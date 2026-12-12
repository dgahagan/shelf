"""The Up Next service: `app/services/up_next.py`, the one writer of
`user_up_next`, and its two hooks: the status funnel and the merge (Up Next, T2).

The queue is driven the way its routes will drive it: `BEGIN IMMEDIATE`, read
the item from `items_live`, call the service, commit, under
`household_scope` + `user_scope` entered *around* `get_db()` (G174). What a
reader sees is asserted through `up_next.listing`; what must not be written is
asserted on the physical table, read outside every scope. Every seed names its
library (G200) and commits before the first read (G48).
"""

import sqlite3
from contextlib import contextmanager

import pytest

from app import household, live_user
from app.database import get_db
from app.services import item_merge, item_write, up_next
from tests.conftest import _add_member, _create_user, _insert_item, signed_in
from tests.test_items import _rendered_form
from tests.test_reads_every_writer import _SG, ISBN, _csv, _hc_import, _import, _pull


@pytest.fixture
def users():
    """Alice and Bob, in library 1. Alice owns it (bulk edit and the CSV
    import need that gate) and library 2; Bob is a member of library 1."""
    a = _create_user("alice", "password123", "Alice", "admin")
    b = _create_user("bob", "password123", "Bob", "editor")
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, a["id"], household_id=2, role="owner")
        db.commit()
    return a["id"], b["id"]


@contextmanager
def _as(user_id, library=1):
    with household.household_scope(library), household.user_scope(user_id), get_db() as db:
        yield db


def _item(title, library=1, **columns):
    with household.household_scope(None), get_db() as db:
        item_id = _insert_item(
            db, title=title, isbn=columns.pop("isbn", None), household_id=library, **columns)
        db.commit()
    return item_id


def _add(user_id, item_id, library=1):
    with _as(user_id, library) as db:
        db.execute("BEGIN IMMEDIATE")
        item = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
        return up_next.add(db, item)


def _remove(user_id, item_id, library=1):
    with _as(user_id, library) as db:
        db.execute("BEGIN IMMEDIATE")
        return up_next.remove(db, item_id)


def _move(user_id, item_id, to, library=1, at=""):
    """`at` is the place the reader saw: pass it for `up` and `down`."""
    with _as(user_id, library) as db:
        db.execute("BEGIN IMMEDIATE")
        return up_next.move(db, item_id, to, at)


def _titles(user_id, library=1, limit=None):
    with _as(user_id, library) as db:
        return [row["title"] for row in up_next.listing(db, limit)]


def _rows():
    """Every physical row, every reader and library, in insert order."""
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT user_id, item_id, position FROM user_up_next ORDER BY rowid")]


def _queued(user_id, item_id):
    return any(row[:2] == (user_id, item_id) for row in _rows())


def _write(user_id, item_id, **fields):
    with _as(user_id) as db:
        item_write.update_item_fields(db, item_id, fields)


def _trash(item_id):
    with household.household_scope(1), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        assert item_write.trash_item(db, item_id)


def _restore(item_id):
    with household.household_scope(1), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        assert item_write.restore_item(db, item_id)


@pytest.fixture
def abc(users):
    """Alice's queue holds A, B, C in that order."""
    ids = {title: _item(title) for title in "ABC"}
    for item_id in ids.values():
        assert _add(users[0], item_id) is None
    return users[0], ids


# --- add, remove, move --------------------------------------------------------

