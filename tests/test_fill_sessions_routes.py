"""The Shelf Fill session routes (plan cataloging-sessions T7).

Editor-only and gated on the Shelf Fill feature. A missing session, or another
library's id, answers 404 with a toast (G145); a correctable refusal answers
200 with the message inline.
"""

import contextlib
import json

import pytest
from starlette.routing import Match

from app import household
from app.database import get_db
from app.services import fill_sessions as fs
from app.services import locations as location_svc
from tests.test_features_gate import off

BASE = "/api/shelf-fill/sessions"
KEY = "key-aaaaaaaaaaaaaaaa"


@contextlib.contextmanager
def _conn(user_id=None, hid=1):
    with household.household_scope(hid), household.user_scope(user_id), get_db() as db:
        yield db
        db.commit()


def _raw(sql, params=()):
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(sql, params)]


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


@pytest.fixture
def theirs(db):
    """A session and a put-aside entry in library 2."""
    with household.household_scope(None), get_db() as c:
        c.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        loc = c.execute("INSERT INTO locations (name, label, household_id) "
                        "VALUES ('Theirs', 'Theirs', 2)").lastrowid
        c.commit()
    with _conn(hid=2) as c:
        sid = fs.create_session(c, name="Theirs", location_id=loc)
        entry = fs.defer(c, fs.get_session(c, sid), key="t" * 16, barcode="THEIRS",
                         location_id=loc)
    return {"session": sid, "entry": entry}


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]


def _defer(client, sid, isbn="9780306406157", key=KEY, **form):
    return client.post(f"{BASE}/{sid}/defer", data={"isbn": isbn, **form},
                       headers={"X-Shelf-Fill-Key": key})


def test_start_redirects_to_the_session(editor_client, shelf):
    resp = editor_client.post(BASE, data={"location_id": str(shelf), "name": "Mine"})
    assert resp.status_code == 200
    rows = _raw("SELECT id, name, location_id FROM fill_sessions")
    assert rows == [(rows[0][0], "Mine", shelf)]
    assert resp.headers["HX-Redirect"] == f"/shelf-fill?session={rows[0][0]}"


def test_start_with_no_name_takes_the_default(editor_client, shelf):
    editor_client.post(BASE, data={"location_id": str(shelf)})
    assert _raw("SELECT name FROM fill_sessions")[0][0].startswith("Room / Shelf 9 · ")


@pytest.mark.parametrize("loc", ["", "0", "999", "abc"])
def test_start_without_a_real_shelf_is_a_404_toast(editor_client, loc):
    resp = editor_client.post(BASE, data={"location_id": loc})
    assert resp.status_code == 404 and _toast(resp)["type"] == "error"
    assert _raw("SELECT COUNT(*) FROM fill_sessions") == [(0,)]


def test_start_on_another_librarys_shelf_is_missing(editor_client, theirs):
    loc = _raw("SELECT id FROM locations WHERE household_id = 2")[0][0]
    resp = editor_client.post(BASE, data={"location_id": str(loc)})
    assert resp.status_code == 404
    assert _raw("SELECT COUNT(*) FROM fill_sessions WHERE household_id = 1") == [(0,)]


def test_list_shows_open_before_finished(editor_client, shelf, editor_user):
    with _conn(editor_user["id"]) as db:
        old = fs.create_session(db, name="Old one", location_id=shelf)
        fs.finish(db, old)
        fs.create_session(db, name="New one", location_id=shelf)
    resp = editor_client.get(BASE)
    assert resp.status_code == 200
    assert resp.text.index("New one") < resp.text.index("Old one")
    assert 'data-fill-state="finished"' in resp.text


def test_the_panel_pages_with_an_offset(editor_client, session):
    with _conn() as db:
        s = fs.get_session(db, session)
        for n in range(fs.PANEL_PAGE + 3):
            fs.defer(db, s, key=f"key-{n:016d}", barcode=f"B{n:04d}", location_id=None)
    first = editor_client.get(f"{BASE}/{session}/panel")
    assert 'id="fill-session-panel"' in first.text and "data-fill-more" in first.text
    more = editor_client.get(f"{BASE}/{session}/panel?offset={fs.PANEL_PAGE}")
    assert 'id="fill-session-panel"' not in more.text
    assert more.text.count("data-fill-entry=") == 3


def test_rename(editor_client, session):
    resp = editor_client.post(f"{BASE}/{session}/rename", data={"name": "  Renamed  "})
    assert resp.status_code == 200 and "Renamed" in resp.text
    assert _raw("SELECT name FROM fill_sessions") == [("Renamed",)]


