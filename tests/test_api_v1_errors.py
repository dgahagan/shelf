"""Every refusal under `/api/v1` has `ok`, `error` and `message` (docs/API.md, Errors)."""

from pathlib import Path

import pytest

from tests.test_api_v1_write import SCAN, _token, writer  # noqa: F401 — a fixture


@pytest.mark.parametrize("method,path,body,status,error,detail", [
    ("GET", "/api/v1/nothing", None, 404, "not_found", "Not Found"),
    ("POST", "/api/v1/nothing", b"{}", 404, "not_found", "Not Found"),
    ("GET", "/api/v1", None, 404, "not_found", "Not Found"),
    ("POST", "/api/v1/items", b"{}", 405, "method_not_allowed", "Method Not Allowed"),
    ("GET", SCAN, None, 405, "method_not_allowed", "Method Not Allowed"),
    ("POST", SCAN, b'{"code": "\xff\xfe"}', 400, "bad_request", "There was an error parsing the body"),
])
def test_a_refusal_before_any_route_has_the_v1_shape(client, writer, method, path, body, status, error, detail):  # noqa: F811
    resp = client.request(method, path, content=body, headers={**writer, "Content-Type": "application/json"})
    assert resp.status_code == status
    answer = resp.json()
    assert (answer["ok"], answer["error"], answer["detail"]) == (False, error, detail)
    assert answer["message"]
    assert resp.headers["cache-control"] == "no-store"
    if status == 405:
        assert resp.headers["allow"]


def test_a_very_deep_body_has_the_v1_shape(client, writer):  # noqa: F811
    resp = client.post(SCAN, content=b"[" * 100_000, headers={**writer, "Content-Type": "application/json"})
    assert resp.status_code in (400, 422)
    assert resp.json()["ok"] is False and resp.json()["error"] and resp.json()["message"]


def test_other_addresses_keep_fastapis_shape(admin_client):
    assert admin_client.get("/api/nothing").json() == {"detail": "Not Found"}


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_a_call_from_another_site_is_refused_in_the_v1_shape(client, writer, method):  # noqa: F811
    path = SCAN if method == "POST" else "/api/v1/token"
    resp = client.request(method, path, headers={**writer, "Origin": "https://evil.example"})
    assert resp.status_code == 403
    assert resp.json() == {"error": "forbidden", "ok": False, "message": "Cross-site request refused"}


def test_a_session_without_its_csrf_token_is_refused_in_the_v1_shape(editor_client):
    editor_client.cookies.delete("csrf_token")
    resp = editor_client.post(SCAN, json={"code": "9780000000026"})
    assert (resp.status_code, resp.json()["error"], resp.json()["message"]) == (403, "forbidden", "CSRF token missing")


def test_an_account_deleted_during_the_request_is_unauthorized(client, db, writer, monkeypatch):  # noqa: F811
    from app import live_user
    from tests.conftest import _insert_borrower, _insert_item

    item_id, borrower_id = _insert_item(db, title="Dune"), _insert_borrower(db, name="Sam")
    db.commit()

    def gone(*_args):
        raise live_user.UserGone(1)

    monkeypatch.setattr(live_user, "require_live_user", gone)
    resp = client.post(f"/api/v1/items/{item_id}/lend", json={"borrower_id": borrower_id}, headers=writer)
    assert resp.status_code == 401
    assert (resp.json()["error"], resp.json()["ok"]) == ("unauthorized", False)
    assert resp.headers["www-authenticate"] == "Bearer"


def test_the_error_table_names_every_error():
    from app.routers import api_v1

    doc = Path(__file__).resolve().parents[1].joinpath("docs", "API.md").read_text()
    table = doc.split("## Errors")[1].split("\n## ")[0]
    for error in api_v1._ERROR_SCHEMA["properties"]["error"]["enum"]:
        assert f"| `{error}` |" in table, error
    for status in (400, 401, 403, 404, 405, 413, 422, 429, 500):
        assert f"| `{status}` |" in table, status
