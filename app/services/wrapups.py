"""Period parsing and summary data for the wrap-up preview.

A wrap-up covers one month or one year, and must agree with `stats()` in
app/routers/pages.py:

- finished: `app/services/finishes.py` says what counts, for Stats and here.
  The verb (read/watch/play) comes from `status_labels(media_type)`.
- `finished` and `finished_total` count reads. The tiles and the top author
  count items, so a book read twice shows one cover and cannot make its
  author "top" alone.
- added: the day by the server's clock (`local_day.local_stamp`), as in the
  growth chart on Stats.
- top author: the first entry of the comma-joined `authors` string, counted
  over the period's finished items, or over the period's additions when
  nothing was finished.

**The closer look** (`closer_look`) is a section of the page for the signed-in
reader only: their goal, re-reads, stops, top-rated and longest/shortest books,
books per month and journal. Its sources are `finishes`, `reading_goals` and
`journal`. Nothing in `CloserLook` may reach the image, which is made to be
sent to other people (design plan § 2): `summarize` and `Summary` do not carry
it, and the markup built from it holds no `data-wrapup-*` attribute.

Every query here reads `items_live`, never `items` (G105) — a trashed item
must never appear in a count or a tile. Every function takes the caller's
already-open connection; nothing here opens its own `get_db()` (G112).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app import i18n
from app.i18n import N_
from app.config import PLAY_LABELS, READ_LABELS, WATCH_LABELS, status_labels
from app.services import finishes, journal, local_day, reading_goals

# [0-9], not \d: \d accepts digits of other scripts. Used with fullmatch, not an
# anchored match: `$` accepts a trailing line feed.
_PERIOD_RE = re.compile(r"[0-9]{4}(-(0[1-9]|1[0-2]))?")

# read/watch/play order, matching finished_this_year in stats() (pages.py).
_VERB_ORDER = (("read", READ_LABELS), ("watch", WATCH_LABELS), ("play", PLAY_LABELS))

#: SQL: when an item was added, by the server's clock.
_ADDED = local_day.local_stamp("created_at")

_MONTH_NAMES = (
    N_("January"), N_("February"), N_("March"), N_("April"), N_("May"), N_("June"),
    N_("July"), N_("August"), N_("September"), N_("October"), N_("November"), N_("December"),
)


@dataclass(frozen=True)
class Period:
    kind: str   # "month" | "year"
    key: str    # "2026-09" | "2026" — the value bound into the SQL prefix match
    label: str  # "September 2026" | "2026"


#: Top rated: four stars or more (ratings are 1 to 10), at most three.
TOP_RATED_FLOOR = 8
TOP_RATED_CAP = 3


@dataclass(frozen=True)
class CloserLook:
    """What the page's "A closer look" section shows. Never reaches the image."""
    goal: dict | None                # `reading_goals.card` for a year with a goal set
    again: int                       # finishes of something finished before
    stopped: int                     # reads stopped in the period
    rated: list                      # rows id, title, rating
    lengths: tuple | None            # (longest, shortest) rows, or None
    months: list[int] | None         # twelve counts for a year, or None
    no_month: int                    # books finished in the year with no month
    journal: dict | None             # journal.in_period, when the feature is on and it has entries


@dataclass(frozen=True)
class Summary:
    finished: list[tuple[int, str]]        # [(count, done_lower), ...], read/watch/play order, zeros dropped
    finished_total: int                     # reads finished in the period, never capped
    finished_items: int                     # different items among them, never capped
    added_total: int                        # full period total, never capped
    top_author: tuple[str, int] | None
    showing: str | None                     # "finished" | "added" | None
    tiles: list[dict]                       # ≤ cap dicts with id, title, cover_path, media_type


def _current_month_period(today: date) -> Period:
    return Period(
        kind="month",
        key=today.strftime("%Y-%m"),
        label=f"{i18n.gettext(_MONTH_NAMES[today.month - 1])} {today.year}",
    )


