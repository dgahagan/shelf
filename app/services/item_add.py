"""What happens when someone adds an item the library already holds.

Finding the holder stays with each route, because the keys really differ
(ISBN, barcode, title and platform, release id, issue number). What happens to
the holder is one rule, and it lives here, so a new way of adding cannot miss
half of it (G100).
"""

from typing import Any, Literal, NamedTuple

from app.services import borrowings, fill_sessions, item_write, lists, publish_year


class Answer(NamedTuple):
    """What `answer_holder` did.

    `outcome`  "restored" (it was in Trash), "promoted" (it was on the
               wishlist, and is now owned) or "duplicate" (nothing changed).
    `bought`   an item that was on the wishlist became owned, whether it was
               live or in Trash. Pass it as the scan card's `promoted`: that
               card says "was on your wishlist", which would be false for a
               restored item that was neither owned nor wished for.
    """

    outcome: Literal["restored", "promoted", "duplicate"]
    bought: bool


def answer_holder(db, item_id: int, *, owned: bool, location_id: int | None) -> Answer:
    """Apply an add to the item that already holds its place, and say what happened.

    `item_id` is an item of this library, live or in Trash. `owned` is False
    for an add in Wishlist mode. `location_id` is the shelf chosen with the
    add; None, or a shelf that no longer exists, leaves the noted shelf.

    - In Trash: restored. An owned add also makes it owned, on the chosen
      shelf, unless it was owned already. A Wishlist-mode add puts it on the
      wishlist unless it is owned.
    - Live and on the wishlist, on an owned add: owned, on the chosen shelf.
    - Borrowed at present: it stays borrowed, and no add makes it owned (#368).
    - Anything else is left exactly as it was (#125). An owned item never
      moves.

    **The caller holds `BEGIN IMMEDIATE`, taken before the read that found the
    holder** (G18), and commits. This opens no connection and logs nothing
    (G3). The caller logs, builds its card and calls providers after its block
    has closed (G112).

    An item that becomes owned answers an open Shelf Fill decision, as an
    insert does, so this may raise `KeyTaken` or `AlreadyResolved`. Let that
    leave the caller's block: the rollback puts a restored item back in Trash.

    Default tags and the default reading status are not applied. F-2 (one
    helper for the whole add sequence) will call this for its holder step.
    """
    live = db.execute("SELECT 1 FROM items_live WHERE id = ?", (item_id,)).fetchone()
    if live is None:
        # Before the first write: a decision someone else made meanwhile must
        # leave the item in Trash.
        fill_sessions.refuse_decided(db)
        if item_write.restore_item(db, item_id):
            return Answer("restored", _apply_to_restored(db, item_id, owned, location_id))
    if owned and item_write.promote_wishlisted(db, item_id, location_id=location_id):
        return Answer("promoted", True)
    return Answer("duplicate", False)


def _apply_to_restored(db, item_id: int, owned: bool, location_id: int | None) -> bool:
    """Carry the add's intent onto an item just restored; True when that bought a wish."""
    was_owned = db.execute("SELECT owned FROM items_live WHERE id = ?", (item_id,)).fetchone()["owned"]
    # Read first: becoming owned takes the item off the wishlist.
    was_wished = lists.is_member(db, lists.WISHLIST, item_id)
    item_write.apply_restored_ownership(
        db, item_id, {"owned": int(owned)}, not owned, location_id=location_id)
    if not owned or was_owned or borrowings.open_loan(db, item_id):
        return False
    # Not `promote_wishlisted`, which claims for itself: the item is owned now,
    # so that would find no wish and record nothing. Last, so an open
    # session's own shelf wins.
    fill_sessions.claim_pending(db, item_id)
    return was_wished


def years_agree(a: Any, b: Any) -> bool:
    """Whether two publication years could be the same title's.

    A missing year (blank or 0) contradicts nothing. For the matches that have
    only a title to go on: marking the wrong film owned is worse than showing
    a duplicate card.
    """
    a, b = publish_year.parse(a), publish_year.parse(b)
    return a is None or b is None or a == b
