"""The journal's period reads: `journal.in_period` and `journal.entry_periods`.

Both read through `reading_entries_live`, `user_reads_live` and `items_live`,
so they answer only for the scope user's own entries on items the connection
may see, and nothing with no user in scope (G187). A scope is fixed when a
connection opens, so each answer in the leak test is read on a connection of
its own (G174). Keys are fixed past periods that nothing compares with today
(G227).
"""
import pytest

from app import household
from app.database import get_db
from app.services import journal
from app.services.wrapups import filled_periods
from tests.conftest import _add_member, _insert_item


def _item(db, title="Book", **kw):
    item_id = _insert_item(db, title=title, isbn=None, **kw)
    db.commit()
    return item_id


def _read(db, item_id, user_id, outcome="finished"):
    read_id = db.execute(
        "INSERT INTO user_reads (user_id, item_id, ended_at, outcome) VALUES (?, ?, ?, ?) "
        "RETURNING id", (user_id, item_id, "2025-01-01", outcome)).fetchone()[0]
    db.commit()
    return read_id


def _entry(db, read_id, entered_on, kind="note", body="text", progress=None, created_at=None):
    unit = "percent" if progress is not None else None
    entry_id = db.execute(
        "INSERT INTO reading_entries (read_id, entered_on, kind, body, progress, progress_unit, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?, COALESCE(?, datetime('now'))) RETURNING id",
        (read_id, entered_on, kind, body, progress, unit, created_at)).fetchone()[0]
    db.commit()
    return entry_id


def _quote(db, read_id, entered_on, body, **kw):
    return _entry(db, read_id, entered_on, kind="quote", body=body, **kw)


@pytest.fixture
def mine(reader, db):
    """The reader, one item and one read of it."""
    item = _item(db, "Mine")
    return {"user": reader["id"], "item": item, "read": _read(db, item, reader["id"])}


def test_a_month_key_and_a_year_key_each_count_their_own_days(mine, db):
    read = mine["read"]
    _entry(db, read, "2025-03-01")
    _entry(db, read, "2025-03-31")
    _entry(db, read, "2025-02-28")
    _entry(db, read, "2025-04-01")
    _entry(db, read, "2024-12-31")
    _entry(db, read, "2026-01-01")
    assert journal.in_period(db, "2025-03")["count"] == 2
    assert journal.in_period(db, "2025")["count"] == 4
    assert journal.in_period(db, "2025-05") == {"count": 0, "quotes": []}


def test_a_progress_only_entry_counts_and_is_not_a_quote(mine, db):
    _entry(db, mine["read"], "2025-03-05", body=None, progress=40)
    assert journal.in_period(db, "2025-03") == {"count": 1, "quotes": []}


def test_a_note_counts_and_is_not_a_quote(mine, db):
    _entry(db, mine["read"], "2025-03-05", kind="note", body="a thought")
    assert journal.in_period(db, "2025-03") == {"count": 1, "quotes": []}


def test_a_quote_carries_its_item_and_its_text(mine, db):
    _quote(db, mine["read"], "2025-03-05", "Call me Ishmael.")
    assert journal.in_period(db, "2025-03")["quotes"] == [
        {"item_id": mine["item"], "title": "Mine", "body": "Call me Ishmael."}]


def test_the_two_newest_quotes_come_in_entry_order(mine, db):
    read = mine["read"]
    _quote(db, read, "2025-03-01", "oldest")
    _quote(db, read, "2025-03-20", "newest")
    _quote(db, read, "2025-03-10", "middle")
    bodies = [q["body"] for q in journal.in_period(db, "2025-03")["quotes"]]
    assert bodies == ["newest", "middle"]
    assert len(journal.in_period(db, "2025-03", quotes=3)["quotes"]) == 3
    assert journal.in_period(db, "2025-03")["count"] == 3


def test_a_same_day_tie_goes_to_the_later_write_then_the_higher_id(mine, db):
    read = mine["read"]
    _quote(db, read, "2025-03-10", "first", created_at="2025-03-10 08:00:00")
    _quote(db, read, "2025-03-10", "third", created_at="2025-03-10 09:00:00")
    _quote(db, read, "2025-03-10", "second", created_at="2025-03-10 08:00:00")
    bodies = [q["body"] for q in journal.in_period(db, "2025-03", quotes=3)["quotes"]]
    assert bodies == ["third", "second", "first"]


