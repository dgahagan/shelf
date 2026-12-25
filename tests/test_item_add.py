"""What an add does to the item already held (app/services/item_add.py).

Service level. The routes that call it are driven in test_add_paths_holder.py.
"""

import pytest

from app.database import get_db
from app.services import fill_sessions, lists
from app.services.item_add import Answer, answer_holder, years_agree
from app.services.item_write import insert_item, trash_item
from tests.conftest import _insert_location

ISBN = "9780441013593"
KEY = "holder-key-0000001"
STATES = {
    "owned": {"owned": 1},
    "wished": {"owned": 0, "wishlisted": True},
    "neither": {"owned": 0},
}


@pytest.fixture
def shelves(db):
    """(the shelf noted on the item, the one chosen with the add)."""
    found = _insert_location(db, "Noted"), _insert_location(db, "Chosen")
    db.commit()
    return found


def _held(db, state, shelf, *, trashed):
    item_id = insert_item(db, title="Held", source="test", isbn=ISBN, media_type="book",
                          location_id=shelf, **STATES[state])
    if trashed:
        trash_item(db, item_id)
    db.commit()
    return item_id


def _now(db, item_id):
    """(owned, on the wishlist, shelf, the shelf of each copy), or "in Trash"."""
    row = db.execute("SELECT owned, location_id FROM items_live WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        return "in Trash"
    copies = [r["location_id"] for r in db.execute(
        "SELECT location_id FROM item_copies WHERE item_id = ? ORDER BY id", (item_id,))]
    return row["owned"], lists.is_member(db, lists.WISHLIST, item_id), row["location_id"], copies


def _answer(item_id, *, owned, shelf):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        return answer_holder(db, item_id, owned=owned, location_id=shelf)


# (state, trashed, owned add) -> the answer, and what the item ends as.
# N and C stand for the noted and the chosen shelf.
CASES = [
    ("owned", False, True, ("duplicate", False), (1, False, "N", ["N"])),
    ("owned", False, False, ("duplicate", False), (1, False, "N", ["N"])),
    ("wished", False, True, ("promoted", True), (1, False, "C", ["C"])),
    ("wished", False, False, ("duplicate", False), (0, True, "N", None)),
    ("neither", False, True, ("duplicate", False), (0, False, "N", None)),
    ("neither", False, False, ("duplicate", False), (0, False, "N", None)),
    ("owned", True, True, ("restored", False), (1, False, "N", ["N"])),
    ("owned", True, False, ("restored", False), (1, False, "N", ["N"])),
    ("wished", True, True, ("restored", True), (1, False, "C", ["C"])),
    ("wished", True, False, ("restored", False), (0, True, "N", None)),
    ("neither", True, True, ("restored", False), (1, False, "C", ["C"])),
    ("neither", True, False, ("restored", False), (0, True, "N", None)),
]


@pytest.mark.parametrize("state,trashed,owned,answer,after", CASES, ids=[
    f"{'trashed' if t else 'live'}-{s}-{'add' if o else 'wish'}" for s, t, o, _a, _b in CASES])
def test_an_add_over_a_held_item(state, trashed, owned, answer, after, db, shelves):
    noted, chosen = shelves
    item_id = _held(db, state, noted, trashed=trashed)
    before_copies = [r["location_id"] for r in db.execute(
        "SELECT location_id FROM item_copies WHERE item_id = ?", (item_id,))]

    assert _answer(item_id, owned=owned, shelf=chosen) == Answer(*answer)

    shelf = {"N": noted, "C": chosen}
    copies = before_copies if after[3] is None else [shelf[s] for s in after[3]]
    assert _now(db, item_id) == (after[0], after[1], shelf[after[2]], copies)


@pytest.mark.parametrize("trashed", [False, True], ids=["live", "trashed"])
@pytest.mark.parametrize("gone", [False, True], ids=["none-chosen", "chosen-one-deleted"])
def test_without_a_usable_shelf_the_noted_one_stands(trashed, gone, db, shelves):
    noted, chosen = shelves
    item_id = _held(db, "wished", noted, trashed=trashed)
    if gone:
        db.execute("DELETE FROM locations WHERE id = ?", (chosen,))
        db.commit()

    assert _answer(item_id, owned=True, shelf=chosen if gone else None).bought

    assert _now(db, item_id) == (1, False, noted, [noted])


class TestAnOpenShelfFillDecision:
    @pytest.fixture
    def session(self, db):
        home = _insert_location(db, "Being filled")
        sid = fill_sessions.create_session(
            db, location_id=home, name="S", media_type="auto")
        db.commit()
        return sid, home

    def _claiming(self, session):
        sid, home = session
        return fill_sessions.claiming(
            {"session_id": sid, "key": KEY}, barcode=ISBN, location_id=home)

    def _entries(self, db):
        return [tuple(r) for r in db.execute("SELECT result, item_id FROM fill_entries")]

    @pytest.mark.parametrize("state,trashed", [
        ("wished", False), ("wished", True), ("neither", True)])
    def test_becoming_owned_answers_it_once_on_its_own_shelf(
            self, state, trashed, db, shelves, session):
        item_id = _held(db, state, shelves[0], trashed=trashed)

        with self._claiming(session) as claim:
            _answer(item_id, owned=True, shelf=shelves[1])
            assert claim.entry is not None

        assert self._entries(db) == [("added", item_id)]
        assert _now(db, item_id) == (1, False, session[1], [session[1]])

    def test_restoring_an_owned_item_leaves_it_open(self, db, shelves, session):
        item_id = _held(db, "owned", shelves[0], trashed=True)

        with self._claiming(session) as claim:
            assert _answer(item_id, owned=True, shelf=shelves[1]) == Answer("restored", False)
            assert claim.entry is None and claim.armed

        assert self._entries(db) == []

    @pytest.mark.parametrize("state", STATES)
    def test_one_already_decided_leaves_the_item_in_trash(self, state, db, shelves, session):
        item_id = _held(db, state, shelves[0], trashed=True)
        other = insert_item(db, title="Other", source="test", isbn=None, media_type="book")
        fill_sessions.record(
            db, fill_sessions.get_session(db, session[0]), key=KEY, barcode=ISBN,
            location_id=session[1], result="added", item_id=other)
        db.commit()

        with self._claiming(session), pytest.raises(fill_sessions.KeyTaken):
            _answer(item_id, owned=True, shelf=shelves[1])

        assert _now(db, item_id) == "in Trash"
        assert self._entries(db) == [("added", other)]


@pytest.mark.parametrize("a,b,agree", [
    (1984, 1984, True), (1984, 2021, False), (None, 2021, True), (2021, None, True),
    (None, None, True), (0, 2021, True), ("", 2021, True),
    ("2021-05-04", 2021, True), ("1984-01-01", "2021", False),
])
def test_years_agree(a, b, agree):
    assert years_agree(a, b) is agree
