"""Look up again resolves a put-aside scan in its place (plan cataloging-sessions T5).

A scan, music pick or film pick that carries `fill_entry` files the item after
the entry's anchor (decision 2) and turns the entry into its result, in the
transaction that places it (G118). An entry no longer deferred files nothing:
the preflight answers **Already decided**, and the placement block re-checks
under its write lock (G18), so the second of two racing resolves rolls back.
"""

import contextlib
import sqlite3
from unittest.mock import AsyncMock, patch

import pytest

from app import household
from app.database import get_db
from app.routers import shelf_fill
from app.services import fill_sessions as fs
from app.services import locations as location_svc
from app.services import musicbrainz, provider_result
from tests.conftest import _insert_item
from tests.test_scan_music import CODE, MBID, _release

SCAN = "/api/shelf-fill/scan"
NEW_ISBN = "9780306406157"
A_ISBN = "9780441013593"
C_ISBN = "9780000000026"
X_ISBN = "9780000000033"
END_NOTE = "Placed at the end of the shelf"


@contextlib.contextmanager
def _conn(user_id=None):
    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()


def _raw(sql, params=()):
    with household.household_scope(None), get_db() as db:
        return [dict(r) for r in db.execute(sql, params)]


@pytest.fixture
def shelf(db):
    room = location_svc.create_location(db, "Room")
    sid = location_svc.create_location(db, "Shelf 9", parent_id=room)
    db.commit()
    return sid


@pytest.fixture
def other_shelf(db):
    sid = location_svc.create_location(db, "Elsewhere")
    db.commit()
    return sid


@pytest.fixture
def session(editor_user, shelf):
    with _conn(editor_user["id"]) as db:
        return fs.create_session(db, name="Evening", location_id=shelf)


@pytest.fixture
def books(db):
    """Owned items, on no shelf, by title."""
    made = {t: _insert_item(db, title=t, isbn=i)
            for t, i in (("A", A_ISBN), ("C", C_ISBN), ("X", X_ISBN))}
    db.commit()
    return made


def _key(n):
    return f"key-{n:016d}"


def _headers(sid, n):
    return {"X-Shelf-Fill-Session": str(sid), "X-Shelf-Fill-Key": _key(n)}


def _scan(client, sid, n, code, shelf, **form):
    data = {"isbn": code, "location_id": shelf, "media_type": "book", **form}
    return client.post(SCAN, data=data, headers=_headers(sid, n))


def _defer(user_id, sid, code, shelf, n=99, media_type="book"):
    with _conn(user_id) as db:
        return fs.defer(db, fs.get_session(db, sid), key=_key(n), barcode=code,
                        location_id=shelf, media_type=media_type, tags="kept")


def _look_up_again(client, sid, n, entry_id, code, shelf, **form):
    """What the panel's Look up again form posts (fill_session_panel.html)."""
    return _scan(client, sid, n, code, shelf, fill_entry=str(entry_id), **form)


def _entry(entry_id):
    return _raw("SELECT * FROM fill_entries WHERE id = ?", (entry_id,))[0]


def _position(item_id):
    row = _raw("SELECT location_id, position_order FROM item_copies "
               "WHERE item_id = ? AND is_primary = 1", (item_id,))
    return (row[0]["location_id"], row[0]["position_order"]) if row else None


def _order(shelf):
    return [r["title"] for r in _raw(
        "SELECT i.title FROM item_copies c JOIN items i ON i.id = c.item_id "
        "WHERE c.location_id = ? AND c.position_order IS NOT NULL "
        "ORDER BY c.position_order", (shelf,))]


async def _found(isbn, hc_token, client, *, google_api_key=None):
    md = {"title": "Filed Book", "authors": "A. Author"}
    return md, "openlibrary", {}, provider_result.found("openlibrary", md)


@contextlib.contextmanager
def _lookup(side_effect=_found):
    with patch("app.routers.items_common._lookup_metadata",
               new=AsyncMock(side_effect=side_effect)), \
            patch("app.routers.items.cover_queue.enqueue"):
        yield


