"""What this library borrowed from somebody else: a friend, a public library (#368).

`checkouts` is the other direction, what this library lent out. One row of
`borrowings` is one loan: open while `returned_on` is NULL, history after that.
This module is the only one that writes the table.

- **A borrowed item is not owned.** So the value, the statistics of what is
  owned, Store Mode and share pages stay right without asking here. It can be on
  the wishlist: a person borrows a book and still wants to buy it.
- **Nothing makes it owned by itself.** Add mode, a restore from Trash and Shelf
  Fill ask `open_loan` before they write `owned = 1`. A person who says that the
  item is theirs (the edit form, a bulk edit, an import) ends the loan: both
  update funnels of `item_write` call `end_bought`.
- **One open loan for each item**, by a partial unique index. The second loan of
  the same book is a second row.
- **The dates are local days** (`services/local_day.py`). `lender` is plain text,
  '' when nobody said. A loan with no due date is never overdue.
- **It belongs to the library**, not to the person who recorded it. Reads go
  through `borrowings_live`, which hides the loans of a private item.

Every write expects the caller's `BEGIN IMMEDIATE` (G18). Nothing here logs (G3).
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from app import household, live_user
from app.services import local_day

MAX_LENDER = 100
HISTORY_SHOWN = 10

#: SQL: the open loan `b` should have been back before today.
OVERDUE_CONDITION = f"(b.returned_on IS NULL AND b.due_date IS NOT NULL AND b.due_date < {local_day.TODAY})"

_MINE = "id IN (SELECT id FROM borrowings_live)"
_SPACES = re.compile("[\\s\x00-\x1f\x7f-\x9f]+")
# `date.fromisoformat` alone also takes `20261220` and `2026-W51-7`.
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_MOMENT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}")


class Refused(ValueError):
    """`code` is a refusal of the edit form (`fragments/item_edit_refusal.html`)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def clean_lender(value) -> str:
    """The name as stored: one line, '' when blank."""
    text = _SPACES.sub(" ", str(value or "").encode("utf-8", "replace").decode("utf-8")).strip()
    if len(text) > MAX_LENDER:
        raise Refused("lender_too_long")
    return text


def parse_due(value) -> str | None:
    """A real day as `YYYY-MM-DD`, or None when blank. A past day is allowed."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if not _DAY.fullmatch(text):
            raise ValueError(text)
        date.fromisoformat(text)
    except ValueError:
        raise Refused("invalid_due_date") from None
    return text


# --- Reading ---

#: SQL: how many copies lose their place when the loan `b` ends with Returned
#: (`give_back`). 0 when there is nothing to ask a person about: a single copy, no
#: place at all, or an item that the library owns too.
_PLACES_LOST = (
    "(SELECT CASE WHEN COUNT(*) > 1 THEN COUNT(*) * (COUNT(c.location_id) > 0) ELSE 0 END "
    "FROM copies_live c JOIN items_live o ON o.id = c.item_id "
    "WHERE c.item_id = b.item_id AND o.owned = 0)")


def open_loan(db, item_id: int) -> dict | None:
    """The item's open loan, with `overdue` and `places_lost`, or None."""
    row = db.execute(
        f"SELECT b.*, {OVERDUE_CONDITION} AS overdue, {_PLACES_LOST} AS places_lost FROM borrowings_live b "
        "WHERE b.item_id = ? AND b.returned_on IS NULL", (item_id,)).fetchone()
    return dict(row) if row else None


def loan(db, loan_id: int) -> dict | None:
    """One loan of this library on an item that is not in Trash, or None."""
    row = db.execute(
        "SELECT b.* FROM borrowings_live b JOIN items_live i ON i.id = b.item_id WHERE b.id = ?",
        (loan_id,)).fetchone()
    return dict(row) if row else None


def history(db, item_id: int) -> list[dict]:
    """The latest loans of the item that ended, newest first."""
    return [dict(r) for r in db.execute(
        "SELECT * FROM borrowings_live WHERE item_id = ? AND returned_on IS NOT NULL "
        "ORDER BY returned_on DESC, id DESC LIMIT ?", (item_id, HISTORY_SHOWN))]


