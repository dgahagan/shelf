"""Release radar: watched series, announced volumes, and the daily digest.

Helpers take the caller's connection. `run_pass` owns its connections: it
opens a short `get_db()` block for each read or write and never holds one
across an `await` (G3, G112). No module-level state (G13). Every read of
`items` goes through `items_live` (G105).

A row is *held* when the library already has the book, owned or wishlisted:
by `hardcover_book_id` anywhere in the library, or by casefolded title of a
book-family item within the watched series (the completeness check's rule,
`series.py`). A held row
is never inserted, never digested, and hidden from `/upcoming`.
"""

import json
import logging
import sqlite3
from datetime import date, datetime, timedelta, timezone

from app import i18n
from app.config import BOOK_MEDIA_TYPES
from app.database import get_db, get_setting
from app.i18n import N_
from app.services import hardcover, lists, notify, series_names

logger = logging.getLogger(__name__)

DEFAULT_CAP = 50
MAX_CAP = 200
# How far back a dated announcement may be and still be recorded.
QUALIFY_DAYS = 30
# Unheld, undismissed rows dated longer ago than this are deleted.
PRUNE_DAYS = 60
WEEK_DAYS = 7
# The page size of `/upcoming` and the most `/api/v1/upcoming` returns. Its
# users read it at call time, never as a default argument.
VISIBLE_LIMIT = 500

# A pass ends on these: every further call would be refused too.
_ENDING_OUTCOMES = ("rejected", "rate_limited", "no_credential")

# The book family, as `series.py`'s BOOK_FAMILY_TYPES: an owned tie-in game
# titled like an announced novel does not hold it (#271, diff-review gemini-F6).
_BOOK_TYPES = tuple(sorted(BOOK_MEDIA_TYPES))
_BOOK_TYPES_IN = "(" + ", ".join("?" * len(_BOOK_TYPES)) + ")"


def get_cap(db) -> int:
    """Most watches checked per pass; missing or out-of-range reads as the default."""
    raw = get_setting(db, "release_radar_cap")
    try:
        value = int(raw) if raw else DEFAULT_CAP
    except ValueError:
        return DEFAULT_CAP
    return value if 1 <= value <= MAX_CAP else DEFAULT_CAP


def select_watches(db, cap: int) -> list:
    """Watches whose series still has a live item: never-checked first, then
    oldest check, ties by id. That order is the round-robin."""
    return db.execute(
        "SELECT w.id, w.series_name FROM release_watches_live w "
        "WHERE EXISTS (SELECT 1 FROM items_live i "
        f"WHERE {series_names.JOIN_SQL.format(a='i.series_name', b='w.series_name')}) "
        "ORDER BY w.checked_at IS NOT NULL, w.checked_at ASC, w.id ASC "
        "LIMIT ?",
        (cap,),
    ).fetchall()


def _title_key(title) -> str:
    return (title or "").casefold().strip()


def held_keys(db, series_name: str) -> tuple[set, set]:
    """`(hardcover ids held anywhere, casefolded book titles held in this series)`.

    Held means owned or wishlisted; an item that is neither does not hold.
    """
    held = f"(i.owned = 1 OR {lists.WISHLISTED_SQL})"
    ids = {
        r[0] for r in db.execute(
            f"SELECT i.hardcover_book_id FROM items_live i "
            f"WHERE i.hardcover_book_id IS NOT NULL AND {held}"
        ).fetchall()
    }
    titles = {
        _title_key(r[0]) for r in db.execute(
            f"SELECT i.title FROM items_live i "
            f"WHERE {series_names.MATCH_SQL.format(col='i.series_name')} "
            f"AND i.media_type IN {_BOOK_TYPES_IN} AND {held}",
            (series_names.key(series_name), *_BOOK_TYPES),
        ).fetchall()
    }
    return ids, titles


def _is_held(keys: tuple[set, set], hc_book_id, title) -> bool:
    ids, titles = keys
    return hc_book_id in ids or _title_key(title) in titles


