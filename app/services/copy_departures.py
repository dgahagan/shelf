"""What a person may record about a copy that left, and what they are asked.

``item_copies`` stores a departure and trusts its values; this module judges
them. It holds the wording and the rules for recording, correcting and undoing
a departure. It writes only through ``item_copies`` and ``item_write``.

Two rules need more than the copy itself, and both apply only when the item's
**last** live copy leaves:

- **An open loan refuses it.** A loan names an item, not a copy, so Shelf
  cannot tell which copy is out. With another copy left the loan may be that
  one's, and it is left alone; with none left, a loan would name something
  that is gone.
- **An owned item needs an answer about ownership.** The household may have
  given the title up, or may still have it another way, such as a digital copy.
  Nothing in the data says which, so no answer is a refusal and never a guess.

**Every write here runs under the caller's** ``BEGIN IMMEDIATE``, with ``item``
read in that same block: the live-copy count, the loan and the ownership
decide the write, so none of them may come from before the lock (G18). Each
function decides everything before its first write (G85), and none of them
logs (G3).

The reasons and the parsers are in ``copy_departure_values``, which reaches no
database, so the archive reader judges an imported departure by the same rules
as the form. They are used from here under the same names.
"""

from collections.abc import Mapping
from datetime import date
from typing import Any

from app import i18n
from app.i18n import N_
from app.services import item_copies, item_write
from app.services.copy_departure_values import (
    REASONS,
    DepartureRefused,
    parse_date,
    parse_note,
    parse_reason,
)

# One whole sentence per reason: a language may not be able to build it from a
# label and a date.
_SENTENCES: dict[str, str] = {
    "donated": N_("Copy #%(n)s was donated on %(date)s"),
    "sold": N_("Copy #%(n)s was sold on %(date)s"),
    "gifted": N_("Copy #%(n)s was given as a gift on %(date)s"),
    "replaced": N_("Copy #%(n)s was replaced on %(date)s"),
    "lost": N_("Copy #%(n)s was recorded as lost on %(date)s"),
}

#: The two answers about ownership when the last copy of an owned item leaves.
GONE = "gone"
KEPT = "kept"


def sentence(reason: str, copy_number: int, on: str) -> str:
    """What happened to the copy and when, in the reader's language."""
    return i18n.gettext(_SENTENCES[reason]) % {"n": copy_number, "date": on}


def reason_label(reason: str) -> str:
    """The reason's own label, in the reader's language."""
    # Its own function, so the extractor meets a bare name: it would read a
    # key written inside a `gettext()` call as a string to translate.
    return i18n.gettext(REASONS[reason])


def _parsed(on: Any, reason: Any, note: Any) -> dict[str, Any]:
    """The three values as `depart_copy` and `edit_departure` take them.

    The clock is read here, so under the caller's lock: a day read before
    waiting for it could be yesterday (G18).
    """
    return {
        "reason": parse_reason(reason),
        "on": parse_date(on, today=date.today()),
        "note": parse_note(note),
    }


def _is_last(db, item_id: int, copy_id: int) -> bool:
    """Whether no other live copy of the item would remain."""
    return all(c["id"] == copy_id for c in item_copies.copies_for_item(db, item_id))


def asks_ownership(db, item: Mapping[str, Any], copy_id: int | None = None) -> bool:
    """Whether recording this departure needs an answer about ownership.

    `copy_id` is the live copy that would leave, `None` for an item with no
    copy row. The form shows the question by this same rule.
    """
    return bool(item["owned"]) and (
        copy_id is None or _is_last(db, item["id"], copy_id))


def _refuse_last_copy(db, item: Mapping[str, Any], ownership: Any) -> None:
    """The two rules for the last copy: the loan first, then the answer."""
    if db.execute(
        "SELECT 1 FROM checkouts_live WHERE item_id = ? AND checked_in IS NULL",
        (item["id"],),
    ).fetchone():
        raise DepartureRefused(
            "on_loan", i18n.gettext("This item is on loan. Check it in first."))
    if item["owned"] and ownership not in (GONE, KEPT):
        raise DepartureRefused(
            "ownership",
            i18n.gettext("This is the last copy. Say whether you still own it."))


def _depart(db, item: Mapping[str, Any], copy_id: int, values: dict[str, Any],
            *, disown: bool) -> dict[str, Any]:
    result = item_copies.depart_copy(db, copy_id, **values)
    if disown:
        # No wishlist key: giving a book away is not wanting it back.
        item_write.update_item_fields(db, item["id"], {"owned": 0})
    number = item_copies.departed_copy(db, item["id"], copy_id)["copy_number"]
    return {**result, "copy_id": copy_id, "copy_number": number,
            "became_unowned": disown}