def newest_id(db, item_id: int) -> int:
    """The id of the item's newest loan, open or ended; 0 when it has none."""
    return db.execute(
        "SELECT COALESCE(MAX(id), 0) FROM borrowings_live WHERE item_id = ?", (item_id,)).fetchone()[0]


def gone_copies(db, loan: dict) -> list[int]:
    """The item's copies that went to Trash, or left, while `loan` was open. Such a copy
    may be the borrowed one. One that was gone before the loan is not."""
    from app.services import item_copies

    return item_copies.gone_since(db, loan["item_id"], day=loan["borrowed_on"], moment=loan["created_at"])


def lenders(db) -> list[str]:
    """The names used before, for the edit form to suggest."""
    return [r["lender"] for r in db.execute(
        "SELECT lender FROM borrowings_live WHERE lender != '' "
        "GROUP BY lender COLLATE NOCASE ORDER BY lender COLLATE NOCASE")]


def open_loans(db) -> list[dict]:
    """Every open loan of the library with its item: by due date, then those without one."""
    return [dict(r) for r in db.execute(
        f"SELECT b.*, i.title, i.authors, {OVERDUE_CONDITION} AS overdue, {_PLACES_LOST} AS places_lost "
        "FROM borrowings_live b JOIN items_live i ON i.id = b.item_id "
        "WHERE b.returned_on IS NULL "
        "ORDER BY b.due_date IS NULL, b.due_date, i.title COLLATE NOCASE, b.id")]


def open_in_trash(db) -> dict[int, dict]:
    """The open loans of items in Trash, by item id. No list and no reminder has
    them, but the item must still go back, so the Trash page says it."""
    return {r["item_id"]: dict(r) for r in db.execute(
        f"SELECT b.*, {OVERDUE_CONDITION} AS overdue FROM borrowings_live b "
        "WHERE b.returned_on IS NULL AND b.item_id NOT IN (SELECT id FROM items_live)")}


def for_archive(db) -> list[dict]:
    """Every loan of the library, those of items in Trash too, oldest first. Not who
    recorded it: an archive carries no accounts."""
    return [dict(r) for r in db.execute(
        "SELECT item_id, lender, borrowed_on, due_date, returned_on, created_at "
        "FROM borrowings_live ORDER BY id")]


def has_open(db) -> bool:
    return bool(db.execute(
        "SELECT EXISTS (SELECT 1 FROM borrowings_live b JOIN items_live i ON i.id = b.item_id "
        "WHERE b.returned_on IS NULL)").fetchone()[0])


def borrowed_ids(db, item_ids: Iterable[int]) -> set[int]:
    """Which of these items have an open loan."""
    ids = list(item_ids)
    marks = ",".join("?" for _ in ids)
    return {r["item_id"] for r in db.execute(
        f"SELECT item_id FROM borrowings_live WHERE returned_on IS NULL AND item_id IN ({marks})", ids)}


# --- Writing ---


def start(db, item_id: int, *, lender: str, due_date: str | None, user_id: int) -> None:
    """Record that the library borrowed this item today."""
    live_user.require_live_user(db, user_id)
    db.execute(
        "INSERT INTO borrowings (item_id, lender, borrowed_on, due_date, recorded_by) "
        f"VALUES (?, ?, {local_day.TODAY}, ?, ?)", (item_id, lender, due_date, user_id))