class TestOrder:
    def test_an_added_item_goes_to_the_end(self, abc):
        user, _ids = abc
        assert _titles(user) == ["A", "B", "C"]

    def test_a_repeated_add_is_one_row(self, abc):
        user, ids = abc
        before = _rows()
        assert _add(user, ids["A"]) is None
        assert _rows() == before
        assert _titles(user) == ["A", "B", "C"]

    def test_remove(self, abc):
        user, ids = abc
        assert _remove(user, ids["B"]) is True
        assert _titles(user) == ["A", "C"]
        assert _remove(user, ids["B"]) is False
        assert _titles(user) == ["A", "C"]

    @pytest.mark.parametrize("title, to, at, expected", [
        ("C", "up", "3", "ACB"), ("A", "down", "1", "BAC"), ("C", "top", "3", "CAB"),
        ("B", "top", "2", "BAC"),
    ])
    def test_move(self, abc, title, to, at, expected):
        user, ids = abc
        assert _move(user, ids[title], to, at=at) is True
        assert "".join(_titles(user)) == expected

    def test_moves_compose(self, abc):
        user, ids = abc
        _move(user, ids["C"], "top")
        _move(user, ids["B"], "top")
        _move(user, ids["B"], "down", at="1")
        assert "".join(_titles(user)) == "CBA"

    @pytest.mark.parametrize("title, to, at", [("A", "up", "1"), ("A", "top", ""),
                                               ("C", "down", "3")])
    def test_a_move_at_the_end_of_the_list_writes_nothing(self, abc, title, to, at):
        user, ids = abc
        before = _rows()
        with _as(user) as db:
            db.execute("BEGIN IMMEDIATE")
            changes = db.total_changes
            assert up_next.move(db, ids[title], to, at) is True
            assert db.total_changes == changes
        assert _rows() == before

    @pytest.mark.parametrize("to, title", [("up", "B"), ("down", "B")])
    @pytest.mark.parametrize("at", ["", "0", "1", "3", "4", "99", "abc", "02", "\u00b2", "9" * 5000])
    def test_a_direction_that_names_another_place_writes_nothing(self, abc, to, title, at):
        """B is at place 2. Any `at` that is not the string "2" is not its place."""
        user, ids = abc
        before = _rows()
        with _as(user) as db:
            db.execute("BEGIN IMMEDIATE")
            changes = db.total_changes
            assert up_next.move(db, ids[title], to, at) is True
            assert db.total_changes == changes
        assert _rows() == before

    @pytest.mark.parametrize("title, to, at, expected", [
        ("B", "up", "2", "BAC"), ("B", "down", "2", "ACB")])
    def test_a_direction_with_the_right_place_swaps(self, abc, title, to, at, expected):
        user, ids = abc
        _move(user, ids[title], to, at=at)
        assert "".join(_titles(user)) == expected

    @pytest.mark.parametrize("to, at, expected", [("up", "3", "ACB"), ("down", "1", "BAC")])
    def test_the_same_press_sent_twice_moves_once(self, abc, to, at, expected):
        """A reply lost, the same press sent again: the item is one place on."""
        user, ids = abc
        title = "C" if to == "up" else "A"
        assert _move(user, ids[title], to, at=at) is True
        assert _move(user, ids[title], to, at=at) is True
        assert "".join(_titles(user)) == expected

    @pytest.mark.parametrize("at", ["", "1", "99", "abc"])
    def test_top_ignores_the_place(self, abc, at):
        user, ids = abc
        _move(user, ids["C"], "top", at=at)
        assert "".join(_titles(user)) == "CAB"

    def test_an_item_that_is_not_queued_answers_false_whatever_the_place(self, abc):
        user, _ids = abc
        assert _move(user, _item("D"), "up", at="1") is False
        assert _move(user, _item("E"), "down", at="") is False

    def test_an_item_that_is_not_queued_cannot_move(self, abc):
        user, _ids = abc
        before = _rows()
        assert _move(user, _item("D"), "top") is False
        assert _rows() == before

    def test_an_unknown_direction_is_refused(self, abc):
        user, ids = abc
        with pytest.raises(ValueError):
            _move(user, ids["A"], "bottom")

    def test_the_listing_carries_what_a_card_needs(self, users):
        a, _b = users
        item = _item("Wanted", authors="A. Writer", owned=0, wishlisted=True,
                     reading_status="want_to_read", state_user=a)
        _add(a, item)
        with _as(a) as db:
            assert up_next.listing(db) == [{
                "id": item, "title": "Wanted", "authors": "A. Writer", "media_type": "book",
                "cover_path": None, "owned": 0, "wishlisted": 1,
                "reading_status": "want_to_read"}]

    def test_the_listing_limit(self, abc):
        assert _titles(abc[0], limit=2) == ["A", "B"]