def record(db, item: Mapping[str, Any], copy_id: int, *, on: Any, reason: Any,
           note: Any, ownership: Any) -> dict[str, Any] | None:
    """Record that one live copy of `item` left.

    Returns `None`, writing nothing, when the copy is not a live copy of this
    item, before any value is judged: an id that is not there answers the same
    whatever the form holds. Raises `DepartureRefused`, also writing nothing.
    Otherwise `depart_copy`'s dict plus `copy_id`, `copy_number` and
    `became_unowned`.

    With another live copy left, `ownership` is ignored even when it is
    `gone`: a form opened on the last copy may be sent after one was added.
    """
    if not any(c["id"] == copy_id
               for c in item_copies.copies_for_item(db, item["id"])):
        return None
    values = _parsed(on, reason, note)
    if _is_last(db, item["id"], copy_id):
        _refuse_last_copy(db, item, ownership)
    disown = asks_ownership(db, item, copy_id) and ownership == GONE
    return _depart(db, item, copy_id, values, disown=disown)


def can_record_without_copy(db, item: Mapping[str, Any]) -> bool:
    """Whether an item with no copy row may be recorded as having left.

    An owned item that never had a location has no copy row (G86), yet the
    object can be given away. An ebook, or an item an Audiobookshelf library
    supplied, is no object. Nor is there a second one once a copy has left: an
    item still owned after that is owned another way.
    """
    return bool(
        item["owned"]
        and item["media_type"] != "ebook"
        and not item["abs_id"]
        and not item_copies.copies_for_item(db, item["id"])
        and not item_copies.departed_for_item(db, item["id"])
    )


def check_without_copy(db, item: Mapping[str, Any]) -> None:
    """Refuse an item that the form for "no copy row" does not fit.

    Apart from `record_without_copy` so that opening the form and sending it
    refuse the same items in the same words.
    """
    if item_copies.copies_for_item(db, item["id"]):
        raise DepartureRefused(
            "has_copy",
            i18n.gettext("This item has a copy now. Use Edit on that copy."))
    if not can_record_without_copy(db, item):
        raise DepartureRefused(
            "no_copy", i18n.gettext("This item has no physical copy to record."))


def record_without_copy(db, item: Mapping[str, Any], *, on: Any, reason: Any,
                        note: Any, ownership: Any) -> dict[str, Any]:
    """Record that an owned item left, though it never had a copy row.

    The copy is created at the item's location and leaves in the same
    transaction, so putting it back knows the shelf. Same rules, refusals and
    result as `record` for a last copy.
    """
    check_without_copy(db, item)
    values = _parsed(on, reason, note)
    _refuse_last_copy(db, item, ownership)
    copy_id = item_copies.add_copy(db, item["id"], {"location_id": item["location_id"]})
    return _depart(db, item, copy_id, values, disown=ownership == GONE)


def correct(db, item_id: int, copy_id: int, *, on: Any, reason: Any,
            note: Any) -> bool:
    """Correct the date, reason and note of a copy of this item that left.

    Returns `False`, before judging any value, when no such copy has left.
    Raises `DepartureRefused` for a bad value. Ownership is not asked again:
    the item page's own control changes it.
    """
    if item_copies.departed_copy(db, item_id, copy_id) is None:
        return False
    return item_copies.edit_departure(db, copy_id, **_parsed(on, reason, note))


def put_back(db, item_id: int, copy_id: int) -> dict[str, Any] | None:
    """Put back a copy of this item that had left, or `None` when none has.

    `return_copy`'s dict, `became_owned` included, plus `copy_number`.
    """
    copy = item_copies.departed_copy(db, item_id, copy_id)
    if copy is None:
        return None
    result = item_copies.return_copy(db, copy_id)
    return {**result, "copy_number": copy["copy_number"]} if result else None


def block_context(db, item: Mapping[str, Any], *, editor: bool) -> dict[str, Any]:
    """The departure half of the item page's copies block.

    `departed_copies` holds only what the list shows. The note may name a
    person, so it is dropped here for anyone but an editor, where no template
    can leak it. `can_record_without_copy` offers the form for an item with no
    copy row, to an editor only.
    """
    return {
        "departed_copies": [
            {
                "id": c["id"],
                "copy_number": c["copy_number"],
                "left_on": c["left_on"],
                "left_reason": c["left_reason"],
                "reason_label": reason_label(c["left_reason"]),
                "left_note": c["left_note"] if editor else None,
            }
            for c in item_copies.departed_for_item(db, item["id"])
        ],
        "can_record_without_copy": editor and can_record_without_copy(db, item),
    }