class TestResolvePlacesInOrder:
    def test_a_known_barcode_goes_between_its_neighbours(
            self, editor_client, editor_user, shelf, session, books):
        _scan(editor_client, session, 1, A_ISBN, shelf)
        entry = _defer(editor_user["id"], session, X_ISBN, shelf)
        _scan(editor_client, session, 2, C_ISBN, shelf)
        assert _order(shelf) == ["A", "C"]

        resp = _look_up_again(editor_client, session, 3, entry, X_ISBN, shelf)
        assert 'data-scan-status="moved"' in resp.text
        assert END_NOTE not in resp.text
        assert _order(shelf) == ["A", "X", "C"]
        e = _entry(entry)
        assert (e["result"], e["item_id"], e["request_key"]) == ("moved", books["X"], _key(99))
        assert e["resolved_at"] is not None
        assert e["copy_id"] == _raw("SELECT id FROM item_copies WHERE item_id = ?",
                                    (books["X"],))[0]["id"]
        assert len(_raw("SELECT id FROM fill_entries")) == 3
        assert "0 to decide" in resp.text

    def test_with_no_anchor_it_goes_to_the_end_and_the_card_says_so(
            self, editor_client, editor_user, shelf, session, books):
        entry = _defer(editor_user["id"], session, X_ISBN, shelf)
        _scan(editor_client, session, 1, A_ISBN, shelf)

        resp = _look_up_again(editor_client, session, 2, entry, X_ISBN, shelf)
        assert END_NOTE in resp.text
        assert _order(shelf) == ["A", "X"]
        assert _entry(entry)["result"] == "moved"

    def test_another_shelf_on_the_form_takes_no_anchor(
            self, editor_client, editor_user, shelf, other_shelf, session, books):
        # T3: the anchor is on the entry's own shelf, so it means nothing here.
        _scan(editor_client, session, 1, A_ISBN, other_shelf)
        _scan(editor_client, session, 2, C_ISBN, other_shelf)
        entry = _defer(editor_user["id"], session, X_ISBN, shelf)
        with _conn(editor_user["id"]) as db:  # an anchor on the entry's own shelf
            shelf_fill._place_item(db, books["A"], shelf)
            fs.record(db, fs.get_session(db, session), key=_key(7), barcode="",
                      location_id=shelf, result="moved", item_id=books["A"])
        later = _defer(editor_user["id"], session, X_ISBN, shelf, n=98)

        resp = _look_up_again(editor_client, session, 3, later, X_ISBN, other_shelf)
        assert END_NOTE in resp.text
        assert _order(other_shelf) == ["C", "X"]
        assert _entry(entry)["result"] == "deferred"

    def test_a_new_isbn_is_added_in_its_place(
            self, editor_client, editor_user, shelf, session, books):
        _scan(editor_client, session, 1, A_ISBN, shelf)
        entry = _defer(editor_user["id"], session, NEW_ISBN, shelf)
        _scan(editor_client, session, 2, C_ISBN, shelf)

        with _lookup():
            resp = _look_up_again(editor_client, session, 3, entry, NEW_ISBN, shelf)
        assert "Added and shelved at" in resp.text
        assert END_NOTE not in resp.text
        assert _order(shelf) == ["A", "Filed Book", "C"]
        item = _raw("SELECT id FROM items WHERE isbn = ?", (NEW_ISBN,))
        assert len(item) == 1
        e = _entry(entry)
        assert (e["result"], e["item_id"]) == ("added", item[0]["id"])

    def test_a_pressing_pick_is_added_in_its_place(
            self, editor_client, editor_user, shelf, session, books, monkeypatch):
        async def _lookup_release(release_id, client):
            return provider_result.found("musicbrainz", _release(release_id))

        async def _art(release_id, client):
            return provider_result.found("coverartarchive", [], status=404)

        monkeypatch.setattr(musicbrainz, "lookup_release", _lookup_release)
        monkeypatch.setattr(musicbrainz, "cover_art", _art)
        _scan(editor_client, session, 1, A_ISBN, shelf)
        entry = _defer(editor_user["id"], session, CODE, shelf, media_type="cd")
        _scan(editor_client, session, 2, C_ISBN, shelf)

        resp = editor_client.post("/api/shelf-fill/music-pick", headers=_headers(session, 3), data={
            "release_id": MBID, "upc": CODE, "media_type": "cd", "mode": "add",
            "location_id": shelf, "tags": "kept", "fill_entry": str(entry)})
        assert 'data-scan-status="moved"' in resp.text
        assert END_NOTE not in resp.text
        e = _entry(entry)
        assert e["result"] == "added" and e["item_id"] is not None
        title = _raw("SELECT title FROM items WHERE id = ?", (e["item_id"],))[0]["title"]
        assert _order(shelf) == ["A", title, "C"]
        assert len(_raw("SELECT id FROM fill_entries")) == 3


