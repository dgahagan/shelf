"""Write tokens on `/api/v1`: scanning, and what stays refused."""

import pytest

from app.routers import items_common
from app.services import api_tokens, provider_result
from tests.conftest import _add_member, _insert_borrower, _insert_item, _insert_location
from tests.test_features_gate import assert_json_403, off

ISBN = "9780000000026"
SCAN = "/api/v1/scan"


def _token(db, user, *, can_write):
    raw = api_tokens.create(db, user["id"], "app", household_id=1, can_write=can_write)["token"]
    db.execute("COMMIT")
    return {"Authorization": f"Bearer {raw}"}


def _scan(client, headers, mode="lookup", **extra):
    return client.post(SCAN, json={"code": ISBN, "mode": mode, **extra}, headers=headers)


@pytest.fixture
def writer(client, editor_user, db):
    client.cookies.clear()
    return _token(db, editor_user, can_write=True)


def test_a_read_token_cannot_scan(client, editor_user, db):
    headers = _token(db, editor_user, can_write=False)
    client.cookies.clear()
    resp = _scan(client, headers)
    # 403, not 401: the token is good, so an app must not drop it as revoked.
    assert resp.status_code == 403
    assert (resp.json()["error"], resp.json()["ok"]) == ("forbidden", False)
    assert resp.headers["cache-control"] == "no-store"


def test_a_viewers_write_token_cannot_scan(client, viewer_user, db):
    headers = _token(db, viewer_user, can_write=True)
    client.cookies.clear()
    assert _scan(client, headers).status_code == 403


# Demoted, the token is read-only (403); removed from the library, it is dead (401).
@pytest.mark.parametrize("change,status", [
    ("UPDATE household_members SET role = 'viewer' WHERE user_id = ?", 403),
    ("DELETE FROM household_members WHERE user_id = ?", 401),
])
def test_an_owner_who_loses_the_role_loses_the_write(client, editor_user, db, writer, change, status):
    assert _scan(client, writer).status_code == 200
    db.execute(change, (editor_user["id"],))
    db.commit()
    assert _scan(client, writer).status_code == status


def test_lookup_finds_an_owned_book_without_a_csrf_token(client, db, writer):
    item_id = _insert_item(db, title="Dune", isbn=ISBN)
    db.execute("COMMIT")
    client.cookies.clear()
    body = _scan(client, writer).json()
    assert (body["ok"], body["status"], body["item_id"], body["title"]) == (True, "found", item_id, "Dune")


@pytest.mark.parametrize("trashed", [False, True])
@pytest.mark.parametrize("mode", ["add", "wishlist", "move", "lookup", "lend", "return"])
def test_a_private_item_is_only_already_in_the_library(client, db, writer, monkeypatch, mode, trashed):
    async def lookup(isbn13, hc_token, client, *, google_api_key=None):
        # An item in Trash is not seen before the lookup.
        meta = {"title": "Secret Diary"}
        return meta, "openlibrary", {}, provider_result.found("openlibrary", meta)

    monkeypatch.setattr(items_common, "_lookup_metadata", lookup)
    item_id = _insert_item(db, title="Secret Diary", isbn=ISBN)
    db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (item_id,))
    if trashed:
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item_id,))
    db.commit()
    before = tuple(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())
    client.cookies.clear()
    resp = _scan(client, writer, mode)
    # A move moves nothing, so it must not answer `ok`.
    ok, status = (False, "not_changed") if mode in ("move", "lend", "return") else (True, "duplicate")
    assert resp.json() == {
        "ok": ok, "status": status, "message": "Already in the library",
        "item_id": None, "title": None, "authors": None, "owned": None,
    }
    assert "Secret" not in resp.text
    assert tuple(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()) == before
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1


def test_a_signed_in_member_still_sees_a_private_item(editor_client, db):
    item_id = _insert_item(db, title="Secret Diary", isbn=ISBN)
    db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (item_id,))
    db.commit()
    body = editor_client.post(SCAN, json={"code": ISBN, "mode": "lookup"}).json()
    assert (body["item_id"], body["title"]) == (item_id, "Secret Diary")


def test_a_cookie_post_still_needs_its_csrf_token(editor_client):
    editor_client.cookies.delete("csrf_token")
    assert editor_client.post(SCAN, json={"code": ISBN, "mode": "lookup"}).status_code == 403


def test_a_cross_site_bearer_post_is_refused(client, writer):
    assert _scan(client, {**writer, "Origin": "https://evil.example"}).status_code == 403


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/scan"), ("POST", "/api/items/manual"), ("POST", "/api/tokens"), ("DELETE", "/api/items/1"),
    ("POST", "/api/v10/scan"), ("POST", "/api/v1x"), ("GET", "/api/tokens"), ("GET", "/browse")])
