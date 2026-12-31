"""The v1-only schema document, and FastAPI's own docs routes turned off.

FastAPI's default `/openapi.json` listed every internal `/api` route — a
contract nobody keeps — and `/docs`/`/redoc` loaded CDN scripts the CSP
blocks. Only `/api/v1/openapi.json` remains, listing only v1.
"""

import json
import re

import pytest

from app.browse_filters import FILTERS
from app.services import api_tokens
from tests.test_features_gate import assert_json_403, off

SCHEMA = "/api/v1/openapi.json"
DATA_ROUTES = {
    "/api/v1/stats", "/api/v1/items", "/api/v1/items/{item_id}",
    "/api/v1/items/{item_id}/cover", "/api/v1/loans", "/api/v1/series", "/api/v1/upcoming",
    "/api/v1/scan", "/api/v1/locations", "/api/v1/token", "/api/v1/borrowers",
    "/api/v1/items/{item_id}/lend", "/api/v1/items/{item_id}/return",
}


@pytest.fixture
def token(client, viewer_user, db):
    created = api_tokens.create(db, viewer_user["id"], "schema", household_id=1)
    db.execute("COMMIT")
    client.cookies.clear()
    return {"Authorization": f"Bearer {created['token']}"}


@pytest.mark.parametrize("path", ["/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"])
def test_fastapis_default_docs_routes_are_gone(admin_client, path):
    assert admin_client.get(path, follow_redirects=False).status_code == 404


def test_a_token_reads_the_v1_schema(client, token):
    resp = client.get(SCHEMA, headers=token)
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    doc = resp.json()
    assert doc["openapi"].startswith("3.")
    assert doc["info"]["version"] == "1"
    assert set(doc["paths"]) == DATA_ROUTES
    assert all(path.startswith("/api/v1/") for path in doc["paths"])


def test_the_schema_declares_the_bearer_scheme(client, token):
    doc = client.get(SCHEMA, headers=token).json()
    assert doc["components"]["securitySchemes"]["bearer"] == {"type": "http", "scheme": "bearer"}
    assert doc["security"] == [{"bearer": []}]


def test_the_list_route_documents_every_filter(client, token):
    doc = client.get(SCHEMA, headers=token).json()
    params = {p["name"]: p for p in doc["paths"]["/api/v1/items"]["get"]["parameters"]}
    expected = {f.name for f in FILTERS if f.condition is not None or f.widens} | {"sort", "page", "per_page"}
    assert set(params) == expected
    assert "include_sublocations" in expected
    assert params["include_sublocations"]["description"] == (
        "1 also matches the places below location_filter. Any other value is ignored."
    )


def test_the_scan_modes_are_an_enum(client, token):
    doc = client.get(SCHEMA, headers=token).json()
    mode = doc["components"]["schemas"]["ScanRequest"]["properties"]["mode"]
    assert (mode["type"], mode["default"]) == ("string", "add")
    assert mode["enum"] == ["add", "wishlist", "move", "lookup", "lend", "return"]


def test_each_route_lists_the_refusals_it_sends(client, token):
    doc = client.get(SCHEMA, headers=token).json()
    listed = {path: {code for code in op["responses"] if code != "200"}
              for path, ops in doc["paths"].items() for op in ops.values()}
    always = {"401", "403", "429"}
    item = always | {"404", "422"}
    assert listed == {
        **{path: always for path in DATA_ROUTES},
        "/api/v1/items": always | {"422"},
        "/api/v1/items/{item_id}": item,
        "/api/v1/items/{item_id}/cover": item,
        "/api/v1/scan": always | {"400", "422"},
        "/api/v1/items/{item_id}/lend": item | {"400"},
        "/api/v1/items/{item_id}/return": item,
    }
    # Every $ref resolves, and FastAPI's own 422 shape, which v1 never sends, is gone.
    assert "HTTPValidationError" not in doc["components"]["schemas"]
    for ref in re.findall(r'"#/components/schemas/([^"]+)"', json.dumps(doc)):
        assert ref in doc["components"]["schemas"]


def test_real_refusals_match_the_error_schema(client, viewer_user, token):
    doc = client.get(SCHEMA, headers=token).json()
    error = doc["components"]["schemas"]["Error"]
    refused = [client.get("/api/v1/token", headers={"Authorization": "Bearer nope"}),
               client.post("/api/v1/scan", json={"code": "1"}, headers=token),
               client.get("/api/v1/items/999999", headers=token),
               client.get("/api/v1/items/abc", headers=token),
               client.get("/api/v1/items?colour=red", headers=token),
               client.get("/api/v1/nothing", headers=token)]
    off("lending")
    refused.append(client.get("/api/v1/loans", headers=token))
    assert [r.status_code for r in refused] == [401, 403, 404, 422, 422, 404, 403]
    for resp in refused:
        body = resp.json()
        assert set(error["required"]) <= set(body) <= set(error["properties"]), body
        assert body["ok"] is False and body["error"] in error["properties"]["error"]["enum"]


def test_servers_follows_the_base_path(client, token, monkeypatch):
    import app.config
    from app.routers import api_v1

    assert "servers" not in client.get(SCHEMA, headers=token).json()
    monkeypatch.setattr(app.config, "BASE_PATH", "/ingress/test")
    monkeypatch.setattr(api_v1, "_SCHEMA", None)
    assert client.get(SCHEMA, headers=token).json()["servers"] == [{"url": "/ingress/test"}]


def test_the_schema_is_gated_by_api(client, token):
    off("api")
    assert_json_403(client.get(SCHEMA, headers=token), "api", "API tokens")


def test_head_is_200(client, token):
    assert client.head(SCHEMA, headers=token).status_code == 200


def test_no_credential_is_a_v1_401(client, viewer_user):
    client.cookies.clear()
    resp = client.get(SCHEMA, follow_redirects=False)
    assert resp.status_code == 401
    assert resp.json()["error"] == "unauthorized"


def test_the_schema_route_is_matched_first():
    """G119: nothing earlier in the table claims /api/v1/openapi.json."""
    from starlette.routing import Match

    from app.main import app

    scope = {"type": "http", "path": SCHEMA, "method": "GET"}
    first = next(r for r in app.router.routes if r.matches(scope)[0] == Match.FULL)
    assert first.name == "openapi_schema"


def test_operation_ids_are_unique_and_head_is_left_out(client, token):
    """GET+HEAD routes share an operationId in FastAPI; a client generator
    refuses a duplicate. HEAD is implicit for every GET, so it is omitted."""
    doc = client.get(SCHEMA, headers=token).json()
    ids = [op["operationId"] for ops in doc["paths"].values() for op in ops.values()]
    assert len(ids) == len(set(ids))
    writes = {"/api/v1/scan", "/api/v1/items/{item_id}/lend", "/api/v1/items/{item_id}/return"}
    assert {path: set(ops) for path, ops in doc["paths"].items()} == {
        path: {"post"} if path in writes else {"get"} for path in DATA_ROUTES}
