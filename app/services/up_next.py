"""Up Next: the one writer of `user_up_next` (reading life, part 4b).

One ordered queue per reader and library: what they mean to read next. The
reader adds to it, removes from it and reorders it. Adding never changes a
reading status, so an item can be queued with no status, or with Read when it
is next for a re-read. This module is the only code that inserts, updates or
deletes `user_up_next`;
`tests/test_item_write.py::TestSingleWritePath::test_only_up_next_writes_user_up_next`
pins that.

**The invariant: an item you are reading is never in your queue.** `add`
refuses one. A status that *changes* to one of `STARTED` takes the item off
the queue (`drop_started`, called by `item_write._write_personal`). A
duplicate merge folds statuses with plain SQL outside that funnel, so
`reparent` (called by `item_merge.reparent_children`) restores the invariant
itself.

**`position` is unique per user by construction**, across all their libraries
and including rows the view hides (a trashed item, an item made private).
No index enforces it. A new row takes the highest of all the user's positions
plus one, "to top" takes the lowest minus one, and a move swaps two. Nothing
is renumbered, so a hidden item keeps its place and returns to it. That is
why the two aggregates read the physical table (G107): computed from the
view, a new row could take a hidden row's position. Every other read of one
reader's queue goes through `user_up_next_live`.

Every function takes the caller's `db` and opens no connection of its own
(G112), and none logs (G3). `add`, `remove` and `move` act for the
connection's scope user and re-check that user first (G18, G209). Their
caller has run `BEGIN IMMEDIATE`, and has read the item from `items_live`
under that lock. This module must not import `item_write`, which imports it.
"""

from __future__ import annotations

from collections.abc import Mapping

from app import household, live_user
from app.config import STATUS_MEDIA_TYPES
from app.services import lists

#: The most visible items one reader's queue holds in one library. Checked by
#: `add` only: a restored item may take the queue over it.
CAP = 20

#: The statuses that take an item off the queue when a status changes to one.
STARTED = ("reading", "read", "dnf")


def listing(db, limit: int | None = None) -> list[dict]:
    """The scope user's queue in order, at most `limit` rows when given."""
    rows = db.execute(
        "SELECT i.id, i.title, i.authors, i.media_type, i.cover_path, i.owned, "
        f"{lists.WISHLISTED_SQL} AS wishlisted, i.reading_status "
        "FROM user_up_next_live u JOIN items_live i ON i.id = u.item_id "
        "ORDER BY u.position, u.item_id LIMIT ?",
        (-1 if limit is None else limit,),  # SQLite reads -1 as no limit
    ).fetchall()
    return [dict(row) for row in rows]


def is_queued(db, item_id: int) -> bool:
    """Whether the item is in the scope user's visible queue."""
    return db.execute(
        "SELECT 1 FROM user_up_next_live WHERE item_id = ?", (item_id,)
    ).fetchone() is not None


def _refusal(item) -> str | None:
    """Why this item cannot join a queue, whatever the queue holds."""
    if item["reading_status"] == "reading":
        return "reading"
    if item["media_type"] not in STATUS_MEDIA_TYPES:
        return "type"
    return None


def control(db, item) -> dict:
    """What the item page shows for `item`, an `items_live` row.

    `offered` is true for a queued item whatever its type, so that an item
    retyped after it was queued can still be removed. It ignores the cap:
    `add` answers a full queue with a refusal.
    """
    queued = is_queued(db, item["id"])
    return {"queued": queued, "offered": queued or _refusal(item) is None}


def add(db, item) -> str | None:
    """Put `item`, an `items_live` row, at the end of the queue.

    None when it is queued, now or already: a repeated add changes nothing,
    and is not refused on a full queue. Otherwise the refusal: `reading`,
    `type` or `full`.
    """
    user_id = household.scope_user(db)
    live_user.require_live_user(db, user_id)
    if is_queued(db, item["id"]):
        return None
    refusal = _refusal(item)
    if refusal:
        return refusal
    count = db.execute("SELECT COUNT(*) FROM user_up_next_live").fetchone()[0]
    if count >= CAP:
        return "full"
    last = db.execute(
        "SELECT COALESCE(MAX(position), 0) FROM user_up_next WHERE user_id = ?",
        (user_id,),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO user_up_next (user_id, item_id, position) VALUES (?, ?, ?)",
        (user_id, item["id"], last + 1),
    )
    return None