def import_archived(db, item_id: int, row: dict) -> None:
    """One loan of an archive (`for_archive`) on an item that this import created, in
    Trash or not. Nobody recorded it here, so its reminders go to the server's URL.
    Raises `Refused`, also with the code `second_open`: the index allows one open loan."""
    borrowed_on, returned_on = parse_due(row.get("borrowed_on")), parse_due(row.get("returned_on"))
    if returned_on is None and db.execute(
            "SELECT 1 FROM borrowings_live WHERE item_id = ? AND returned_on IS NULL", (item_id,)).fetchone():
        raise Refused("second_open")
    created_at = row.get("created_at")
    if not (isinstance(created_at, str) and _MOMENT.fullmatch(created_at)):
        created_at = None
    db.execute(
        "INSERT INTO borrowings (item_id, lender, borrowed_on, due_date, returned_on, created_at) "
        f"VALUES (?, ?, COALESCE(?, {local_day.TODAY}), ?, ?, COALESCE(?, datetime('now')))",
        (item_id, clean_lender(row.get("lender")), borrowed_on, parse_due(row.get("due_date")), returned_on,
         created_at))


def change(db, loan_id: int, **values) -> bool:
    """Set `lender` or `due_date`, or both, on an open loan; False when it is not open."""
    assert values and set(values) <= {"lender", "due_date"}, values
    cursor = db.execute(
        f"UPDATE borrowings SET {', '.join(f'{name} = ?' for name in values)} "
        f"WHERE id = ? AND returned_on IS NULL AND {_MINE}", [*values.values(), loan_id])
    return cursor.rowcount > 0


def mark_announced(db, loan_id: int, due_date: str) -> None:
    """A reminder named this due date (`services/loan_reminders`)."""
    db.execute(f"UPDATE borrowings SET soon_sent_for = ? WHERE id = ? AND {_MINE}", (due_date, loan_id))


def give_back(db, loan_id: int, *, clear_location: bool = True) -> bool:
    """End an open loan today; False when it is not open.

    The whole item is no longer in the house, so its location and the one of every
    live copy are cleared, or the next audit would call them missing. So is the one of
    a copy that went to Trash or left during the loan, or it would be back on the shelf
    when somebody restores it. Not when the
    library owns the item too: then the copies are its own (`item_merge.hides_borrowed_copy`
    refuses a merge that would mix them). `clear_location=False` keeps the item's
    location, which its first copy shares, for a person who chose one in the same save.
    """
    row = loan(db, loan_id)
    if row is None or row["returned_on"] is not None:
        return False
    db.execute(
        f"UPDATE borrowings SET returned_on = {local_day.TODAY} WHERE id = ? AND {_MINE}", (loan_id,))
    if db.execute("SELECT 1 FROM items_live WHERE id = ? AND owned = 0", (row["item_id"],)).fetchone():
        from app.services import item_copies, item_write  # item_write imports this module

        if clear_location:
            item_write.update_item_fields(db, row["item_id"], {"location_id": None})
        for copy in item_copies.copies_for_item(db, row["item_id"]):
            if not copy["is_primary"] and copy["location_id"] is not None:
                item_copies.update_copy(db, copy["id"], {"location_id": None})
        for copy_id in gone_copies(db, row):
            item_copies.update_copy(db, copy_id, {"location_id": None})
    return True


def forget(db, loan_id: int) -> bool:
    """Delete an open loan that was recorded by mistake; False when it is not open."""
    return db.execute(
        f"DELETE FROM borrowings WHERE id = ? AND returned_on IS NULL AND {_MINE}", (loan_id,)).rowcount > 0


def end_bought(db, item_ids: Iterable[int]) -> None:
    """End the open loans of items that just became owned. Their location stays."""
    ids = list(item_ids)
    if not ids:
        return
    marks = ",".join("?" for _ in ids)
    db.execute(
        f"UPDATE borrowings SET returned_on = {local_day.TODAY} "
        f"WHERE returned_on IS NULL AND item_id IN ({marks}) AND {_MINE}", ids)


def reparent(db, keep_id: int, other_id: int) -> None:
    """Move every loan of `other_id` onto `keep_id` before a merge deletes it (G208).

    An open loan stays open, also when the kept item is owned. The merge route has
    refused two open ones before this.
    """
    db.execute(f"UPDATE borrowings SET item_id = ? WHERE item_id = ? AND {_MINE}", (keep_id, other_id))


