"""A resolved Shelf Fill scan goes back to its place in the shelf's order.

`fill_sessions.anchor_for` picks the position (plan decision 2) and
`shelf_fill._insert_copy_after` writes it (decision 3). Each scan below is
filed and recorded in one transaction, as the routes do.
"""

import contextlib

import pytest

from app import household
from app.database import get_db
from app.routers import shelf_fill
from app.services import fill_sessions as fs
from app.services import item_copies
from app.services.item_write import trash_item
from tests.conftest import _create_user, _insert_item, _insert_location


@contextlib.contextmanager
def _conn(user_id=None):
    """A scoped connection holding the write lock, committed on exit."""
    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()


@pytest.fixture
def ann():
    return _create_user("fill-ann", "password123", "Ann", "editor")


@pytest.fixture
def bob():
    return _create_user("fill-bob", "password123", "Bob", "editor")


@pytest.fixture
def shelf(db):
    loc = _insert_location(db, "Hall Shelf")
    db.commit()
    return loc


@pytest.fixture
def other_shelf(db):
    loc = _insert_location(db, "Study Shelf")
    db.commit()
    return loc


@pytest.fixture
def items(db, ann):
    """Item ids by title. `ann` first, so `_insert_item` has a user."""
    made = {}
    for n, title in enumerate(["A", "A0", "B", "B1", "B2", "C", "Z"]):
        made[title] = _insert_item(db, title=title, isbn=f"97800000{n:05d}", owned=0)
    db.commit()
    return made


def _start(shelf_id, user_id):
    with _conn(user_id) as db:
        return fs.create_session(db, name="Evening", location_id=shelf_id)


def _scan(sid, item_id, shelf_id, user_id):
    """File an item at the end of the shelf and record it."""
    with _conn(user_id) as db:
        session = fs.open_session_for_write(db, sid)
        placed = shelf_fill._place_item(db, item_id, shelf_id)
        return fs.record(db, session, key=f"k{item_id}-{user_id}", barcode="", location_id=shelf_id,
                         result="added", item_id=item_id, copy_id=placed["copy_id"])


def _defer(sid, shelf_id, user_id, key):
    with _conn(user_id) as db:
        session = fs.open_session_for_write(db, sid)
        return fs.defer(db, session, key=key, barcode=key, location_id=shelf_id)


def _resolve(sid, entry_id, item_id, user_id):
    """Resolve a put-aside entry onto its own shelf; return the anchor used."""
    with _conn(user_id) as db:
        session = fs.open_session_for_write(db, sid)
        entry = fs.get_entry(db, sid, entry_id)
        anchor = fs.anchor_for(db, entry)
        placed = shelf_fill._place_item(db, item_id, entry["location_id"], anchor)
        fs.resolve(db, entry_id, session, result="added", item_id=item_id,
                   copy_id=placed["copy_id"])
        return anchor


def _order(shelf_id):
    """Titles on the shelf by position, ignoring the empty slots a move leaves."""
    with household.household_scope(1), get_db() as db:
        rows = db.execute(
            "SELECT i.title FROM copies_live c JOIN items_live i ON i.id = c.item_id "
            "WHERE c.location_id = ? AND c.position_order IS NOT NULL "
            "ORDER BY c.position_order",
            (shelf_id,),
        ).fetchall()
    return [r["title"] for r in rows]


def _anchor(sid, entry_id):
    with household.household_scope(1), get_db() as db:
        return fs.anchor_for(db, fs.get_entry(db, sid, entry_id))


def _copy_of(item_id):
    with household.household_scope(1), get_db() as db:
        return db.execute(
            "SELECT id FROM copies_live WHERE item_id = ? AND is_primary = 1", (item_id,)
        ).fetchone()["id"]


