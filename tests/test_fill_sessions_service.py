"""The Shelf Fill session service (app/services/fill_sessions.py).

Service-level: every test drives the module on its own scoped connections,
committing seeds first. Routes come later and are pinned in their own files.
"""

import contextlib
import datetime
import inspect

import pytest

from app import household
from app.database import get_db
from app.live_user import UserGone
from app.services import fill_sessions as fs
from app.services import item_copies, item_merge
from app.services.item_write import trash_item
from tests.conftest import _create_user, _insert_item, _insert_location


@contextlib.contextmanager
def _conn(user_id=None, hid=1):
    """A connection scoped to library `hid` and user `user_id`, committed on exit."""
    with household.household_scope(hid), household.user_scope(user_id), get_db() as db:
        yield db
        db.commit()


def _copy(db, item_id, location_id, position=None):
    cid = item_copies.insert_copy(db, {
        "item_id": item_id, "copy_number": 1, "location_id": location_id, "is_primary": 1,
    })
    if position is not None:
        item_copies.update_copy(db, cid, {"position_order": position})
    return cid


def _raw(sql, params=()):
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(sql, params)]


@pytest.fixture
def ed():
    return _create_user("fill-ed", "password123", "Ed Itor", "editor")


@pytest.fixture
def shelf(db):
    loc = _insert_location(db, "Hall Shelf")
    db.commit()
    return loc


def _start(user_id=None, shelf_id=None, name="Evening"):
    with _conn(user_id) as db:
        return fs.create_session(db, name=name, location_id=shelf_id)


def _session(sid, user_id=None):
    with _conn(user_id) as db:
        return fs.get_session(db, sid)


class TestSessions:
    def test_create_reads_back_with_its_starter_and_shelf(self, ed, shelf):
        sid = _start(ed["id"], shelf)
        s = _session(sid)
        assert (s["name"], s["location_id"], s["location_name"]) == ("Evening", shelf, "Hall Shelf")
        assert s["starter_name"] == "Ed Itor"
        assert s["is_open"] and not s["location_deleted"]
        assert (s["media_type"], s["platform"], s["tags"], s["open_decisions"]) == ("auto", "", "", 0)

    def test_a_blank_name_takes_the_shelf_and_the_date(self, shelf):
        sid = _start(shelf_id=shelf, name="  ")
        assert _session(sid)["name"] == f"Hall Shelf · {datetime.date.today().isoformat()}"

    def test_starting_needs_a_shelf_of_this_library(self, shelf):
        for bad in (None, 0, shelf + 999):
            with pytest.raises(fs.ShelfMissing), _conn() as db:
                fs.create_session(db, name="x", location_id=bad)
        assert _raw("SELECT id FROM fill_sessions") == []

    def test_list_puts_open_first_then_newest(self, shelf):
        a = _start(shelf_id=shelf, name="A")
        b = _start(shelf_id=shelf, name="B")
        c = _start(shelf_id=shelf, name="C")
        with _conn() as db:
            assert fs.finish(db, c)
        with _conn() as db:
            assert [s["id"] for s in fs.list_sessions(db)] == [b, a, c]

    def test_rename_finish_reopen(self, shelf):
        sid = _start(shelf_id=shelf)
        with _conn() as db:
            assert fs.rename(db, sid, "  Attic  ")
            with pytest.raises(fs.NameEmpty):
                fs.rename(db, sid, " ")
            assert fs.finish(db, sid)
            assert not fs.finish(db, sid)
        s = _session(sid)
        assert s["name"] == "Attic" and not s["is_open"]
        with _conn() as db:
            assert fs.reopen(db, sid)
            assert not fs.reopen(db, sid)
        assert _session(sid)["is_open"]

    def test_open_session_for_write(self, shelf):
        sid = _start(shelf_id=shelf)
        with _conn() as db:
            assert fs.open_session_for_write(db, sid)["id"] == sid
            fs.finish(db, sid)
            with pytest.raises(fs.SessionClosed):
                fs.open_session_for_write(db, sid)
            assert fs.open_session_for_write(db, sid, allow_finished=True)["id"] == sid
            fs.delete_session(db, sid)
            with pytest.raises(fs.SessionMissing):
                fs.open_session_for_write(db, sid, allow_finished=True)

    def test_a_deleted_shelf_keeps_its_name(self, db, shelf):
        sid = _start(shelf_id=shelf)
        db.execute("DELETE FROM locations WHERE id = ?", (shelf,))
        db.commit()
        s = _session(sid)
        assert s["location_id"] is None and s["location_deleted"]
        assert s["location_name"] == "Hall Shelf"
        assert [x["location_name"] for x in fs.list_sessions(db)] == ["Hall Shelf"]