def test_a_write_token_reaches_nothing_outside_v1(client, db, writer, method, path):
    _insert_item(db, title="Dune", isbn=ISBN)
    db.commit()
    before = db.execute("SELECT COUNT(*) FROM api_tokens").fetchone()[0]
    # The matching CSRF pair, so that Auth is what refuses and not the check behind it.
    client.cookies.set("csrf_token", "same")
    resp = client.request(method, path, headers={**writer, "X-CSRF-Token": "same"}, follow_redirects=False)
    assert (resp.status_code, resp.headers["location"]) == (303, "/login")
    assert db.execute("SELECT COUNT(*) FROM items_live").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM api_tokens").fetchone()[0] == before


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_other_methods_stay_refused(client, writer, method):
    resp = client.request(method, SCAN, headers=writer)
    assert (resp.status_code, resp.json()["error"]) == (403, "forbidden")
    # Not "may not make changes": this token may.
    assert resp.json()["message"] == "Only GET, HEAD and POST are accepted with a bearer token"


def test_a_wrong_token_is_still_unauthorized(client):
    client.cookies.clear()
    resp = _scan(client, {"Authorization": "Bearer shelf_wrong"})
    assert resp.status_code == 401


def test_an_unknown_body_field_is_refused_and_nothing_is_filed(client, db, writer):
    # A misspelt `mode` must not fall back to `add`.
    resp = client.post(SCAN, json={"code": ISBN, "mod": "lookup"}, headers=writer)
    assert resp.status_code == 422
    assert (resp.json()["error"], resp.json()["parameter"]) == ("invalid_parameter", "mod")
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


@pytest.mark.parametrize("mode", ["inventory", "quick_rate"])
def test_a_mode_this_route_does_not_offer_is_refused(client, writer, mode):
    assert _scan(client, writer, mode).status_code == 422


def test_the_token_route_mints_a_write_token(editor_client):
    made = editor_client.post("/api/tokens", data={"name": "phone", "can_write": "1"}).json()
    assert made["can_write"] is True
    plain = editor_client.post("/api/tokens", data={"name": "dash"}).json()
    assert plain["can_write"] is False


def test_token_info_says_whether_it_may_write(client, editor_user, db):
    write = _token(db, editor_user, can_write=True)
    read = _token(db, editor_user, can_write=False)
    client.cookies.clear()
    assert client.get("/api/v1/token", headers=write).json() == {"can_write": True}
    assert client.get("/api/v1/token", headers=read).json() == {"can_write": False}


@pytest.mark.parametrize("has_column", [True, False])
def test_migration_154_runs_with_or_without_the_column(tmp_path, has_column):
    from app import database

    path = tmp_path / "old.db"
    database.prepare_database(path)
    with database.get_db(path) as db:
        db.execute("DELETE FROM schema_version WHERE version = 154")
        if not has_column:
            db.execute("ALTER TABLE api_tokens DROP COLUMN can_write")
    database.prepare_database(path)
    with database.get_db(path) as db:
        assert "can_write" in [r["name"] for r in db.execute("PRAGMA table_info(api_tokens)")]
        assert db.execute("SELECT 1 FROM schema_version WHERE version = 154").fetchone()


def test_every_status_the_scan_names_is_documented():
    from pathlib import Path

    from app.routers import api_v1_write

    doc = Path(__file__).resolve().parents[1].joinpath("docs", "API.md").read_text()
    for status, ok in api_v1_write.STATUSES.items():
        assert f"| `{status}` | `{str(ok).lower()}` |" in doc, status


@pytest.mark.parametrize("status,ok", [("not_owned", False), ("in_trash", False),
                                       ("legacy_incomplete", False), ("found", True),
                                       ("something_new", False)])
def test_ok_follows_the_status(status, ok):
    from types import SimpleNamespace

    from app.routers import api_v1_write

    card = SimpleNamespace(template=SimpleNamespace(name="fragments/scan_result.html"),
                           context={"status": status})
    answer = api_v1_write._from_card(card)
    assert answer["ok"] is ok
    assert answer["status"] == (status if status in api_v1_write.STATUSES else "error")


def test_media_type_defaults_to_auto():
    from app.routers import api_v1_write

    assert api_v1_write.ScanRequest(code=ISBN).media_type == "auto"


def test_auto_is_accepted(client, writer):
    assert _scan(client, writer, media_type="auto").status_code == 200


@pytest.mark.parametrize("body", [{}, {"code": ""}, {"code": ISBN, "location_id": "x"}])
def test_a_body_that_does_not_validate_uses_the_v1_error(client, writer, body):
    resp = client.post(SCAN, json=body, headers=writer)
    assert resp.status_code == 422
    assert resp.json()["error"] == "invalid_parameter"
    assert resp.headers["cache-control"] == "no-store"


