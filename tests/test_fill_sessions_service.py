"""The Shelf Fill session service (app/services/fill_sessions.py).

Service-level: every test drives the module on its own scoped connections,
committing seeds first. Routes come later and are pinned in their own files.
"""

import asyncio
import contextlib
import contextvars
import datetime
import inspect
import sqlite3
from types import SimpleNamespace

import pytest

from app import household
from app.database import get_db
from app.live_user import UserGone
from app.routers import items, items_common, items_music_scan
from app.services import fill_sessions as fs
from app.services import item_copies, item_merge, lists
from app.services.item_write import insert_item, promote_wishlisted, trash_item, was_restored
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


KEY = "claim-key-0000001"
ISBN = "9780000000118"


def _fill(sid, key=KEY):
    return {"session_id": sid, "key": key}


def _entries():
    return _raw("SELECT id, result, item_id, copy_id, request_key, barcode, location_id, "
                "media_type, platform, tags, scanned_by FROM fill_entries ORDER BY id")


def _defer(sid, shelf_id, user_id=None, key="aside-key-0000001"):
    with _conn(user_id) as c:
        return fs.defer(c, fs.get_session(c, sid), key=key, barcode="aside", location_id=shelf_id)


def _file(shelf_id, isbn=ISBN, title="Dune"):
    """One filing in a transaction of its own, as the add routes make it."""
    with _conn() as c:
        return insert_item(c, title=title, isbn=isbn, location_id=shelf_id)


