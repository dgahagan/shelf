"""**Borrowed from** and **Due back** for a selection in Browse (#368).

It follows the edit form, and where a selection makes a rule of the form unclear
it leaves the item alone and says so:

- **A name says "these are borrowed".** An item with no open loan starts one. A
  date alone only moves the date of loans that are open.
- **An owned item is never taken for a borrowed one.** The form refuses both boxes
  together, and ticking Borrowed visibly unticks "I own this item". Here that untick
  is `not_owned`, which a person sets for the whole selection. It holds for an item
  that is owned and borrowed (a merge leaves one) as well.
- **An owned item that is lent out stays owned**, also with `not_owned`: what you lend
  to somebody is hardly what you borrowed. A borrowed item can be lent on, so the loan
  out is no reason to leave alone an item that is not owned.
- **One open loan for each item.** An open loan from somebody else keeps its
  lender and its date. One with no name yet takes the name.
- **An empty field changes nothing**, so a date cannot be removed here.

The caller holds the write lock, and has checked the role and the feature.
"""

from dataclasses import dataclass, field

from app import household, i18n
from app.services import borrowings, item_write

#: How many titles a message names for one reason.
NAMED = 3
#: A longer title is cut in the message.
TITLE_SHOWN = 60


@dataclass
class Result:
    changed: int = 0
    #: Of the changed ones, those that were owned before.
    disowned: int = 0
    #: Open loans that said all this already.
    same: int = 0
    #: reason -> [(item id, title)]: "owned", "lent", "not_borrowed" or "other_lender".
    skipped: dict[str, list[tuple[int, str]]] = field(default_factory=dict)
    #: Selected, but in Trash or not in this library any more.
    gone: int = 0

    def skip(self, reason: str, row) -> None:
        self.skipped.setdefault(reason, []).append((row["id"], row["title"] or ""))

    @property
    def skipped_ids(self) -> list[int]:
        return [item_id for rows in self.skipped.values() for item_id, _title in rows]


def record(db, item_ids: list[int], *, lender: str, due_date: str | None, not_owned: bool) -> Result:
    """Write `lender` and `due_date`, both already clean, on the live items among `item_ids`."""
    assert lender or due_date
    marks = ",".join("?" for _ in item_ids)
    rows = db.execute(
        f"SELECT id, title, owned FROM items_live WHERE id IN ({marks}) ORDER BY title COLLATE NOCASE, id",
        item_ids).fetchall()
    result = Result(gone=len(set(item_ids)) - len(rows))
    lent = {row["item_id"] for row in db.execute(
        f"SELECT item_id FROM checkouts_live WHERE checked_in IS NULL AND item_id IN ({marks})", item_ids)}
    user_id = household.actor(db)
    for row in rows:
        loan = borrowings.open_loan(db, row["id"])
        disown = bool(row["owned"] and not_owned)
        if loan is None:
            if not lender:
                result.skip("not_borrowed", row)
                continue
            if row["owned"] and not not_owned:
                result.skip("owned", row)
                continue
            if disown and row["id"] in lent:
                result.skip("lent", row)
                continue
            borrowings.start(db, row["id"], lender=lender, due_date=due_date, user_id=user_id)
        else:
            if lender and loan["lender"] and loan["lender"].casefold() != lender.casefold():
                result.skip("other_lender", row)
                continue
            if disown and row["id"] in lent:
                result.skip("lent", row)
                continue
            values = {}
            if lender and not loan["lender"]:
                values["lender"] = lender
            if due_date and due_date != loan["due_date"]:
                values["due_date"] = due_date
            if values:
                borrowings.change(db, loan["id"], **values)
            elif not disown:
                result.same += 1
                continue
        if disown:
            item_write.update_item_fields(db, row["id"], {"owned": 0})
            result.disowned += 1
        result.changed += 1
    return result


def _titles(rows: list[tuple[int, str]]) -> str:
    """The first titles in quotes, and how many more there are."""
    names = [title if len(title) <= TITLE_SHOWN else title[:TITLE_SHOWN - 1].rstrip() + "…" for _id, title in rows]
    shown = ", ".join(f'"{name}"' for name in names[:NAMED])
    more = len(names) - NAMED
    if more <= 0:
        return shown
    return i18n.ngettext("%(titles)s and %(num)s more", "%(titles)s and %(num)s more", more) % {
        "titles": shown, "num": more}


def sentence(result: Result) -> str:
    """What was done and what was left alone, with the reason for each."""
    parts = [i18n.ngettext("Updated %(num)s item.", "Updated %(num)s items.", result.changed)
             % {"num": result.changed} if result.changed else i18n.gettext("Nothing was changed.")]
    if result.disowned:
        parts.append(i18n.ngettext(
            "%(num)s item no longer counts as yours.", "%(num)s items no longer count as yours.", result.disowned)
            % {"num": result.disowned})
    if result.same:
        parts.append(i18n.ngettext(
            "%(num)s item was already noted like this.", "%(num)s items were already noted like this.", result.same)
            % {"num": result.same})
    if rows := result.skipped.get("owned"):
        parts.append(i18n.gettext(
            "Left alone, because you own it: %(titles)s. If it is not yours, tick “I do not own them”.")
            % {"titles": _titles(rows)})
    if rows := result.skipped.get("lent"):
        parts.append(i18n.gettext("Left alone, because it is yours and lent out at the moment: %(titles)s.")
                     % {"titles": _titles(rows)})
    if rows := result.skipped.get("other_lender"):
        parts.append(i18n.gettext("Left alone, because it is borrowed from somebody else: %(titles)s.")
                     % {"titles": _titles(rows)})
    if rows := result.skipped.get("not_borrowed"):
        parts.append(i18n.gettext(
            "Left alone, because it is not borrowed: %(titles)s. To note a loan, fill in Borrowed from.")
            % {"titles": _titles(rows)})
    if result.gone:
        parts.append(i18n.ngettext(
            "%(num)s is no longer in this library.", "%(num)s are no longer in this library.", result.gone)
            % {"num": result.gone})
    return " ".join(parts)
