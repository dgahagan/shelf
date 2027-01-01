"""The bell: which notices a person has, which are new to them, and opening it.

Shelf works each notice out elsewhere (borrow requests, loans, price
drops, announced volumes, an update of Shelf, a newer version, Trash, missing covers). This module
only gathers them for one person in the active library and remembers what that
person has seen. Nothing is stored per notice: a notice goes when its cause
goes.

Up to four `user_settings` rows for each person:

- `bell_seen.<household id>`: JSON with the highest `request`, `loan`, `price`,
  `release`, `borrowed` and `lent_soon` id listed so far, and `at`, the UTC moment the bell was last
  opened there. One row for each library.
- `bell_seen_version`: the newest version listed, for the whole server.
- `bell_seen_update`: the version whose "Shelf was updated to" was listed last.
- `update_notes_seen`: the version that ran when this person last opened the
  version page after an update. It takes that notice off their list.

No row, or one that does not hold exactly that, means nothing was seen. The two
last ids came later (0.188.0): a row without them has 0 there and keeps the rest,
or everything would be new to everybody after that update.

Trash and missing covers are listed but never new: Trash has its own banner,
and every scanned book has no cover for some seconds.

Every function takes the caller's connection, opened in the active library's
scope, and opens no other (G112). Nothing here logs, since `open_bell` runs
under the write lock (G3), and nothing is cached (G13).
"""

import json
from dataclasses import asdict, dataclass
from datetime import datetime

from app import household
from app.features import feature_enabled
from app.routers.checkouts import OVERDUE_AT_CONDITION, get_overdue_days
from app.row_ids import fits_sqlite_int
from app.services import (
    borrow_requests,
    loan_reminders,
    price_alerts,
    release_notes,
    release_radar,
    trash,
    update_check,
    user_settings,
)
from app.version import Build

DROPS_NAMED = 5
VERSION_KEY = "bell_seen_version"
UPDATE_KEY = "bell_seen_update"
NOTES_KEY = "update_notes_seen"

_MOMENT_SQL = "SELECT strftime('%Y-%m-%d %H:%M:%f', 'now')"


@dataclass(frozen=True)
class Seen:
    """What one person has seen in one library."""

    request: int = 0
    loan: int = 0
    price: int = 0
    release: int = 0
    borrowed: int = 0
    lent_soon: int = 0
    at: str | None = None


def kinds(user: dict | None) -> frozenset[str]:
    """The kinds of notice this person can have in the active library.

    No query of its own, but a cold flag cache makes `feature_enabled` open a
    connection and perhaps log. So ask before opening one, and pass the answer
    on. A server admin always has `updated` and `version`; with the update
    check off the second answers nothing.
    """
    if not user or not user.get("household_id"):
        return frozenset()
    found = set()
    if user.get("role") in ("admin", "editor"):
        found.add("covers")
        if feature_enabled("lending"):
            found |= {"requests", "overdue", "borrowed", "lent_soon"}
        if feature_enabled("price_alerts"):
            found.add("prices")
        if feature_enabled("release_radar") and feature_enabled("hardcover"):
            found.add("releases")
    if user.get("role") == "admin":
        found.add("trash")
    if user.get("is_server_admin"):
        found |= {"updated", "version"}
    return frozenset(found)


def has_new(db, user: dict, allowed: frozenset[str], build: Build) -> bool:
    """Does any notice light the dot? Stops at the first that does.

    This runs on every page, so the cheap reads come first, and
    `release_radar.visible_rows` and the covers count are never asked.
    """
    moment = _moment(db)
    seen = _seen(db, user, moment)
    if "requests" in allowed and borrow_requests.any_actionable_after(db, seen.request):
        return True
    if "overdue" in allowed and _overdue(db, seen, moment)[2]:
        return True
    if "borrowed" in allowed and _borrowed(db, seen, moment)[2]:
        return True
    if "lent_soon" in allowed and _lent_soon(db, seen, moment)[2]:
        return True
    if "updated" in allowed and was_updated(db, user, build) and _update_is_new(db, user, build):
        return True
    if "version" in allowed:
        version = update_check.newest(db, build)
        if version and _version_is_new(db, user, version):
            return True
    if "prices" in allowed and price_alerts.recent_drops(db, after_id=seen.price):
        return True
    return "releases" in allowed and next(
        release_radar.iter_recent(db, after_id=seen.release), None) is not None


