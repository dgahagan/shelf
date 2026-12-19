"""Every Shelf Fill placement is recorded in its session (plan cataloging-sessions T4).

With an `X-Shelf-Fill-Session` header each placement and its entry commit in
one transaction (G118); a repeated request key answers from the first record.
An item the Add funnel or a pick files is recorded in the filing's own
transaction, also when the session was finished meanwhile, and not when it was
deleted (codex R1). Without the header nothing here changes.
"""

import contextlib
import re
import sqlite3
from unittest.mock import AsyncMock, patch

import pytest

from app import household
from app.database import get_db
from app.routers import shelf_fill
from app.services import fill_sessions as fs
from app.services import item_copies, musicbrainz, provider_result, upcitemdb
from app.services import locations as location_svc
from app.services.item_write import trash_item
from tests.conftest import _insert_item
from tests.test_dvd_pick_kind import movie_calls  # noqa: F401  (fixture)
from tests.test_legacy_book import KRISTY_SUPPLEMENT, KRISTY_UPC
from tests.test_legacy_book_scan import KRISTY_ISBN13
from tests.test_fill_sessions_resolve import _Rival
from tests.test_scan_music import CODE, KEY, MBID, MBID_2, _release
from tests.test_scan_upc_enrichment import DVD_UPC, _set_tmdb_key

NEW_ISBN = "9780306406157"
KNOWN_ISBN = "9780441013593"
SCAN = "/api/shelf-fill/scan"
KEY_A = "key-aaaaaaaaaaaaaaaa"
KEY_B = "key-bbbbbbbbbbbbbbbb"


@contextlib.contextmanager
def _conn(user_id=None, hid=1):
    with household.household_scope(hid), household.user_scope(user_id), get_db() as db:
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
def session(editor_user, shelf):
    with _conn(editor_user["id"]) as db:
        return fs.create_session(db, name="Evening", location_id=shelf)


def _headers(sid, key=KEY_A, seq=None):
    h = {"X-Shelf-Fill-Session": str(sid), "X-Shelf-Fill-Key": key}
    if seq:
        h["X-Shelf-Fill-Seq"] = seq
    return h


async def _found(isbn, hc_token, client, *, google_api_key=None):
    metadata = {"title": "Filed Book", "authors": "A. Author"}
    return metadata, "openlibrary", {}, provider_result.found("openlibrary", metadata)


@contextlib.contextmanager
def _lookup(side_effect=_found):
    with patch("app.routers.items_common._lookup_metadata", new=AsyncMock(side_effect=side_effect)), \
            patch("app.routers.items.cover_queue.enqueue") as enqueue:
        yield enqueue


def _scan(client, shelf, code, headers=None, **form):
    data = {"isbn": code, "location_id": shelf, "media_type": "book", **form}
    return client.post(SCAN, data=data, headers=headers or {})


def _entries():
    return _raw("SELECT * FROM fill_entries ORDER BY id")


def _item_by_isbn(isbn):
    rows = _raw("SELECT * FROM items WHERE isbn = ?", (isbn,))
    return rows[0] if rows else None


def _primary(item_id):
    return _raw("SELECT * FROM item_copies WHERE item_id = ? AND is_primary = 1", (item_id,))[0]


def _known(db, shelf_id=None, isbn=KNOWN_ISBN, title="Known Book", **kw):
    item_id = _insert_item(db, title=title, isbn=isbn, **kw)
    if shelf_id is not None:
        shelf_fill._place_item(db, item_id, shelf_id)
    db.commit()
    return item_id