def test_every_refusal_is_not_stored(client, viewer_client, writer):
    for resp in (viewer_client.post(SCAN, json={"code": ISBN}),
                 client.post(SCAN, content=b"{", headers={**writer, "Content-Type": "application/json"}),
                 client.put(SCAN, headers=writer),
                 client.post(SCAN, json={"code": ISBN, "mode": "nope"}, headers=writer),
                 _scan(client, {**writer, "Origin": "https://evil.example"}),
                 client.post("/api/v1/items/999999/return", headers=writer)):
        assert resp.status_code >= 400
        assert resp.headers["cache-control"] == "no-store"


def test_a_viewer_cannot_make_a_write_token(viewer_client):
    made = viewer_client.post("/api/tokens", data={"name": "phone", "can_write": "1"}).json()
    assert made["ok"] is False
    assert "token" not in made


def test_lend_then_return_by_item_id(client, db, writer):
    item_id = _insert_item(db, title="Dune", isbn=None)
    borrower_id = _insert_borrower(db, name="Sam")
    db.execute("COMMIT")
    client.cookies.clear()
    lend = f"/api/v1/items/{item_id}/lend"
    assert client.post(lend, json={"borrower_id": borrower_id}, headers=writer).json()["status"] == "checked_out"
    again = client.post(lend, json={"borrower_id": borrower_id}, headers=writer)
    assert again.json()["status"] == "already_checked_out"
    back = client.post(f"/api/v1/items/{item_id}/return", headers=writer)
    assert back.json()["status"] == "returned"


def test_lend_refuses_an_unknown_body_field(client, db, writer):
    item_id = _insert_item(db, title="Dune", isbn=None)
    borrower_id = _insert_borrower(db, name="Sam")
    db.execute("COMMIT")
    client.cookies.clear()
    resp = client.post(f"/api/v1/items/{item_id}/lend", headers=writer,
                       json={"borrower_id": borrower_id, "due": "2027-01-01"})
    assert (resp.status_code, resp.json()["parameter"]) == (422, "due")
    assert db.execute("SELECT COUNT(*) FROM checkouts").fetchone()[0] == 0


@pytest.mark.parametrize("action", ["lend", "return"])
def test_a_private_item_cannot_be_reached_by_id(client, db, writer, action):
    item_id = _insert_item(db, title="Secret Diary", isbn=None)
    borrower_id = _insert_borrower(db, name="Sam")
    db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (item_id,))
    db.commit()
    client.cookies.clear()
    resp = client.post(f"/api/v1/items/{item_id}/{action}",
                       json={"borrower_id": borrower_id}, headers=writer)
    assert resp.status_code == 404
    assert "Secret" not in resp.text
    assert db.execute("SELECT COUNT(*) FROM checkouts").fetchone()[0] == 0


def test_borrowers_are_for_a_write_token_only(client, db, editor_user):
    _insert_borrower(db, name="Sam")
    write = _token(db, editor_user, can_write=True)
    read = _token(db, editor_user, can_write=False)
    client.cookies.clear()
    body = client.get("/api/v1/borrowers", headers=write).json()
    assert [b["name"] for b in body["borrowers"]] == ["Sam"]
    refused = client.get("/api/v1/borrowers", headers=read)
    assert refused.status_code == 403
    assert refused.json()["error"] == "forbidden"
    assert refused.headers["cache-control"] == "no-store"


# --- what an app is told (messages and `owned`) --------------------------------

def _from_scan_card(status, **context):
    from types import SimpleNamespace

    from app.routers import api_v1_write

    return api_v1_write._from_card(SimpleNamespace(
        template=SimpleNamespace(name="fragments/scan_result.html"), context={"status": status, **context}))


@pytest.mark.parametrize("state,later", [(None, False), ("no_credential", False), ("no_provider", False),
                                         ("rejected", True), ("quota", True), ("offline", True),
                                         ("unavailable", True)])
def test_not_found_never_points_at_the_web_form(state, later):
    answer = _from_scan_card("not_found", message="Not found — add manually below", enrich_status=state)
    assert "below" not in answer["message"]
    assert "in Shelf" in answer["message"]
    assert ("Try again later" in answer["message"]) is later


@pytest.mark.parametrize("status", ["film_choice", "music_choice", "legacy_ambiguous"])
def test_a_choice_says_where_to_make_it(status):
    answer = _from_scan_card(status, message="Pick one below")
    assert (answer["status"], answer["ok"]) == ("needs_choice", False)
    assert "Scan page" in answer["message"] and "below" not in answer["message"]