def open_bell(db, user: dict, allowed: frozenset[str], build: Build) -> list[dict]:
    """The notices to list, and remember them as seen by this person.

    Call it inside `BEGIN IMMEDIATE`, with the account and the membership
    checked again there. Each entry has `kind`, `new` and `path` (without the
    base path), then what its sentence needs: `count`, or `title`, `previous`
    and `price` as numbers, or `version`, and `running` for a newer one. `more_prices` leads
    nowhere (`path` is None): it holds the remaining `drops`, each with its own
    `path`, `new` and the words of a `price`. A stored id never goes down, or a notice whose item comes back would be announced twice.
    """
    moment = _moment(db)
    seen = _seen(db, user, moment)
    top = asdict(seen) | {"at": moment}
    entries = []

    def add(kind, new, path, **words):
        entries.append({"kind": kind, "new": bool(new), "path": path, **words})

    def priced(drop):
        return {"new": drop["id"] > seen.price, "path": f"/item/{drop['item_id']}",
                "title": drop["title"], "previous": drop["previous"], "price": drop["price"]}

    if "requests" in allowed:
        count, highest = borrow_requests.actionable_summary(db)
        if count:
            add("requests", highest > seen.request, "/borrow-requests", count=count)
            top["request"] = max(seen.request, highest)
    if "overdue" in allowed:
        count, highest, new = _overdue(db, seen, moment)
        if count:
            add("overdue", new, "/browse?lent_out=1", count=count)
            top["loan"] = max(seen.loan, highest)
    if "lent_soon" in allowed:
        count, highest, new = _lent_soon(db, seen, moment)
        if count:
            add("lent_soon", new, "/browse?lent_out=1", count=count)
            top["lent_soon"] = max(seen.lent_soon, highest)
    if "borrowed" in allowed:
        count, highest, new = _borrowed(db, seen, moment)
        if count:
            add("borrowed", new, "/borrowing", count=count)
            top["borrowed"] = max(seen.borrowed, highest)
    if "prices" in allowed:
        drops = price_alerts.recent_drops(db)
        for drop in drops[:DROPS_NAMED]:
            entries.append({"kind": "price", **priced(drop)})
        if rest := drops[DROPS_NAMED:]:
            add("more_prices", rest[0]["id"] > seen.price, None, count=len(rest), drops=[priced(d) for d in rest])
        if drops:
            top["price"] = max(seen.price, drops[0]["id"])
    if "releases" in allowed:
        recent = list(release_radar.iter_recent(db))
        if recent:
            add("releases", recent[0]["id"] > seen.release, "/upcoming", count=len(recent))
            top["release"] = max(seen.release, recent[0]["id"])
    if "updated" in allowed and was_updated(db, user, build):
        add("updated", _update_is_new(db, user, build), "/settings/version#releases", version=build.number)
        user_settings.put(db, user["id"], UPDATE_KEY, build.number)
    if "version" in allowed:
        version = update_check.newest(db, build)
        if version:
            add("version", _version_is_new(db, user, version), "/settings/version#updates",
                version=version, running=build.number)
            before = _seen_version(db, user)
            if before is None or release_notes.parts(version) > before:
                user_settings.put(db, user["id"], VERSION_KEY, version)
    if "trash" in allowed and (count := trash.expired_count(db)):
        add("trash", False, "/trash?expired=1", count=count)
    if "covers" in allowed:
        from app.routers.cover_review import queue_total

        if count := queue_total(db):
            add("covers", False, "/cover-review", count=count)

    user_settings.put(db, user["id"], _seen_key(db), json.dumps(top))
    return entries


def _overdue(db, seen: Seen, moment: str) -> tuple[int, int, bool]:
    """`(how many loans are overdue, the highest id, is any new)`.

    A loan is new when it was not overdue yet at the last opening, or came
    after the loans listed then. The join drops loans on trashed items (G114),
    as `count_overdue` does.
    """
    days = get_overdue_days(db)
    then = seen.at or "0000-01-01 00:00:00.000"
    row = db.execute(
        "SELECT COUNT(*), COALESCE(MAX(c.id), 0), "
        f"COALESCE(MAX(c.id > ? OR NOT ({OVERDUE_AT_CONDITION})), 0) "
        "FROM checkouts_live c JOIN items_live i ON i.id = c.item_id "
        f"WHERE {OVERDUE_AT_CONDITION}",
        (seen.loan, then, then, days, moment, moment, days),
    ).fetchone()
    return row[0], row[1], bool(row[2])