class TestRefusals:
    def test_an_item_being_read(self, users):
        a, b = users
        item = _item("Open", reading_status="reading", state_user=a)
        assert _add(a, item) == "reading"
        assert _rows() == []
        assert _add(b, item) is None  # Alice's status is hers alone

    @pytest.mark.parametrize("status", [None, "want_to_read", "paused", "read", "dnf"])
    def test_any_other_status_can_be_queued_and_is_not_changed(self, users, status):
        a, _b = users
        item = _item("Book", reading_status=status, state_user=a)
        assert _add(a, item) is None
        with _as(a) as db:
            assert [r["reading_status"] for r in up_next.listing(db)] == [status]

    def test_a_type_that_carries_no_status(self, users):
        item = _item("Album", media_type="cd")
        assert _add(users[0], item) == "type"
        assert _rows() == []

    def test_control(self, users):
        a, _b = users
        plain = _item("Plain")
        reading = _item("Open", reading_status="reading", state_user=a)
        album = _item("Album", media_type="cd")
        retyped = _item("Retyped")
        _add(a, plain)
        _add(a, retyped)
        with household.household_scope(1), get_db() as db:
            db.execute("UPDATE items SET media_type = 'cd' WHERE id = ?", (retyped,))
            db.commit()
        other = _item("Other")
        with _as(a) as db:
            def control(item_id):
                item = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
                got = up_next.control(db, item)
                return got["queued"], got["offered"]
            assert control(plain) == (True, True)
            assert control(other) == (False, True)
            assert control(reading) == (False, False)
            assert control(album) == (False, False)
            assert control(retyped) == (True, True)  # it can still be removed

    def test_a_deleted_reader_writes_nothing(self, abc):
        user, ids = abc
        with _as(user) as db:
            item = db.execute("SELECT * FROM items_live WHERE id = ?", (ids["A"],)).fetchone()
            with household.household_scope(None), get_db() as other:
                other.execute("DELETE FROM users WHERE id = ?", (user,))
                other.commit()
            for call in (lambda: up_next.add(db, item), lambda: up_next.remove(db, ids["A"]),
                         lambda: up_next.move(db, ids["B"], "top")):
                with pytest.raises(live_user.UserGone):
                    call()
        assert _rows() == []  # the account's rows cascaded


class TestCap:
    @pytest.fixture
    def full(self, users):
        a, _b = users
        ids = [_item(f"Q{n:02d}") for n in range(20)]
        for item_id in ids:
            assert _add(a, item_id) is None
        return a, ids

    def test_the_21st_add_is_refused(self, full):
        user, _ids = full
        assert _add(user, _item("Late")) == "full"
        assert len(_titles(user)) == 20

    def test_a_repeated_add_on_a_full_list_is_not_refused(self, full):
        user, ids = full
        assert _add(user, ids[0]) is None
        assert len(_rows()) == 20

    def test_a_removal_frees_a_place(self, full):
        user, ids = full
        late = _item("Late")
        _remove(user, ids[3])
        assert _add(user, late) is None
        assert _titles(user)[-1] == "Late"

    def test_a_trashed_row_does_not_count(self, full):
        user, ids = full
        _trash(ids[3])
        assert _add(user, _item("Late")) is None
        _restore(ids[3])  # a restored item may take the list over the cap
        assert len(_titles(user)) == 21
        assert _add(user, _item("Later")) == "full"

    def test_another_librarys_rows_do_not_count(self, full):
        user, _ids = full
        assert _add(user, _item("Elsewhere", library=2), library=2) is None
        assert _titles(user, library=2) == ["Elsewhere"]

    def test_another_members_rows_do_not_count(self, full, users):
        assert _add(users[1], _item("Bobs")) is None


