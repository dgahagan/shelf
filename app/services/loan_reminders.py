"""Which loans a person should hear about, both ways: what this library lent and
what it borrowed (#368).

One rule for three readers. The daily digest (`app.main.check_loan_reminders`)
asks `find` and `mark`; the bell (`services/notices`) builds its counts from
`LENT_SOON_AT`, `BORROWED_SOON_AT` and `BORROWED_OVERDUE_AT`. The overdue rule of
lent loans stays in `routers/checkouts`.

**Due soon**: open, with a due date from today to N days ahead, and not made
today, or a loan for two days would be announced the moment it is made. The
digest names it once for each due date: `soon_sent_for` holds the date that was
named, so a new date is named again. The bell keeps no such mark.

A borrowed item with no due date is never overdue. The fallback of N days without
a due date is for what we lent.
"""

from datetime import datetime

from app import numbers
from app.database import get_setting
from app.routers import checkouts
from app.services import borrowings, local_day

DAYS_KEY = "lending_remind_days"
DEFAULT_DAYS = 3
MAX_DAYS = 60
#: No loan message before this hour of the server's day. A due date passes at
#: midnight, and a phone should not ring then.
FIRST_HOUR = 8

#: The parts of a digest, in the order they are written.
PARTS = ("borrowed_soon", "borrowed_overdue", "lent_soon", "lent_overdue")

_LENT_ON = f"substr({local_day.local_stamp('c.checked_out')}, 1, 10)"


def _soon(alias: str, made_on: str, open_sql: str, day: str) -> str:
    """One `?` for each `?` in `day`, three times, and then the days ahead last."""
    return (f"({open_sql} AND {alias}.due_date >= {day} AND {made_on} < {day} "
            f"AND {alias}.due_date <= date({day}, ? || ' days'))")


def _lent_soon(day: str) -> str:
    return _soon("c", _LENT_ON, "c.checked_in IS NULL", day)


def _borrowed_soon(day: str) -> str:
    return _soon("b", "b.borrowed_on", "b.returned_on IS NULL", day)


_DAY_AT = "date(?, 'localtime')"
#: The rules for a given UTC moment. `?`: the moment three times, then the days.
LENT_SOON_AT = _lent_soon(_DAY_AT)
BORROWED_SOON_AT = _borrowed_soon(_DAY_AT)
#: `?`: the moment.
BORROWED_OVERDUE_AT = f"(b.returned_on IS NULL AND b.due_date < {_DAY_AT})"


def days_ahead(db) -> int:
    """How many days before the due date the reminder starts; 0 turns it off.

    A stored value that the Settings form would refuse counts as not set.
    """
    days = numbers.whole((get_setting(db, DAYS_KEY) or "").strip(), 0, MAX_DAYS)
    return DEFAULT_DAYS if days is None else days


def local_hour() -> int:
    """The hour on the server's clock. Its own function, for a test to fix."""
    return datetime.now().hour


def too_early() -> bool:
    return local_hour() < FIRST_HOUR


def find(db) -> list[dict]:
    """The loans of this library that belong in a digest now.

    Each has `part` (one of `PARTS`), `person`, who gets it (None: nobody is
    recorded), and what `notify_text.loan_digest` writes. A loan due soon is left
    out once its due date was announced.
    """
    found = [{**row, "part": "lent_overdue", "person": row.get("lent_by")}
             for row in checkouts.get_overdue_loans(db)]
    found += [{**row, "part": "borrowed_overdue", "person": row["recorded_by"]}
              for row in borrowings.open_loans(db) if row["overdue"]]
    if days := days_ahead(db):
        found += [{**dict(r), "part": "lent_soon"} for r in db.execute(
            "SELECT c.id, c.due_date, c.lent_by AS person, i.title, bo.name AS borrower_name "
            "FROM checkouts_live c JOIN items_live i ON i.id = c.item_id "
            "JOIN borrowers_live bo ON bo.id = c.borrower_id "
            f"WHERE {_lent_soon(local_day.TODAY)} AND c.soon_sent_for IS NOT c.due_date "
            "ORDER BY c.due_date, c.id", (days,))]
        found += [{**dict(r), "part": "borrowed_soon"} for r in db.execute(
            "SELECT b.id, b.due_date, b.recorded_by AS person, i.title, b.lender "
            "FROM borrowings_live b JOIN items_live i ON i.id = b.item_id "
            f"WHERE {_borrowed_soon(local_day.TODAY)} AND b.soon_sent_for IS NOT b.due_date "
            "ORDER BY b.due_date, b.id", (days,))]
    return found


def mark(db, loans: list[dict]) -> None:
    """Remember that these loans were announced, each with the date that was named:
    one that got a new date while the message was on its way is announced again."""
    for loan in loans:
        if loan["part"] == "lent_soon":
            db.execute("UPDATE checkouts SET soon_sent_for = ? "
                       "WHERE id = ? AND id IN (SELECT id FROM checkouts_live)", (loan["due_date"], loan["id"]))
        elif loan["part"] == "borrowed_soon":
            borrowings.mark_announced(db, loan["id"], loan["due_date"])