def remove(db, item_id: int) -> bool:
    """Take the item off the queue. Whether a visible row was deleted."""
    user_id = household.scope_user(db)
    live_user.require_live_user(db, user_id)
    if not is_queued(db, item_id):
        return False
    db.execute(
        "DELETE FROM user_up_next WHERE user_id = ? AND item_id = ?", (user_id, item_id)
    )
    return True


def move(db, item_id: int, to: str, at: str = "") -> bool:
    """Move the item `up` or `down` one place, or to the `top`.

    `at` is the 1-based place the reader saw the item at, as the form sent it,
    and stays a string: it is compared with the item's place now, never parsed.
    An `up` or `down` whose `at` is not that place writes nothing, so a press
    repeated after a lost reply finds the item one place on and does nothing.
    A missing `at` is a page rendered before this check existed. `top` ignores
    `at`: it is already idempotent.

    The order is the visible one, read here under the caller's lock, so a
    move past a hidden row swaps with the neighbour the reader sees. False
    when the item is not in that order. True with no write when it is already
    at that end of it.
    """
    if to not in ("up", "down", "top"):
        raise ValueError(f"unknown move {to!r}")
    user_id = household.scope_user(db)
    live_user.require_live_user(db, user_id)
    order = [tuple(row) for row in db.execute(
        "SELECT item_id, position FROM user_up_next_live ORDER BY position, item_id")]
    index = next((n for n, (queued, _) in enumerate(order) if queued == item_id), None)
    if index is None:
        return False
    if to == "top":
        if index > 0:
            first = db.execute(
                "SELECT MIN(position) FROM user_up_next WHERE user_id = ?", (user_id,)
            ).fetchone()[0]
            _set_position(db, user_id, item_id, first - 1)
        return True
    if at != str(index + 1):
        return True
    other = index - 1 if to == "up" else index + 1
    if 0 <= other < len(order):
        neighbour, neighbour_position = order[other]
        _set_position(db, user_id, item_id, neighbour_position)
        _set_position(db, user_id, neighbour, order[index][1])
    return True


def _set_position(db, user_id: int, item_id: int, position: int) -> None:
    db.execute(
        "UPDATE user_up_next SET position = ? WHERE user_id = ? AND item_id = ?",
        (position, user_id, item_id),
    )


def drop_started(db, user_id: int, before: Mapping[int, tuple | None],
                 status: str | None) -> None:
    """Take each item whose status just changed to `status` off the queue of
    `user_id`, when `status` is one of `STARTED`.

    `before` is the funnel's snapshot: item id -> (status, date_started,
    date_finished), or None where the user had no state row. An item that
    already had `status` stays queued (G217): a queued re-read is still next
    after its dates are corrected. Uses the explicit `user_id` and the
    physical table, because the funnel writes trashed items too and the view
    hides their rows.
    """
    if status not in STARTED:
        return
    db.executemany(
        "DELETE FROM user_up_next WHERE user_id = ? AND item_id = ?",
        [(user_id, item_id) for item_id, old in before.items()
         if (old[0] if old else None) != status],
    )


def reparent(db, keep_id: int, other_id: int) -> None:
    """Move every reader's queue row for `other_id` onto `keep_id` (G208).

    A reader with both items queued keeps one row, at the earlier position.
    Then the kept item leaves the queue of each reader whose status on it is
    now `reading`, so this runs after `item_merge._reparent_state` has folded
    the statuses. A folded `read` keeps the row: the merge is not the reader
    finishing the item.

    Plain physical SQL with no scope read: the rows are every reader's, and
    the boot merge (`_retire_kids_book`) has no user in scope.
    """
    db.execute(
        "UPDATE user_up_next SET position = (SELECT MIN(p.position) FROM user_up_next p "
        "WHERE p.user_id = user_up_next.user_id AND p.item_id IN (:keep, :other)) "
        "WHERE item_id = :keep",
        {"keep": keep_id, "other": other_id},
    )
    db.execute(
        "UPDATE OR IGNORE user_up_next SET item_id = ? WHERE item_id = ?",
        (keep_id, other_id),
    )
    db.execute("DELETE FROM user_up_next WHERE item_id = ?", (other_id,))
    db.execute(
        "DELETE FROM user_up_next WHERE item_id = ? AND user_id IN "
        "(SELECT user_id FROM user_item_state WHERE item_id = ? "
        "AND reading_status = 'reading')",
        (keep_id, keep_id),
    )