# --- hidden rows keep their place ----------------------------------------------

class TestHiddenRows:
    """The ids are chosen so that a position given twice would let the
    `item_id` tiebreak put the trashed item on the wrong side."""

    def test_a_restored_item_returns_before_one_added_meanwhile(self, users):
        a, _b = users
        late, first, trashed = _item("Late"), _item("First"), _item("Trashed")
        _add(a, first)
        _add(a, trashed)
        _trash(trashed)
        _add(a, late)
        assert _titles(a) == ["First", "Late"]
        _restore(trashed)
        assert _titles(a) == ["First", "Trashed", "Late"]

    def test_a_move_to_the_top_goes_above_a_hidden_row(self, users):
        a, _b = users
        # The trashed item has the lower id here: at an equal position the
        # tiebreak would sort it above the moved one.
        trashed, second, third = _item("Trashed"), _item("Second"), _item("Third")
        for item_id in (trashed, second, third):
            _add(a, item_id)
        _trash(trashed)
        _move(a, third, "top")
        assert _titles(a) == ["Third", "Second"]
        _restore(trashed)
        assert _titles(a) == ["Third", "Trashed", "Second"]

    def test_a_move_past_a_hidden_row_swaps_with_the_visible_neighbour(self, abc):
        user, ids = abc
        _trash(ids["B"])
        _move(user, ids["C"], "up", at="2")
        assert _titles(user) == ["C", "A"]
        _restore(ids["B"])
        assert _titles(user) == ["C", "B", "A"]

    def test_positions_are_unique_per_user_across_libraries(self, users):
        a, _b = users
        here, there, again = _item("Here"), _item("There", library=2), _item("Again")
        _add(a, here)
        _add(a, there, library=2)
        _add(a, again)
        _move(a, again, "top")
        positions = [row[2] for row in _rows()]
        assert len(positions) == 3 and len(set(positions)) == 3, positions


class TestIsolation:
    def test_no_writer_touches_another_queue(self, users):
        """Bob queues the same items; Alice also has a queue in library 2."""
        a, b = users
        x, y, z = _item("X"), _item("Y"), _item("Z")
        there = [_item("T1", library=2), _item("T2", library=2)]
        for item_id in (x, y, z):
            _add(b, item_id)
        for item_id in there:
            _add(a, item_id, library=2)
        others = _rows()
        assert len(others) == 5

        for item_id in (x, y, z):
            _add(a, item_id)
        _move(a, z, "top")
        _move(a, x, "down", at="2")
        _move(a, y, "up", at="2")
        _remove(a, y)
        _write(a, x, reading_status="reading")
        assert _titles(a) == ["Z"]
        assert [r for r in _rows() if r[0] == b or r[1] in there] == others

    def test_another_librarys_item_is_out_of_reach(self, users):
        a, _b = users
        there = _item("There", library=2)
        _add(a, there, library=2)
        before = _rows()
        assert _move(a, there, "top") is False
        assert _remove(a, there) is False
        assert _rows() == before


# --- the status hook ----------------------------------------------------------

STARTED = ["reading", "read", "dnf"]