def qualifies(row: dict, today: date) -> bool:
    """A parsed Hardcover row worth recording: dated no more than 30 days
    ago, or undated with a release year of this year or later."""
    raw = row.get("release_date")
    if raw:
        try:
            return date.fromisoformat(raw) >= today - timedelta(days=QUALIFY_DAYS)
        except ValueError:
            return False
    year = row.get("release_year")
    return isinstance(year, int) and year >= today.year


def _safe_cover(url) -> str | None:
    # The CSP allows `img-src https:`; anything else would be a violation at render.
    return url if isinstance(url, str) and url.startswith("https://") else None


def upsert_rows(db, watch_id: int, rows: list[dict]) -> None:
    """Insert new (watch, book) pairs and refresh known ones.

    One statement per row, no read-then-write (G18). The update never touches
    `notified_at`, `reminded_at` or `dismissed`, so a date slip does not
    re-announce and a dismissal survives.
    """
    for r in rows:
        authors = r.get("authors")
        if isinstance(authors, (list, tuple)):
            authors = ", ".join(a for a in authors if a) or None
        db.execute(
            "INSERT INTO upcoming_releases (watch_id, hc_book_id, title, authors, "
            "cover_url, series_position, release_date) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(watch_id, hc_book_id) DO UPDATE SET "
            "title = excluded.title, authors = excluded.authors, "
            "cover_url = excluded.cover_url, series_position = excluded.series_position, "
            "release_date = excluded.release_date",
            (watch_id, r["hardcover_book_id"], r["title"], authors,
             _safe_cover(r.get("cover_url")), r.get("series_position"),
             r.get("release_date")),
        )


def mark_watch(db, watch_id: int, state: str) -> None:
    """Record an answered check: `ok` or `not_found`, stamped now."""
    db.execute(
        "UPDATE release_watches SET check_state = ?, checked_at = datetime('now') "
        "WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)",
        (state, watch_id),
    )


def _iter_unheld(db, rows):
    """The rows the library does not hold, one at a time. A series is looked up
    when its first row is reached, so a caller that stops early pays no more."""
    keys_by_series: dict = {}
    for r in rows:
        series = r["series_name"]
        key = series_names.key(series)
        if key not in keys_by_series:
            keys_by_series[key] = held_keys(db, series)
        if not _is_held(keys_by_series[key], r["hc_book_id"], r["title"]):
            yield dict(r)


def _unheld(db, rows) -> list[dict]:
    return list(_iter_unheld(db, rows))


_ROW_SELECT = (
    "SELECT u.id, u.watch_id, u.hc_book_id, u.title, u.authors, u.cover_url, "
    "u.series_position, u.release_date, u.notified_at, u.reminded_at, "
    "w.series_name FROM upcoming_releases u "
    "JOIN release_watches_live w ON w.id = u.watch_id "
    "WHERE u.dismissed = 0 "
)


def digest_rows(db, today: date) -> tuple[list[dict], list[dict]]:
    """`(new, out_this_week)` among undismissed, unheld rows.

    New is every row never announced. Out this week is an already-announced
    row dated today to today+7 that has had no reminder. A new row dated
    this week is in New only; `stamp` reminds it at the same time.
    """
    rows = _unheld(db, db.execute(
        _ROW_SELECT + "ORDER BY u.release_date IS NULL, u.release_date, "
        "w.series_name COLLATE NOCASE, u.series_position, u.id"
    ).fetchall())
    start, end = today.isoformat(), (today + timedelta(days=WEEK_DAYS)).isoformat()
    new = [r for r in rows if r["notified_at"] is None]
    week = [
        r for r in rows
        if r["notified_at"] is not None and r["reminded_at"] is None
        and r["release_date"] is not None and start <= r["release_date"] <= end
    ]
    return new, week


def in_week(row: dict, today: date) -> bool:
    d = row.get("release_date")
    return d is not None and today.isoformat() <= d <= (today + timedelta(days=WEEK_DAYS)).isoformat()


def _position(pos) -> str:
    if pos is None:
        return ""
    return f" #{int(pos)}" if float(pos).is_integer() else f" #{pos}"


def _line(r: dict) -> str:
    return (f"{r['title']} — {r['series_name']}{_position(r['series_position'])} — "
            f"{r['release_date'] or 'date TBA'}")