def parse_period(raw: str | None, today: date) -> Period:
    """Parse a `?period=` value into a `Period`, falling back to the current month.

    Grammar: ``[0-9]{4}(-(0[1-9]|1[0-2]))?``, matched whole with `fullmatch`. It is
    not ``^\\d{4}...$`` with `match`: `$` accepts a trailing line feed and `\\d`
    accepts digits of other scripts, and either gives a period that matches no
    stored date. Missing, malformed, or a month/year after `today` all fall back
    to the current month — there is no error case.
    """
    if not raw or not _PERIOD_RE.fullmatch(raw):
        return _current_month_period(today)

    if len(raw) == 4:
        year = int(raw)
        if year > today.year:
            return _current_month_period(today)
        return Period(kind="year", key=raw, label=raw)

    year_str, month_str = raw.split("-")
    year, month = int(year_str), int(month_str)
    if (year, month) > (today.year, today.month):
        return _current_month_period(today)
    return Period(kind="month", key=raw, label=f"{i18n.gettext(_MONTH_NAMES[month - 1])} {year}")


def summarize(db, period: Period, cap: int = 24) -> Summary:
    """Build the wrap-up `Summary` for `period` from the caller's open connection."""
    key = period.key
    created_at_prefix = f"substr({_ADDED}, 1, {len(key)}) = ?"

    by_verb_key: dict[str, int] = {}
    for media_type, count in finishes.by_type(db, key).items():
        verb_key = status_labels(media_type).key
        by_verb_key[verb_key] = by_verb_key.get(verb_key, 0) + count

    finished = [
        (by_verb_key.get(verb_key, 0), i18n.gettext(labels.done_lower))
        for verb_key, labels in _VERB_ORDER
    ]
    finished = [(count, word) for count, word in finished if count > 0]
    finished_total = sum(by_verb_key.values())

    added_total = db.execute(
        f"SELECT COUNT(*) as c FROM items_live WHERE {created_at_prefix}",
        (key,),
    ).fetchone()["c"]

    if finished_total > 0:
        author_rows = finishes.authors(db, key)
    else:
        author_rows = db.execute(
            "SELECT authors, COUNT(*) as c FROM items_live "
            f"WHERE {created_at_prefix} AND authors IS NOT NULL AND TRIM(authors) != '' "
            "GROUP BY authors",
            (key,),
        ).fetchall()

    author_counts: dict[str, int] = {}
    for row in author_rows:
        first = row["authors"].split(",")[0].strip()
        if first:
            author_counts[first] = author_counts.get(first, 0) + row["c"]
    top_author = (
        sorted(author_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        if author_counts else None
    )
    # A "top" author nobody repeats is only the alphabetical tie-break winner
    # (qa-wrapups Observation 2), so it is not shown.
    if top_author and top_author[1] < 2:
        top_author = None

    if finished_total > 0:
        showing = "finished"
        tile_rows = finishes.items(db, key, cap)
    elif added_total > 0:
        showing = "added"
        tile_rows = db.execute(
            "SELECT id, title, cover_path, media_type FROM items_live "
            f"WHERE {created_at_prefix} ORDER BY created_at DESC, id DESC LIMIT ?",
            (key, cap),
        ).fetchall()
    else:
        showing = None
        tile_rows = []

    tiles = [
        {"id": row["id"], "title": row["title"], "cover_path": row["cover_path"],
         "media_type": row["media_type"]}
        for row in tile_rows
    ]

    return Summary(
        finished=finished,
        finished_total=finished_total,
        finished_items=finishes.item_count(db, key),
        added_total=added_total,
        top_author=top_author,
        showing=showing,
        tiles=tiles,
    )


def closer_look(db, period: Period, *, with_journal: bool) -> CloserLook | None:
    """The closer look at `period` from the caller's open connection, or None
    when every fact is empty.

    `with_journal` is the journal feature's state, asked by the caller before
    it opened `db` (G112). When false, the journal is not read at all.
    """
    key = period.key
    goal = None
    months = None
    no_month = 0
    if period.kind == "year":
        card = reading_goals.card(db, int(key))
        if card["goal"] is not None:
            goal = card
        by_month = finishes.books_by_month(db, f"{key}-01", f"{key}-12")
        counts = [by_month.get(f"{key}-{n:02d}", 0) for n in range(1, 13)]
        if any(counts):
            months = counts
            no_month = card["count"] - sum(counts)

    entries = journal.in_period(db, key) if with_journal else None
    look = CloserLook(
        goal=goal,
        again=finishes.again(db, key),
        stopped=finishes.stopped(db, key),
        rated=finishes.rated(db, key, TOP_RATED_FLOOR, TOP_RATED_CAP),
        lengths=finishes.page_extremes(db, key),
        months=months,
        no_month=no_month,
        journal=entries if entries and entries["count"] > 0 else None,
    )
    if not (look.goal or look.again or look.stopped or look.rated or look.lengths
            or look.months or look.journal):
        return None
    return look


def latest_period(db, today: date) -> Period:
    """The newest month, up to `today`'s, in which anything was finished or added.

    The page opens here rather than on the current month, which a household that
    catalogues in bursts usually finds empty (qa-wrapups Observation 1). Falls back
    to the current month when the library has nothing dated at all. A date
    that names no real month is skipped here; `summarize` still counts it in its year.
    """
    this_month = today.strftime("%Y-%m")
    added = db.execute(
        f"SELECT MAX(substr({_ADDED}, 1, 7)) AS m FROM items_live "
        f"WHERE {finishes.names_month(_ADDED)} AND substr({_ADDED}, 1, 7) <= ?",
        (this_month,),
    ).fetchone()["m"]
    months = [m for m in (added, finishes.latest_month(db, this_month)) if m]
    return parse_period(max(months, default=None), today)


def _keys(prefix: str) -> set[str]:
    """The period keys a stored date prefix (up to seven characters) fills: its
    year, and its month when it is a full `YYYY-MM` with a real month. `2026`
    and `2026-00` give the year alone; ` c. 1999` gives nothing."""
    if not re.match(r"[0-9]{4}", prefix or ""):
        return set()
    keys = {prefix[:4]}
    if re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", prefix):
        keys.add(prefix)
    return keys


def filled_periods(db, *, with_journal: bool = False) -> set[str]:
    """Every year and month key that holds a live item added, finished or stopped.

    A journal entry counts too, only when `with_journal` is true: the journal
    feature is on, so its entries may fill a closer look (G229). Keys are the
    stored text, so `0999` keeps its zero.
    """
    prefixes = {row["p"] for row in db.execute(
        f"SELECT DISTINCT substr({_ADDED}, 1, 7) AS p FROM items_live "
        f"WHERE {finishes.names_year(_ADDED)}"
    )}
    prefixes |= finishes.periods(db) | finishes.stopped_periods(db)
    if with_journal:
        prefixes |= journal.entry_periods(db)
    return {key for prefix in prefixes for key in _keys(prefix)}


def period_options(today: date, filled: set[str], chosen: Period) -> list[tuple[str, str]]:
    """Picker choices, newest first: each year with something, then its months.

    `filled` plus today's year and month and the chosen period; a month brings
    its year. Nothing after today is listed, which `parse_period` refuses.
    """
    keys = set(filled) | {f"{today.year:04d}", today.strftime("%Y-%m"), chosen.key}
    keys |= {key[:4] for key in keys}
    this_month = today.strftime("%Y-%m")
    years = sorted((k for k in keys if len(k) == 4 and int(k) <= today.year), reverse=True)
    options: list[tuple[str, str]] = []
    for year in years:
        options.append((year, i18n.gettext("%(year)s — whole year") % {"year": int(year)}))
        for month in sorted((k for k in keys if len(k) == 7 and k[:4] == year
                             and k <= this_month), reverse=True):
            month_name = _MONTH_NAMES[int(month[5:]) - 1]
            options.append((month, f"{i18n.gettext(month_name)} {int(year)}"))
    return options
