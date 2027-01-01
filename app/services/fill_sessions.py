"""Shelf Fill sessions: a named run of scans onto shelves, and its entries.

A session (`fill_sessions`) belongs to the library; any editor opens it on any
device. Each scan that files an item, or that is put aside to decide later,
is one entry (`fill_entries`). This module is the only one that names either
table.

**A NULL foreign key never carries domain meaning here** (G146). Starting a
session needs a shelf, so a session whose `location_id` is NULL is one whose
shelf was deleted, and its name reads from `location_name`. An entry's
`result` is what the scan did; a deleted item or copy leaves it as it was.

Reads go through `fill_sessions_live`, `fill_entries_live`, `items_live`,
`copies_live` and `locations_live` (G105), so another library's session reads
as missing everywhere. Writes take the caller's connection and transaction:
the caller holds `BEGIN IMMEDIATE` around the decision and the write together
(G18). `check_claim` is the one function that opens a connection of its own. Every INSERT names `household_id`; every UPDATE and DELETE carries the
household predicate. Nothing here logs: it runs inside write transactions (G3).

Functions return data and raise outcome exceptions, never copy: the route
picks the fragment and the template holds the words.
"""

from __future__ import annotations

import datetime
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from app import household
from app.database import get_db
from app.live_user import require_live_user
from app.services import item_copies

#: The results a filed entry may carry. `deferred` is written only by `defer`.
FILED = ("added", "moved")

#: The panel's page size (design § 6).
PANEL_PAGE = 50


class SessionMissing(LookupError):
    """No such session in this library (deleted, or another library's id)."""


class SessionClosed(RuntimeError):
    """The session is finished; a scan into it files nothing."""


class ShelfMissing(ValueError):
    """Starting a session needs a shelf of this library that exists."""


class NameEmpty(ValueError):
    """A session's name may not be blank."""


class KeyTaken(RuntimeError):
    """This request key is already recorded in the session. Roll back."""


class AlreadyResolved(RuntimeError):
    """The deferred entry is gone or already decided. Roll back."""


# ── Sessions ────────────────────────────────────────────────────────────────

_SESSION_SELECT = (
    "SELECT s.id, s.name, l.id AS location_id, "
    "       COALESCE(l.name, s.location_name) AS location_name, "
    "       s.media_type, s.platform, s.tags, s.started_by, "
    "       COALESCE(NULLIF(u.display_name, ''), u.username) AS starter_name, "
    "       s.started_at, s.finished_at, "
    "       (SELECT COUNT(*) FROM fill_entries_live e "
    "        WHERE e.session_id = s.id AND e.result = 'deferred') AS open_decisions "
    "FROM fill_sessions_live s "
    "LEFT JOIN locations_live l ON l.id = s.location_id "
    "LEFT JOIN users u ON u.id = s.started_by "
)


def _session_dict(row) -> dict[str, Any] | None:
    if row is None:
        return None
    session = dict(row)
    session["location_deleted"] = session["location_id"] is None
    session["is_open"] = session["finished_at"] is None
    return session


def _shelf_name(db, location_id: int | None) -> str | None:
    if not location_id:
        return None
    row = db.execute(
        "SELECT name FROM locations_live WHERE id = ?", (location_id,)
    ).fetchone()
    return None if row is None else row["name"]


def _writer(db) -> int | None:
    """The actor (the signed-in person, never a reader they read as),
    re-checked under the lock before a write names them (G209)."""
    user_id = household.actor(db)
    if user_id is not None:
        require_live_user(db, user_id)
    return user_id


def default_name(shelf_name: str, day: datetime.date | None = None) -> str:
    """`<shelf> · <YYYY-MM-DD>` (decision 8)."""
    return f"{shelf_name} · {(day or datetime.date.today()).isoformat()}"


