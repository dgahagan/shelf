"""Save anyway and a board-game pick record in the Shelf Fill session (plan cataloging-sessions T6).

Both post to shared routes (`/api/items/manual`, `/api/board-games/add`), which
file without a shelf position. With the session header, the item and its
entry commit in one transaction (G118); a finished or missing session refuses
before anything is filed. Without the header nothing changes.
"""

import contextlib
import json
import re
import sqlite3
from unittest.mock import patch

import pytest

from app import household
from app.database import get_db
from app.services import fill_sessions as fs
from app.services import locations as location_svc
from app.services import upc as upc_svc
from tests.conftest import _insert_item
from tests.test_board_games import CASCADIA_EAN, CATAN_EAN, board_game_stubs  # noqa: F401  (fixture)

CODE = "9780306406157"
MANUAL = "/api/items/manual"
PICK = "/api/board-games/add"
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


def _headers(sid, key=KEY_A):
    return {"X-Shelf-Fill-Session": str(sid), "X-Shelf-Fill-Key": key}


def _save_anyway(client, shelf, headers=None, code=CODE, **form):
    """What the not_found card's Save anyway button posts from Shelf Fill."""
    data = {"isbn": code, "media_type": "book", "unresolved": "1", "location_id": shelf, **form}
    return client.post(MANUAL, data=data, headers=headers or {})


def _pick(client, shelf, headers=None, **form):
    """What the board-game choice card posts for a scanned barcode."""
    data = {"bgg_id": 2, "upc": CASCADIA_EAN, "location_id": shelf, **form}
    return client.post(PICK, data=data, headers=headers or {})


def _entries():
    return _raw("SELECT * FROM fill_entries ORDER BY id")


def _items():
    return _raw("SELECT * FROM items ORDER BY id")


def _no_position(sid):
    with _conn() as db:
        return fs.panel(db, fs.get_session(db, sid))["no_position"]


def _assert_one_added(sid, shelf):
    [entry] = _entries()
    [item] = _items()
    assert (entry["result"], entry["item_id"], entry["location_id"]) == ("added", item["id"], shelf)
    copy = _raw("SELECT * FROM item_copies WHERE id = ?", (entry["copy_id"],))[0]
    assert (copy["item_id"], copy["position_order"]) == (item["id"], None)
    assert _no_position(sid) == 1
    return entry


class TestRecorded:
    def test_save_anyway_is_one_added_entry_without_a_position(
            self, editor_client, shelf, session):
        resp = _save_anyway(editor_client, shelf, _headers(session))
        assert resp.status_code == 200
        assert 'data-scan-status="added"' in resp.text
        _assert_one_added(session, shelf)

    def test_a_board_game_pick_is_one_added_entry_without_a_position(
            self, editor_client, shelf, session, board_game_stubs):  # noqa: F811
        resp = _pick(editor_client, shelf, _headers(session))
        assert 'data-scan-status="added"' in resp.text
        entry = _assert_one_added(session, shelf)
        assert entry["barcode"] == CASCADIA_EAN

    def test_save_anyway_promoting_a_wishlisted_item_is_added(
            self, editor_client, db, shelf, session):
        # Codex R4: the duplicate branch files nothing new but buys the item.
        item_id = _insert_item(db, title="Wanted", isbn=CODE, owned=0, wishlisted=1)
        db.commit()
        _save_anyway(editor_client, shelf, _headers(session))
        [entry] = _entries()
        assert (entry["result"], entry["item_id"]) == ("added", item_id)

    def test_a_board_game_pick_promoting_a_wishlisted_game_is_added(
            self, editor_client, db, shelf, session, board_game_stubs):  # noqa: F811
        item_id = _insert_item(db, title="Wanted", media_type="board_game",
                               upc=upc_svc.normalize_upc(CASCADIA_EAN), owned=0, wishlisted=1)
        db.commit()
        _pick(editor_client, shelf, _headers(session))
        [entry] = _entries()
        assert (entry["result"], entry["item_id"]) == ("added", item_id)

    def test_a_plain_duplicate_records_nothing(self, editor_client, db, shelf, session):
        _insert_item(db, title="Owned", isbn=CODE)
        db.commit()
        resp = _save_anyway(editor_client, shelf, _headers(session))
        assert 'data-scan-status="duplicate"' in resp.text
        assert _entries() == []

    def test_the_automatic_board_game_match_is_placed_and_recorded_once(
            self, editor_client, shelf, session, board_game_stubs):  # noqa: F811
        # Codex R3: `_file_game` serves Shelf Fill's own scan too; it must not
        # take the key, or the placement rolls back as a replay.
        resp = editor_client.post(
            "/api/shelf-fill/scan", headers=_headers(session),
            data={"isbn": CATAN_EAN, "location_id": shelf, "media_type": "board_game"})
        assert resp.status_code == 200
        [entry] = _entries()
        copy = _raw("SELECT * FROM item_copies WHERE id = ?", (entry["copy_id"],))[0]
        assert copy["position_order"] == 1
        assert _no_position(session) == 0