def test_an_unknown_book_barcode_answers_in_words_for_an_app(client, db, writer, monkeypatch):
    from unittest.mock import AsyncMock

    from app.services import provider_result
    monkeypatch.setattr("app.routers.items_common._lookup_metadata", AsyncMock(
        return_value=(None, "manual", {}, provider_result.no_match("openlibrary"))))
    monkeypatch.setattr("app.routers.items_common._fetch_preview_cover", AsyncMock(return_value=None))
    body = _scan(client, writer, "add").json()
    assert body["status"] == "not_found"
    assert body["message"] == "Shelf found no record for this barcode. You can add it by hand in Shelf."


def test_a_magazine_barcode_needs_the_scan_page(client, db, writer, monkeypatch):
    """Its card is a form from another template."""
    from types import SimpleNamespace

    async def candidate(*args):
        return SimpleNamespace(template=SimpleNamespace(name="fragments/periodical_scan_result.html"), context={})

    monkeypatch.setattr("app.routers.periodicals.render_scan_candidate", candidate)
    body = client.post(SCAN, json={"code": "9770317847001", "mode": "add"}, headers=writer).json()
    assert body["status"] == "needs_choice" and body["message"]
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


def test_an_item_in_trash_says_so_in_words(client, db, writer):
    item_id = _insert_item(db, title="Dune", isbn=ISBN)
    db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item_id,))
    db.commit()
    body = _scan(client, writer, "lookup").json()
    assert (body["status"], body["ok"], body["owned"]) == ("in_trash", False, None)
    assert "in Trash" in body["message"]


def test_an_old_book_barcode_asks_for_its_other_digits(client, writer):
    from tests.test_legacy_book_scan import KRISTY_UPC5

    body = client.post(SCAN, json={"code": KRISTY_UPC5[:12], "mode": "add"}, headers=writer).json()
    assert body["status"] == "legacy_incomplete"
    assert "5 digits" in body["message"]


@pytest.mark.parametrize("owned", [True, False])
def test_lookup_says_whether_the_item_is_owned(client, db, writer, owned):
    _insert_item(db, title="Dune", isbn=ISBN, owned=int(owned), wishlisted=not owned)
    db.commit()
    body = _scan(client, writer, "lookup").json()
    assert (body["status"], body["ok"], body["owned"]) == ("found", True, owned)


def test_only_a_lookup_answers_owned(client, db, writer):
    _insert_item(db, title="Dune", isbn=ISBN)
    db.commit()
    body = _scan(client, writer, "add").json()
    assert (body["status"], body["owned"]) == ("duplicate", None)


# --- refusals ------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/api/v1/items/abc", "/api/v1/items/1.5/cover"])
def test_a_read_with_an_id_that_is_no_number_uses_the_v1_error(client, writer, path):
    resp = client.get(path, headers=writer)
    assert resp.status_code == 422
    assert resp.json() == {"error": "invalid_parameter", "parameter": "item_id", "ok": False,
                           "message": "Invalid value: item_id"}
    assert resp.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("action", ["lend", "return"])
def test_a_write_with_an_id_that_is_no_number_uses_the_v1_error(client, writer, action):
    resp = client.post(f"/api/v1/items/abc/{action}", json={"borrower_id": 1}, headers=writer)
    assert (resp.status_code, resp.json()["parameter"]) == (422, "item_id")


@pytest.mark.parametrize("fixture", ["viewer_client", "cookieless"])
def test_a_refused_role_is_json_for_a_page_request_too(request, client, db, editor_user, fixture):
    """0.180.0 sends a plain form below its role to a page; a v1 request keeps its JSON."""
    headers = {"Accept": "text/html,*/*;q=0.8", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "same-origin"}
    if fixture == "viewer_client":
        client = request.getfixturevalue("viewer_client")
    else:
        headers.update(_token(db, editor_user, can_write=False))
        client.cookies.clear()
    resp = client.get("/api/v1/borrowers", headers=headers, follow_redirects=False)
    assert resp.status_code == 403
    assert resp.json() == {"error": "forbidden", "ok": False, "message": "Forbidden"}
    assert "set-cookie" not in resp.headers


def test_a_plain_form_outside_v1_still_gets_the_page_with_the_reason(viewer_client):
    from urllib.parse import unquote

    from app import next_page

    resp = viewer_client.post("/api/items/1/checkout", data={"borrower_id": "1"},
                              headers={"Accept": "text/html,*/*;q=0.8"}, follow_redirects=False)
    assert (resp.status_code, resp.headers["location"]) == (303, "/login")
    assert "Your role in this library" in unquote(resp.cookies.get(next_page.COOKIE))


# --- lending -------------------------------------------------------------------

@pytest.mark.parametrize("ids,code", [({"isbn": ISBN}, ISBN), ({"isbn": None, "upc": "0012345678905"}, "0012345678905"),
                                      ({"isbn": None}, "")])