def build_digest(new: list[dict], this_week: list[dict],
                 library: str | None = None) -> tuple[str, str]:
    """Title and body for one digest. Omits an empty section. With `library`
    set (a server with more than one library) the title reads
    `Shelf · <library>: …`; with None it is `Shelf: …`."""
    n = len(new) + len(this_week)
    prefix = f"Shelf · {library}" if library else "Shelf"
    title = f"{prefix}: {n} release update{'' if n == 1 else 's'}"
    parts = []
    if new:
        parts.append("New:\n" + "\n".join(_line(r) for r in new))
    if this_week:
        parts.append("Out this week:\n" + "\n".join(_line(r) for r in this_week))
    return title, "\n\n".join(parts)


def stamp(db, ids_new: list[int], ids_week: list[int]) -> None:
    """Mark rows announced (`notified_at`) and reminded (`reminded_at`)."""
    for rid in ids_new:
        db.execute("UPDATE upcoming_releases SET notified_at = datetime('now') WHERE id = ?", (rid,))
    for rid in ids_week:
        db.execute("UPDATE upcoming_releases SET reminded_at = datetime('now') WHERE id = ?", (rid,))


def prune(db, today: date) -> int:
    """Delete undismissed rows dated more than 60 days ago. A held row is
    hidden anyway and cannot re-qualify, so its deletion loses nothing."""
    cur = db.execute(
        "DELETE FROM upcoming_releases "
        "WHERE release_date < date(?, ?) AND dismissed = 0 "
        "AND watch_id IN (SELECT id FROM release_watches_live)",
        (today.isoformat(), f"-{PRUNE_DAYS} days"),
    )
    return cur.rowcount


def visible_rows(db) -> list[dict]:
    """Every `/upcoming` row: undismissed, unheld, dated first by date, then
    undated, then by series and position. Callers cut their own page."""
    rows = db.execute(
        _ROW_SELECT + "ORDER BY u.release_date IS NULL, u.release_date, "
        "w.series_name COLLATE NOCASE, u.series_position, u.id"
    ).fetchall()
    return _unheld(db, rows)


def iter_recent(db, *, days: int = 14, after_id: int = 0):
    """The `/upcoming` rows recorded in the last `days` days with an id above
    `after_id`, newest first and lazily.

    For a page load, where `visible_rows` is too slow: `next(..., None)` checks
    only the series it has to.
    """
    return _iter_unheld(db, db.execute(
        _ROW_SELECT + "AND u.id > ? AND u.created_at > datetime('now', ?) "
        "ORDER BY u.id DESC",
        (after_id, f"-{int(days)} days"),
    ))


def next_release_date(rows: list[dict], today: date) -> str | None:
    """The first release date on or after `today` among `visible_rows` output,
    which is already ordered dated-first ascending; None if there is none."""
    floor = today.isoformat()
    for r in rows:
        if r["release_date"] and r["release_date"] >= floor:
            return r["release_date"]
    return None


_OUTCOME_TEXT = {
    "rejected": N_("Hardcover refused the token"),
    "rate_limited": N_("Hardcover rate limit"),
    "no_credential": N_("no Hardcover token"),
}


