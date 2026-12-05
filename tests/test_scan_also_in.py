"""The "Also in" line on a scan card (households cross-library, T4).

One user is a member of library 1 (active) and library 2 ("Riverside").
Every arm of `POST /api/scan` that can show the line gets its own test, so a
dropped key at any one call site reds exactly that arm (the plan's "every
guard" mutations). `POST /api/board-games/add` with a barcode is a scan's
second step (the choice card), so it carries the line too (triage R2).

Library 2 is seeded on an unscoped connection and committed before the
request (G48). UPCs are seeded normalized (G130); only real media types are
used (G140). Providers are patched on their defining modules (G37).
"""

import logging
import sqlite3

import pytest

from app import household
from app.database import get_db
from app.routers import items_common
from app.services import cross_library, igdb, provider_result, upcitemdb
from app.services import upc as upc_svc
from tests.conftest import _add_member, _insert_item, _insert_location, signed_in
from tests.test_board_games import CATAN_EAN, CASCADIA_EAN, board_game_stubs  # noqa: F401 (fixture)
from tests.test_scan_upc_enrichment import (
    DVD_UPC, GAME_UPC, _product, _set_igdb_creds, _set_tmdb_key, _stub_tmdb_search,
)

LINE = 'data-testid="scan-also-in"'
OTHER = "Riverside"


def _isbn(n: int) -> str:
    """A valid ISBN-13 in a range no other fixture uses."""
    body = f"978000077{n:03d}"
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(body))
    return body + str((10 - total % 10) % 10)


def _library_2(user_id=None, role="member"):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, ?)", (OTHER,))
        if user_id is not None:
            _add_member(db, user_id, household_id=2, role=role)


def _put(hid, **kw):
    """One row in library `hid`, on its own committed connection."""
    kw.setdefault("title", "Seed")
    kw.setdefault("isbn", None)
    with household.household_scope(None), get_db() as db:
        return _insert_item(db, household_id=hid, **kw)


def _shows(resp):
    assert resp.status_code == 200
    return LINE in resp.text and f"Also in {OTHER}" in resp.text


def _status(resp):
    return resp.text.split('data-scan-status="', 1)[1].split('"', 1)[0]


@pytest.fixture
def two_libs(editor_client, editor_user):
    """The editor is in library 1 (active) and library 2."""
    _library_2(editor_user["id"])
    return editor_client


# --- ISBN path (`items.scan_isbn`) ------------------------------------------

def _metadata(monkeypatch):
    async def lookup(isbn13, hc_token, client, *, google_api_key=None):
        return {"title": "Fresh Title", "authors": None}, "openlibrary", {}, None
    monkeypatch.setattr(items_common, "_lookup_metadata", lookup)


def _forbid_metadata(monkeypatch):
    async def lookup(*a, **kw):
        raise AssertionError("no provider call for a row already on the shelf (G100)")
    monkeypatch.setattr(items_common, "_lookup_metadata", lookup)


def _scan(client, code, media_type="book", **extra):
    return client.post("/api/scan", data={"isbn": code, "media_type": media_type, **extra})


