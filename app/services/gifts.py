"""Gift ideas: the active library's wishlist as a gifter sees it.

This module is the only reader of `wishlist_claims_live`, and every read here
serves a gifter's request: a viewer of the library whose owner allowed them to
see gift ideas (`membership.can_see_wishlist`). The view itself holds the
secrecy rule, so an owner or member who reached a read here would still see no
claim; the routes in `app/routers/gifts.py` refuse them before that anyway.

Every read runs under the caller's viewer scope, through `items_live`, so a
private or trashed item is already gone (G187, G105). Nothing here reads the
physical `items` table. One statement reads the physical `wishlist_claims`
table: `claim`'s uniqueness prediction, which must see every claim the
`UNIQUE (item_id)` constraint sees (G107).

**Claim and release** (`claim`, `release`) write. Each expects the caller to
hold the write lock already (`BEGIN IMMEDIATE` as the route's first
statement, G18) and to have re-checked the user and their gifter flag under
it. Each returns an outcome code, never copy: the route picks the fragment and
the template holds the words (G58). Nothing here logs: both run inside the
write transaction (G3), and a claim must never reach `log_entries`, which an
owner can read at `/logs` (decision 13).
"""

import sqlite3

from app import household
from app.services.lists import WISHLISTED_SQL

#: Outcome codes of `claim` and `release`.
CLAIMED, TAKEN, GONE, RELEASED, NOT_YOURS = "claimed", "taken", "gone", "released", "not_yours"


def wishlist(db) -> list[dict]:
    """The library's wishlisted items, each with its claim if there is one.

    -> [{"id", "title", "authors", "media_type", "cover_path", "claimed_by",
         "claimer_name"}], by title. `claimed_by` is None for an unclaimed item.
    The claimer's name is their display name, else their username, the
    share-links pattern.
    """
    rows = db.execute(_WISHLIST_SQL + "ORDER BY i.title COLLATE NOCASE, i.id").fetchall()
    return [dict(r) for r in rows]


_WISHLIST_SQL = (
    "SELECT i.id, i.title, i.authors, i.media_type, i.cover_path, c.claimed_by, "
    "COALESCE(NULLIF(u.display_name, ''), u.username) AS claimer_name "
    "FROM items_live i "
    "LEFT JOIN wishlist_claims_live c ON c.item_id = i.id "
    "LEFT JOIN users u ON u.id = c.claimed_by "
    f"WHERE {WISHLISTED_SQL} "
)


def row(db, item_id: int) -> dict | None:
    """One item of `wishlist()`, by id, or None when it is not on the visible
    wishlist (private, trashed, owned, removed, another library's, no such id).

    None is the caller's cue to render the title-free row: never fill the row
    from the physical table, which would name a hidden item (codex-R8).
    """
    r = db.execute(_WISHLIST_SQL + "AND i.id = ?", (item_id,)).fetchone()
    return dict(r) if r else None


def gone(db) -> list[dict]:
    """The caller's own claims whose item is not on the visible wishlist.

    -> [{"item_id", "live_item_id", "title"}], oldest claim first. The item is
    owned now, removed from the wishlist, private or trashed. `live_item_id`
    and `title` are None when the item is not visible to the caller at all
    (private or trashed): such a row names nothing (G114, G196). Links key on
    `live_item_id`, never `item_id`.
    """
    rows = db.execute(
        "SELECT c.item_id, i.id AS live_item_id, i.title "
        "FROM wishlist_claims_live c "
        "LEFT JOIN items_live i ON i.id = c.item_id "
        f"WHERE c.claimed_by = {household.SCOPE_USER_SQL} "
        f"AND NOT (i.id IS NOT NULL AND {WISHLISTED_SQL}) "
        "ORDER BY c.created_at, c.id"
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        if d["live_item_id"] is None:
            d["title"] = None
        out.append(d)
    return out


def reparent(db, keep_id: int, other_id: int) -> None:
    """Move `other_id`'s claim onto `keep_id` when a duplicate merge deletes it.

    Called from `item_merge.reparent_children`, before the merged row is
    deleted, so the cascade does not drop a claim whose wish the merge moved.
    `UPDATE OR IGNORE`: when the keeper already has a claim the move is
    skipped and the other's claim cascades away (one claim per item).
    Runs in the caller's transaction and logs nothing (G3).
    """
    db.execute(
        "UPDATE OR IGNORE wishlist_claims SET item_id = ? WHERE item_id = ? "
        f"AND household_id = {household.SCOPE_SQL}",
        (keep_id, other_id),
    )


def _on_wishlist(db, item_id: int) -> bool:
    return db.execute(
        f"SELECT 1 FROM items_live i WHERE i.id = ? AND {WISHLISTED_SQL}", (item_id,)
    ).fetchone() is not None


def _claim_holder(db, item_id: int):
    """The physical uniqueness prediction: who holds `item_id`'s claim slot.

    Reads `wishlist_claims`, not the view, because `UNIQUE (item_id)` is
    physical (G107). Named, not inline, so a test can make it miss and drive
    the `IntegrityError` backstop in `claim` (G31). The caller has already
    seen the item through `items_live`, so a holder here is a claim of this
    library, and the answer is only "held, and by the caller or not": the
    holder is never named from this read (G176).
    """
    r = db.execute(
        "SELECT claimed_by FROM wishlist_claims WHERE item_id = ?", (item_id,)
    ).fetchone()
    return r[0] if r else None


def claim(db, user_id: int, item_id: int) -> str:
    """Claim `item_id` for `user_id`. -> CLAIMED, TAKEN or GONE.

    GONE when the item is not on the visible wishlist; TAKEN when someone
    else already holds it. A repeat claim by the holder is CLAIMED and writes
    nothing (idempotent), so a retry never shows "Someone else claimed this
    first." beside *Claimed by you* (codex-m1); the row's Claim/Release
    control relies on that to skip the busy-disable (G188). Writes only on a
    first CLAIMED.
    """
    if not _on_wishlist(db, item_id):
        return GONE
    holder = _claim_holder(db, item_id)
    if holder == user_id:
        return CLAIMED
    if holder is not None:
        return TAKEN
    try:
        db.execute(
            "INSERT INTO wishlist_claims (household_id, item_id, claimed_by) "
            f"VALUES ({household.SCOPE_SQL}, ?, ?)",
            (item_id, user_id),
        )
    except sqlite3.IntegrityError as exc:
        # Unreachable under the caller's lock, kept so a double tap never
        # answers 500. The winner is not re-read here (G176): the route's
        # re-rendered row names them, under the caller's scope.
        if "UNIQUE" not in str(exc):
            raise
        return TAKEN
    return CLAIMED


def release(db, user_id: int, item_id: int) -> str:
    """Release `user_id`'s own claim on `item_id`. -> RELEASED or NOT_YOURS.

    The item need not be visible: a claimer can release a claim whose item
    went private or was trashed. Another person's claim, or no claim, is
    NOT_YOURS and nothing is written.
    """
    cur = db.execute(
        "DELETE FROM wishlist_claims WHERE item_id = ? AND claimed_by = ? "
        f"AND household_id = {household.SCOPE_SQL}",
        (item_id, user_id),
    )
    return RELEASED if cur.rowcount else NOT_YOURS