def create_session(
    db, *, name: str | None, location_id: int | None, media_type: str = "auto",
    platform: str = "", tags: str = "",
) -> int:
    """Start a session on a shelf and return its id. Caller holds the write lock.

    A blank name takes `default_name`. Raises `ShelfMissing` when the shelf is
    not one of this library's.
    """
    shelf = _shelf_name(db, location_id)
    if shelf is None:
        raise ShelfMissing(location_id)
    name = (name or "").strip() or default_name(shelf)
    user_id = _writer(db)
    cursor = db.execute(
        "INSERT INTO fill_sessions (household_id, name, location_id, location_name, "
        "media_type, platform, tags, started_by) "
        f"VALUES ({household.SCOPE_SQL}, ?, ?, ?, ?, ?, ?, ?)",
        (name, location_id, shelf, media_type or "auto", platform or "", tags or "", user_id),
    )
    return cursor.lastrowid


def get_session(db, session_id: int | None) -> dict[str, Any] | None:
    """The session (open or finished) with its derived fields, or None."""
    if not session_id:
        return None
    return _session_dict(
        db.execute(_SESSION_SELECT + "WHERE s.id = ?", (session_id,)).fetchone()
    )


def list_sessions(db, limit: int = 100) -> list[dict[str, Any]]:
    """The library's sessions: open ones first, then newest first."""
    rows = db.execute(
        _SESSION_SELECT
        + "ORDER BY s.finished_at IS NOT NULL, s.started_at DESC, s.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [_session_dict(r) for r in rows]


def rename(db, session_id: int, name: str | None) -> bool:
    """Rename a session. False when it is missing; `NameEmpty` when blank."""
    name = (name or "").strip()
    if not name:
        raise NameEmpty()
    return db.execute(
        "UPDATE fill_sessions SET name = ? WHERE id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (name, session_id),
    ).rowcount > 0


def finish(db, session_id: int) -> bool:
    """Stamp `finished_at` on an open session. False when missing or finished."""
    return db.execute(
        "UPDATE fill_sessions SET finished_at = datetime('now') "
        "WHERE id = ? AND finished_at IS NULL "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (session_id,),
    ).rowcount > 0


def reopen(db, session_id: int) -> bool:
    """Clear `finished_at`. False when missing or already open."""
    return db.execute(
        "UPDATE fill_sessions SET finished_at = NULL "
        "WHERE id = ? AND finished_at IS NOT NULL "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (session_id,),
    ).rowcount > 0


def delete_session(db, session_id: int) -> int | None:
    """Delete the record and its entries; no item, copy or position changes.

    Returns how many open decisions went with it, or None when the session is
    missing. Caller holds the write lock, so the count is the one deleted.
    """
    session = get_session(db, session_id)
    if session is None:
        return None
    db.execute(
        "DELETE FROM fill_sessions WHERE id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (session_id,),
    )
    return session["open_decisions"]


def open_session_for_write(
    db, session_id: int | None, *, allow_finished: bool = False,
) -> dict[str, Any]:
    """The session a scan writes into, or `SessionMissing` / `SessionClosed`.

    **Call it inside the caller's `BEGIN IMMEDIATE`** (G18): a scan racing
    Finish or Delete must see the row as it is now. `allow_finished` is for an
    item already filed before the session was finished (rev 2, codex R1).
    """
    session = get_session(db, session_id)
    if session is None:
        raise SessionMissing(session_id)
    if not session["is_open"] and not allow_finished:
        raise SessionClosed(session_id)
    return session


# ── Entries ─────────────────────────────────────────────────────────────────

_ENTRY_SELECT = (
    "SELECT e.id, e.session_id, e.request_key, e.barcode, l.id AS location_id, "
    "       e.location_name, e.media_type, e.platform, e.tags, e.result, "
    "       e.item_id, e.copy_id, e.scanned_by, e.scanned_at, e.resolved_at "
    "FROM fill_entries_live e LEFT JOIN locations_live l ON l.id = e.location_id "
)


def find_by_key(db, session_id: int, key: str) -> dict[str, Any] | None:
    """The entry this request key already recorded in the session, or None."""
    row = db.execute(
        _ENTRY_SELECT + "WHERE e.session_id = ? AND e.request_key = ?", (session_id, key)
    ).fetchone()
    return dict(row) if row else None


def get_entry(db, session_id: int, entry_id: int) -> dict[str, Any] | None:
    """One entry of the session, or None."""
    row = db.execute(
        _ENTRY_SELECT + "WHERE e.session_id = ? AND e.id = ?", (session_id, entry_id)
    ).fetchone()
    return dict(row) if row else None


def _primary_copy(db, item_id: int) -> int | None:
    row = db.execute(
        "SELECT id FROM copies_live WHERE item_id = ? ORDER BY is_primary DESC, id LIMIT 1",
        (item_id,),
    ).fetchone()
    return None if row is None else row["id"]


def _insert_entry(
    db, session: dict, *, key: str, barcode: str, location_id: int | None, result: str,
    item_id: int | None, copy_id: int | None, media_type: str, platform: str, tags: str,
) -> int:
    shelf = _shelf_name(db, location_id)
    user_id = _writer(db)
    values = (
        session["id"], key, barcode or "", location_id if shelf is not None else None,
        shelf or "", media_type or "auto", platform or "", tags or "", result,
        item_id, copy_id, user_id,
    )
    try:
        cursor = db.execute(
            "INSERT INTO fill_entries (household_id, session_id, request_key, barcode, "
            "location_id, location_name, media_type, platform, tags, result, item_id, "
            "copy_id, scanned_by) "
            f"VALUES ({household.SCOPE_SQL}, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            values,
        )
    except sqlite3.IntegrityError:
        # Only the unique key is the caller's race; any other constraint is a bug.
        if find_by_key(db, session["id"], key) is not None:
            raise KeyTaken(key) from None
        raise
    # The session resumes as its last scan left it (design § 2).
    if shelf is not None:
        db.execute(
            "UPDATE fill_sessions SET location_id = ?, location_name = ?, "
            "media_type = ?, platform = ?, tags = ? WHERE id = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (location_id, shelf, media_type or "auto", platform or "", tags or "",
             session["id"]),
        )
    return cursor.lastrowid