class TestIsbnArms:
    def test_added(self, two_libs, monkeypatch):
        code = _isbn(1)
        _put(2, isbn=code)
        _metadata(monkeypatch)
        resp = _scan(two_libs, code)
        assert _status(resp) == "added" and _shows(resp)

    def test_wishlisted(self, two_libs, monkeypatch):
        code = _isbn(2)
        _put(2, isbn=code)
        _metadata(monkeypatch)
        resp = _scan(two_libs, code, mode="wishlist")
        assert _status(resp) == "wishlisted" and _shows(resp)

    def test_restored(self, two_libs, monkeypatch):
        code = _isbn(3)
        _put(1, isbn=code, deleted_at="2026-01-01 00:00:00")
        _put(2, isbn=code)
        _metadata(monkeypatch)
        resp = _scan(two_libs, code)
        assert _status(resp) == "restored" and _shows(resp)

    def test_pre_guard_duplicate(self, two_libs, monkeypatch):
        code = _isbn(4)
        _put(1, isbn=code)
        _put(2, isbn=code)
        _forbid_metadata(monkeypatch)
        resp = _scan(two_libs, code)
        assert _status(resp) == "duplicate" and _shows(resp)

    def test_pre_guard_promoted(self, two_libs, monkeypatch):
        code = _isbn(5)
        _put(1, isbn=code, owned=0, wishlisted=True)
        _put(2, isbn=code)
        _forbid_metadata(monkeypatch)
        resp = _scan(two_libs, code)
        assert _status(resp) == "promoted" and _shows(resp)

    def test_race_guard(self, two_libs, monkeypatch):
        code = _isbn(6)
        _put(2, isbn=code)

        async def lookup(isbn13, hc_token, client, *, google_api_key=None):
            with get_db() as rival:  # the request's own library, committed mid-lookup
                _insert_item(rival, title="Raced In", isbn=isbn13)
            return {"title": "Winner", "authors": None}, "openlibrary", {}, None

        monkeypatch.setattr(items_common, "_lookup_metadata", lookup)
        resp = _scan(two_libs, code)
        assert _status(resp) == "duplicate" and _shows(resp)


    # The ISBN key carries `media_type` (design section 3): library 2 holding the same
    # ISBN as another format is not "also in". One case per ISBN call site
    # (`items.py` fresh add, pre-guard duplicate, race-guard duplicate).
    @pytest.mark.parametrize("arm", ["fresh_add", "pre_guard", "race_guard"])
    def test_other_media_type_is_not_also_in(self, two_libs, monkeypatch, arm):
        code = _isbn({"fresh_add": 7, "pre_guard": 8, "race_guard": 9}[arm])
        _put(2, isbn=code, media_type="audiobook")
        if arm == "pre_guard":
            _put(1, isbn=code, media_type="book")
            _forbid_metadata(monkeypatch)
        elif arm == "race_guard":
            async def lookup(isbn13, hc_token, client, *, google_api_key=None):
                with get_db() as rival:
                    _insert_item(rival, title="Raced In", isbn=isbn13, media_type="book")
                return {"title": "Winner", "authors": None}, "openlibrary", {}, None
            monkeypatch.setattr(items_common, "_lookup_metadata", lookup)
        else:
            _metadata(monkeypatch)
        resp = _scan(two_libs, code, media_type="book")
        expected = {"fresh_add": "added", "pre_guard": "duplicate", "race_guard": "duplicate"}[arm]
        assert _status(resp) == expected
        assert LINE not in resp.text


# --- UPC paths (`items_common._scan_upc`, `_scan_upc_game`) -------------------

def _stub_upc(monkeypatch, title, race_type=None):
    async def lookup(code, client):
        if race_type:
            with get_db() as rival:
                _insert_item(rival, title="Raced In", isbn=None, media_type=race_type,
                             upc=upc_svc.normalize_upc(code))
        return provider_result.found("upcitemdb", _product(title))

    async def by_title(query, key, client, **kw):
        return provider_result.no_match("tmdb")

    async def games(query, cid, secret, client, platform=None, limit=10):
        return provider_result.no_match("igdb")

    monkeypatch.setattr(upcitemdb, "lookup", lookup)
    _stub_tmdb_search(monkeypatch, by_title)
    monkeypatch.setattr(igdb, "search_games", games)
    _set_tmdb_key(monkeypatch)
    _set_igdb_creds(monkeypatch)


class TestUpcArms:
    def test_pre_guard(self, two_libs, monkeypatch):
        _put(1, title="Disc", media_type="dvd", upc=upc_svc.normalize_upc(DVD_UPC))
        _put(2, title="Disc", media_type="dvd", upc=upc_svc.normalize_upc(DVD_UPC))

        async def no_call(code, client):
            raise AssertionError("no provider call for a known barcode (G100)")

        monkeypatch.setattr(upcitemdb, "lookup", no_call)
        resp = _scan(two_libs, DVD_UPC, "dvd")
        assert _status(resp) == "duplicate" and _shows(resp)

    def test_film_race_guard(self, two_libs, monkeypatch):
        _put(2, title="Disc", media_type="dvd", upc=upc_svc.normalize_upc(DVD_UPC))
        _stub_upc(monkeypatch, "Goodfellas [DVD]", race_type="dvd")
        resp = _scan(two_libs, DVD_UPC, "dvd")
        assert _status(resp) == "duplicate" and _shows(resp)

    def test_game_race_guard(self, two_libs, monkeypatch):
        _put(2, title="Game", media_type="video_game", upc=upc_svc.normalize_upc(GAME_UPC))
        _stub_upc(monkeypatch, "Super Mario: Odyssey - Nintendo Switch", race_type="video_game")
        resp = _scan(two_libs, GAME_UPC, "video_game")
        assert _status(resp) == "duplicate" and _shows(resp)

    def test_film_fresh_add(self, two_libs, monkeypatch):
        """A `cd` asks UPC Item DB only, no film or game provider."""
        _put(2, title="Album", media_type="cd", upc=upc_svc.normalize_upc(DVD_UPC))
        _stub_upc(monkeypatch, "Kind of Blue - Miles Davis")
        resp = _scan(two_libs, DVD_UPC, "cd")
        assert _status(resp) == "added" and _shows(resp)

    def test_game_fresh_add(self, two_libs, monkeypatch):
        _put(2, title="Game", media_type="video_game", upc=upc_svc.normalize_upc(GAME_UPC))
        _stub_upc(monkeypatch, "Super Mario: Odyssey - Nintendo Switch")
        resp = _scan(two_libs, GAME_UPC, "video_game")
        assert _status(resp) == "added" and _shows(resp)