# --- The edit form ---


@dataclass(frozen=True)
class FormChange:
    """What a save of the edit form does to the loan, once the item is written."""

    action: str  # "start", "change", "return", or "ended": a stale form wanted a loan that is over
    loan_id: int | None = None
    values: dict | None = None
    clear_location: bool = True

    def apply(self, db, item_id: int) -> None:
        if self.action == "start":
            start(db, item_id, **self.values, user_id=household.actor(db))
        elif self.action == "change":
            change(db, self.loan_id, **self.values)
        elif self.action == "return":
            give_back(db, self.loan_id, clear_location=self.clear_location)


def _one_ended_since(db, item_id: int, newest) -> bool:
    """Whether a loan that is newer than `newest`, the newest one a form knew, has ended."""
    if not re.fullmatch("[0-9]{1,18}", str(newest or "")):
        return False  # a page drawn by an older release
    return bool(db.execute(
        "SELECT EXISTS (SELECT 1 FROM borrowings_live WHERE item_id = ? AND returned_on IS NOT NULL "
        "AND id > ?)", (item_id, int(newest))).fetchone()[0])


def form_change(db, row, item_id: int, fields: dict, form) -> FormChange | None:
    """What the edit form says about the loan; brings `owned` in `fields` in line with it.

    The form can be older than the row. It carries the id of the open loan it was
    drawn with (`borrowing_id`), the id of the newest loan then (`newest_borrowing_id`),
    and what it showed (`original_*`):

    - That loan has ended since: the form says nothing about loans. It must not
      open a new one, and it must not take back an "I own this" set meanwhile. If its
      box is still ticked, the answer is "ended", and the person is told.
    - A loan was opened since: an empty box does not end it, and an unchanged
      "I own this" does not count as buying.
    - A name or a date that the form did not change is not written, so a date
      that was moved in another tab stays.
    - A location that the form did not change is not written once the loan it was
      drawn with has ended: **Returned** cleared it. The same when a whole loan began
      and ended since, and then an unchanged "I own this" is not written either. With
      no such loan, the location is written as in any other edit.

    Raises `Refused`. The caller holds the write lock and writes the item before it
    calls `apply`.
    """
    wanted = form.get("borrowed")
    if wanted not in ("0", "1"):
        return None  # Lending was off when the form was drawn
    now, drawn = open_loan(db, item_id), str(form.get("borrowing_id") or "")
    ended = _one_ended_since(db, item_id, form.get("newest_borrowing_id"))
    stale = str(now["id"]) != drawn if now else bool(drawn) or ended
    if stale and form.get("original_owned") == str(fields.get("owned")):
        del fields["owned"]
        if row["owned"]:
            fields.pop("wishlisted", None)
    place = form.get("original_location_id")
    if place is None:  # a page drawn by an older release
        place = row["location_id"]
    same_place = "location_id" not in fields or str(fields["location_id"] or "") == str(place or "")
    if (stale and drawn or ended) and same_place:
        fields.pop("location_id", None)
    if stale and drawn and wanted == "1":
        return FormChange("ended")
    if stale and (drawn or wanted == "0"):
        return None
    if wanted == "0":
        if now is None:
            return None
        if same_place:
            fields.pop("location_id", None)
        return FormChange("return", now["id"], clear_location=same_place)
    if fields.get("owned") == 1 and not (now and row["owned"]):
        raise Refused("owned_borrowed")
    if now is None:
        fields["owned"] = 0
        return FormChange("start", values={
            "lender": clean_lender(form.get("lender")), "due_date": parse_due(form.get("borrowed_due"))})
    values = {}
    if form.get("lender") is not None and form["lender"] != form.get("original_lender"):
        values["lender"] = clean_lender(form["lender"])
    if form.get("borrowed_due") is not None and form["borrowed_due"] != form.get("original_borrowed_due"):
        values["due_date"] = parse_due(form["borrowed_due"])
    return FormChange("change", now["id"], values) if values else None