def record(
    db, session: dict, *, key: str, barcode: str, location_id: int | None, result: str,
    item_id: int, copy_id: int | None = None, media_type: str = "auto", platform: str = "",
    tags: str = "",
) -> int:
    """Record a filed scan and return the entry id. Caller holds the write lock.

    `result` is `added` or `moved` (decision 1). With no `copy_id` the item's
    primary live copy is recorded, so the no-position count sees it. Raises
    `KeyTaken` when the key is already in the session: roll back.
    """
    if result not in FILED:
        raise ValueError(f"record() takes {FILED}, not {result!r}")
    if copy_id is None:
        copy_id = _primary_copy(db, item_id)
    return _insert_entry(
        db, session, key=key, barcode=barcode, location_id=location_id, result=result,
        item_id=item_id, copy_id=copy_id, media_type=media_type, platform=platform, tags=tags,
    )


def defer(
    db, session: dict, *, key: str, barcode: str, location_id: int | None,
    media_type: str = "auto", platform: str = "", tags: str = "",
) -> int:
    """Put a scan aside: store the barcode and the shelf, file nothing."""
    return _insert_entry(
        db, session, key=key, barcode=barcode, location_id=location_id, result="deferred",
        item_id=None, copy_id=None, media_type=media_type, platform=platform, tags=tags,
    )


def resolve(
    db, entry_id: int, session: dict, *, result: str, item_id: int,
    copy_id: int | None = None,
) -> None:
    """Turn a deferred entry into its result. `AlreadyResolved`: roll back.

    `scanned_by` stays the person who put it aside (decision 2).
    """
    if result not in FILED:
        raise ValueError(f"resolve() takes {FILED}, not {result!r}")
    if copy_id is None:
        copy_id = _primary_copy(db, item_id)
    updated = db.execute(
        "UPDATE fill_entries SET result = ?, item_id = ?, copy_id = ?, "
        "resolved_at = datetime('now') "
        "WHERE id = ? AND session_id = ? AND result = 'deferred' "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (result, item_id, copy_id, entry_id, session["id"]),
    ).rowcount
    if updated == 0:
        raise AlreadyResolved(entry_id)