class TestNoSession:
    def test_without_the_header_nothing_is_recorded_and_no_panel_renders(
            self, editor_client, db, shelf):
        _known(db)
        with _lookup():
            known = _scan(editor_client, shelf, KNOWN_ISBN)
            new = _scan(editor_client, shelf, NEW_ISBN)
        for resp in (known, new):
            assert resp.status_code == 200
            assert 'data-scan-status="moved"' in resp.text
            assert "fill-session" not in resp.text and "data-fill" not in resp.text
        assert _raw("SELECT COUNT(*) AS n FROM fill_entries")[0]["n"] == 0
        assert _raw("SELECT COUNT(*) AS n FROM fill_sessions")[0]["n"] == 0

    @pytest.mark.parametrize("value", ["", "abc", "1" * 16, "-1", "1.5"])
    def test_a_malformed_session_header_is_no_session(self, editor_client, db, shelf, session, value):
        _known(db)
        resp = _scan(editor_client, shelf, KNOWN_ISBN, {"X-Shelf-Fill-Session": value,
                                                         "X-Shelf-Fill-Key": KEY_A})
        assert 'data-scan-status="moved"' in resp.text
        assert "fill-session" not in resp.text
        assert _entries() == []


class TestEveryFilingWayMakesOneEntry:
    def test_a_known_barcode_is_moved(self, editor_client, editor_user, db, shelf, session):
        item_id = _known(db)
        resp = _scan(editor_client, shelf, KNOWN_ISBN, _headers(session), platform="", tags="")
        assert 'data-scan-status="moved"' in resp.text
        [e] = _entries()
        assert (e["result"], e["item_id"], e["barcode"], e["request_key"]) == (
            "moved", item_id, KNOWN_ISBN, KEY_A)
        assert e["copy_id"] == _primary(item_id)["id"]
        assert e["scanned_by"] == editor_user["id"] and e["location_id"] == shelf

    def test_a_wishlisted_known_barcode_is_added(self, editor_client, db, shelf, session):
        item_id = _known(db, owned=0, wishlisted=True)
        _scan(editor_client, shelf, KNOWN_ISBN, _headers(session))
        [e] = _entries()
        assert (e["result"], e["item_id"]) == ("added", item_id)

    def test_a_copy_barcode_records_that_copy(self, editor_client, db, shelf, session):
        other = location_svc.create_location(db, "Elsewhere")
        item_id = _known(db, shelf_id=other)
        copy_id = item_copies.insert_copy(db, {
            "item_id": item_id, "copy_number": 2, "location_id": other,
            "is_primary": 0, "copy_barcode": "COPY-0002"})
        db.commit()
        resp = _scan(editor_client, shelf, "COPY-0002", _headers(session))
        assert 'data-scan-status="moved"' in resp.text
        [e] = _entries()
        assert (e["result"], e["item_id"], e["copy_id"]) == ("moved", item_id, copy_id)

    def test_a_new_isbn_is_added_with_its_position(self, editor_client, db, shelf, session):
        with _lookup():
            resp = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
        assert "Added and shelved at" in resp.text
        item = _item_by_isbn(NEW_ISBN)
        [e] = _entries()
        assert (e["result"], e["item_id"]) == ("added", item["id"])
        assert e["copy_id"] == _primary(item["id"])["id"]
        assert _primary(item["id"])["position_order"] == 1

    def test_a_legacy_continuation_is_added(self, editor_client, db, shelf, session, monkeypatch):
        async def _forbidden(upc, client):
            raise AssertionError("no UPC lookup")
        monkeypatch.setattr(upcitemdb, "lookup", _forbidden)

        async def lookup(isbn, hc_token, client, *, google_api_key=None):
            if isbn == KRISTY_ISBN13:
                md = {"title": "Kristy", "authors": "Ann M. Martin"}
                return md, "openlibrary", {}, provider_result.found("openlibrary", md)
            return None, "manual", {}, provider_result.no_match("openlibrary")

        card = _scan(editor_client, shelf, KRISTY_UPC, _headers(session))
        assert 'data-scan-status="legacy_incomplete"' in card.text
        assert _entries() == []
        payload = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', card.text))
        payload["legacy_supplement"] = KRISTY_SUPPLEMENT
        with _lookup(lookup):
            filed = editor_client.post(SCAN, data=payload, headers=_headers(session, KEY_B))
        assert 'data-testid="shelf-fill-position"' in filed.text
        item = _item_by_isbn(KRISTY_ISBN13)
        [e] = _entries()
        assert (e["result"], e["item_id"], e["request_key"]) == ("added", item["id"], KEY_B)

    def test_a_music_pick_is_added(self, editor_client, db, shelf, session, monkeypatch):
        async def _lookup_release(release_id, client):
            return provider_result.found("musicbrainz", _release(release_id))

        async def _art(release_id, client):
            return provider_result.found("coverartarchive", [], status=404)

        monkeypatch.setattr(musicbrainz, "lookup_release", _lookup_release)
        monkeypatch.setattr(musicbrainz, "cover_art", _art)
        resp = editor_client.post("/api/shelf-fill/music-pick", headers=_headers(session), data={
            "release_id": MBID, "upc": CODE, "media_type": "cd", "mode": "add",
            "location_id": shelf})
        assert 'data-scan-status="moved"' in resp.text
        [e] = _entries()
        assert (e["result"], e["barcode"]) == ("added", CODE)
        # The pressing's own type does not become the session's.
        assert _raw("SELECT media_type FROM fill_sessions")[0]["media_type"] == "auto"

    def test_a_film_pick_is_added(self, editor_client, db, shelf, session, monkeypatch, movie_calls):  # noqa: F811
        _set_tmdb_key(monkeypatch)
        resp = editor_client.post("/api/shelf-fill/film-pick", headers=_headers(session), data={
            "tmdb_id": "1095", "title": "Fargo", "description": "d", "publish_year": "1996",
            "cover_url": "", "upc": DVD_UPC, "location_id": shelf, "tags": "",
            "reading_status": ""})
        assert 'data-scan-status="moved"' in resp.text
        [e] = _entries()
        assert (e["result"], e["barcode"]) == ("added", DVD_UPC)

    def test_a_book_restored_from_trash_is_added(self, editor_client, db, shelf, session, monkeypatch):
        item_id = _known(db, isbn=NEW_ISBN)
        trash_item(db, item_id)
        db.commit()
        # Reach the Add funnel's restore: a barcode Shelf Fill resolves as
        # trashed answers the in-Trash card before it, so that lookup misses here.
        monkeypatch.setattr(shelf_fill.barcode_resolve, "resolve", lambda raw, shelf_hint=None: None)
        with _lookup():
            resp = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
        assert 'data-scan-status="moved"' in resp.text
        [e] = _entries()
        assert (e["result"], e["item_id"]) == ("added", item_id)
        assert _raw("SELECT COUNT(*) AS n FROM items")[0]["n"] == 1

    def test_an_unplaced_item_is_recorded_without_a_position(
            self, editor_client, db, shelf, session, monkeypatch):
        def _boom(db_, item_id, location_id, anchor_position=None):
            raise ValueError("Shelf location no longer exists")
        monkeypatch.setattr(shelf_fill, "_place_item", _boom)
        with _lookup():
            resp = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
        assert "placement incomplete" in resp.text
        item = _item_by_isbn(NEW_ISBN)
        [e] = _entries()
        assert (e["result"], e["item_id"]) == ("added", item["id"])
        assert e["copy_id"] == _primary(item["id"])["id"]
        assert 'id="fill-session-panel"' in resp.text
        assert "1 has no position on the shelf" in resp.text