class TestStatusHook:
    """Through the real writers, for a reader who is not alone: Bob queues
    the same item, and his row must outlive every write of Alice's."""

    @pytest.fixture
    def alice(self, users, client):
        a, _b = users
        return signed_in(client, {"id": a, "username": "alice", "role": "admin",
                                  "display_name": "Alice"})

    @pytest.fixture
    def both(self, users):
        """Seed an item both readers have queued."""
        def make(title="Dune", **columns):
            item = _item(title, state_user=users[0], **columns)
            for user in users:
                assert _add(user, item) is None
            return item
        return make

    def _only_bob(self, users, item):
        return (_queued(users[0], item), _queued(users[1], item)) == (False, True)

    def _neither_dropped(self, users, item):
        return _queued(users[0], item) and _queued(users[1], item)

    @pytest.mark.parametrize("status", STARTED)
    def test_the_toggle(self, users, alice, both, status):
        item = both()
        assert alice.post(f"/api/items/{item}/reading-status",
                          data={"status": status}).status_code == 200
        assert self._only_bob(users, item)

    @pytest.mark.parametrize("status", STARTED)
    def test_bulk_update(self, users, alice, both, status):
        one, two = both("One"), both("Two")
        resp = alice.post("/api/items/bulk-update", json={
            "item_ids": [one, two], "updates": {"reading_status": status}})
        assert resp.json()["ok"] is True
        assert self._only_bob(users, one) and self._only_bob(users, two)

    @pytest.mark.parametrize("word, status", [
        ("currently-reading", "reading"), ("read", "read"), ("did-not-finish", "dnf")])
    def test_a_csv_import(self, users, alice, both, word, status):
        item = both(isbn=ISBN)
        _import(alice, _csv(_SG, {"Title": "Dune", "Authors": "Frank Herbert",
                                  "ISBN/UID": ISBN, "Format": "paperback",
                                  "Read Status": word}),
                mode="update")
        with _as(users[0]) as db:
            assert db.execute("SELECT reading_status FROM items_live WHERE id = ?",
                              (item,)).fetchone()[0] == status
        assert self._only_bob(users, item)

    @pytest.mark.parametrize("status", STARTED)
    def test_the_hardcover_sync(self, users, client, both, monkeypatch, status):
        item = both(hardcover_book_id=7, reading_status="want_to_read")
        assert _pull(monkeypatch, status, users[0])["total"] == 1
        assert self._only_bob(users, item)

    def test_a_hardcover_import(self, users, client, both):
        item = both(isbn=ISBN, hardcover_book_id=4)
        book = {"title": "Dune", "isbn": ISBN, "hardcover_book_id": 4, "reading_status": "read"}
        with household.household_scope(1), household.user_scope(users[0]):
            _hc_import({"id": users[0]}, book, True)
        assert self._only_bob(users, item)

    @pytest.mark.parametrize("old, new", [
        (None, "want_to_read"), (None, "paused"), ("read", "want_to_read"),
        ("want_to_read", None), ("read", None)])
    def test_a_status_that_starts_nothing_leaves_it_queued(self, users, both, old, new):
        item = both(reading_status=old)
        _write(users[0], item, reading_status=new)
        assert self._neither_dropped(users, item)

    def test_a_rating_leaves_it_queued(self, users, both):
        item = both(reading_status="read")
        _write(users[0], item, rating=8)
        assert self._neither_dropped(users, item)

    def test_a_queued_reread_survives_the_edit_form(self, users, alice, both):
        """The form posts the unchanged status beside the corrected dates."""
        item = both(reading_status="read", date_started="2024-01-01",
                    date_finished="2024-01-09")
        fields, _html = _rendered_form(alice, item)
        assert fields["reading_status"] == "read"
        fields.update(date_started="2024-01-02", date_finished="2024-02-03")
        resp = alice.post(f"/api/items/{item}", data=fields, follow_redirects=False)
        assert resp.status_code == 303
        with _as(users[0]) as db:
            row = up_next.listing(db)[0]
            assert (row["id"], row["reading_status"]) == (item, "read")
            assert db.execute("SELECT date_finished FROM items_live WHERE id = ?",
                              (item,)).fetchone()[0] == "2024-02-03"
        assert self._neither_dropped(users, item)

    @pytest.mark.parametrize("status", ["read", "dnf"])
    def test_the_same_status_again_leaves_it_queued(self, users, both, status):
        item = both(reading_status=status)
        _write(users[0], item, reading_status=status)
        assert self._neither_dropped(users, item)

    def test_a_bulk_write_drops_only_the_items_that_changed(self, users, both):
        reread, fresh = both("Re-read", reading_status="read"), both("Fresh")
        with _as(users[0]) as db:
            item_write.update_items_fields(db, [reread, fresh], {"reading_status": "read"})
        assert self._neither_dropped(users, reread)
        assert self._only_bob(users, fresh)

    def test_a_trashed_items_hidden_row_goes_too(self, users, both):
        """The funnel writes trashed items; the view hides their rows."""
        item = both()
        _trash(item)
        _write(users[0], item, reading_status="read")
        assert self._only_bob(users, item)