class TestEntries:
    def test_record_writes_the_entry_and_the_session_resumes_from_it(self, db, ed, shelf):
        other = _insert_location(db, "Den")
        item = _insert_item(db, title="Dune", isbn="9780000000101")
        cid = _copy(db, item, other)
        db.commit()
        sid = _start(ed["id"], shelf)
        with _conn(ed["id"]) as c:
            s = fs.open_session_for_write(c, sid)
            eid = fs.record(c, s, key="k" * 16, barcode="9780000000101", location_id=other,
                            result="added", item_id=item, media_type="book",
                            platform="", tags="sf, signed")
        e = _raw("SELECT result, item_id, copy_id, scanned_by, location_name, tags "
                 "FROM fill_entries WHERE id = ?", (eid,))
        assert e == [("added", item, cid, ed["id"], "Den", "sf, signed")]
        s = _session(sid)
        assert (s["location_id"], s["location_name"], s["media_type"], s["tags"]) == (
            other, "Den", "book", "sf, signed")
        with _conn() as c:
            assert fs.find_by_key(c, sid, "k" * 16)["id"] == eid
            assert fs.find_by_key(c, sid, "other-key-000000") is None

    def test_a_repeated_key_raises_key_taken(self, db, shelf):
        item = _insert_item(db, isbn="9780000000102")
        db.commit()
        sid = _start(shelf_id=shelf)
        with _conn() as c:
            s = fs.open_session_for_write(c, sid)
            fs.record(c, s, key="same-key-0000001", barcode="b", location_id=shelf,
                      result="moved", item_id=item)
            with pytest.raises(fs.KeyTaken):
                fs.record(c, s, key="same-key-0000001", barcode="b", location_id=shelf,
                          result="moved", item_id=item)
            with pytest.raises(fs.KeyTaken):
                fs.defer(c, s, key="same-key-0000001", barcode="b", location_id=shelf)
        assert _raw("SELECT COUNT(*) FROM fill_entries") == [(1,)]

    def test_record_refuses_a_deferred_result(self, db, shelf):
        sid = _start(shelf_id=shelf)
        with pytest.raises(ValueError), _conn() as c:
            fs.record(c, fs.get_session(c, sid), key="k" * 16, barcode="b",
                      location_id=shelf, result="deferred", item_id=1)

    def test_resolve_once_then_already_resolved(self, db, ed, shelf):
        item = _insert_item(db, isbn="9780000000103")
        cid = _copy(db, item, shelf)
        db.commit()
        sid = _start(ed["id"], shelf)
        with _conn(ed["id"]) as c:
            s = fs.get_session(c, sid)
            eid = fs.defer(c, s, key="d" * 16, barcode="0123456789012", location_id=shelf)
        resolver = _create_user("fill-res", "password123", "Res", "editor")
        with _conn(resolver["id"]) as c:
            fs.resolve(c, eid, fs.get_session(c, sid), result="added", item_id=item)
        with _conn(resolver["id"]) as c, pytest.raises(fs.AlreadyResolved):
            fs.resolve(c, eid, fs.get_session(c, sid), result="moved", item_id=item)
        row = _raw("SELECT result, item_id, copy_id, scanned_by, resolved_at IS NOT NULL "
                   "FROM fill_entries WHERE id = ?", (eid,))
        assert row == [("added", item, cid, ed["id"], 1)]

    def test_remove_drops_only_a_deferred_entry(self, db, shelf):
        item = _insert_item(db, isbn="9780000000104")
        db.commit()
        sid = _start(shelf_id=shelf)
        with _conn() as c:
            s = fs.get_session(c, sid)
            d = fs.defer(c, s, key="d" * 16, barcode="b", location_id=shelf)
            f = fs.record(c, s, key="f" * 16, barcode="b", location_id=shelf,
                          result="added", item_id=item)
            assert not fs.remove_entry(c, s, f)
            assert fs.remove_entry(c, s, d)
            assert not fs.remove_entry(c, s, d)
        assert _raw("SELECT id FROM fill_entries") == [(f,)]