class TestRequestKey:
    def test_a_deliberate_second_scan_is_a_second_entry(self, editor_client, db, shelf, session):
        _known(db)
        _scan(editor_client, shelf, KNOWN_ISBN, _headers(session, KEY_A))
        _scan(editor_client, shelf, KNOWN_ISBN, _headers(session, KEY_B))
        assert [e["result"] for e in _entries()] == ["moved", "moved"]

    def test_the_same_key_twice_is_one_entry_one_position_one_item(
            self, editor_client, db, shelf, session):
        with _lookup():
            first = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
            again = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
        assert len(_entries()) == 1
        assert _raw("SELECT COUNT(*) AS n FROM items")[0]["n"] == 1
        item = _item_by_isbn(NEW_ISBN)
        assert _primary(item["id"])["position_order"] == 1
        for resp in (first, again):
            assert "Added and shelved at" in resp.text
            assert 'data-testid="shelf-fill-position"' in resp.text
            assert "data-scan-badge" in resp.text
            assert "data-shelf-fill-unplaced" not in resp.text
            assert 'id="fill-session-counts"' in resp.text

    def test_a_rival_with_the_same_key_during_the_lookup_leaves_one_entry(
            self, editor_client, editor_user, db, shelf, session):
        other = _known(db)

        async def rival_then_found(isbn, hc_token, client, *, google_api_key=None):
            # G223: the rival writes on its own connection, inside the await.
            with _conn(editor_user["id"]) as rival:
                fs.record(rival, fs.get_session(rival, session), key=KEY_A, barcode=KNOWN_ISBN,
                          location_id=shelf, result="moved", item_id=other)
            return await _found(isbn, hc_token, client)

        with _lookup(rival_then_found) as enqueue:
            resp = _scan(editor_client, shelf, NEW_ISBN, _headers(session), tags="refused")
        assert resp.status_code == 200
        [e] = _entries()
        assert (e["request_key"], e["item_id"]) == (KEY_A, other)
        assert "Known Book" in resp.text
        # The refused filing leaves nothing behind.
        assert _item_by_isbn(NEW_ISBN) is None
        assert _raw("SELECT id FROM scan_log") == []
        assert _raw("SELECT id FROM tags WHERE name = 'refused'") == []
        enqueue.assert_not_called()

    @pytest.mark.parametrize("second_key, filed", [
        (KEY_A, ["First Pressing"]), (KEY_B, ["First Pressing", "Second Pressing"])])
    def test_two_picks_at_once_are_one_filing_only_under_one_key(
            self, editor_client, db, shelf, session, monkeypatch, second_key, filed):
        """A CD and a vinyl of one barcode: two items unless the key says otherwise."""
        def pick(key, release, media_type):
            return editor_client.post("/api/shelf-fill/music-pick", headers=_headers(session, key),
                                      data={"release_id": release, "upc": CODE, "mode": "add",
                                            "media_type": media_type, "location_id": shelf})

        rival = _Rival(lambda: pick(KEY_A, MBID, "cd"))

        async def _release_after_rival(release_id, client):
            await rival()
            title = "First Pressing" if release_id == MBID else "Second Pressing"
            return provider_result.found("musicbrainz", _release(release_id, title))

        async def _art(release_id, client):
            return provider_result.found("coverartarchive", [], status=404)

        monkeypatch.setattr(musicbrainz, "lookup_release", _release_after_rival)
        monkeypatch.setattr(musicbrainz, "cover_art", _art)
        resp = pick(second_key, MBID_2, "vinyl")
        assert [i["title"] for i in _raw("SELECT title FROM items ORDER BY id")] == filed
        assert len(_entries()) == len(filed)
        assert len(_raw("SELECT id FROM scan_log")) == len(filed)
        card = resp.text[:resp.text.index('id="shelf-fill-summary"')]
        assert filed[-1] in card and "Added and shelved at" in card

    def test_an_accepted_duplicate_is_placed_and_logs_once(
            self, editor_client, db, shelf, session):
        """Two scans of one new ISBN, each with its own key: two entries, one item."""
        rival = _Rival(lambda: _scan(editor_client, shelf, NEW_ISBN, _headers(session, KEY_A)))

        async def found_after_rival(isbn, hc_token, client, *, google_api_key=None):
            await rival()
            return await _found(isbn, hc_token, client)

        with _lookup(found_after_rival):
            resp = _scan(editor_client, shelf, NEW_ISBN, _headers(session, KEY_B))
        assert 'data-scan-status="moved"' in resp.text and "shelved at" in resp.text.lower()
        assert len(_raw("SELECT id FROM items")) == 1
        assert [(e["request_key"], e["result"]) for e in _entries()] == [
            (KEY_A, "added"), (KEY_B, "moved")]
        assert [r["result"] for r in _raw("SELECT result FROM scan_log ORDER BY id")] == [
            "added", "duplicate"]

    def test_a_repeated_key_whose_item_was_trashed_is_item_not_available(
            self, editor_client, db, shelf, session):
        item_id = _known(db)
        _scan(editor_client, shelf, KNOWN_ISBN, _headers(session))
        trash_item(db, item_id)
        db.commit()
        resp = _scan(editor_client, shelf, KNOWN_ISBN, _headers(session))
        assert KNOWN_ISBN not in resp.text
        assert "Known Book" not in resp.text
        assert "Item not available" in resp.text
        assert len(_entries()) == 1