def anchor_for(db, entry: dict) -> int | None:
    """The shelf position a resolved entry goes after, or None for the end.

    The anchor is the nearest earlier filed entry of the same session, shelf
    and person (`scanned_by`, who put it aside). Only that one entry counts:
    if its copy is gone, moved, trashed or has no position, the answer is
    None, never an older entry (plan decision 2). A filed entry whose copy
    was purged has `copy_id` NULL and still counts, so it too answers None.

    With no earlier filed entry at all, the entry goes before the nearest
    later one of the same run of put-aside scans that is already resolved,
    so two put aside in a row stand in scan order whichever is resolved
    first (design § 5, codex B6). The run ends at the first scan filed
    directly; with no resolved sibling in it the answer is None, the end.

    A person whose account was deleted has `scanned_by` NULL, which would
    match every other deleted person's scans (`IS NULL`): no anchor (codex B9).
    """
    if entry.get("location_id") is None or entry.get("scanned_by") is None:
        return None
    mine = (entry["session_id"], entry["location_id"], entry["scanned_by"])
    row = db.execute(
        "SELECT copy_id FROM fill_entries_live "
        "WHERE session_id = ? AND location_id = ? AND scanned_by = ? AND id < ? "
        "AND result IN ('added', 'moved') "
        "ORDER BY id DESC LIMIT 1",
        (*mine, entry["id"]),
    ).fetchone()
    if row is None:
        return _before_resolved_sibling(db, entry, mine)
    return _position_on(db, row["copy_id"], entry["location_id"])


def _position_on(db, copy_id: int | None, location_id: int) -> int | None:
    """The copy's position on this shelf, or None when it has none there."""
    if copy_id is None:
        return None
    copy = db.execute(
        "SELECT position_order FROM copies_live "
        "WHERE id = ? AND location_id = ? AND position_order IS NOT NULL",
        (copy_id, location_id),
    ).fetchone()
    return None if copy is None else copy["position_order"]


def _before_resolved_sibling(db, entry: dict, mine: tuple) -> int | None:
    """The anchor that puts the entry just before its run's next resolved scan.

    The later entries of the same session, shelf and person, in scan order: a
    still-deferred one is skipped, a directly filed one (never deferred, so no
    `resolved_at`) ends the run. The first resolved one decides, as the
    earlier anchor does: its copy's position minus one, or None.
    """
    for row in db.execute(
        "SELECT result, copy_id, resolved_at FROM fill_entries_live "
        "WHERE session_id = ? AND location_id = ? AND scanned_by = ? AND id > ? "
        "ORDER BY id",
        (*mine, entry["id"]),
    ):
        if row["result"] == "deferred":
            continue
        if row["resolved_at"] is None:
            return None
        position = _position_on(db, row["copy_id"], entry["location_id"])
        return None if position is None else position - 1
    return None


def remove_entry(db, session: dict, entry_id: int) -> bool:
    """Drop a deferred entry (a misread barcode). False when none matched."""
    return db.execute(
        "DELETE FROM fill_entries WHERE id = ? AND session_id = ? AND result = 'deferred' "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (entry_id, session["id"]),
    ).rowcount > 0


def reparent(db, keep_id: int, other_id: int) -> None:
    """Move entries naming `other_id` onto `keep_id` before a merge deletes it.

    Called from `item_merge.reparent_children` (G208). Copies are moved by the
    merge with their ids, so `copy_id` needs no change. Logs nothing (G3).
    """
    db.execute(
        "UPDATE fill_entries SET item_id = ? WHERE item_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (keep_id, other_id),
    )


# ── The panel ───────────────────────────────────────────────────────────────

# A filed row names its item only through the live join: links, titles and
# covers key on `live_item_id`, never `e.item_id` (G114). A filed row's
# barcode is never returned: for an item the reader may not see, an ISBN
# would name it. A deferred row names no item, so it shows its barcode.
_PANEL_ROWS = (
    "SELECT e.id, e.result, "
    "       CASE WHEN e.result = 'deferred' THEN e.barcode END AS barcode, "
    "       l.id AS location_id, e.location_name, e.media_type, e.platform, e.tags, "
    "       e.scanned_at, e.resolved_at, "
    "       COALESCE(NULLIF(u.display_name, ''), u.username) AS scanner_name, "
    "       i.id AS live_item_id, i.title, i.authors, i.cover_path, "
    "       i.media_type AS item_media_type "
    "FROM fill_entries_live e "
    "LEFT JOIN items_live i ON i.id = e.item_id "
    "LEFT JOIN locations_live l ON l.id = e.location_id "
    "LEFT JOIN users u ON u.id = e.scanned_by "
    "WHERE e.session_id = ? "
    "ORDER BY e.result = 'deferred' DESC, e.id DESC LIMIT ? OFFSET ?"
)