class TestNoSession:
    def test_without_the_header_nothing_is_recorded(
            self, editor_client, shelf, session, board_game_stubs):  # noqa: F811
        saved = _save_anyway(editor_client, shelf)
        picked = _pick(editor_client, shelf)
        for resp in (saved, picked):
            assert 'data-scan-status="added"' in resp.text
            assert "fill-session" not in resp.text
        assert len(_items()) == 2
        assert _entries() == []


def _assert_refusal_toast(resp, route, sentence):
    """Save anyway says the refusal in a toast too; a board-game pick does not."""
    if route == "pick":
        assert "HX-Trigger" not in resp.headers
        return
    assert json.loads(resp.headers["HX-Trigger"]) == {
        "showToast": {"message": sentence, "type": "error"}}


class TestRefusals:
    def _assert_refused(self, resp, *, reopen):
        assert resp.status_code == 200
        assert "nothing was filed" in resp.text
        assert ("/reopen" in resp.text) is reopen
        assert _items() == []
        assert _entries() == []

    @pytest.mark.parametrize("route", ["save", "pick"])
    def test_a_finished_session_files_nothing(
            self, editor_client, shelf, session, board_game_stubs, route):  # noqa: F811
        with _conn() as c:
            fs.finish(c, session)
        post = _save_anyway if route == "save" else _pick
        resp = post(editor_client, shelf, _headers(session))
        self._assert_refused(resp, reopen=True)
        _assert_refusal_toast(resp, route, "This session is finished, so nothing was filed.")

    @pytest.mark.parametrize("route", ["save", "pick"])
    def test_a_deleted_session_files_nothing(
            self, editor_client, shelf, session, board_game_stubs, route):  # noqa: F811
        with _conn() as c:
            fs.delete_session(c, session)
        post = _save_anyway if route == "save" else _pick
        resp = post(editor_client, shelf, _headers(session))
        self._assert_refused(resp, reopen=False)
        _assert_refusal_toast(resp, route, "This session no longer exists, so nothing was filed.")

    def test_the_scan_routes_send_no_toast(self, editor_client, shelf, session):
        # The page words a scan's card itself, so a header would say it twice (G62).
        bad = editor_client.post("/api/scan", data={"isbn": "9780306406158"})
        with _conn() as c:
            fs.finish(c, session)
        finished = editor_client.post(
            "/api/shelf-fill/scan", headers=_headers(session),
            data={"isbn": CODE, "location_id": shelf, "media_type": "book"})
        for resp, sentence in ((bad, "Invalid ISBN"), (finished, "nothing was filed")):
            assert sentence in resp.text
            assert "HX-Trigger" not in resp.headers

    @pytest.mark.parametrize("module", ["items", "items_board_games"])
    def test_a_finished_session_refuses_before_the_insert(
            self, editor_client, shelf, session, board_game_stubs, module):  # noqa: F811
        # The rollback alone would hide a late check: the funnel must not run.
        with _conn() as c:
            fs.finish(c, session)
        post = _save_anyway if module == "items" else _pick
        with patch(f"app.routers.{module}.insert_item") as insert:
            self._assert_refused(post(editor_client, shelf, _headers(session)), reopen=True)
        insert.assert_not_called()

    def test_a_failed_record_leaves_no_item(self, editor_client, shelf, session):
        # G118: the entry fails after the insert, and the insert goes with it.
        locked = sqlite3.OperationalError("database is locked")
        with patch.object(fs, "record", side_effect=locked), \
                pytest.raises(sqlite3.OperationalError):
            _save_anyway(editor_client, shelf, _headers(session))
        assert _items() == []
        _save_anyway(editor_client, shelf, _headers(session))
        assert len(_items()) == 1 and len(_entries()) == 1