class TestRefusals:
    def _assert_refused(self, resp, *, reopen):
        assert resp.status_code == 200
        assert 'data-scan-status="error"' in resp.text
        assert "nothing was filed" in resp.text
        assert ("/reopen" in resp.text) is reopen
        assert 'href="/shelf-fill"' in resp.text
        assert _entries() == []
        assert _item_by_isbn(NEW_ISBN) is None

    def test_a_finished_session_files_nothing(self, editor_client, db, shelf, session):
        with _conn() as c:
            fs.finish(c, session)
        with _lookup():
            resp = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
        self._assert_refused(resp, reopen=True)

    def test_a_deleted_session_files_nothing(self, editor_client, db, shelf, session):
        with _conn() as c:
            fs.delete_session(c, session)
        with _lookup():
            resp = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
        self._assert_refused(resp, reopen=False)

    def test_another_librarys_session_files_nothing(self, editor_client, db, shelf):
        with household.household_scope(None), get_db() as raw:
            sid = raw.execute(
                "INSERT INTO fill_sessions (household_id, name, location_name) "
                "VALUES (2, 'Theirs', 'Their shelf')").lastrowid
            raw.commit()
        with _lookup():
            resp = _scan(editor_client, shelf, NEW_ISBN, _headers(sid))
        self._assert_refused(resp, reopen=False)

    def test_a_pick_into_a_finished_session_files_nothing(
            self, editor_client, db, shelf, session, monkeypatch, movie_calls):  # noqa: F811
        # The preflight is the only guard before a pick files its item: the
        # scan route's exact-copy block would also refuse under the lock.
        _set_tmdb_key(monkeypatch)
        with _conn() as c:
            fs.finish(c, session)
        resp = editor_client.post("/api/shelf-fill/film-pick", headers=_headers(session), data={
            "tmdb_id": "1095", "title": "Fargo", "upc": DVD_UPC, "location_id": shelf})
        assert "nothing was filed" in resp.text and "/reopen" in resp.text
        assert movie_calls == []
        assert _raw("SELECT COUNT(*) AS n FROM items")[0]["n"] == 0
        assert _entries() == []

    def test_a_finished_session_refuses_a_known_barcode_too(self, editor_client, db, shelf, session):
        item_id = _known(db)
        with _conn() as c:
            fs.finish(c, session)
        resp = _scan(editor_client, shelf, KNOWN_ISBN, _headers(session))
        assert "nothing was filed" in resp.text
        assert _raw("SELECT location_id FROM items WHERE id = ?", (item_id,))[0]["location_id"] is None


