"""#281: a path id SQLite cannot store answers 404, not a 500.

`app/row_ids.py` declares the bound; `app.main`'s `RequestValidationError`
handler turns a path range error into the same 404 as an unknown id. Every
other validation error keeps FastAPI's 422.
"""

import asyncio
import json
import logging

import pytest
from fastapi.exceptions import RequestValidationError
from starlette.requests import Request

from app.row_ids import SQLITE_INT_MAX, SQLITE_INT_MIN, fits_sqlite_int

HX = {"HX-Request": "true"}
NOT_FOUND_TOAST = json.dumps({"showToast": {"message": "Not found", "type": "error"}})
OUT_OF_RANGE = [2 ** 63, -(2 ** 63) - 1]


@pytest.mark.parametrize("n,fits", [
    (SQLITE_INT_MAX, True),
    (SQLITE_INT_MAX + 1, False),
    (SQLITE_INT_MIN, True),
    (SQLITE_INT_MIN - 1, False),
])
def test_fits_sqlite_int_at_each_bound(n, fits):
    assert SQLITE_INT_MAX == 2 ** 63 - 1
    assert SQLITE_INT_MIN == -(2 ** 63)
    assert fits_sqlite_int(n) is fits


@pytest.mark.parametrize("path", [
    "/api/library/members/{n}/remove",
    "/api/library/invites/{n}/revoke",
])
@pytest.mark.parametrize("n", OUT_OF_RANGE)
def test_an_unstorable_path_id_answers_404_with_a_toast(admin_client, caplog, path, n):
    with caplog.at_level(logging.ERROR):
        resp = admin_client.post(path.format(n=n), headers=HX)
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert resp.status_code == 404
    assert resp.headers["HX-Trigger"] == NOT_FOUND_TOAST
    assert resp.json() == {"ok": False, "message": "Not found"}


def test_a_non_numeric_path_id_still_answers_422(admin_client):
    resp = admin_client.post("/api/library/members/abc/remove", headers=HX)
    assert resp.status_code == 422
    assert "HX-Trigger" not in resp.headers
    assert resp.json()["detail"][0]["type"] == "int_parsing"


def test_a_static_segment_that_falls_into_a_dynamic_route_still_answers_422(admin_client):
    """G119: `revoke-all` is no route of its own, so Starlette hands it to
    `/invites/{invite_id}/revoke`. That is a routing mistake to see, not an
    id to call missing, so it keeps its 422."""
    from starlette.routing import Match
    from app.main import app
    from app.routers import sharing

    scope = {"type": "http", "method": "POST", "path": "/api/library/invites/revoke-all/revoke",
             "root_path": "", "headers": [], "query_string": b""}
    endpoint = next(r.endpoint for r in app.router.routes
                    if hasattr(r, "matches") and r.matches(scope)[0] == Match.FULL)
    assert endpoint is sharing.revoke_invite
    resp = admin_client.post("/api/library/invites/revoke-all/revoke", headers=HX)
    assert resp.status_code == 422


def _request(path: str, headers: dict | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "method": "GET", "path": path, "root_path": "",
                    "headers": raw, "query_string": b""})


def _range_error(loc=("path", "item_id"), kind="less_than_equal"):
    return {"type": kind, "loc": loc, "msg": "out of range", "input": str(2 ** 63)}


def _handle(request: Request, exc: RequestValidationError):
    from app.main import row_id_range_handler
    return asyncio.run(row_id_range_handler(request, exc))


def test_a_page_path_answers_404_with_an_html_body():
    resp = _handle(_request(f"/items/{2 ** 63}"), RequestValidationError([_range_error()]))
    assert resp.status_code == 404
    assert resp.media_type == "text/html"
    assert resp.body == b"Not found"
    assert "hx-trigger" not in resp.headers


def test_a_page_path_under_htmx_carries_the_toast():
    resp = _handle(_request(f"/items/{2 ** 63}", HX),
                   RequestValidationError([_range_error(kind="greater_than_equal")]))
    assert resp.status_code == 404
    assert resp.headers["hx-trigger"] == NOT_FOUND_TOAST