def panel(db, session: dict, offset: int = 0, limit: int = PANEL_PAGE) -> dict[str, Any]:
    """What "Filed this session" shows: counts, the warning, one page of rows.

    Opens `BEGIN` when no transaction is open, so every number and row is one
    snapshot (G228); the caller's `with get_db()` ends it. Counts read the
    entries alone, so they are the same for every editor; the no-position
    count reads the copies as they are now (decision 7).
    """
    if not db.in_transaction:
        db.execute("BEGIN")
    sid = session["id"]
    counts = {"added": 0, "moved": 0, "deferred": 0}
    for row in db.execute(
        "SELECT result, COUNT(*) AS n FROM fill_entries_live "
        "WHERE session_id = ? GROUP BY result",
        (sid,),
    ):
        counts[row["result"]] = row["n"]
    no_position = db.execute(
        "SELECT COUNT(DISTINCT c.id) AS n FROM fill_entries_live e "
        "JOIN copies_live c ON c.id = e.copy_id "
        "WHERE e.session_id = ? AND e.result IN ('added', 'moved') "
        "AND c.position_order IS NULL",
        (sid,),
    ).fetchone()["n"]
    offset = max(0, int(offset))
    rows = [dict(r) for r in db.execute(_PANEL_ROWS, (sid, limit + 1, offset))]
    has_more = len(rows) > limit
    return {
        "counts": counts,
        "no_position": no_position,
        "rows": rows[:limit],
        "has_more": has_more,
        "next_offset": offset + limit if has_more else None,
    }


# ── Filings outside Shelf Fill's own routes (plan cataloging-sessions T6) ────

#: What `record_for_request` raises to refuse. The caller's block rolls back,
#: and the route answers from Shelf Fill's preflight.
REFUSALS = (SessionMissing, SessionClosed, KeyTaken, AlreadyResolved)


def _file_on_shelf(db, item_id: int, location_id: int | None) -> None:
    """Put a filed item on the card's shelf when it is not there yet (codex B7).

    A new item was inserted there already, and one the filing promoted is on
    the shelf chosen with the add. When that is another shelf than the card's,
    the entry would name a shelf with no copy on it. Through the item funnel,
    which mirrors the location into the primary copy (G96); same transaction
    as the record.
    """
    if _shelf_name(db, location_id) is None:
        return
    row = db.execute("SELECT location_id FROM items_live WHERE id = ?", (item_id,)).fetchone()
    if row is not None and row["location_id"] != location_id:
        # Deferred: item_write imports half the services; this module is small.
        from app.services.item_write import update_item_fields
        item_copies.lead_with_copy_at(db, item_id, location_id)
        update_item_fields(db, item_id, {"location_id": location_id})


def _scan_defaults(session: dict, defaults) -> dict[str, str]:
    """What the session resumes with after a shared filing (codex B10).

    The request's own tags, and the picker's type and platform the card
    carried (`fill_media_type`, `fill_platform`), never the item's medium.
    Anything the request lacks keeps the session's value.
    """
    defaults = defaults or {}
    tags = defaults.get("tags")
    picker = (defaults.get("fill_media_type") or "").strip()
    return {
        "media_type": picker[:32] if picker else session["media_type"],
        "platform": ((defaults.get("fill_platform") or "")[:100] if picker
                     else session["platform"]),
        "tags": session["tags"] if tags is None else str(tags)[:500],
    }