class TestPlacedAfterItsNeighbour:
    def test_a_put_aside_scan_goes_back_between_its_neighbours(self, ann, shelf, items):
        sid = _start(shelf, ann["id"])
        _scan(sid, items["A"], shelf, ann["id"])
        b = _defer(sid, shelf, ann["id"], "b")
        _scan(sid, items["C"], shelf, ann["id"])
        assert _order(shelf) == ["A", "C"]

        assert _resolve(sid, b, items["B"], ann["id"]) == 1
        assert _order(shelf) == ["A", "B", "C"]
        with household.household_scope(1), get_db() as db:
            positions = [r[0] for r in db.execute(
                "SELECT position_order FROM copies_live WHERE location_id = ? "
                "ORDER BY position_order", (shelf,))]
        assert positions == [1, 2, 3], "C moved up by one, B took its slot"

    @pytest.mark.parametrize("first", ["B1", "B2"])
    def test_two_put_aside_in_a_row_stand_in_scan_order(self, ann, shelf, items, first):
        sid = _start(shelf, ann["id"])
        _scan(sid, items["A"], shelf, ann["id"])
        entries = {"B1": _defer(sid, shelf, ann["id"], "b1"),
                   "B2": _defer(sid, shelf, ann["id"], "b2")}
        _scan(sid, items["C"], shelf, ann["id"])

        second = "B2" if first == "B1" else "B1"
        _resolve(sid, entries[first], items[first], ann["id"])
        _resolve(sid, entries[second], items[second], ann["id"])
        assert _order(shelf) == ["A", "B1", "B2", "C"]

    @pytest.mark.parametrize("first", ["B1", "B2"])
    def test_two_put_aside_with_nothing_filed_before_stand_in_scan_order(
        self, ann, shelf, items, first,
    ):
        """codex-B6: no earlier anchor, so the second resolved takes its place
        before the first resolved sibling of its run, not the end."""
        sid = _start(shelf, ann["id"])
        entries = {"B1": _defer(sid, shelf, ann["id"], "b1"),
                   "B2": _defer(sid, shelf, ann["id"], "b2")}
        _scan(sid, items["C"], shelf, ann["id"])

        second = "B2" if first == "B1" else "B1"
        _resolve(sid, entries[first], items[first], ann["id"])
        _resolve(sid, entries[second], items[second], ann["id"])
        assert _order(shelf) == ["C", "B1", "B2"]

    def test_a_filed_scan_ends_the_run_of_put_aside_scans(self, ann, shelf, items):
        """codex-B6: the sibling rule looks no further than the next direct filing."""
        sid = _start(shelf, ann["id"])
        a = _defer(sid, shelf, ann["id"], "a")
        _scan(sid, items["C"], shelf, ann["id"])
        x = _defer(sid, shelf, ann["id"], "x")
        _resolve(sid, x, items["Z"], ann["id"])
        assert _anchor(sid, a) is None

    def test_another_persons_scans_on_the_same_shelf_are_not_anchors(
        self, ann, bob, shelf, items,
    ):
        sid = _start(shelf, ann["id"])
        _scan(sid, items["A"], shelf, ann["id"])
        _scan(sid, items["Z"], shelf, bob["id"])
        b = _defer(sid, shelf, ann["id"], "b")
        _scan(sid, items["C"], shelf, ann["id"])

        # Bob resolves Ann's entry: the anchor is still Ann's, the person who put it aside.
        _resolve(sid, b, items["B"], bob["id"])
        assert _order(shelf) == ["A", "B", "Z", "C"]

    def test_scans_on_another_shelf_are_not_anchors(self, ann, shelf, other_shelf, items):
        sid = _start(shelf, ann["id"])
        _scan(sid, items["A"], shelf, ann["id"])
        _scan(sid, items["Z"], other_shelf, ann["id"])
        b = _defer(sid, shelf, ann["id"], "b")
        assert _anchor(sid, b) == 1


def test_two_deleted_scanners_are_not_one_person(ann, shelf, items):
    """codex-B9: deleted accounts leave `scanned_by` NULL; NULL is nobody's anchor."""
    cat = _create_user("fill-cat", "password123", "Cat", "editor")
    dan = _create_user("fill-dan", "password123", "Dan", "editor")
    sid = _start(shelf, ann["id"])
    _scan(sid, items["A"], shelf, cat["id"])
    x = _defer(sid, shelf, dan["id"], "x")
    _scan(sid, items["C"], shelf, ann["id"])
    assert _anchor(sid, x) is None
    with household.household_scope(1), get_db() as db:
        db.execute("DELETE FROM users WHERE id IN (?, ?)", (cat["id"], dan["id"]))
        db.commit()
        assert db.execute("SELECT COUNT(*) FROM fill_entries WHERE scanned_by IS NULL "
                          "AND session_id = ?", (sid,)).fetchone()[0] == 2
    assert _anchor(sid, x) is None