# --- Board games (`items_board_games._file_game`) -----------------------------

class TestBoardGameArms:
    def test_fresh_add_from_a_scan(self, two_libs, board_game_stubs):  # noqa: F811
        _put(2, title="CATAN", media_type="board_game", upc=upc_svc.normalize_upc(CATAN_EAN))
        resp = _scan(two_libs, CATAN_EAN, "board_game")
        assert _status(resp) == "added" and _shows(resp)

    def test_guard_on_the_choice_card_pick(self, two_libs, board_game_stubs):  # noqa: F811
        """The board-game guard: reached from the choice card, which posts the
        scanned barcode; `_scan_upc`'s barcode guard is not on this route."""
        _put(1, title="Cascadia", media_type="board_game", upc=upc_svc.normalize_upc(CASCADIA_EAN))
        _put(2, title="Cascadia", media_type="board_game", upc=upc_svc.normalize_upc(CASCADIA_EAN))
        resp = two_libs.post("/api/board-games/add", data={"bgg_id": 2, "upc": CASCADIA_EAN})
        assert _status(resp) == "duplicate" and _shows(resp)

    def test_fresh_add_on_the_choice_card_pick(self, two_libs, board_game_stubs):  # noqa: F811
        """Triage R2: the pick completes a barcode scan, so it asks the same question."""
        _put(2, title="Cascadia", media_type="board_game", upc=upc_svc.normalize_upc(CASCADIA_EAN))
        resp = two_libs.post("/api/board-games/add", data={"bgg_id": 2, "upc": CASCADIA_EAN})
        assert _status(resp) == "added" and _shows(resp)

    def test_a_title_search_add_has_no_key_and_reads_nothing(
        self, two_libs, board_game_stubs, monkeypatch  # noqa: F811
    ):
        _put(2, title="CATAN", media_type="board_game", bgg_id=13)
        calls = []
        monkeypatch.setattr(cross_library, "find", lambda *a, **kw: calls.append(a) or [])
        resp = two_libs.post("/api/board-games/add", data={"bgg_id": 13})
        assert _status(resp) == "added"
        assert LINE not in resp.text
        assert calls == []


# --- Existing-item modes: the `not_owned` card --------------------------------

class TestNotOwned:
    @pytest.mark.parametrize("mode", ["lookup", "lend"])
    def test_not_owned_names_the_other_library(self, two_libs, mode):
        code = _isbn(10)
        _put(2, isbn=code)
        resp = _scan(two_libs, code, mode=mode)
        assert _status(resp) == "not_owned" and _shows(resp)

    def test_not_owned_by_upc(self, two_libs):
        _put(2, title="Disc", media_type="dvd", upc=upc_svc.normalize_upc(DVD_UPC))
        resp = _scan(two_libs, DVD_UPC, mode="lookup")
        assert _status(resp) == "not_owned" and _shows(resp)


# --- No line ----------------------------------------------------------------