def record_for_request(
    db, request, *, barcode: str, item_id: int | None = None,
    location_id: int | None = None, result: str = "added", fill_entry: str = "",
    defaults=None,
) -> dict[str, Any] | None:
    """Record a Save anyway or a board-game pick in the request's session.

    Call it twice inside the caller's `BEGIN IMMEDIATE` (G18, G118): first
    with no `item_id`, before the duplicate guard (codex R4), to refuse a
    missing or finished session, a recorded key or a decided entry; then with
    the filed item, to `record` it, or to `resolve` the put-aside entry named
    by `fill_entry`. The item goes onto `location_id` first when it is not
    there (a promoted wishlist entry). `defaults` is the request's form, read
    for `tags`, `fill_media_type` and `fill_platform`. Raises one of
    `REFUSALS`. Without a session header it reads nothing and returns None.
    """
    # Deferred: the router imports this module. One parse for every route.
    from app.routers.shelf_fill import _fill_context, _fill_entry_id

    fill = _fill_context(request)
    if fill is None:
        return None
    session = open_session_for_write(db, fill["session_id"])
    entry_id = _fill_entry_id(fill, fill_entry)
    if item_id is None:
        if find_by_key(db, session["id"], fill["key"]) is not None:
            raise KeyTaken(fill["key"])
        entry = get_entry(db, session["id"], entry_id) if entry_id is not None else None
        if entry_id is not None and (entry is None or entry["result"] != "deferred"):
            raise AlreadyResolved(entry_id)
    elif entry_id is not None:
        _file_on_shelf(db, item_id, location_id)
        resolve(db, entry_id, session, result=result, item_id=item_id)
    else:
        _file_on_shelf(db, item_id, location_id)
        record(db, session, key=fill["key"], barcode=barcode, location_id=location_id,
               result=result, item_id=item_id, **_scan_defaults(session, defaults))
    return session


# ── The claim: a filing and its decision in one transaction ─────────────────


class Claim:
    """One request's right to record its filing, once.

    `entry` is the id of the entry the filing recorded or resolved, and None
    until then. It stays readable after the block.
    """

    def __init__(self, fill: dict | None, barcode: str, location_id: int | None,
                 entry_id: int | None, defaults):
        self.fill = fill
        self.barcode = barcode
        self.location_id = location_id
        self.entry_id = entry_id
        self.defaults = defaults or {}
        self.mapping: tuple[str, str] | None = None
        self.entry: int | None = None
        self.armed = fill is not None


_claim: ContextVar = ContextVar("pending_fill_claim", default=None)


@contextmanager
def claiming(fill: dict | None, *, barcode: str, location_id: int | None,
             entry_id: int | None = None, defaults=None):
    """Within this block, the first item filed records itself in the session.

    `fill` is the request's session id and key (`shelf_fill._fill_context`);
    None yields a claim that does nothing. `entry_id` names the put-aside
    entry the filing resolves. The item funnel consumes the claim
    (`claim_pending`) in the transaction that files the item, so of two
    answers to one decision the second raises `KeyTaken` or `AlreadyResolved`
    and its filing rolls back.

    The claim is closed on exit, not only unset: a task spawned inside the
    block copies the context, and must not record what it files later (as
    `tags.default_tags`).
    """
    claim = Claim(fill, barcode, location_id, entry_id, defaults)
    if fill is None:
        yield claim
        return
    token = _claim.set(claim)
    try:
        yield claim
    finally:
        claim.armed = False
        claim.fill = None
        _claim.reset(token)


def _armed_claim() -> Claim | None:
    claim = _claim.get()
    return claim if claim is not None and claim.armed else None


def _refuse_decided(db, session: dict, claim: Claim) -> None:
    """Raise when another request has already answered this decision."""
    if find_by_key(db, session["id"], claim.fill["key"]) is not None:
        raise KeyTaken(claim.fill["key"])
    if claim.entry_id is not None:
        entry = get_entry(db, session["id"], claim.entry_id)
        if entry is None or entry["result"] != "deferred":
            raise AlreadyResolved(claim.entry_id)


