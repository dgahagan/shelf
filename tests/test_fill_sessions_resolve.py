"""Look up again resolves a put-aside scan in its place (plan cataloging-sessions T5).

A scan, music pick or film pick that carries `fill_entry` files the item after
the entry's anchor (decision 2) and turns the entry into its result, in the
transaction that files it (`fill_sessions.claiming`), or that places it when
the item was in the library already (G118). An entry no longer deferred files
nothing: the preflight answers **Already decided**, and the filing and the
placement each re-check under their write lock (G18), so the second of two
racing answers rolls back.
"""

import asyncio
import contextlib
import contextvars
import sqlite3
from unittest.mock import AsyncMock, patch

import pytest

from app import household
from app.database import get_db
from app.routers import shelf_fill
from app.services import fill_sessions as fs
from app.services import locations as location_svc
from app.services import lists, musicbrainz, provider_result, tmdb
from tests.conftest import _insert_item
from tests.test_legacy_book_scan import KRISTY_ISBN13, KRISTY_OTHER_ISBN13, KRISTY_UPC5
from tests.test_scan_music import CODE, KEY, MBID, MBID_2, _release
from tests.test_scan_upc_enrichment import DVD_UPC, _set_tmdb_key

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


def _order_count():
    return _raw("SELECT COUNT(*) AS n FROM item_copies WHERE position_order IS NOT NULL")[0]["n"]


async def _found(isbn, hc_token, client, *, google_api_key=None):
    md = {"title": "Filed Book", "authors": "A. Author"}
    return md, "openlibrary", {}, provider_result.found("openlibrary", md)


