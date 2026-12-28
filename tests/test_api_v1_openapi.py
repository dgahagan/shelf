"""The v1-only schema document, and FastAPI's own docs routes turned off.

FastAPI's default `/openapi.json` listed every internal `/api` route — a
contract nobody keeps — and `/docs`/`/redoc` loaded CDN scripts the CSP
blocks. Only `/api/v1/openapi.json` remains, listing only v1.
"""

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