def claim_pending(db, item_id: int) -> None:
    """Record the item just filed as the enclosing `claiming` block's decision.

    A no-op outside a block and after the claim is spent. Call it after the
    filing's first write, on the same connection: the transaction then holds
    the write lock, so it reads the latest state (G18). Raises `KeyTaken` or
    `AlreadyResolved` for the caller's transaction to roll back. A session
    finished since the request began still records the item; a deleted one
    cannot, and the item is filed without an entry.
    """
    claim = _armed_claim()
    if claim is None:
        return
    item_id = int(item_id)
    session = get_session(db, claim.fill["session_id"])
    if session is not None:
        _refuse_decided(db, session, claim)
    if claim.mapping is not None:
        save_legacy_mapping(db, *claim.mapping)
    if session is None:
        return
    _file_on_shelf(db, item_id, claim.location_id)
    if _primary_copy(db, item_id) is None and _shelf_name(db, claim.location_id) is not None:
        # Already at this location, but with no copy (G86): the entry needs one.
        item_copies.sync_primary_location(db, item_id, claim.location_id)
    if claim.entry_id is not None:
        resolve(db, claim.entry_id, session, result="added", item_id=item_id)
        entry = claim.entry_id
    else:
        entry = record(
            db, session, key=claim.fill["key"], barcode=claim.barcode,
            location_id=claim.location_id, result="added", item_id=item_id,
            media_type=claim.defaults.get("media_type", session["media_type"]),
            platform=claim.defaults.get("platform", session["platform"]),
            tags=claim.defaults.get("tags", session["tags"]),
        )
    claim.entry = entry
    claim.armed = False


def refuse_decided(db) -> None:
    """Refuse on the caller's locked connection when the decision is made.

    For a write that comes before the filing consumes the claim, such as a
    restore from Trash: the raise rolls it back. Does nothing without an armed
    claim, or when its session was deleted.
    """
    claim = _armed_claim()
    if claim is None:
        return
    session = get_session(db, claim.fill["session_id"])
    if session is not None:
        _refuse_decided(db, session, claim)


def check_claim() -> None:
    """Refuse a duplicate whose decision is already made, before it is logged.

    A duplicate files nothing, so it never reaches `claim_pending`. Raises
    `KeyTaken` or `AlreadyResolved` as that does, and otherwise saves a staged
    legacy mapping. Does nothing without a claim, or once it is spent: the
    entry is then this request's own. A deleted session refuses nothing.

    Opens its own connection, so call it outside every `get_db()` block (G112).
    """
    claim = _armed_claim()
    if claim is None:
        return
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        refuse_decided(db)
        if claim.mapping is not None:
            save_legacy_mapping(db, *claim.mapping)


def rearm_claim() -> None:
    """Let the next filing claim again, after a spent claim was rolled back.

    For a caller that catches an error outside its transaction and files
    again in a new one. A staged mapping is kept, so that attempt writes it.
    Does nothing when the claim was not spent, or its block has ended.
    """
    claim = _claim.get()
    if claim is not None and claim.fill is not None and claim.entry is not None:
        claim.entry = None
        claim.armed = True


def complete_claim(db, session: dict, entry_id: int, *, item_id: int, copy_id: int) -> bool:
    """Name the copy that was placed on a claimed entry. False when none matched."""
    return db.execute(
        "UPDATE fill_entries SET copy_id = ? WHERE id = ? AND session_id = ? AND item_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (copy_id, entry_id, session["id"], item_id),
    ).rowcount > 0


def stage_legacy_mapping(barcode: str, isbn13: str) -> bool:
    """Hold a learned barcode's ISBN until the filing claims its decision.

    Saved at once, the losing answer to a decision would overwrite what the
    winner taught Shelf. False without an armed claim: the caller saves it.
    """
    claim = _armed_claim()
    if claim is None:
        return False
    claim.mapping = (barcode, isbn13)
    return True


def save_legacy_mapping(db, barcode: str, isbn13: str) -> None:
    """Remember the ISBN a person chose for an older book barcode.

    The pair is already validated (`items._save_confirmed_legacy_mapping`).
    """
    db.execute(
        """INSERT INTO legacy_book_mappings (barcode, isbn13)
           VALUES (?, ?)
           ON CONFLICT(barcode) DO UPDATE SET
               isbn13 = excluded.isbn13,
               confirmed_at = datetime('now')""",
        (barcode, isbn13),
    )