class TestRepeatedKey:
    @pytest.mark.parametrize("route", ["save", "pick"])
    def test_the_same_key_twice_is_one_entry_and_one_item(
            self, editor_client, shelf, session, board_game_stubs, route):  # noqa: F811
        post = _save_anyway if route == "save" else _pick
        post(editor_client, shelf, _headers(session))
        again = post(editor_client, shelf, _headers(session))
        assert again.status_code == 200
        assert 'id="fill-session-counts"' in again.text
        assert len(_entries()) == 1 and len(_items()) == 1

    def test_a_title_only_retry_files_no_second_item(self, editor_client, shelf, session):
        # The key is read before the duplicate guard (codex R4): a manual add
        # with no barcode has no guard to stop it.
        data = {"title": "No Barcode", "media_type": "book", "location_id": shelf}
        for _ in range(2):
            editor_client.post(MANUAL, data=data, headers=_headers(session))
        assert len(_items()) == 1 and len(_entries()) == 1

    def test_a_new_key_is_a_new_entry(self, editor_client, db, shelf, session):
        _save_anyway(editor_client, shelf, _headers(session, KEY_A))
        _save_anyway(editor_client, shelf, _headers(session, KEY_B), code="9780441013593")
        assert [e["result"] for e in _entries()] == ["added", "added"]


class TestResolve:
    def _defer(self, user_id, sid, shelf, code=CODE):
        with _conn(user_id) as db:
            return fs.defer(db, fs.get_session(db, sid), key="key-deferdeferdefer",
                            barcode=code, location_id=shelf)

    def test_save_anyway_with_fill_entry_resolves_it(
            self, editor_client, editor_user, shelf, session):
        entry_id = self._defer(editor_user["id"], session, shelf)
        _save_anyway(editor_client, shelf, _headers(session), fill_entry=str(entry_id))
        [entry] = _entries()
        [item] = _items()
        assert (entry["id"], entry["result"], entry["item_id"]) == (entry_id, "added", item["id"])
        assert entry["resolved_at"] is not None

    def test_a_board_game_pick_with_fill_entry_resolves_it(
            self, editor_client, editor_user, shelf, session, board_game_stubs):  # noqa: F811
        entry_id = self._defer(editor_user["id"], session, shelf, CASCADIA_EAN)
        _pick(editor_client, shelf, _headers(session), fill_entry=str(entry_id))
        [entry] = _entries()
        assert (entry["id"], entry["result"]) == (entry_id, "added")

    def test_a_decided_entry_files_nothing(self, editor_client, editor_user, shelf, session):
        entry_id = self._defer(editor_user["id"], session, shelf)
        with _conn(editor_user["id"]) as db:
            fs.remove_entry(db, fs.get_session(db, session), entry_id)
        resp = _save_anyway(editor_client, shelf, _headers(session), fill_entry=str(entry_id))
        assert "Already decided" in resp.text
        assert _items() == [] and _entries() == []


# ── Review fixes (cataloging-sessions diff review) ──────────────────────────

def _oob_tag(text, element_id):
    found = re.search(rf'<div id="{element_id}"[^>]*>', text)
    return found.group(0) if found else None