class TestPanel:
    def _seed(self, db, shelf):
        a = _insert_item(db, title="Alpha", isbn="9780000000201")
        b = _insert_item(db, title="Beta", isbn="9780000000202")
        ca = _copy(db, a, shelf, position=1)
        cb = _copy(db, b, shelf)
        db.commit()
        sid = _start(shelf_id=shelf)
        with _conn() as c:
            s = fs.get_session(c, sid)
            fs.record(c, s, key="a" * 16, barcode="9780000000201", location_id=shelf,
                      result="added", item_id=a)
            fs.defer(c, s, key="d" * 16, barcode="0000000000017", location_id=shelf)
            fs.record(c, s, key="b" * 16, barcode="9780000000202", location_id=shelf,
                      result="moved", item_id=b)
        return sid, (a, b), (ca, cb)

    def _panel(self, sid, user_id=None, **kw):
        with _conn(user_id) as c:
            return fs.panel(c, fs.get_session(c, sid), **kw)

    def test_counts_and_the_no_position_count_follow_the_copies(self, db, shelf):
        sid, _items, (_ca, cb) = self._seed(db, shelf)
        p = self._panel(sid)
        assert p["counts"] == {"added": 1, "moved": 1, "deferred": 1}
        assert p["no_position"] == 1
        with _conn() as c:
            item_copies.update_copy(c, cb, {"position_order": 2})
        assert self._panel(sid)["no_position"] == 0
        assert _session(sid)["open_decisions"] == 1

    def test_open_decisions_first_then_filed_newest_first(self, db, shelf):
        sid, (a, b), _copies = self._seed(db, shelf)
        rows = self._panel(sid)["rows"]
        assert [(r["result"], r["live_item_id"]) for r in rows] == [
            ("deferred", None), ("moved", b), ("added", a)]
        # A deferred row names no item, so it shows its barcode; a filed row never does.
        assert [r["barcode"] for r in rows] == ["0000000000017", None, None]
        assert rows[1]["title"] == "Beta"

    def test_paging(self, db, shelf):
        sid, (a, _b), _copies = self._seed(db, shelf)
        first = self._panel(sid, limit=2)
        assert len(first["rows"]) == 2 and first["has_more"] and first["next_offset"] == 2
        rest = self._panel(sid, offset=2, limit=2)
        assert [r["live_item_id"] for r in rest["rows"]] == [a]
        assert not rest["has_more"] and rest["next_offset"] is None

    def test_a_trashed_item_is_not_available_with_no_title_or_barcode(self, db, shelf):
        sid, (a, _b), _copies = self._seed(db, shelf)
        trash_item(db, a)
        db.commit()
        row = next(r for r in self._panel(sid)["rows"] if r["result"] == "added")
        assert (row["live_item_id"], row["title"], row["barcode"], row["cover_path"]) == (
            None, None, None, None)
        # The counts read the entries alone.
        assert self._panel(sid)["counts"]["added"] == 1

    def test_a_private_item_shows_to_another_editor_as_in_browse(self, db, shelf, ed):
        sid, (a, _b), _copies = self._seed(db, shelf)
        db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (a,))
        db.commit()
        other = _create_user("fill-ed2", "password123", "Other Editor", "editor")
        viewer = _create_user("fill-view", "password123", "Viewer", "viewer")
        for uid in (ed["id"], other["id"], viewer["id"]):
            with _conn(uid) as c:
                in_browse = c.execute("SELECT 1 FROM items_live WHERE id = ?", (a,)).fetchone()
            row = next(r for r in self._panel(sid, uid)["rows"] if r["result"] == "added")
            assert (row["live_item_id"] == a) == (in_browse is not None)
            assert row["title"] == ("Alpha" if in_browse else None)
        # Both branches ran: every editor sees it, a viewer does not.
        with _conn(other["id"]) as c:
            assert c.execute("SELECT 1 FROM items_live WHERE id = ?", (a,)).fetchone()
        with _conn(viewer["id"]) as c:
            assert c.execute("SELECT 1 FROM items_live WHERE id = ?", (a,)).fetchone() is None
        assert {self._panel(sid, u)["counts"]["added"] for u in (ed["id"], other["id"])} == {1}


def test_delete_keeps_every_item_copy_and_position(db, shelf):
    sid, (a, b), (ca, cb) = TestPanel()._seed(db, shelf)
    before = _raw("SELECT id, item_id, location_id, position_order FROM item_copies ORDER BY id")
    items = _raw("SELECT id, location_id, deleted_at FROM items ORDER BY id")
    with _conn() as c:
        assert fs.delete_session(c, sid) == 1
    with _conn() as c:
        assert fs.delete_session(c, sid) is None
    assert _raw("SELECT COUNT(*) FROM fill_entries") == [(0,)]
    assert _raw("SELECT id, item_id, location_id, position_order FROM item_copies ORDER BY id") == before
    assert _raw("SELECT id, location_id, deleted_at FROM items ORDER BY id") == items