def test_a_loan_by_id_is_logged_with_the_barcode(client, db, writer, ids, code):
    item_id = _insert_item(db, title="Dune", **ids)
    borrower_id = _insert_borrower(db, name="Sam")
    db.commit()
    client.post(f"/api/v1/items/{item_id}/lend", json={"borrower_id": borrower_id}, headers=writer)
    client.post(f"/api/v1/items/{item_id}/return", headers=writer)
    rows = [tuple(r) for r in db.execute("SELECT mode, result, isbn FROM scan_log ORDER BY id")]
    assert rows == [("lend", "checked_out", code), ("return", "returned", code)]


def test_a_loan_from_the_api_has_no_due_date(client, db, writer):
    item_id = _insert_item(db, title="Dune", isbn=ISBN)
    borrower_id = _insert_borrower(db, name="Sam")
    db.commit()
    assert _scan(client, writer, "lend", borrower_id=borrower_id).json()["status"] == "checked_out"
    loan = db.execute("SELECT item_id, due_date FROM checkouts").fetchone()
    assert tuple(loan) == (item_id, None)


def test_returning_what_is_not_lent(client, db, writer):
    item_id = _insert_item(db, title="Dune", isbn=ISBN)
    db.commit()
    for resp in (client.post(f"/api/v1/items/{item_id}/return", headers=writer), _scan(client, writer, "return")):
        body = resp.json()
        assert (resp.status_code, body["status"], body["ok"]) == (200, "not_checked_out", False)


def test_with_lending_off(client, db, writer):
    item_id = _insert_item(db, title="Dune", isbn=ISBN)
    borrower_id = _insert_borrower(db, name="Sam")
    db.commit()
    off("lending")
    base = f"/api/v1/items/{item_id}"
    assert_json_403(client.post(f"{base}/lend", json={"borrower_id": borrower_id}, headers=writer), "lending", "Lending")
    assert_json_403(client.post(f"{base}/return", headers=writer), "lending", "Lending")
    assert_json_403(client.get("/api/v1/borrowers", headers=writer), "lending", "Lending")
    for mode in ("lend", "return"):
        body = _scan(client, writer, mode, borrower_id=borrower_id).json()
        assert (body["status"], body["ok"]) == ("error", False)
        assert "Lending is turned off" in body["message"]
    assert db.execute("SELECT COUNT(*) FROM checkouts").fetchone()[0] == 0


# --- one library, one person ---------------------------------------------------

@pytest.fixture
def second_library(db):
    """Library 2, with a book, a place and a borrower of its own."""
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    ids = {
        "item": db.execute("INSERT INTO items (title, isbn, household_id) VALUES ('Elsewhere', ?, 2) "
                           "RETURNING id", (ISBN,)).fetchone()[0],
        "location": db.execute("INSERT INTO locations (name, label, household_id) VALUES ('Far', 'Far', 2) "
                               "RETURNING id").fetchone()[0],
        "borrower": db.execute("INSERT INTO borrowers (name, household_id) VALUES ('Stranger', 2) "
                               "RETURNING id").fetchone()[0],
    }
    db.commit()
    return ids


def _library(db, household_id):
    return [tuple(r) for r in db.execute(
        "SELECT * FROM items WHERE household_id = ? ORDER BY id", (household_id,))]


def test_an_item_of_another_library_is_not_there(client, db, writer, second_library):
    before = _library(db, 2)
    borrower_id = _insert_borrower(db, name="Sam")
    shelf = _insert_location(db, name="Hall")
    db.commit()
    for mode in ("lookup", "move", "lend", "return"):
        resp = _scan(client, writer, mode, borrower_id=borrower_id, location_id=shelf)
        assert resp.json()["status"] == "not_owned", mode
        assert "Elsewhere" not in resp.text and "Second" not in resp.text
    for action in ("lend", "return"):
        resp = client.post(f"/api/v1/items/{second_library['item']}/{action}",
                           json={"borrower_id": borrower_id}, headers=writer)
        assert resp.status_code == 404
    assert _library(db, 2) == before
    assert db.execute("SELECT COUNT(*) FROM checkouts").fetchone()[0] == 0


def test_a_borrower_or_a_place_of_another_library_is_refused(client, db, writer, second_library):
    item_id = _insert_item(db, title="Dune", isbn=ISBN)
    db.commit()
    answers = [
        client.post(f"/api/v1/items/{item_id}/lend", json={"borrower_id": second_library["borrower"]}, headers=writer),
        _scan(client, writer, "lend", borrower_id=second_library["borrower"]),
        _scan(client, writer, "move", location_id=second_library["location"]),
    ]
    for resp in answers:
        assert (resp.status_code, resp.json()["status"], resp.json()["ok"]) == (200, "error", False)
        assert "Stranger" not in resp.text and "Far" not in resp.text
    assert db.execute("SELECT COUNT(*) FROM checkouts").fetchone()[0] == 0
    assert db.execute("SELECT location_id FROM items WHERE id = ?", (item_id,)).fetchone()[0] is None
    for path, name in (("borrowers", "Stranger"), ("locations", "Far")):
        assert name not in client.get(f"/api/v1/{path}", headers=writer).text