# --- the merge ------------------------------------------------------------------

class TestMerge:
    @pytest.fixture
    def two(self, users):
        """Two records of one book, and a third item queued between them."""
        return _item("Keep"), _item("Other"), _item("Between")

    def _merge(self, keep, other, as_user):
        """What the merge route does to the merged-away row."""
        with household.household_scope(1), household.user_scope(as_user), get_db() as db:
            item_merge.reparent_children(db, keep, other)
            assert db.execute("SELECT COUNT(*) FROM user_up_next WHERE item_id = ?",
                              (other,)).fetchone()[0] == 0  # not left to the cascade
            db.execute("DELETE FROM items WHERE id = ?", (other,))
            db.commit()

    def test_a_reader_with_both_keeps_the_earlier_place(self, users, two):
        a, b = users
        keep, other, between = two
        for item_id in (other, between, keep):  # Alice: the duplicate is first
            _add(a, item_id)
        for item_id in (keep, between, other):  # Bob: the kept item is first
            _add(b, item_id)
        self._merge(keep, other, a)
        assert _titles(a) == ["Keep", "Between"]
        assert _titles(b) == ["Keep", "Between"]
        assert len(_rows()) == 4

    def test_a_row_on_the_other_item_moves_with_its_place(self, users, two):
        a, b = users
        keep, other, between = two
        for user in users:
            _add(user, other)
            _add(user, between)
        self._merge(keep, other, a)  # run by Alice; Bob's follows too
        assert _titles(a) == ["Keep", "Between"]
        assert _titles(b) == ["Keep", "Between"]

    def test_a_folded_reading_status_leaves_no_row(self, users, two):
        a, b = users
        keep, other, between = two
        for user in users:
            _add(user, keep)
            _add(user, between)
        _write(a, other, reading_status="reading")
        self._merge(keep, other, b)
        assert _titles(a) == ["Between"]
        assert _titles(b) == ["Keep", "Between"]

    def test_a_folded_read_status_keeps_the_row(self, users, two):
        a, _b = users
        keep, other, _between = two
        _add(a, keep)
        _write(a, other, reading_status="read")
        self._merge(keep, other, a)
        with _as(a) as db:
            assert [(r["id"], r["reading_status"]) for r in up_next.listing(db)] == [
                (keep, "read")]

    def test_a_merge_with_no_user_in_scope_moves_every_readers_row(self, users, two):
        a, b = users
        keep, other, between = two
        _add(a, other)
        _add(a, between)
        _add(b, between)
        _add(b, other)
        self._merge(keep, other, None)
        assert _titles(a) == ["Keep", "Between"]
        assert _titles(b) == ["Between", "Keep"]


# --- the lock -------------------------------------------------------------------

def test_the_writers_hold_the_write_lock(abc):
    """With no `BEGIN IMMEDIATE` from the caller, each writer still takes the
    lock before it reads the order it acts on (G18)."""
    user, ids = abc
    for call in (lambda db: up_next.add(db, {"id": ids["A"]}),
                 lambda db: up_next.remove(db, -1),
                 lambda db: up_next.move(db, ids["A"], "up", "1")):
        with _as(user) as db:
            call(db)
            rival = sqlite3.connect(
                db.execute("PRAGMA database_list").fetchone()["file"], timeout=0)
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                rival.execute("BEGIN IMMEDIATE")
            rival.close()