def test_another_librarys_session_is_missing_everywhere(db, shelf):
    item = _insert_item(db, isbn="9780000000301")
    db.commit()
    with household.household_scope(None), get_db() as c:
        c.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        loc2 = c.execute("INSERT INTO locations (name, label, household_id) "
                         "VALUES ('Theirs', 'Theirs', 2)").lastrowid
        c.commit()
    with _conn(hid=2) as c:
        theirs = fs.create_session(c, name="Theirs", location_id=loc2)
        ts = fs.get_session(c, theirs)
        entry = fs.defer(c, ts, key="t" * 16, barcode="b", location_id=loc2)
    snapshot = (_raw("SELECT * FROM fill_sessions"), _raw("SELECT * FROM fill_entries"))
    mine = _start(shelf_id=shelf)
    with _conn() as c:
        assert fs.get_session(c, theirs) is None
        assert [s["id"] for s in fs.list_sessions(c)] == [mine]
        assert not fs.rename(c, theirs, "x")
        assert not fs.finish(c, theirs)
        assert not fs.reopen(c, theirs)
        assert fs.delete_session(c, theirs) is None
        with pytest.raises(fs.SessionMissing):
            fs.open_session_for_write(c, theirs, allow_finished=True)
        assert fs.find_by_key(c, theirs, "t" * 16) is None
        assert fs.get_entry(c, theirs, entry) is None
        with pytest.raises(fs.AlreadyResolved):
            fs.resolve(c, entry, ts, result="added", item_id=item)
        assert not fs.remove_entry(c, ts, entry)
        p = fs.panel(c, ts)
        assert p["rows"] == [] and p["counts"] == {"added": 0, "moved": 0, "deferred": 0}
        with pytest.raises(fs.ShelfMissing):
            fs.create_session(c, name="x", location_id=loc2)
    assert (_raw("SELECT * FROM fill_sessions WHERE id = ?", (theirs,)),
            _raw("SELECT * FROM fill_entries")) == (
        [r for r in snapshot[0] if r[0] == theirs], snapshot[1])


def test_merge_moves_the_entries_to_the_kept_item(db, shelf):
    keep = _insert_item(db, title="Keep", isbn="9780000000401")
    other = _insert_item(db, title="Other", isbn="9780000000402")
    cid = _copy(db, other, shelf)
    db.commit()
    sid = _start(shelf_id=shelf)
    with _conn() as c:
        fs.record(c, fs.get_session(c, sid), key="m" * 16, barcode="x", location_id=shelf,
                  result="added", item_id=other)
    with _conn() as c:
        item_merge.reparent_children(c, keep, other)
        c.execute("DELETE FROM items WHERE id = ?", (other,))
    assert _raw("SELECT item_id, copy_id FROM fill_entries") == [(keep, cid)]


def test_a_ghost_user_writes_nothing(db, shelf, ed):
    item = _insert_item(db, isbn="9780000000501")
    db.commit()
    sid = _start(ed["id"], shelf)
    before = (_raw("SELECT * FROM fill_sessions"), _raw("SELECT * FROM fill_entries"))
    with household.household_scope(1), household.user_scope(ed["id"]), get_db() as c:
        s = fs.get_session(c, sid)
        c.execute("DELETE FROM users WHERE id = ?", (ed["id"],))
        c.commit()
        with pytest.raises(UserGone):
            fs.create_session(c, name="x", location_id=shelf)
        c.rollback()
        with pytest.raises(UserGone):
            fs.record(c, s, key="g" * 16, barcode="b", location_id=shelf,
                      result="added", item_id=item)
        c.rollback()
        with pytest.raises(UserGone):
            fs.defer(c, s, key="h" * 16, barcode="b", location_id=shelf)
        c.rollback()
    after_sessions = _raw("SELECT * FROM fill_sessions")
    assert len(after_sessions) == 1 and _raw("SELECT * FROM fill_entries") == before[1]


def test_nothing_in_the_module_logs():
    # G3: every write here runs inside the caller's write transaction.
    assert "logging" not in inspect.getsource(fs) and "logger" not in inspect.getsource(fs)