def test_a_token_writes_to_its_own_library_whatever_the_browser_shows(client, db, editor_user, second_library):
    """The owner is in both libraries and their browser shows the second one."""
    from app import household
    from app.auth import create_token

    _add_member(db, editor_user["id"], 2, "owner")
    headers = _token(db, editor_user, can_write=True)
    mine = _insert_item(db, title="Dune", isbn=ISBN)
    borrower_id = _insert_borrower(db, name="Sam")
    db.commit()
    client.cookies.set("access_token", create_token(
        editor_user["id"], editor_user["username"], editor_user["role"], editor_user["display_name"]))
    client.cookies.set(household.LIBRARY_COOKIE, "2")
    assert "Elsewhere" in client.get("/api/v1/items").text  # the cookie alone reads library 2
    body = _scan(client, headers, "lend", borrower_id=borrower_id).json()
    assert (body["status"], body["item_id"]) == ("checked_out", mine)
    assert [r[0] for r in db.execute("SELECT item_id FROM checkouts")] == [mine]


def test_a_cookie_beside_the_bearer_lends_no_rights_and_no_name(client, db, admin_client, editor_user, viewer_user):
    """An owner's cookie rides along: the token's own person and role count."""
    item_id = _insert_item(db, title="Dune", isbn=ISBN)
    borrower_id = _insert_borrower(db, name="Sam")
    db.commit()
    read_only = _token(db, viewer_user, can_write=True)
    assert _scan(admin_client, read_only, "lend", borrower_id=borrower_id).status_code == 403
    assert admin_client.get("/api/v1/borrowers", headers=read_only).status_code == 403
    write = _token(db, editor_user, can_write=True)
    assert _scan(admin_client, write, "lend", borrower_id=borrower_id).json()["status"] == "checked_out"
    assert tuple(db.execute("SELECT item_id, lent_by FROM checkouts").fetchone()) == (item_id, editor_user["id"])


def test_a_private_disc_of_another_type_stops_a_product_barcode(client, db, writer):
    """docs/API.md: a product barcode is looked up whatever the type."""
    _insert_item(db, title="Secret Film", isbn=None, upc="0012345678905", media_type="dvd")
    db.execute("UPDATE items SET visibility = 'private'")
    db.commit()
    resp = client.post(SCAN, headers=writer,
                       json={"code": "012345678905", "mode": "add", "media_type": "video_game"})
    assert (resp.json()["status"], resp.json()["item_id"]) == ("duplicate", None)
    assert "Secret" not in resp.text
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1


# --- a private item beside one of yours ----------------------------------------

UPC = "0012345678905"
ALL_MODES = ["add", "wishlist", "move", "lookup", "lend", "return"]


def _hide(db, item_id, *, trashed=False):
    db.execute("UPDATE items SET visibility = 'private', deleted_at = CASE WHEN ? THEN datetime('now') END "
               "WHERE id = ?", (trashed, item_id))
    db.commit()


def _row(db, item_id):
    return tuple(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())