class TestEndOfShelf:
    """When the item before it is no longer there with a position, it goes to the end.

    `A0` is an older valid anchor in every case: the answer is still None,
    because the rule does not fall back to it.
    """

    def _setup(self, ann, shelf, items):
        sid = _start(shelf, ann["id"])
        _scan(sid, items["A0"], shelf, ann["id"])
        _scan(sid, items["A"], shelf, ann["id"])
        b = _defer(sid, shelf, ann["id"], "b")
        _scan(sid, items["C"], shelf, ann["id"])
        assert _anchor(sid, b) == 2
        return sid, b

    def _ends_last(self, sid, b, ann, shelf, items):
        assert _anchor(sid, b) is None
        assert _resolve(sid, b, items["B"], ann["id"]) is None
        assert _order(shelf)[-1] == "B"

    def test_the_anchor_moved_to_another_shelf(self, ann, shelf, other_shelf, items):
        sid, b = self._setup(ann, shelf, items)
        # Filed onto another shelf, so it holds a position there: only the
        # shelf check can reject it.
        with _conn(ann["id"]) as db:
            assert shelf_fill._place_item(db, items["A"], other_shelf)["position_order"] == 1
        self._ends_last(sid, b, ann, shelf, items)

    def test_the_anchor_was_trashed(self, ann, shelf, items):
        sid, b = self._setup(ann, shelf, items)
        with _conn(ann["id"]) as db:
            assert trash_item(db, items["A"])
        self._ends_last(sid, b, ann, shelf, items)

    def test_the_anchor_lost_its_position(self, ann, shelf, items):
        sid, b = self._setup(ann, shelf, items)
        with _conn(ann["id"]) as db:
            item_copies.update_copy(db, _copy_of(items["A"]), {"position_order": None})
        self._ends_last(sid, b, ann, shelf, items)

    def test_the_anchor_copy_was_purged(self, ann, shelf, items):
        """codex-R10: a purged copy leaves `copy_id` NULL; that entry still decides."""
        sid, b = self._setup(ann, shelf, items)
        copy_id = _copy_of(items["A"])
        with _conn(ann["id"]) as db:
            db.execute("DELETE FROM item_copies WHERE id = ?", (copy_id,))
        with household.household_scope(1), get_db() as db:
            assert db.execute(
                "SELECT COUNT(*) FROM fill_entries_live WHERE session_id = ? "
                "AND result = 'added' AND copy_id IS NULL", (sid,)).fetchone()[0] == 1
        self._ends_last(sid, b, ann, shelf, items)

    def test_nothing_filed_before_it(self, ann, shelf, items):
        sid = _start(shelf, ann["id"])
        b = _defer(sid, shelf, ann["id"], "b")
        _scan(sid, items["C"], shelf, ann["id"])
        assert _anchor(sid, b) is None


class TestInsertAfter:
    def test_a_copy_that_has_left_the_shelf_moves_nothing(self, db, shelf, other_shelf, items):
        copies = {}
        for title in ("A", "C"):
            shelf_fill._place_item(db, items[title], shelf)
            copies[title] = _copy_of_db(db, items[title])
        stray = _insert_item(db, title="Stray", isbn="9780000099999")
        shelf_fill._place_item(db, stray, other_shelf)
        assert shelf_fill._insert_copy_after(db, _copy_of_db(db, stray), shelf, 1) is None
        rows = dict(db.execute(
            "SELECT item_id, position_order FROM copies_live WHERE location_id = ?", (shelf,)
        ).fetchall())
        assert rows == {items["A"]: 1, items["C"]: 2}

    def test_the_exact_copy_path_takes_the_anchor_too(self, db, shelf, other_shelf, items):
        """codex-R10: a secondary copy's label goes after the anchor, not to the end."""
        for title in ("A", "C"):
            shelf_fill._place_item(db, items[title], shelf)
        shelf_fill._place_item(db, items["B"], other_shelf)
        second = item_copies.insert_copy(db, {
            "item_id": items["B"], "copy_number": 2, "location_id": other_shelf,
            "is_primary": 0, "copy_barcode": "COPY-B2",
        })
        copy = shelf_fill._copy_by_barcode(db, "COPY-B2")
        placed = shelf_fill._place_exact_copy(db, copy, shelf, anchor_position=1)
        assert (placed["copy_id"], placed["position_order"]) == (second, 2)
        rows = [tuple(r) for r in db.execute(
            "SELECT id, position_order FROM copies_live WHERE location_id = ? "
            "ORDER BY position_order", (shelf,))]
        assert [r[0] for r in rows] == [
            _copy_of_db(db, items["A"]), second, _copy_of_db(db, items["C"])]
        assert [r[1] for r in rows] == [1, 2, 3]


def _copy_of_db(db, item_id):
    return db.execute(
        "SELECT id FROM copies_live WHERE item_id = ? AND is_primary = 1", (item_id,)
    ).fetchone()["id"]