class TestRepliesCarryThePanel:
    """codex-B4: a recorded shared filing answers with the counts and the
    panel out of band, stamped with the request's sequence, as Shelf Fill's
    own replies do. Without the header the card is unchanged."""

    def test_save_anyway_carries_counts_and_panel(self, editor_client, shelf, session):
        resp = _save_anyway(editor_client, shelf, {**_headers(session), "X-Shelf-Fill-Seq": "7"})
        for element_id in ("fill-session-counts", "fill-session-panel"):
            tag = _oob_tag(resp.text, element_id)
            assert tag and 'hx-swap-oob="true"' in tag and 'data-fill-seq="7"' in tag
        assert "1 added" in resp.text and 'data-scan-status="added"' in resp.text

    def test_a_resolving_save_anyway_takes_the_decision_off_the_panel(
            self, editor_client, editor_user, shelf, session):
        entry_id = TestResolve()._defer(editor_user["id"], session, shelf)
        resp = _save_anyway(editor_client, shelf, _headers(session), fill_entry=str(entry_id))
        assert "0 to decide" in resp.text and "1 added" in resp.text
        assert "data-fill-result=\"deferred\"" not in resp.text

    def test_a_promoting_save_anyway_carries_the_panel(self, editor_client, db, shelf, session):
        _insert_item(db, title="Wanted", isbn=CODE, owned=0, wishlisted=1)
        db.commit()
        resp = _save_anyway(editor_client, shelf, _headers(session))
        assert _oob_tag(resp.text, "fill-session-counts") and "1 added" in resp.text

    def test_a_board_game_pick_carries_the_panel(
            self, editor_client, shelf, session, board_game_stubs):  # noqa: F811
        resp = _pick(editor_client, shelf, {**_headers(session), "X-Shelf-Fill-Seq": "9"})
        tag = _oob_tag(resp.text, "fill-session-panel")
        assert tag and 'data-fill-seq="9"' in tag and "1 added" in resp.text

    def test_without_the_header_the_card_is_unchanged(self, editor_client, shelf):
        resp = _save_anyway(editor_client, shelf)
        assert 'data-scan-status="added"' in resp.text
        assert "fill-session-counts" not in resp.text and "fill-session-panel" not in resp.text


class TestPromotionIsShelved:
    """codex-B7: a wishlisted item the filing buys goes onto the card's shelf,
    so the entry names a shelf that holds its copy."""

    def _assert_on_shelf(self, item_id, shelf):
        [entry] = _entries()
        assert (entry["result"], entry["item_id"], entry["location_id"]) == ("added", item_id, shelf)
        [item] = _raw("SELECT owned, location_id FROM items WHERE id = ?", (item_id,))
        assert (item["owned"], item["location_id"]) == (1, shelf)
        assert entry["copy_id"] is not None
        [copy] = _raw("SELECT item_id, location_id FROM item_copies WHERE id = ?",
                      (entry["copy_id"],))
        assert (copy["item_id"], copy["location_id"]) == (item_id, shelf)

    def test_save_anyway(self, editor_client, db, shelf, session):
        item_id = _insert_item(db, title="Wanted", isbn=CODE, owned=0, wishlisted=1)
        db.commit()
        _save_anyway(editor_client, shelf, _headers(session))
        self._assert_on_shelf(item_id, shelf)

    def test_a_board_game_pick(self, editor_client, db, shelf, session, board_game_stubs):  # noqa: F811
        item_id = _insert_item(db, title="Wanted", media_type="board_game",
                               upc=upc_svc.normalize_upc(CASCADIA_EAN), owned=0, wishlisted=1)
        db.commit()
        _pick(editor_client, shelf, _headers(session))
        self._assert_on_shelf(item_id, shelf)


class TestResumeDefaults:
    """codex-B10: the entry and the session take the request's tags and the
    picker's type and platform the card carried, not the session's old ones."""

    def _resumes_with(self, tags, media_type, platform):
        [entry] = _entries()
        [s] = _raw("SELECT tags, media_type, platform FROM fill_sessions")
        assert (entry["tags"], entry["media_type"], entry["platform"]) == (tags, media_type, platform)
        assert (s["tags"], s["media_type"], s["platform"]) == (tags, media_type, platform)

    def test_save_anyway(self, editor_client, shelf, session):
        _save_anyway(editor_client, shelf, _headers(session), tags="Fresh",
                     fill_media_type="video_game", fill_platform="PC")
        self._resumes_with("Fresh", "video_game", "PC")

    def test_a_board_game_pick(self, editor_client, shelf, session, board_game_stubs):  # noqa: F811
        _pick(editor_client, shelf, _headers(session), tags="Fresh",
              fill_media_type="board_game", fill_platform="")
        self._resumes_with("Fresh", "board_game", "")

    def test_without_the_picker_the_session_keeps_its_type(self, editor_client, shelf, session):
        _save_anyway(editor_client, shelf, _headers(session), tags="Fresh")
        self._resumes_with("Fresh", "auto", "")