def test_an_api_v1_path_answers_the_v1_not_found_shape():
    resp = _handle(_request(f"/api/v1/items/{2 ** 63}"), RequestValidationError([_range_error()]))
    assert resp.status_code == 404
    assert json.loads(resp.body)["error"] == "not_found"
    assert resp.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("errors", [
    [],
    [_range_error(loc=("query", "limit"))],
    [_range_error(), {"type": "missing", "loc": ("body", "name"), "msg": "m", "input": None}],
    [_range_error(kind="int_parsing")],
], ids=["empty", "query-range", "mixed-with-body", "path-parse"])
def test_anything_but_path_range_errors_keeps_its_422(errors):
    resp = _handle(_request("/api/items/1"), RequestValidationError(errors))
    assert resp.status_code == 422


def _int_path_params(routes):
    """(route path, param name, field) for every `int` path parameter in
    `routes`, including one a dependency declares (diff review D4)."""
    from fastapi.dependencies.utils import get_flat_dependant
    from fastapi.routing import APIRoute

    seen = []
    for route in routes:
        if not isinstance(route, APIRoute):
            continue
        for field in get_flat_dependant(route.dependant).path_params:
            if field.field_info.annotation is int:
                seen.append((route.path, field.name, field))
    return seen


def _unbounded(seen):
    """The params in `seen` that lack the SQLite INTEGER bound."""
    from annotated_types import Ge, Le

    bad = []
    for path, name, field in seen:
        meta = field.field_info.metadata
        if Ge(SQLITE_INT_MIN) not in meta or Le(SQLITE_INT_MAX) not in meta:
            bad.append(f"{path} ({name})")
    return bad


def test_every_int_path_parameter_is_a_row_id():
    """The census: no route may take a path id SQLite cannot store (#281)."""
    from app.main import app

    seen = _int_path_params(app.routes)
    assert len(seen) >= 98, f"the walk saw only {len(seen)} int path params"
    bad = _unbounded(seen)
    assert not bad, (
        "int path parameter(s) without the SQLite bound: " + ", ".join(bad)
        + " - annotate it `RowId` (app/row_ids.py)"
    )


def test_the_census_sees_a_path_id_a_dependency_declares():
    """A path id taken inside a `Depends` is a path parameter too (diff review D4)."""
    from fastapi import APIRouter, Depends

    router = APIRouter()

    def owner(thing_id: int):
        return thing_id

    @router.get("/things/{thing_id}")
    def read(_=Depends(owner)):
        return {}

    assert _unbounded(_int_path_params(router.routes)) == ["/things/{thing_id} (thing_id)"]


def test_an_out_of_range_id_answers_404_on_each_router(admin_client):
    for method, path in [
        ("delete", "/api/items/{n}"),
        ("get", "/api/items/{n}/copies"),
        ("post", "/api/tags/{n}/delete"),
    ]:
        r = getattr(admin_client, method)(path.format(n=2 ** 63))
        assert r.status_code == 404, (method, path, r.status_code, r.text[:200])


def test_a_page_route_answers_404_html_for_an_out_of_range_id(admin_client):
    r = admin_client.get(f"/item/{2 ** 63}")
    assert r.status_code == 404
    assert r.text == "Not found"
    assert "text/html" in r.headers["content-type"]


def test_an_api_v1_item_route_answers_the_v1_not_found_shape(client, viewer_user, db):
    from app.services import api_tokens

    created = api_tokens.create(db, viewer_user["id"], "script", household_id=1)
    db.execute("COMMIT")
    client.cookies.clear()
    resp = client.get(f"/api/v1/items/{2 ** 63}",
                      headers={"Authorization": f"Bearer {created['token']}"})
    assert resp.status_code == 404
    assert resp.json()["error"] == "not_found"
    assert resp.headers["cache-control"] == "no-store"


def test_the_64_bit_bound_is_written_once_in_app_code():
    """Only `app/row_ids.py` may spell the bound; every other site calls
    `fits_sqlite_int`. Comments and docstrings are skipped."""
    import io
    import pathlib
    import re
    import tokenize

    pattern = re.compile(r"2\s*\*\*\s*63|1\s*<<\s*63|9223372036854775807")
    offenders = []
    for path in sorted(pathlib.Path("app").rglob("*.py")):
        if path.as_posix() == "app/row_ids.py":
            continue
        src = path.read_text()
        code = []
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type not in (tokenize.COMMENT, tokenize.STRING):
                code.append(tok.string)
        if pattern.search(" ".join(code)):
            offenders.append(path.as_posix())
    assert not offenders, f"hand-written 64-bit bound in {offenders}"