@contextlib.contextmanager
def _lookup(side_effect=_found):
    with patch("app.routers.items_common._lookup_metadata",
               new=AsyncMock(side_effect=side_effect)), \
            patch("app.routers.items.cover_queue.enqueue") as enqueue:
        yield enqueue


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
    def test_a_failed_resolve_files_nothing_and_the_retry_files_both(
            self, editor_client, editor_user, shelf, session, monkeypatch):
        """The item and its decision commit together, so one failing takes both."""
        entry = _defer(editor_user["id"], session, NEW_ISBN, shelf)
        real, calls = fs.resolve, []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise sqlite3.OperationalError("forced")
            return real(*args, **kwargs)

        monkeypatch.setattr(fs, "resolve", flaky)
        with _lookup(), pytest.raises(sqlite3.OperationalError):
            _look_up_again(editor_client, session, 1, entry, NEW_ISBN, shelf)
        assert _raw("SELECT id FROM items") == []
        assert _entry(entry)["result"] == "deferred"

        with _lookup():
            resp = _look_up_again(editor_client, session, 1, entry, NEW_ISBN, shelf)
        assert "Added and shelved at" in resp.text
        [item] = _raw("SELECT id FROM items")
        assert [(e["id"], e["result"], e["item_id"]) for e in _raw(
            "SELECT * FROM fill_entries ORDER BY id")] == [(entry, "added", item["id"])]

    def test_a_failed_placement_leaves_one_item_and_the_entry_resolved(
            self, editor_client, editor_user, shelf, session, monkeypatch):
        entry = _defer(editor_user["id"], session, NEW_ISBN, shelf)

        def _boom(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(shelf_fill, "_place_item", _boom)
        with _lookup():
            resp = _look_up_again(editor_client, session, 1, entry, NEW_ISBN, shelf)
        assert "placement incomplete" in resp.text
        [item] = _raw("SELECT id FROM items")
        resolved = _entry(entry)
        assert (resolved["result"], resolved["item_id"]) == ("added", item["id"])
        assert _position(item["id"]) == (shelf, None)
        # A retry of the same request finds the entry decided and files nothing.
        with _lookup():
            again = _look_up_again(editor_client, session, 1, entry, NEW_ISBN, shelf)
        assert "Already decided" in again.text
        assert len(_raw("SELECT id FROM items")) == 1
        assert _raw("SELECT * FROM fill_entries") == [resolved]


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

    def test_an_entry_removed_while_a_pick_is_looked_up_files_nothing(
            self, editor_client, editor_user, shelf, session, books, monkeypatch):
        _scan(editor_client, session, 1, A_ISBN, shelf)
        entry = _defer(editor_user["id"], session, CODE, shelf, media_type="cd")

        async def _remove_then_release(release_id, client):
            with _conn(editor_user["id"]) as db:
                fs.remove_entry(db, fs.get_session(db, session), entry)
            return provider_result.found("musicbrainz", _release(release_id))

        monkeypatch.setattr(musicbrainz, "lookup_release", _remove_then_release)
        resp = editor_client.post("/api/shelf-fill/music-pick", headers=_headers(session, 2), data={
            "release_id": MBID, "upc": CODE, "media_type": "cd", "mode": "add",
            "location_id": shelf, "fill_entry": str(entry)})
        assert "Already decided" in resp.text
        assert _raw("SELECT id FROM items WHERE upc = ?", (KEY,)) == []
        rows = _raw("SELECT result, request_key FROM fill_entries ORDER BY id")
        assert [(r["result"], r["request_key"]) for r in rows] == [("moved", _key(1))]
        assert _order(shelf) == ["A"]


class _Rival:
    """Another person's whole request, sent once from inside a provider stub.

    It runs on a thread of its own with an empty context: a copied one would
    carry the held request's claim, and the rival would spend it.
    """

    def __init__(self, post):
        self.post, self.fired, self.reply = post, False, None

    async def __call__(self):
        if not self.fired:
            self.fired = True
            self.reply = await asyncio.get_running_loop().run_in_executor(
                None, contextvars.Context().run, self.post)


class TestTwoAnswersAtOnce:
    """The rival answers the same put-aside entry during the first one's lookup."""

    def _assert_refused(self, resp, rival, entry, *, title):
        """Only the rival's filing is left, and nothing of the refused answer."""
        assert rival.reply.status_code == 200 and "Already decided" not in rival.reply.text
        assert resp.status_code == 200
        assert "Already decided" in resp.text
        [only] = _raw("SELECT * FROM fill_entries")
        assert (only["id"], only["result"]) == (entry, "added")
        owned = _raw("SELECT id, title FROM items WHERE owned = 1")
        assert owned == [{"id": only["item_id"], "title": title}]
        assert _order_count() == 1
        assert _raw("SELECT name FROM tags WHERE name = 'refused'") == []
        return only

    @staticmethod
    def _pick_music(client, sid, n, entry, shelf, release, media_type, tags=""):
        return client.post("/api/shelf-fill/music-pick", headers=_headers(sid, n), data={
            "release_id": release, "upc": CODE, "media_type": media_type, "mode": "add",
            "location_id": shelf, "tags": tags, "fill_entry": str(entry)})

    @staticmethod
    def _stub_releases(monkeypatch, rival):
        async def _release_after_rival(release_id, client):
            await rival()
            title = "First Pressing" if release_id == MBID else "Second Pressing"
            return provider_result.found("musicbrainz", _release(release_id, title))

        async def _art(release_id, client):
            return provider_result.found("coverartarchive", [], status=404)

        monkeypatch.setattr(musicbrainz, "lookup_release", _release_after_rival)
        monkeypatch.setattr(musicbrainz, "cover_art", _art)

    def test_two_pressings_of_different_types_file_one(
            self, editor_client, editor_user, shelf, session, monkeypatch):
        entry = _defer(editor_user["id"], session, CODE, shelf)
        rival = _Rival(lambda: self._pick_music(editor_client, session, 1, entry, shelf, MBID, "cd"))
        self._stub_releases(monkeypatch, rival)
        resp = self._pick_music(editor_client, session, 2, entry, shelf, MBID_2, "vinyl",
                                tags="refused")
        self._assert_refused(resp, rival, entry, title="First Pressing")
        assert len(_raw("SELECT id FROM items")) == 1
        assert [r["result"] for r in _raw("SELECT result FROM scan_log")] == ["added"]

    @pytest.mark.parametrize("rivalled", [True, False])
    def test_a_refused_pick_leaves_its_trashed_item_in_trash(
            self, editor_client, editor_user, db, shelf, session, monkeypatch, rivalled):
        """The held pick's release sits on a trashed row, which the guard restores."""
        mine = _insert_item(db, title="Our Sap", isbn=None, media_type="cd")
        db.execute("INSERT INTO music_releases (item_id, musicbrainz_release_id) VALUES (?, ?)",
                   (mine, MBID))
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (mine,))
        db.commit()
        entry = _defer(editor_user["id"], session, CODE, shelf)
        rival = _Rival(lambda: self._pick_music(
            editor_client, session, 1, entry, shelf, MBID_2, "vinyl"))
        rival.fired = not rivalled
        self._stub_releases(monkeypatch, rival)
        resp = self._pick_music(editor_client, session, 2, entry, shelf, MBID, "cd")
        live = [r["title"] for r in _raw("SELECT title FROM items WHERE deleted_at IS NULL")]
        if rivalled:
            assert "Already decided" in resp.text
            assert live == ["Second Pressing"]
        else:  # accepted: back from Trash and on the shelf
            assert live == ["Our Sap"]
            assert _order_count() == 1
            assert _entry(entry)["item_id"] == mine

    @pytest.mark.parametrize("wishlisted, title", [("vinyl", "First Pressing"), ("cd", "Wanted")])
    def test_buying_a_wishlisted_item_is_an_answer_too(
            self, editor_client, editor_user, db, shelf, session, monkeypatch, wishlisted, title):
        """The rival files a CD, the held pick a vinyl; one of them is a promotion."""
        wanted = _insert_item(db, title="Wanted", isbn=None, upc=KEY, media_type=wishlisted,
                              owned=0, wishlisted=True)
        db.commit()
        entry = _defer(editor_user["id"], session, CODE, shelf)
        rival = _Rival(lambda: self._pick_music(editor_client, session, 1, entry, shelf, MBID, "cd"))
        self._stub_releases(monkeypatch, rival)
        resp = self._pick_music(editor_client, session, 2, entry, shelf, MBID_2, "vinyl")
        self._assert_refused(resp, rival, entry, title=title)
        if wishlisted == "vinyl":  # the refused promotion is undone
            assert _raw("SELECT owned, location_id FROM items WHERE id = ?", (wanted,)) == [
                {"owned": 0, "location_id": None}]
            with _conn() as c:
                assert lists.is_member(c, lists.WISHLIST, wanted)
        assert len(_raw("SELECT id FROM scan_log")) == 1

    def test_two_films_file_one_and_log_one(
            self, editor_client, editor_user, shelf, session, monkeypatch):
        # One type, so the barcode's own guard already stops the second item;
        # the scan history is what the refusal has to keep clean.
        _set_tmdb_key(monkeypatch)
        entry = _defer(editor_user["id"], session, DVD_UPC, shelf)

        def pick(n, tmdb_id):
            return editor_client.post(
                "/api/shelf-fill/film-pick", headers=_headers(session, n), data={
                    "tmdb_id": str(tmdb_id), "title": "Posted", "upc": DVD_UPC,
                    "location_id": shelf, "fill_entry": str(entry)})

        rival = _Rival(lambda: pick(1, 1))

        async def _movie(tmdb_id, api_key, client, **kwargs):
            await rival()
            return provider_result.found("tmdb", {
                "tmdb_id": tmdb_id, "title": f"Film {tmdb_id}", "description": "",
                "publish_year": 1996, "cover_url": None, "duration_mins": 98, "directors": ""})

        monkeypatch.setattr(tmdb, "movie_details", _movie)
        resp = pick(2, 2)
        self._assert_refused(resp, rival, entry, title="Film 1")
        assert [r["result"] for r in _raw("SELECT result FROM scan_log")] == ["added"]

    def test_a_scan_and_a_save_anyway_of_another_type_file_one(
            self, editor_client, editor_user, shelf, session):
        entry = _defer(editor_user["id"], session, NEW_ISBN, shelf)
        rival = _Rival(lambda: editor_client.post(
            "/api/items/manual", headers=_headers(session, 1), data={
                "title": "Saved Anyway", "isbn": NEW_ISBN, "media_type": "audiobook",
                "location_id": shelf, "fill_entry": str(entry)}))

        async def found_after_rival(isbn, hc_token, client, *, google_api_key=None):
            await rival()
            return await _found(isbn, hc_token, client)

        with _lookup(found_after_rival) as enqueue:
            resp = _look_up_again(editor_client, session, 2, entry, NEW_ISBN, shelf,
                                  tags="refused")
        assert "Already decided" in resp.text and "Already decided" not in rival.reply.text
        assert [i["title"] for i in _raw("SELECT title FROM items")] == ["Saved Anyway"]
        [only] = _raw("SELECT * FROM fill_entries")
        assert (only["id"], only["result"]) == (entry, "added")
        assert _raw("SELECT id FROM scan_log WHERE media_type = 'book'") == []
        assert _raw("SELECT id FROM tags WHERE name = 'refused'") == []
        enqueue.assert_not_called()

    def test_two_scans_of_one_isbn_log_one(self, editor_client, editor_user, shelf, session):
        entry = _defer(editor_user["id"], session, NEW_ISBN, shelf)
        rival = _Rival(lambda: _look_up_again(editor_client, session, 1, entry, NEW_ISBN, shelf))

        async def found_after_rival(isbn, hc_token, client, *, google_api_key=None):
            await rival()
            return await _found(isbn, hc_token, client)

        with _lookup(found_after_rival) as enqueue:
            resp = _look_up_again(editor_client, session, 2, entry, NEW_ISBN, shelf)
        self._assert_refused(resp, rival, entry, title="Filed Book")
        assert [r["result"] for r in _raw("SELECT result FROM scan_log")] == ["added"]
        enqueue.assert_called_once()

    def test_the_refused_choice_does_not_teach_its_barcode(
            self, editor_client, editor_user, shelf, session):
        """An older book's barcode fits two ISBNs, and each person picked one."""
        entry = _defer(editor_user["id"], session, KRISTY_UPC5, shelf)

        def choose(n, isbn):
            return _look_up_again(editor_client, session, n, entry, KRISTY_UPC5, shelf,
                                  legacy_confirm_isbn13=isbn)

        rival = _Rival(lambda: choose(1, KRISTY_ISBN13))

        async def verified_after_rival(isbn, hc_token, client, *, google_api_key=None):
            await rival()
            md = {"title": f"Book {isbn}", "authors": "A. Author"}
            return md, "openlibrary", {}, provider_result.found("openlibrary", md)

        with _lookup(verified_after_rival):
            resp = choose(2, KRISTY_OTHER_ISBN13)
        self._assert_refused(resp, rival, entry, title=f"Book {KRISTY_ISBN13}")
        assert [m["isbn13"] for m in _raw("SELECT isbn13 FROM legacy_book_mappings")] == [
            KRISTY_ISBN13]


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