class TestClaim:
    """`claiming`: the filing records its decision in its own transaction."""

    def test_a_new_row_records_one_added_entry(self, shelf):
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf,
                         defaults={"media_type": "book", "tags": "sf"}) as claim:
            assert claim.entry is None
            item = _file(shelf)
        (entry,) = _entries()
        copy = _raw("SELECT id FROM item_copies WHERE item_id = ?", (item,))[0][0]
        # The platform the request did not carry keeps the session's value.
        assert entry == (claim.entry, "added", item, copy, KEY, "123", shelf, "book", "", "sf", None)
        assert _session(sid)["tags"] == "sf"

    def test_a_restored_twin_records_one_and_moves_to_the_shelf(self, db, shelf):
        den = _insert_location(db, "Den")
        db.commit()
        item = _file(den)
        with _conn() as c:
            trash_item(c, item)
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf):
            again = _file(shelf)
        assert again == item and was_restored(again)
        ((copy, where),) = _raw("SELECT id, location_id FROM item_copies WHERE item_id = ?", (item,))
        assert where == shelf
        assert [(e[1], e[2], e[3]) for e in _entries()] == [("added", item, copy)]

    @pytest.mark.parametrize("on_the_shelf", [True, False])
    def test_a_promoted_item_with_no_copy_records_one_with_a_copy(self, db, shelf, on_the_shelf):
        item = _insert_item(db, isbn=ISBN, owned=0, wishlisted=True,
                            location_id=shelf if on_the_shelf else None)
        db.commit()
        assert _raw("SELECT id FROM item_copies") == []
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf), _conn() as c:
            assert promote_wishlisted(c, item, location_id=None)
        ((copy, where),) = _raw("SELECT id, location_id FROM item_copies WHERE item_id = ?", (item,))
        assert where == shelf
        assert [(e[1], e[2], e[3]) for e in _entries()] == [("added", item, copy)]

    @pytest.mark.parametrize("trashed", [False, True])
    def test_the_sessions_shelf_beats_the_one_chosen_with_the_add(self, db, shelf, trashed):
        chosen = _insert_location(db, "Chosen Shelf")
        item = _insert_item(db, isbn=ISBN, owned=0, wishlisted=True)
        if trashed:
            trash_item(db, item)
        db.commit()
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf), _conn() as c:
            if trashed:
                assert was_restored(insert_item(c, title="Again", isbn=ISBN, location_id=chosen))
            else:
                assert promote_wishlisted(c, item, location_id=chosen)
        ((copy, where),) = _raw("SELECT id, location_id FROM item_copies WHERE item_id = ?", (item,))
        assert where == shelf
        assert [(e[1], e[2], e[3]) for e in _entries()] == [("added", item, copy)]

    def test_the_copy_on_the_sessions_shelf_leads_and_the_first_stays(self, db, shelf):
        noted = _insert_location(db, "Noted Shelf")
        item = _insert_item(db, isbn=ISBN, owned=0, wishlisted=True, location_id=noted)
        db.executemany("INSERT INTO item_copies (item_id, copy_number, is_primary, location_id) "
                       "VALUES (?, ?, ?, ?)", [(item, 1, 1, noted), (item, 2, 0, shelf)])
        db.commit()
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf), _conn() as c:
            assert promote_wishlisted(c, item, location_id=None)
        first, second = _raw("SELECT id, is_primary, location_id FROM item_copies ORDER BY copy_number")
        assert (first[1:], second[1:]) == ((0, noted), (1, shelf))
        assert [(e[1], e[2], e[3]) for e in _entries()] == [("added", item, second[0])]

    def test_an_owned_item_is_no_promotion_and_records_nothing(self, db, shelf):
        item = _insert_item(db, isbn=ISBN)
        db.commit()
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf) as claim, _conn() as c:
            assert not promote_wishlisted(c, item, location_id=None)
        assert _entries() == [] and claim.entry is None

    def test_a_put_aside_entry_is_resolved_and_keeps_its_scanner_and_key(self, ed, shelf):
        sid = _start(ed["id"], shelf)
        aside = _defer(sid, shelf, ed["id"])
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf, entry_id=aside) as claim:
            item = _file(shelf)
        (entry,) = _entries()
        assert claim.entry == aside
        assert entry[:3] == (aside, "added", item) and entry[3] is not None
        assert (entry[4], entry[5], entry[10]) == ("aside-key-0000001", "aside", ed["id"])

    def test_a_taken_key_leaves_no_item(self, shelf):
        sid = _start(shelf_id=shelf)
        _defer(sid, shelf, key=KEY)
        with pytest.raises(fs.KeyTaken), fs.claiming(
                _fill(sid), barcode="123", location_id=shelf) as claim:
            _file(shelf)
        assert _raw("SELECT id FROM items") == [] and claim.entry is None
        assert [e[1] for e in _entries()] == ["deferred"]

    @pytest.mark.parametrize("rival", ["decided", "removed"])
    def test_a_decided_or_removed_entry_leaves_no_item_and_no_promotion(self, db, shelf, rival):
        other = _insert_item(db, isbn="9780000000125")
        wished = _insert_item(db, isbn="9780000000132", owned=0, wishlisted=True)
        db.commit()
        sid = _start(shelf_id=shelf)
        aside = _defer(sid, shelf)
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf, entry_id=aside):
            with _conn() as c:
                session = fs.get_session(c, sid)
                if rival == "decided":
                    fs.resolve(c, aside, session, result="added", item_id=other)
                else:
                    assert fs.remove_entry(c, session, aside)
            before = _entries()
            with pytest.raises(fs.AlreadyResolved):
                _file(shelf)
            with pytest.raises(fs.AlreadyResolved), _conn() as c:
                promote_wishlisted(c, wished, location_id=None)
        assert _raw("SELECT id FROM items ORDER BY id") == [(other,), (wished,)]
        assert _raw("SELECT owned FROM items WHERE id = ?", (wished,)) == [(0,)]
        with _conn() as c:
            assert lists.is_member(c, lists.WISHLIST, wished)
        assert _entries() == before

    def test_a_finished_session_records_and_a_deleted_one_only_files(self, shelf):
        done, gone = _start(shelf_id=shelf), _start(shelf_id=shelf)
        with fs.claiming(_fill(done), barcode="123", location_id=shelf):
            with _conn() as c:
                fs.finish(c, done)
            first = _file(shelf)
        with fs.claiming(_fill(gone), barcode="123", location_id=shelf) as claim:
            with _conn() as c:
                fs.delete_session(c, gone)
            _file(shelf, isbn="9780000000125")
            fs.check_claim()
        assert claim.entry is None
        assert [(e[1], e[2]) for e in _entries()] == [("added", first)]
        assert _raw("SELECT COUNT(*) FROM items") == [(2,)]

    def test_only_the_first_filing_in_the_block_claims(self, shelf):
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf), _conn() as c:
            first = insert_item(c, title="One", isbn=ISBN, location_id=shelf)
            insert_item(c, title="Two", isbn="9780000000125", location_id=shelf)
        _file(shelf, isbn="9780000000132")
        assert [e[2] for e in _entries()] == [first]

    def test_a_copied_context_cannot_claim_after_the_block(self, shelf):
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf):
            unused = contextvars.copy_context()
        unused.run(_file, shelf)
        unused.run(fs.rearm_claim)
        unused.run(_file, shelf, "9780000000125")
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf) as claim:
            _file(shelf, isbn="9780000000132")
            spent = contextvars.copy_context()
        spent.run(fs.rearm_claim)
        spent.run(_file, shelf, "9780000000149")
        assert [e[0] for e in _entries()] == [claim.entry]

    @pytest.mark.parametrize("rearm", [True, False])
    def test_a_rolled_back_claim_is_spent_until_it_is_rearmed(self, shelf, rearm):
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf) as claim:
            fs.stage_legacy_mapping("0" * 17, ISBN)
            with pytest.raises(sqlite3.IntegrityError, match="a later write"), _conn() as c:
                insert_item(c, title="One", isbn=ISBN, location_id=shelf)
                raise sqlite3.IntegrityError("a later write in the same block")
            assert _entries() == []
            if rearm:
                fs.rearm_claim()
                assert claim.entry is None
            item = _file(shelf)
        assert [e[2] for e in _entries()] == ([item] if rearm else [])
        assert len(_raw("SELECT * FROM legacy_book_mappings")) == int(rearm)

    def test_no_session_changes_nothing(self, shelf):
        _start(shelf_id=shelf)
        with fs.claiming(None, barcode="123", location_id=shelf) as claim:
            _file(shelf)
            fs.check_claim()
            fs.rearm_claim()
            assert not fs.stage_legacy_mapping("0" * 17, ISBN)
        assert _entries() == [] and claim.entry is None

    def test_complete_claim_names_the_copy_of_that_entry_only(self, db, shelf):
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf) as claim:
            item = _file(shelf)
        with _conn() as c:
            second = item_copies.add_copy(c, item, {"location_id": shelf})
            session = fs.get_session(c, sid)
            assert not fs.complete_claim(c, session, claim.entry, item_id=item + 1, copy_id=second)
            assert not fs.complete_claim(c, {"id": sid + 1}, claim.entry, item_id=item, copy_id=second)
            assert fs.complete_claim(c, session, claim.entry, item_id=item, copy_id=second)
        assert _entries()[0][3] == second