def describe_last_run(stamp_value: str | None, summary: str | None) -> str:
    """The Settings "Last run" text, or `Never`.

    `YYYY-MM-DD HH:MM UTC — N checked[, M not found][, K failed][, stopped: why]`.
    A missing or unreadable summary shows the time alone.
    """
    try:
        when = datetime.fromtimestamp(float(stamp_value), timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (TypeError, ValueError, OverflowError, OSError):
        return i18n.pgettext("last run", "Never")
    try:
        info = json.loads(summary)
        text = i18n.gettext("%(when)s — %(count)s checked") % {"when": when, "count": int(info["checked"])}
        if int(info.get("not_found") or 0):
            text += i18n.gettext(", %(count)s not found on Hardcover") % {"count": int(info["not_found"])}
        if int(info.get("failed") or 0):
            text += i18n.gettext(", %(count)s failed (no usable answer from Hardcover)") % {
                "count": int(info["failed"])}
        why = _OUTCOME_TEXT.get(info.get("outcome"))
        if why:
            text += i18n.gettext(", stopped: %(why)s") % {"why": i18n.gettext(why)}
        return text
    except (TypeError, ValueError, KeyError):
        return when


def _save_answer(watch: dict, result, today: date) -> None:
    """Store one watch's answer and stamp it, in one transaction: a failure
    leaves neither a row nor a stamp."""
    with get_db() as db:
        if result.outcome == "no_match":
            mark_watch(db, watch["id"], "not_found")
            return
        keys = held_keys(db, watch["series_name"])
        # Admit and refresh are separate: a new book must qualify and be
        # unheld, but a stored one is refreshed whatever its new date, or a
        # slip past the 30-day window would leave a false future date.
        known = {
            r[0] for r in db.execute(
                "SELECT hc_book_id FROM upcoming_releases WHERE watch_id = ?",
                (watch["id"],),
            ).fetchall()
        }
        rows = [
            r for r in (result.payload or [])
            if r["hardcover_book_id"] in known
            or (qualifies(r, today)
                and not _is_held(keys, r["hardcover_book_id"], r["title"]))
        ]
        upsert_rows(db, watch["id"], rows)
        mark_watch(db, watch["id"], "ok")


async def run_pass(token: str, *, cap: int, targets: list[tuple[str, str]],
                   library: str | None = None, today: date | None = None) -> dict:
    """One daily pass. Returns the summary
    `{checked, not_found, failed, outcome, new, reminded, sent}`.

    `checked` counts watches Hardcover answered (found or not found);
    `failed` counts transport failures and answers that could not be read or
    saved. Those record nothing, so the watch keeps its place and is asked
    again; the next watch still runs. `sqlite3.OperationalError` is the
    exception: a locked or full database is not one series' fault, so it ends
    the pass and reaches the caller. `outcome` is `complete`, or the outcome that ended the
    pass early (`rejected`, `rate_limited`, `no_credential`).

    `targets` is the library's `[(url, fmt), …]` from `notify.notify_targets`,
    resolved by the caller outside this household's scope. The digest goes to
    each in turn; one that raises or refuses does not stop the rest. The rows
    are stamped when any target accepted, or when there are no targets; when
    every target refused they stay unstamped and the next run sends again.
    """
    today = today or date.today()
    with get_db() as db:
        watches = [dict(w) for w in select_watches(db, cap)]

    checked = not_found = failed = 0
    outcome = "complete"
    for w in watches:
        try:
            result = await hardcover.get_series_upcoming(w["series_name"], token, today=today)
            if result.outcome in _ENDING_OUTCOMES:
                outcome = result.outcome
                break
            if result.outcome == "transport_failed":
                failed += 1
                continue
            _save_answer(w, result, today)
        except sqlite3.OperationalError:
            raise
        except Exception as exc:
            failed += 1
            # After the transaction has closed (G3), and the type only: the
            # text can hold what the provider sent (G76).
            logger.warning("Release check failed for watch %d: %s",
                           w["id"], type(exc).__name__)
            continue
        checked += 1
        if result.outcome == "no_match":
            not_found += 1

    with get_db() as db:
        new, week = digest_rows(db, today)
    ids_new = [r["id"] for r in new]
    ids_week = [r["id"] for r in week] + [r["id"] for r in new if in_week(r, today)]

    sent = False
    deliver = True
    if (new or week) and targets:
        title, body = build_digest(new, week, library)
        for url, fmt in targets:
            try:
                ok = await notify.send_notification(url, title, body, fmt)
            except Exception as exc:
                # The type only: an httpx error's string embeds the URL (G76).
                logger.warning("Release digest send failed: %s", type(exc).__name__)
                continue
            sent = sent or bool(ok)
        deliver = sent
        if not sent:
            logger.warning("Release digest for %d row(s) was not accepted", len(new) + len(week))
    with get_db() as db:
        if deliver:
            stamp(db, ids_new, ids_week)
        prune(db, today)
    return {"checked": checked, "not_found": not_found, "failed": failed,
            "outcome": outcome, "new": len(new), "reminded": len(week), "sent": sent}