def test_rename_to_nothing_answers_inline(editor_client, session):
    resp = editor_client.post(f"{BASE}/{session}/rename", data={"name": "   "})
    assert resp.status_code == 200 and "data-fill-rename-error" in resp.text
    assert _raw("SELECT name FROM fill_sessions") == [("Evening",)]


def test_finish_says_how_many_are_left_to_decide(editor_client, session):
    _defer(editor_client, session)
    resp = editor_client.post(f"{BASE}/{session}/finish")
    assert resp.status_code == 200
    assert "1 scan is still to decide" in _toast(resp)["message"]
    assert _raw("SELECT finished_at IS NOT NULL FROM fill_sessions") == [(1,)]


def test_finish_with_nothing_open_has_no_count(editor_client, session):
    resp = editor_client.post(f"{BASE}/{session}/finish")
    assert "still to decide" not in _toast(resp)["message"]


def test_reopen(editor_client, session):
    editor_client.post(f"{BASE}/{session}/finish")
    resp = editor_client.post(f"{BASE}/{session}/reopen")
    assert resp.status_code == 200
    assert _raw("SELECT finished_at FROM fill_sessions") == [(None,)]


def test_delete_removes_the_session_and_its_entries(editor_client, session):
    _defer(editor_client, session)
    resp = editor_client.delete(f"{BASE}/{session}")
    assert resp.status_code == 200 and "1 scan to decide" in _toast(resp)["message"]
    assert _raw("SELECT COUNT(*) FROM fill_sessions") == [(0,)]
    assert _raw("SELECT COUNT(*) FROM fill_entries") == [(0,)]


def test_defer_stores_the_barcode_and_renders_the_put_aside_card(editor_client, session, shelf):
    resp = _defer(editor_client, session, location_id=str(shelf), media_type="book")
    assert resp.status_code == 200
    assert 'data-scan-status="put_aside"' in resp.text
    assert 'class="scan-result' in resp.text
    assert 'id="fill-session-counts"' in resp.text and 'hx-swap-oob="true"' in resp.text
    assert "1 to decide" in resp.text
    assert _raw("SELECT barcode, result, location_id, item_id FROM fill_entries") == [
        ("9780306406157", "deferred", shelf, None)]
    assert _raw("SELECT COUNT(*) FROM items") == [(0,)]


def test_defer_twice_with_one_key_records_once(editor_client, session):
    _defer(editor_client, session)
    resp = _defer(editor_client, session)
    assert resp.status_code == 200 and 'data-scan-status="put_aside"' in resp.text
    assert _raw("SELECT COUNT(*) FROM fill_entries") == [(1,)]


def test_defer_into_a_finished_session_is_refused_inline(editor_client, session):
    editor_client.post(f"{BASE}/{session}/finish")
    resp = _defer(editor_client, session)
    assert resp.status_code == 200
    assert "data-fill-refusal" in resp.text and 'data-scan-status="error"' in resp.text
    assert "Reopen" in resp.text
    assert _raw("SELECT COUNT(*) FROM fill_entries") == [(0,)]


def test_defer_with_no_barcode_is_refused_inline(editor_client, session):
    resp = _defer(editor_client, session, isbn="  ")
    assert resp.status_code == 200 and "data-fill-refusal" in resp.text
    assert _raw("SELECT COUNT(*) FROM fill_entries") == [(0,)]


def test_remove_drops_a_put_aside_entry_and_refreshes_the_counts(editor_client, session):
    _defer(editor_client, session)
    entry = _raw("SELECT id FROM fill_entries")[0][0]
    resp = editor_client.post(f"{BASE}/{session}/entries/{entry}/remove")
    assert resp.status_code == 200
    assert "0 to decide" in resp.text and 'hx-swap-oob="true"' in resp.text
    assert _raw("SELECT COUNT(*) FROM fill_entries") == [(0,)]


def test_remove_of_a_decided_entry_changes_nothing(editor_client, session):
    _defer(editor_client, session)
    entry = _raw("SELECT id FROM fill_entries")[0][0]
    editor_client.post(f"{BASE}/{session}/entries/{entry}/remove")
    resp = editor_client.post(f"{BASE}/{session}/entries/{entry}/remove")
    assert resp.status_code == 200 and _toast(resp)["type"] == "info"