@pytest.mark.parametrize("private_in_trash", [False, True])
@pytest.mark.parametrize("mine_in_trash", [False, True])
@pytest.mark.parametrize("ids", [{"isbn": ISBN}, {"isbn": None, "upc": UPC}])
@pytest.mark.parametrize("mode", ALL_MODES)
def test_a_private_item_changes_no_answer_about_yours(client, db, writer, mode, ids, mine_in_trash, private_in_trash,
                                                      monkeypatch):
    """The answers are the ones the token gets once the private item is gone."""
    from unittest.mock import AsyncMock

    from app.services import provider_result, upcitemdb
    monkeypatch.setattr("app.routers.items_common._lookup_metadata", AsyncMock(
        return_value=(None, "manual", {}, provider_result.no_match("openlibrary"))))
    monkeypatch.setattr("app.routers.items_common._fetch_preview_cover", AsyncMock(return_value=None))
    monkeypatch.setattr(upcitemdb, "lookup", AsyncMock(return_value=provider_result.no_match("upcitemdb")))
    kinds = ("audiobook", "book") if ids["isbn"] else ("video_game", "dvd")
    secret = _insert_item(db, title="Secret Diary", media_type=kinds[0], **ids)
    _hide(db, secret, trashed=private_in_trash)
    mine = _insert_item(db, title="Dune", media_type=kinds[1], authors="Frank Herbert", **ids)
    if mine_in_trash:
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (mine,))
    extra = {"borrower_id": _insert_borrower(db, name="Sam"), "location_id": _insert_location(db, name="Hall")}
    db.commit()
    before = _row(db, secret)

    def scan():
        return client.post(SCAN, json={"code": ids["isbn"] or UPC, "mode": mode, **extra}, headers=writer)

    beside = scan()
    assert "Secret" not in beside.text
    assert _row(db, secret) == before
    body = beside.json()
    if mine_in_trash and ids["isbn"] is None and mode in ("add", "wishlist") and not private_in_trash:
        # docs/API.md: a private disc still stops a product barcode here.
        assert (body["status"], body["item_id"]) == ("duplicate", None)
        return
    if mine_in_trash:
        assert (body["status"], body["title"]) == ("in_trash", "Dune")
    else:
        assert body["status"] == {"lookup": "found", "move": "moved", "lend": "checked_out",
                                  "return": "not_checked_out"}.get(mode, "duplicate")
        assert (body["item_id"], body["title"], body["authors"]) == (mine, "Dune", "Frank Herbert")
    # Undo, take the private one away and ask again.
    db.execute("DELETE FROM checkouts")
    db.execute("DELETE FROM items WHERE id = ?", (secret,))
    db.execute("UPDATE items SET location_id = NULL WHERE id = ?", (mine,))
    db.execute("DELETE FROM item_copies")
    db.commit()
    assert scan().json() == body


def test_a_loan_by_id_is_returned_by_scan_beside_a_private_item(client, db, writer):
    _hide(db, _insert_item(db, title="Secret Diary", isbn=ISBN, media_type="audiobook"))
    mine = _insert_item(db, title="Dune", isbn=ISBN)
    borrower_id = _insert_borrower(db, name="Sam")
    db.commit()
    lent = client.post(f"/api/v1/items/{mine}/lend", json={"borrower_id": borrower_id}, headers=writer).json()
    back = _scan(client, writer, "return").json()
    assert (lent["status"], back["status"], back["item_id"]) == ("checked_out", "returned", mine)


def test_a_wish_is_bought_beside_a_private_item_stored_under_the_isbn10(client, db, writer):
    """Both are books: two spellings of one ISBN are two rows to the database."""
    from app.services import isbn as isbn_svc

    _hide(db, _insert_item(db, title="Secret Diary", isbn=ISBN))
    mine = _insert_item(db, title="Dune", isbn=isbn_svc.canonical_isbn_pair(ISBN)[1], owned=0, wishlisted=True)
    db.commit()
    body = _scan(client, writer, "add").json()
    assert (body["status"], body["item_id"]) == ("promoted", mine)


def test_a_wish_with_two_copies_is_bought_at_the_shelf_of_the_second(client, db, writer):
    first, second = _insert_location(db, name="Attic"), _insert_location(db, name="Hall")
    wish = _insert_item(db, title="Dune", isbn=ISBN, owned=0, wishlisted=True, location_id=first)
    db.executemany("INSERT INTO item_copies (item_id, copy_number, is_primary, location_id) "
                   "VALUES (?, ?, ?, ?)", [(wish, 1, 1, first), (wish, 2, 0, second)])
    db.commit()
    assert _scan(client, writer, "add", location_id=second).json()["status"] == "promoted"
    assert [tuple(row) for row in db.execute(
        "SELECT is_primary, location_id FROM item_copies ORDER BY copy_number")] == [(0, first), (1, second)]


@pytest.mark.parametrize("mode", ALL_MODES)
def test_your_item_wins_over_the_label_of_a_private_copy(client, db, writer, mode):
    secret = _insert_item(db, title="Secret Diary", isbn=None)
    db.execute("INSERT INTO item_copies (item_id, copy_number, is_primary, copy_barcode) VALUES (?, 1, 1, ?)",
               (secret, ISBN))
    _hide(db, secret)
    alone = _scan(client, writer, mode)
    assert alone.json()["status"] == ("not_changed" if mode in ("move", "lend", "return") else "duplicate")
    assert alone.json()["item_id"] is None and "Secret" not in alone.text
    mine = _insert_item(db, title="Dune", isbn=ISBN)
    extra = {"borrower_id": _insert_borrower(db, name="Sam"), "location_id": _insert_location(db, name="Hall")}
    db.commit()
    body = _scan(client, writer, mode, **extra).json()
    assert body["item_id"] == mine, body