class TestFinishOrDeleteDuringTheLookup:
    def _during(self, action):
        async def lookup(isbn, hc_token, client, *, google_api_key=None):
            with _conn() as c:
                action(c)
            return await _found(isbn, hc_token, client)
        return lookup

    def test_a_finish_still_records_the_filed_item(self, editor_client, db, shelf, session):
        with _lookup(self._during(lambda c: fs.finish(c, session))):
            resp = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
        assert "Added and shelved at" in resp.text
        item = _item_by_isbn(NEW_ISBN)
        [e] = _entries()
        assert (e["result"], e["item_id"]) == ("added", item["id"])
        assert _primary(item["id"])["position_order"] == 1

    def test_a_delete_leaves_the_item_filed_and_unrecorded(self, editor_client, db, shelf, session):
        with _lookup(self._during(lambda c: fs.delete_session(c, session))):
            resp = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
        assert "placement incomplete" in resp.text
        assert "The session was deleted" in resp.text
        assert _item_by_isbn(NEW_ISBN)["location_id"] == shelf
        assert _entries() == []


class TestRecordFailure:
    """G118's Verify: force the record to fail, inspect, then retry."""

    @staticmethod
    def _fail_once(monkeypatch):
        real = fs.record
        calls = []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise sqlite3.OperationalError("forced")
            return real(*args, **kwargs)

        monkeypatch.setattr(fs, "record", flaky)
        return calls

    def test_a_known_barcode_commits_neither_and_the_retry_files_both(
            self, editor_client, db, shelf, session, monkeypatch):
        other = location_svc.create_location(db, "Before")
        item_id = _known(db, shelf_id=other)
        self._fail_once(monkeypatch)
        with pytest.raises(sqlite3.OperationalError):
            _scan(editor_client, shelf, KNOWN_ISBN, _headers(session))
        assert _entries() == []
        assert _primary(item_id)["location_id"] == other
        assert _raw("SELECT location_id FROM items WHERE id = ?", (item_id,))[0]["location_id"] == other

        resp = _scan(editor_client, shelf, KNOWN_ISBN, _headers(session))
        assert 'data-scan-status="moved"' in resp.text
        [e] = _entries()
        assert (e["result"], e["item_id"]) == ("moved", item_id)
        assert _primary(item_id)["location_id"] == shelf
        assert _primary(item_id)["position_order"] == 1

    def test_a_new_isbn_commits_neither_and_the_retry_files_both(
            self, editor_client, db, shelf, session, monkeypatch):
        self._fail_once(monkeypatch)
        with _lookup() as enqueue, pytest.raises(sqlite3.OperationalError):
            _scan(editor_client, shelf, NEW_ISBN, _headers(session))
        assert _item_by_isbn(NEW_ISBN) is None
        assert _entries() == []
        enqueue.assert_not_called()

        with _lookup():
            resp = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
        assert "Added and shelved at" in resp.text
        [e] = _entries()
        assert (e["result"], e["item_id"]) == ("added", _item_by_isbn(NEW_ISBN)["id"])
        assert len(_raw("SELECT id FROM items")) == 1