def test_remove_from_a_stale_page_of_a_finished_session_keeps_the_entry(editor_client, session):
    """codex-M6: Remove needs an open session, as Defer does; the reply's toast
    says why and its panel is the finished one, with no Remove."""
    _defer(editor_client, session)
    entry = _raw("SELECT id FROM fill_entries")[0][0]
    editor_client.post(f"{BASE}/{session}/finish")
    resp = editor_client.post(f"{BASE}/{session}/entries/{entry}/remove")
    assert resp.status_code == 200
    assert _toast(resp)["type"] == "error" and "finished" in _toast(resp)["message"]
    assert 'id="fill-session-panel"' in resp.text and "/remove" not in resp.text
    assert _raw("SELECT id, result FROM fill_entries") == [(entry, "deferred")]


def test_a_filed_entry_is_not_removable(editor_client, session, db):
    from tests.conftest import _insert_item
    item = _insert_item(db, isbn="9780000000301")
    db.commit()
    with _conn() as c:
        entry = fs.record(c, fs.get_session(c, session), key="f" * 16, barcode="x",
                          location_id=None, result="added", item_id=item)
    resp = editor_client.post(f"{BASE}/{session}/entries/{entry}/remove")
    assert resp.status_code == 200 and "HX-Trigger" in resp.headers
    assert _raw("SELECT COUNT(*) FROM fill_entries") == [(1,)]


# ── Roles, other libraries, the feature flag ────────────────────────────────

def _every_route(session, entry):
    s = f"{BASE}/{session}"
    return [
        ("POST", BASE, {"location_id": "1"}),
        ("GET", BASE, None),
        ("GET", f"{s}/panel", None),
        ("POST", f"{s}/rename", {"name": "x"}),
        ("POST", f"{s}/finish", None),
        ("POST", f"{s}/reopen", None),
        ("DELETE", s, None),
        ("POST", f"{s}/defer", {"isbn": "123"}),
        ("POST", f"{s}/entries/{entry}/remove", None),
    ]


def test_a_viewer_is_refused_everywhere(viewer_client, session):
    entry = 1
    for method, path, data in _every_route(session, entry):
        resp = viewer_client.request(method, path, data=data, follow_redirects=False)
        assert resp.status_code == 403, (method, path, resp.status_code)
    assert _raw("SELECT name, finished_at FROM fill_sessions") == [("Evening", None)]


def test_anonymous_requests_go_to_login(client, admin_user, session):
    for method, path, data in _every_route(session, 1):
        resp = client.request(method, path, data=data, follow_redirects=False)
        assert resp.status_code == 303 and resp.headers["location"] == "/login", (method, path)


def test_another_librarys_ids_are_missing_everywhere(editor_client, theirs):
    sid, entry = theirs["session"], theirs["entry"]
    before = (_raw("SELECT * FROM fill_sessions"), _raw("SELECT * FROM fill_entries"))
    for method, path, data in _every_route(sid, entry)[2:]:
        resp = editor_client.request(method, path, data=data)
        assert resp.status_code == 404, (method, path, resp.status_code)
        assert _toast(resp)["type"] == "error"
    assert (_raw("SELECT * FROM fill_sessions"), _raw("SELECT * FROM fill_entries")) == before


def test_a_missing_entry_in_my_session_is_not_another_librarys(editor_client, session, theirs):
    resp = editor_client.post(f"{BASE}/{session}/entries/{theirs['entry']}/remove")
    assert resp.status_code == 200 and _toast(resp)["type"] == "info"
    assert _raw("SELECT COUNT(*) FROM fill_entries WHERE household_id = 2") == [(1,)]


def test_the_routes_are_gated_on_the_feature(editor_client, session):
    off("shelf_fill")
    for method, path, data in _every_route(session, 1):
        resp = editor_client.request(method, path, data=data, headers={"HX-Request": "true"},
                                     follow_redirects=False)
        assert resp.status_code == 403, (method, path, resp.status_code)
        assert "Shelf Fill" in json.loads(resp.headers["HX-Trigger"])["showToast"]["message"]
    assert _raw("SELECT name, finished_at FROM fill_sessions") == [("Evening", None)]


def test_the_static_paths_win_over_the_session_id_paths():
    from app.main import app

    def first(method, path):
        scope = {"type": "http", "method": method, "path": path, "root_path": "", "headers": []}
        for route in app.router.routes:
            if route.matches(scope)[0] == Match.FULL:
                return route.endpoint
    from app.routers import fill_sessions as routes
    assert first("GET", BASE) is routes.list_sessions
    assert first("POST", BASE) is routes.start_session
    assert first("GET", f"{BASE}/5/panel") is routes.session_panel
    assert first("DELETE", f"{BASE}/5") is routes.delete_session
    assert first("POST", f"{BASE}/5/entries/7/remove") is routes.remove_entry