def test_entry_periods_are_the_months_of_the_entries(mine, db):
    assert journal.entry_periods(db) == set()
    _entry(db, mine["read"], "2024-06-01")
    _entry(db, mine["read"], "2024-06-20")
    _entry(db, mine["read"], "2025-06-01")
    _entry(db, mine["read"], " c. 1999")
    assert journal.entry_periods(db) == {"2024-06", "2025-06"}


def test_no_user_in_scope_answers_nothing(mine, db):
    _quote(db, mine["read"], "2025-03-05", "kept")
    household.current_user.set(None)
    with household.user_scope(None), get_db() as bare:
        assert journal.in_period(bare, "2025-03") == {"count": 0, "quotes": []}
        assert journal.entry_periods(bare) == set()


# --- what the reader may see ------------------------------------------------------------
#
# Each case returns whom the foreign entries answer for, in which library, and a
# step that hides them again. The control reader's answer must not move.

def _answer(user_id, household_id=1):
    with household.household_scope(household_id), household.user_scope(user_id), get_db() as db:
        found = journal.in_period(db, "2025-03", quotes=10)
        return {"count": found["count"], "quotes": [q["body"] for q in found["quotes"]],
                "periods": journal.entry_periods(db)}


def _foreign(db, user_id, title, household_id=1):
    item = _item(db, title, household_id=household_id)
    read = _read(db, item, user_id)
    _entry(db, read, "2025-03-15", body="progress", progress=10)
    _quote(db, read, "2025-03-16", f"quote on {title}")
    # Older than any entry of the control reader.
    _entry(db, read, "2019-03-15")
    return item


def _trashed_item(db, viewer, editor):
    item = _foreign(db, viewer, "Trashed")
    return viewer, 1, lambda: db.execute(
        "UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item,))


def _members_item(db, viewer, editor):
    _foreign(db, editor, "Members")
    return editor, 1, lambda: None


def _other_librarys_item(db, viewer, editor):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _add_member(db, viewer, household_id=2, role="viewer")
    _foreign(db, viewer, "Elsewhere", household_id=2)
    return viewer, 2, lambda: None


def _private_item(db, viewer, editor):
    item = _foreign(db, viewer, "Private")
    return viewer, 1, lambda: db.execute(
        "UPDATE items SET visibility = 'private' WHERE id = ?", (item,))


@pytest.mark.parametrize("seed", [_trashed_item, _members_item, _other_librarys_item,
                                  _private_item])
def test_entries_answer_only_from_what_the_reader_may_see(viewer_user, editor_user, db, seed):
    viewer = viewer_user["id"]
    control_item = _item(db, "Control")
    control_read = _read(db, control_item, viewer)
    _entry(db, control_read, "2025-03-02", body=None, progress=5)
    _quote(db, control_read, "2025-03-03", "control quote")
    _entry(db, control_read, "2025-04-03")
    control = _answer(viewer)
    assert control == {"count": 2, "quotes": ["control quote"],
                       "periods": {"2025-03", "2025-04"}}

    whom, library, hide = seed(db, viewer, editor_user["id"])
    same_reader = (whom, library) == (viewer, 1)
    db.commit()
    # The foreign entries answer for someone who may see them.
    seen = _answer(whom, library)
    # Two entries in the month, on top of the control's two where it is the same reader.
    assert seen["count"] == (4 if same_reader else 2) 
    assert seen["periods"] == ({"2019-03", "2025-03", "2025-04"} if same_reader
                               else {"2019-03", "2025-03"})
    assert any(body.startswith("quote on ") for body in seen["quotes"])

    hide()
    db.commit()
    assert _answer(viewer) == control


# --- the periods of the wrap-up menu ------------------------------------------------------

def test_an_older_stop_adds_its_periods(reader, db):
    item = _item(db, "Added", created_at="2025-02-01 00:00:00")
    assert filled_periods(db) == {"2025", "2025-02"}
    _read(db, item, reader["id"], outcome="dnf")
    db.execute("UPDATE user_reads SET ended_at = '2022-05-05' WHERE outcome = 'dnf'")
    db.commit()
    assert filled_periods(db) == {"2025", "2025-02", "2022", "2022-05"}


def test_an_older_entry_adds_its_periods_only_with_the_journal(reader, db):
    item = _item(db, "Added", created_at="2025-02-01 00:00:00")
    _entry(db, _read(db, item, reader["id"]), "2021-07-07")
    plain = {"2025", "2025-01", "2025-02"}
    assert filled_periods(db) == plain
    assert filled_periods(db, with_journal=False) == plain
    assert filled_periods(db, with_journal=True) == plain | {"2021", "2021-07"}