# The Hound at the Hospital barcode and one of its two candidate ISBNs
# (tests/test_legacy_book_scan.py).
LEGACY = "07807300399044891"
LEGACY_ISBN = "9780439448918"


class TestStagedLegacyMapping:
    """A learned barcode is saved with the decision, or not at all."""

    def _learn(self):
        items._save_confirmed_legacy_mapping(LEGACY, LEGACY_ISBN)

    def _saved(self):
        return [r[0] for r in _raw("SELECT isbn13 FROM legacy_book_mappings")]

    def _card(self, db_item):
        """Build the duplicate card without a template engine."""
        request = SimpleNamespace(state=SimpleNamespace(user=None))
        templates = SimpleNamespace(TemplateResponse=lambda req, name, context: context)
        with household.household_scope(1), household.user_scope(None):
            return items_common._duplicate_card(
                request, templates, "123", "book", {"id": db_item, "title": "Dune"}, False, "add")

    def test_without_a_claim_it_is_saved_at_once(self, shelf):
        with household.household_scope(1), household.user_scope(None):
            self._learn()
        assert self._saved() == [LEGACY_ISBN]

    def test_an_accepted_filing_saves_it(self, shelf):
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode=LEGACY, location_id=shelf):
            self._learn()
            assert self._saved() == []
            _file(shelf)
        assert self._saved() == [LEGACY_ISBN]

    def test_a_filing_whose_session_was_deleted_saves_it(self, shelf):
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode=LEGACY, location_id=shelf):
            self._learn()
            with _conn() as c:
                fs.delete_session(c, sid)
            _file(shelf)
        assert self._saved() == [LEGACY_ISBN]

    def test_a_refused_filing_does_not(self, shelf):
        sid = _start(shelf_id=shelf)
        _defer(sid, shelf, key=KEY)
        with fs.claiming(_fill(sid), barcode=LEGACY, location_id=shelf):
            self._learn()
            with pytest.raises(fs.KeyTaken):
                _file(shelf)
        assert self._saved() == []

    def test_an_accepted_duplicate_saves_it_and_logs_once(self, db, shelf):
        item = _insert_item(db, isbn=ISBN)
        db.commit()
        sid = _start(shelf_id=shelf)
        with fs.claiming(_fill(sid), barcode=LEGACY, location_id=shelf) as claim:
            self._learn()
            assert self._card(item)["status"] == "duplicate"
        assert self._saved() == [LEGACY_ISBN]
        assert claim.entry is None and _entries() == []
        assert _raw("SELECT result FROM scan_log") == [("duplicate",)]

    @pytest.mark.parametrize("refusal", ["key", "entry"])
    def test_a_refused_duplicate_saves_and_logs_nothing(self, db, shelf, refusal):
        item = _insert_item(db, isbn=ISBN)
        db.commit()
        sid = _start(shelf_id=shelf)
        aside = _defer(sid, shelf, key=KEY)
        entry_id = None
        if refusal == "entry":
            entry_id = aside
            with _conn() as c:
                fs.resolve(c, aside, fs.get_session(c, sid), result="added", item_id=item)
        key = KEY if refusal == "key" else "another-key-00001"
        with fs.claiming(_fill(sid, key), barcode=LEGACY, location_id=shelf, entry_id=entry_id):
            self._learn()
            with pytest.raises(fs.KeyTaken if refusal == "key" else fs.AlreadyResolved):
                self._card(item)
        assert self._saved() == [] and _raw("SELECT id FROM scan_log") == []

    def test_the_card_of_our_own_promotion_is_not_refused(self, db, shelf):
        item = _insert_item(db, isbn=ISBN, owned=0, wishlisted=True)
        db.commit()
        sid = _start(shelf_id=shelf)
        aside = _defer(sid, shelf)
        with fs.claiming(_fill(sid), barcode="123", location_id=shelf, entry_id=aside):
            with _conn() as c:
                assert promote_wishlisted(c, item, location_id=None)
            self._card(item)
        assert len(_raw("SELECT id FROM scan_log")) == 1