class TestNoLine:
    @pytest.mark.parametrize("role", ["owner", "member"])
    def test_a_private_row_never_crosses(self, editor_client, editor_user, monkeypatch, role):
        _library_2(editor_user["id"], role=role)
        code = _isbn(20)
        _put(1, isbn=code)
        _put(2, isbn=code, visibility="private")
        _forbid_metadata(monkeypatch)
        resp = _scan(editor_client, code)
        assert _status(resp) == "duplicate" and LINE not in resp.text

    def test_a_wishlist_only_row_does_not_count(self, two_libs, monkeypatch):
        code = _isbn(21)
        _put(1, isbn=code)
        _put(2, isbn=code, owned=0, wishlisted=True)
        _forbid_metadata(monkeypatch)
        assert LINE not in _scan(two_libs, code).text

    def test_a_trashed_row_does_not_count(self, two_libs, monkeypatch):
        code = _isbn(22)
        _put(1, isbn=code)
        _put(2, isbn=code, deleted_at="2026-01-01 00:00:00")
        _forbid_metadata(monkeypatch)
        assert LINE not in _scan(two_libs, code).text

    def test_a_user_with_one_library_sees_no_line(self, editor_client, monkeypatch):
        _library_2()  # exists, holds the row, but the editor is not a member
        code = _isbn(23)
        _put(1, isbn=code)
        _put(2, isbn=code)
        _forbid_metadata(monkeypatch)
        resp = _scan(editor_client, code)
        assert _status(resp) == "duplicate" and LINE not in resp.text

    def test_leaving_library_2_ends_the_line_on_the_next_request(self, two_libs, editor_user, monkeypatch):
        code = _isbn(24)
        _put(1, isbn=code)
        _put(2, isbn=code)
        _forbid_metadata(monkeypatch)
        assert _shows(_scan(two_libs, code))  # not vacuous
        with household.household_scope(None), get_db() as db:
            db.execute("DELETE FROM household_members WHERE user_id = ? AND household_id = 2",
                       (editor_user["id"],))
        assert LINE not in _scan(two_libs, code).text

    def test_a_server_admin_reads_no_library_they_are_not_in(self, admin_client, monkeypatch):
        _library_2()
        code = _isbn(25)
        _put(1, isbn=code)
        _put(2, isbn=code)
        _forbid_metadata(monkeypatch)
        resp = _scan(admin_client, code)
        assert _status(resp) == "duplicate" and LINE not in resp.text

    def test_a_copy_label_duplicate_is_not_annotated(self, two_libs, db, monkeypatch):
        from app.services import item_copies

        code = _isbn(26)
        item_id = _insert_item(db, title="Labelled", isbn=_isbn(27))
        item_copies.insert_copy(db, {"item_id": item_id, "copy_number": 1,
                                     "copy_barcode": code, "is_primary": 1})
        db.commit()
        _put(2, isbn=code)
        calls = []
        monkeypatch.setattr(cross_library, "find", lambda *a, **kw: calls.append(a) or [])
        _forbid_metadata(monkeypatch)
        resp = _scan(two_libs, code)
        assert _status(resp) == "duplicate" and LINE not in resp.text
        assert calls == []

    def test_inventory_mode_is_not_annotated(self, two_libs, db):
        loc = _insert_location(db, "Shelf A")
        db.commit()
        code = _isbn(28)
        _put(2, isbn=code)
        resp = _scan(two_libs, code, mode="inventory", location_id=str(loc))
        assert _status(resp) == "not_owned" and LINE not in resp.text


# --- No side effects, failure isolation ---------------------------------------

def test_a_hit_writes_one_scan_log_row_in_the_active_library_only(two_libs, db, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="app")  # G170: INFO rows would land
    code = _isbn(30)
    item_id = _put(1, isbn=code, title="Home Copy")
    _put(2, isbn=code, title="Their Secret Title")
    _forbid_metadata(monkeypatch)
    before = db.execute("SELECT COALESCE(MAX(id), 0) FROM scan_log").fetchone()[0]
    logs_before = db.execute("SELECT COALESCE(MAX(id), 0) FROM log_entries").fetchone()[0]

    resp = _scan(two_libs, code)

    assert _shows(resp)
    rows = [dict(r) for r in db.execute(
        "SELECT isbn, media_type, result, item_id, mode, household_id FROM scan_log WHERE id > ?",
        (before,))]
    assert rows == [{"isbn": code, "media_type": "book", "result": "duplicate",
                     "item_id": item_id, "mode": "add", "household_id": 1}]
    leaked = db.execute(
        "SELECT message FROM log_entries WHERE id > ? AND (message LIKE ? OR message LIKE ?)",
        (logs_before, f"%{OTHER}%", "%Their Secret Title%")).fetchall()
    assert leaked == []


def test_a_failed_read_of_another_library_leaves_the_add_settled(two_libs, monkeypatch):
    """G115: `owners` swallows the error, so the pin records the call too."""
    code = _isbn(31)
    _put(2, isbn=code)
    _metadata(monkeypatch)
    calls = []

    def broken(user, fn):
        calls.append(user["id"])
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(cross_library, "find", broken)
    resp = _scan(two_libs, code)
    assert _status(resp) == "added" and LINE not in resp.text
    assert calls


def test_the_line_escapes_the_library_name(editor_client, editor_user, monkeypatch):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, '<b>Mine</b>')")
        _add_member(db, editor_user["id"], household_id=2, role="member")
    code = _isbn(32)
    _put(1, isbn=code)
    _put(2, isbn=code)
    _forbid_metadata(monkeypatch)
    resp = _scan(signed_in(editor_client, editor_user), code)
    assert "Also in &lt;b&gt;Mine&lt;/b&gt;" in resp.text
