"""Write tokens on `/api/v1`: scanning, and what stays refused."""

import pytest

from app.services import api_tokens
from tests.conftest import _insert_borrower, _insert_item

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
def test_a_private_item_is_only_already_in_the_library(client, db, writer, mode, trashed):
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
        "item_id": None, "title": None, "authors": None,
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


def test_a_write_token_reaches_nothing_outside_v1(client, writer):
    resp = client.post("/api/scan", data={"isbn": ISBN}, headers=writer, follow_redirects=False)
    assert resp.status_code != 200


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_other_methods_stay_refused(client, writer, method):
    assert client.request(method, SCAN, headers=writer).status_code == 403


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