class TestRepeatAfterAFailedPlacement:
    """The item is filed and recorded, so a repeat adds neither and says which it is."""

    @pytest.fixture
    def unplaced(self, monkeypatch):
        def _boom(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")
        monkeypatch.setattr(shelf_fill, "_place_item", _boom)

    def _assert_recorded_not_shelved(self, resp, item_id, shelf):
        card = resp.text[:resp.text.index('id="shelf-fill-summary"')]
        assert "data-shelf-fill-unplaced" in card
        assert "Already recorded in this session" in card
        assert "data-scan-badge" not in card and "shelved at" not in card
        assert "shelf-fill-position" not in card
        [e] = _entries()
        assert (e["result"], e["item_id"]) == ("added", item_id)
        copy = _primary(item_id)
        assert e["copy_id"] == copy["id"]
        assert (copy["location_id"], copy["position_order"]) == (shelf, None)
        assert "1 has no position on the shelf" in resp.text

    def test_a_new_isbn(self, editor_client, db, shelf, session, unplaced):
        with _lookup():
            first = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
            again = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
        assert "placement incomplete" in first.text
        assert len(_raw("SELECT id FROM items")) == 1
        self._assert_recorded_not_shelved(again, _item_by_isbn(NEW_ISBN)["id"], shelf)

    @pytest.mark.parametrize("located", [False, True])
    def test_a_wishlisted_item_with_no_copy(
            self, editor_client, db, shelf, session, monkeypatch, unplaced, located):
        async def _lookup_release(release_id, client):
            return provider_result.found("musicbrainz", _release(release_id))
        monkeypatch.setattr(musicbrainz, "lookup_release", _lookup_release)
        wanted = _insert_item(db, title="Wanted", isbn=None, upc=KEY, media_type="cd", owned=0,
                              wishlisted=True, location_id=shelf if located else None)
        db.commit()
        for _ in range(2):
            resp = editor_client.post(
                "/api/shelf-fill/music-pick", headers=_headers(session), data={
                    "release_id": MBID, "upc": CODE, "media_type": "cd", "location_id": shelf})
        assert len(_raw("SELECT id FROM items")) == 1
        self._assert_recorded_not_shelved(resp, wanted, shelf)

    def test_a_book_restored_from_another_shelf(
            self, editor_client, db, shelf, session, monkeypatch):
        other = location_svc.create_location(db, "Elsewhere")
        item_id = _known(db, shelf_id=other, isbn=NEW_ISBN)
        trash_item(db, item_id)
        db.commit()
        # The lookup misses, as the in-Trash card would answer before the funnel.
        monkeypatch.setattr(shelf_fill.barcode_resolve, "resolve", lambda raw, shelf_hint=None: None)

        def _boom(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")
        monkeypatch.setattr(shelf_fill, "_place_item", _boom)
        with _lookup():
            _scan(editor_client, shelf, NEW_ISBN, _headers(session))
            again = _scan(editor_client, shelf, NEW_ISBN, _headers(session))
        self._assert_recorded_not_shelved(again, item_id, shelf)

    def test_a_copy_moved_to_another_shelf_since(self, editor_client, db, shelf, session):
        item_id = _known(db)
        _scan(editor_client, shelf, KNOWN_ISBN, _headers(session))
        with _conn() as c:
            shelf_fill._place_item(c, item_id, location_svc.create_location(c, "Elsewhere"))
        again = _scan(editor_client, shelf, KNOWN_ISBN, _headers(session))
        assert "data-shelf-fill-unplaced" in again.text
        assert "shelf-fill-position" not in again.text


class TestPanelRidesAlong:
    def test_a_recorded_reply_carries_counts_and_panel_with_the_sequence(
            self, editor_client, db, shelf, session):
        _known(db)
        resp = _scan(editor_client, shelf, KNOWN_ISBN, _headers(session, seq="41"))
        counts = re.search(r'<div id="fill-session-counts"[^>]*>', resp.text).group(0)
        panel = re.search(r'<div id="fill-session-panel"[^>]*>', resp.text).group(0)
        for tag in (counts, panel):
            assert 'hx-swap-oob="true"' in tag and 'data-fill-seq="41"' in tag
        assert "1 moved" in resp.text and "0 added" in resp.text and "0 to decide" in resp.text
        assert 'href="/item/' in resp.text

    def test_titles_render_escaped_and_a_trashed_row_shows_no_barcode(
            self, editor_client, db, shelf, session):
        bad = _known(db, title="<b>Bold</b>", isbn="9780000000026")
        gone = _known(db, title="Gone Book", isbn=KNOWN_ISBN)
        _scan(editor_client, shelf, KNOWN_ISBN, _headers(session, KEY_A))
        trash_item(db, gone)
        db.commit()
        resp = _scan(editor_client, shelf, "9780000000026", _headers(session, KEY_B))
        panel = resp.text[resp.text.index('id="fill-session-panel"'):]
        assert "&lt;b&gt;Bold&lt;/b&gt;" in panel and "<b>Bold</b>" not in panel
        assert f'href="/item/{bad}"' in panel
        assert "Item not available" in panel
        assert "Gone Book" not in panel and KNOWN_ISBN not in panel
        assert f"/item/{gone}" not in panel