class TestPlacementFails:
    def test_the_put_aside_entry_is_resolved_not_recorded_twice(
            self, editor_client, editor_user, shelf, session, monkeypatch):
        """codex-B2: Add commits, the placement fails; the recovery record
        resolves the put-aside entry, so one book is one decision."""
        entry = _defer(editor_user["id"], session, NEW_ISBN, shelf)
        real, calls = fs.resolve, []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise sqlite3.OperationalError("forced")
            return real(*args, **kwargs)

        monkeypatch.setattr(fs, "resolve", flaky)
        with _lookup():
            resp = _look_up_again(editor_client, session, 1, entry, NEW_ISBN, shelf)
        assert "placement incomplete" in resp.text
        [item] = _raw("SELECT id FROM items WHERE isbn = ?", (NEW_ISBN,))
        assert [(e["id"], e["result"], e["item_id"]) for e in _raw(
            "SELECT * FROM fill_entries ORDER BY id")] == [(entry, "added", item["id"])]
        # A retry of the same request finds the entry decided and files nothing.
        with _lookup():
            again = _look_up_again(editor_client, session, 1, entry, NEW_ISBN, shelf)
        assert "placement incomplete" not in again.text
        assert len(_raw("SELECT id FROM fill_entries")) == 1


class TestAlreadyDecided:
    def test_a_second_look_up_again_files_nothing(
            self, editor_client, editor_user, shelf, session, books):
        _scan(editor_client, session, 1, A_ISBN, shelf)
        entry = _defer(editor_user["id"], session, X_ISBN, shelf)
        _scan(editor_client, session, 2, C_ISBN, shelf)
        _look_up_again(editor_client, session, 3, entry, X_ISBN, shelf)
        before = _entry(entry)

        resp = _look_up_again(editor_client, session, 4, entry, X_ISBN, shelf)
        assert "Already decided" in resp.text
        assert 'data-scan-status="duplicate"' in resp.text
        assert _order(shelf) == ["A", "X", "C"]
        assert _entry(entry) == before
        assert len(_raw("SELECT id FROM fill_entries")) == 3

    def test_a_removed_entry_files_nothing(
            self, editor_client, editor_user, shelf, session, books):
        entry = _defer(editor_user["id"], session, X_ISBN, shelf)
        with _conn(editor_user["id"]) as db:
            fs.remove_entry(db, fs.get_session(db, session), entry)
        resp = _look_up_again(editor_client, session, 1, entry, X_ISBN, shelf)
        assert "Already decided" in resp.text
        assert _position(books["X"]) is None or _position(books["X"])[0] is None
        assert _raw("SELECT id FROM fill_entries") == []

    def test_a_pick_for_a_decided_entry_looks_nothing_up(
            self, editor_client, editor_user, shelf, session, monkeypatch):
        async def _forbidden(*a, **kw):
            raise AssertionError("no lookup")
        monkeypatch.setattr(musicbrainz, "lookup_release", _forbidden)
        entry = _defer(editor_user["id"], session, CODE, shelf, media_type="cd")
        with _conn(editor_user["id"]) as db:
            fs.remove_entry(db, fs.get_session(db, session), entry)
        resp = editor_client.post("/api/shelf-fill/music-pick", headers=_headers(session, 1), data={
            "release_id": MBID, "upc": CODE, "media_type": "cd", "location_id": shelf,
            "fill_entry": str(entry)})
        assert "Already decided" in resp.text
        assert _raw("SELECT COUNT(*) AS n FROM items")[0]["n"] == 0

    def test_a_rival_resolve_after_the_preflight_rolls_the_placement_back(
            self, editor_client, editor_user, shelf, other_shelf, session, books, monkeypatch):
        # G18: the rival wins between the preflight's read and the write lock.
        # Two layers hold this: the re-check under the lock and `resolve`'s
        # own `result = 'deferred'` predicate. Each absorbs the other's
        # mutation; only with both gone does this go red (G31).
        entry = _defer(editor_user["id"], session, X_ISBN, shelf)
        real = shelf_fill._preflight

        def preflight_then_rival(*args, **kwargs):
            answer = real(*args, **kwargs)
            with _conn(editor_user["id"]) as db:
                placed = shelf_fill._place_item(db, books["X"], other_shelf)
                fs.resolve(db, entry, fs.get_session(db, session), result="moved",
                           item_id=books["X"], copy_id=placed["copy_id"])
            return answer

        monkeypatch.setattr(shelf_fill, "_preflight", preflight_then_rival)
        resp = _look_up_again(editor_client, session, 1, entry, X_ISBN, shelf)
        assert "Already decided" in resp.text
        assert _position(books["X"]) == (other_shelf, 1)
        assert _raw("SELECT location_id FROM items WHERE id = ?",
                    (books["X"],))[0]["location_id"] == other_shelf
        assert [e["id"] for e in _raw("SELECT id FROM fill_entries")] == [entry]

    def test_a_rival_filing_the_same_new_isbn_leaves_one_item_and_one_entry(
            self, editor_client, editor_user, shelf, session, books):
        _scan(editor_client, session, 1, A_ISBN, shelf)
        entry = _defer(editor_user["id"], session, NEW_ISBN, shelf)

        async def rival_then_found(isbn, hc_token, client, *, google_api_key=None):
            with _conn(editor_user["id"]) as db:
                item_id = _insert_item(db, title="Rival Book", isbn=NEW_ISBN)
                placed = shelf_fill._place_item(db, item_id, shelf, 1)
                fs.resolve(db, entry, fs.get_session(db, session), result="added",
                           item_id=item_id, copy_id=placed["copy_id"])
            return await _found(isbn, hc_token, client)

        with _lookup(rival_then_found):
            resp = _look_up_again(editor_client, session, 2, entry, NEW_ISBN, shelf)
        assert "Already decided" in resp.text
        assert _raw("SELECT COUNT(*) AS n FROM items WHERE isbn = ?", (NEW_ISBN,))[0]["n"] == 1
        assert _order(shelf) == ["A", "Rival Book"]
        assert len(_raw("SELECT id FROM fill_entries")) == 2


    def test_an_entry_removed_while_a_pick_files_its_item_records_the_item(
            self, editor_client, editor_user, shelf, session, books, monkeypatch):
        # The pick committed the item before the placement block, so the
        # session lists it as a scan of its own rather than losing it.
        _scan(editor_client, session, 1, A_ISBN, shelf)
        entry = _defer(editor_user["id"], session, CODE, shelf, media_type="cd")

        async def _remove_then_release(release_id, client):
            with _conn(editor_user["id"]) as db:
                fs.remove_entry(db, fs.get_session(db, session), entry)
            return provider_result.found("musicbrainz", _release(release_id))

        async def _art(release_id, client):
            return provider_result.found("coverartarchive", [], status=404)

        monkeypatch.setattr(musicbrainz, "lookup_release", _remove_then_release)
        monkeypatch.setattr(musicbrainz, "cover_art", _art)
        resp = editor_client.post("/api/shelf-fill/music-pick", headers=_headers(session, 2), data={
            "release_id": MBID, "upc": CODE, "media_type": "cd", "mode": "add",
            "location_id": shelf, "fill_entry": str(entry)})
        assert "Already decided" not in resp.text
        assert 'data-scan-status="moved"' in resp.text
        rows = _raw("SELECT result, request_key, item_id FROM fill_entries ORDER BY id")
        assert [(r["result"], r["request_key"]) for r in rows] == [
            ("moved", _key(1)), ("added", _key(2))]
        title = _raw("SELECT title FROM items WHERE id = ?", (rows[1]["item_id"],))[0]["title"]
        assert _order(shelf) == ["A", title]


class TestEdges:
    def test_a_deleted_entry_shelf_is_the_shelf_no_longer_exists_card(
            self, editor_client, editor_user, shelf, session, books):
        entry = _defer(editor_user["id"], session, X_ISBN, shelf)
        # The panel posts `row.location_id or 0` once the shelf is gone.
        resp = _look_up_again(editor_client, session, 1, entry, X_ISBN, 0)
        assert "Shelf location no longer exists" in resp.text
        assert _entry(entry)["result"] == "deferred"

    def test_without_a_session_the_entry_is_ignored(
            self, editor_client, editor_user, shelf, session, books):
        entry = _defer(editor_user["id"], session, X_ISBN, shelf)
        resp = editor_client.post(SCAN, data={"isbn": X_ISBN, "location_id": shelf,
                                              "media_type": "book", "fill_entry": str(entry)})
        assert 'data-scan-status="moved"' in resp.text
        assert "fill-session" not in resp.text and END_NOTE not in resp.text
        assert _entry(entry)["result"] == "deferred"
        assert len(_raw("SELECT id FROM fill_entries")) == 1