def test_a_session_still_finds_the_older_item(editor_client, db):
    """Only a token looks past a private item: its person sees both."""
    secret = _insert_item(db, title="Secret Diary", isbn=ISBN)
    _hide(db, secret)
    db.execute("UPDATE items SET media_type = 'audiobook' WHERE id = ?", (secret,))
    _insert_item(db, title="Dune", isbn=ISBN)
    db.commit()
    assert editor_client.post(SCAN, json={"code": ISBN, "mode": "lookup"}).json()["item_id"] == secret


# --- a book in Trash that no source knows --------------------------------------

@pytest.fixture
def unknown_book(monkeypatch):
    from unittest.mock import AsyncMock

    from app.services import provider_result

    def answer(record):
        monkeypatch.setattr("app.routers.items_common._lookup_metadata",
                            AsyncMock(return_value=(None, "manual", {}, record)))

    monkeypatch.setattr("app.routers.items_common._fetch_preview_cover", AsyncMock(return_value=None))
    answer(provider_result.no_match("openlibrary"))
    return answer


@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize("media_type", ["book", "comic"])
@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_an_unknown_book_in_trash_says_so(client, db, writer, unknown_book, mode, media_type, offline):
    from app.services import provider_result
    if offline:
        unknown_book(provider_result.transport_failed("openlibrary"))
    item_id = _insert_item(db, title="Dune", isbn=ISBN, media_type=media_type)
    db.execute("UPDATE items SET deleted_at = datetime('now')")
    db.commit()
    before = _row(db, item_id)
    body = _scan(client, writer, mode).json()
    assert body == _scan(client, writer, "lookup").json()
    assert (body["status"], body["ok"], body["title"]) == ("in_trash", False, "Dune")
    assert _row(db, item_id) == before


@pytest.mark.parametrize("media_type,status", [("book", "duplicate"), ("audiobook", "not_found")])
@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_an_unknown_private_book_in_trash_keeps_its_secret(client, db, writer, unknown_book, mode, media_type, status):
    """One of another type does not stop yours, so it is not mentioned either."""
    _hide(db, _insert_item(db, title="Secret Diary", isbn=ISBN, media_type=media_type), trashed=True)
    resp = _scan(client, writer, mode)
    body = resp.json()
    assert (body["status"], body["item_id"], body["title"]) == (status, None, None)
    assert "Secret" not in resp.text and "Trash" not in resp.text


@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_the_scan_page_says_it_too_and_offers_restore(editor_client, db, unknown_book, mode):
    item_id = _insert_item(db, title="Dune", isbn=ISBN)
    db.execute("UPDATE items SET deleted_at = datetime('now')")
    db.commit()
    page = editor_client.post("/api/scan", data={"isbn": ISBN, "media_type": "auto", "mode": mode}).text
    assert 'data-scan-status="in_trash"' in page
    assert f"/api/trash/items/{item_id}/restore" in page


@pytest.fixture(params=["ebook", "audiobook"])
def other_type_in_trash(db, unknown_book, request):
    _insert_item(db, title="Dune", isbn=ISBN, media_type=request.param)
    db.execute("UPDATE items SET deleted_at = datetime('now')")
    db.commit()


@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_an_ebook_in_trash_does_not_hide_the_form_for_the_book(editor_client, other_type_in_trash, mode):
    page = editor_client.post("/api/scan", data={"isbn": ISBN, "media_type": "auto", "mode": mode}).text
    assert 'data-scan-status="not_found"' in page and "/api/items/manual" in page


@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_an_ebook_in_trash_is_not_the_book_for_a_token(client, writer, other_type_in_trash, mode):
    assert _scan(client, writer, mode).json()["status"] == "not_found"


@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_a_private_book_holds_its_place_beside_your_audiobook(client, db, writer, unknown_book, mode):
    """docs/API.md, Private items: the second exception."""
    mine = _insert_item(db, title="Dune", isbn=ISBN, media_type="audiobook")
    _hide(db, _insert_item(db, title="Secret Diary", isbn=ISBN))
    resp = _scan(client, writer, mode)
    assert (resp.json()["status"], resp.json()["item_id"]) == ("duplicate", None)
    assert "Secret" not in resp.text
    assert _scan(client, writer, "lookup").json()["item_id"] == mine


# --- authors -------------------------------------------------------------------

def test_an_answer_about_a_known_item_names_its_authors(client, db, writer):
    _insert_item(db, title="Dune", isbn=ISBN, authors="Frank Herbert", owned=0, wishlisted=True)
    borrower_id = _insert_borrower(db, name="Sam")
    db.commit()
    seen = [_scan(client, writer, mode, borrower_id=borrower_id).json()
            for mode in ("wishlist", "add", "return", "lend", "lend")]
    assert [(b["status"], b["authors"]) for b in seen] == [
        (status, "Frank Herbert") for status in
        ("duplicate", "promoted", "not_checked_out", "checked_out", "already_checked_out")]