def test_a_lost_music_release_race_still_claims_the_retry(db, shelf):
    """`file_scan` files again after its first transaction rolled back: the
    claim that transaction spent is rearmed."""
    item = _insert_item(db, title="Disc", isbn=None, media_type="cd", upc="724384960650",
                        owned=0, wishlisted=True)
    db.commit()
    sid = _start(shelf_id=shelf)

    def lost_race(conn, release, **kwargs):
        insert_item(conn, title="Disc", media_type="cd", location_id=shelf)
        raise sqlite3.IntegrityError("UNIQUE constraint failed: music_releases")

    guards = iter([(None, True), ({"id": item, "title": "Disc"}, True)])
    request = SimpleNamespace(state=SimpleNamespace(user=None))
    templates = SimpleNamespace(TemplateResponse=lambda req, name, context: context)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(items_music_scan, "_guard", lambda *a: next(guards))
        mp.setattr(items_music_scan.music, "insert_release_item", lost_race)
        with household.household_scope(1), household.user_scope(None), fs.claiming(
                _fill(sid), barcode="724384960650", location_id=shelf) as claim:
            card = asyncio.run(items_music_scan.file_scan(
                request, templates, release={"title": "Disc"}, title=None, media_type="cd",
                upc_norm="724384960650", location_id=shelf, mode="add"))
    assert card["status"] == "promoted"
    assert [(e[0], e[2]) for e in _entries()] == [(claim.entry, item)]
    assert _raw("SELECT id FROM items") == [(item,)]