def _lent_soon(db, seen: Seen, moment: str) -> tuple[int, int, bool]:
    """The same three facts, for lent loans that are due soon."""
    days = loan_reminders.days_ahead(db)
    if not days:
        return 0, 0, False
    then = seen.at or "0000-01-01 00:00:00.000"
    rule = loan_reminders.LENT_SOON_AT
    row = db.execute(
        f"SELECT COUNT(*), COALESCE(MAX(c.id), 0), COALESCE(MAX(c.id > ? OR NOT {rule}), 0) "
        f"FROM checkouts_live c JOIN items_live i ON i.id = c.item_id WHERE {rule}",
        (seen.lent_soon, then, then, then, days, moment, moment, moment, days),
    ).fetchone()
    return row[0], row[1], bool(row[2])


def _borrowed(db, seen: Seen, moment: str) -> tuple[int, int, bool]:
    """The same, for what this library borrowed and has to bring back: due soon or
    overdue. One is new twice: when it becomes due soon, and when the date passed."""
    days = loan_reminders.days_ahead(db)
    then = seen.at or "0000-01-01 00:00:00.000"
    soon, late = loan_reminders.BORROWED_SOON_AT, loan_reminders.BORROWED_OVERDUE_AT
    ahead = days or -1  # off: the window ends before it starts, so nothing is "soon"
    row = db.execute(
        "SELECT COUNT(*), COALESCE(MAX(id), 0), "
        "COALESCE(MAX(id > ? OR NOT (soon_then OR late_then) OR (late AND NOT late_then)), 0) "
        f"FROM (SELECT b.id, {late} AS late, {late} AS late_then, {soon} AS soon_then "
        "FROM borrowings_live b JOIN items_live i ON i.id = b.item_id "
        f"WHERE b.returned_on IS NULL AND b.due_date IS NOT NULL AND ({late} OR {soon}))",
        (seen.borrowed, moment, then, then, then, then, ahead, moment, moment, moment, moment, ahead),
    ).fetchone()
    return row[0], row[1], bool(row[2])


def _version_is_new(db, user: dict, version: str) -> bool:
    before = _seen_version(db, user)
    return ((before is None or release_notes.parts(version) > before)
            and not update_check.is_dismissed(db, user["id"], version))


def was_updated(db, user: dict, build: Build) -> bool:
    """Was Shelf updated to this copy, and has this server admin not opened the
    version page since? A first start, a downgrade and an unknown version are no
    update (`release_notes.updated_from`)."""
    return (release_notes.updated_from(db, build) is not None
            and _stored(db, user, NOTES_KEY) != build.number.encode())


def _update_is_new(db, user: dict, build: Build) -> bool:
    return _stored(db, user, UPDATE_KEY) != build.number.encode()


def close_update(db, user: dict, build: Build) -> None:
    """The person has the version page open: take "Shelf was updated to" off
    their list. Call it inside `BEGIN IMMEDIATE`. Without that notice it writes
    nothing."""
    if was_updated(db, user, build):
        user_settings.put(db, user["id"], NOTES_KEY, build.number)


# --- What was seen ---


def _moment(db) -> str:
    """Now, in UTC with fractions of a second. One moment judges the loans and
    is stored as `at`: whole seconds would call a loan new twice that became
    overdue within the second of the opening."""
    return db.execute(_MOMENT_SQL).fetchone()[0]


def _seen_key(db) -> str:
    return f"bell_seen.{household.scope_id(db)}"


def _stored(db, user: dict, key: str) -> bytes | None:
    # As bytes: a row edited by hand can hold text the driver would raise on.
    row = db.execute(
        "SELECT CAST(value AS BLOB) FROM user_settings WHERE user_id = ? AND key = ?",
        (user["id"], key),
    ).fetchone()
    return row[0] if row else None


def _seen(db, user: dict, moment: str) -> Seen:
    raw = _stored(db, user, _seen_key(db))
    if raw is None:
        return Seen()
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return Seen()
    if not isinstance(data, dict):
        return Seen()
    ids = [data.get(name) for name in ("request", "loan", "price", "release")]
    ids += [data.get(name, 0) for name in ("borrowed", "lent_soon")]
    at = data.get("at")
    # `type`, not isinstance: True is an int. A time in the future means the
    # clock went back.
    if not all(type(i) is int and i >= 0 and fits_sqlite_int(i) for i in ids) or not _is_moment(at) or at > moment:
        return Seen()
    return Seen(*ids, at=at)


def _is_moment(text) -> bool:
    """Is it exactly what `_moment` writes? SQLite reads anything else its own way."""
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f").isoformat(" ", "milliseconds") == text
    except (TypeError, ValueError):
        return False


def _seen_version(db, user: dict) -> tuple[int, ...] | None:
    text = (_stored(db, user, VERSION_KEY) or b"").decode("utf-8", "replace")
    return release_notes.parts(text) if release_notes.NUMBER.fullmatch(text) else None
