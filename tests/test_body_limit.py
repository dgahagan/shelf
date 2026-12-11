"""BodyLimitMiddleware refuses an oversized body with 413 before any stage reads it."""

import asyncio
import json

import pytest

MiB = 1024 * 1024


def _assert_413(resp):
    assert resp.status_code == 413
    assert b"Request body too large" in resp.content
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["cache-control"] == "no-store"


def _assert_htmx_413(resp, limit_bytes):
    """An htmx 413 carries the event and no English text (G145: pin the header)."""
    assert resp.status_code == 413
    assert resp.content == b""
    assert resp.headers["content-length"] == "0"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["cache-control"] == "no-store"
    assert json.loads(resp.headers["hx-trigger"]) == {
        "shelfRefused": {"target": "body", "kind": "body", "limit_bytes": limit_bytes}}


def test_an_anonymous_login_over_the_auth_ceiling_is_refused_unread(client, admin_user, monkeypatch):
    from app.body_limit import AUTH_FORM_CEILING
    from app.routers import auth_routes

    calls = []
    monkeypatch.setattr(auth_routes, "verify_password", lambda *a: calls.append(a) or False)
    client.cookies.clear()
    resp = client.post(
        "/login",
        content=b"username=" + b"a" * AUTH_FORM_CEILING + b"&password=x",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    _assert_413(resp)
    assert calls == []
    # Answered outside SecurityHeaders: no stage inside it ran.
    assert "content-security-policy" not in resp.headers


def test_a_viewer_multipart_without_the_header_is_refused_before_csrf_reads_it(viewer_client):
    from app.body_limit import DEFAULT_CEILING

    viewer_client.headers.pop("X-CSRF-Token")
    resp = viewer_client.post(
        "/api/items/bulk-update",
        files={"junk": ("x.bin", b"x" * (DEFAULT_CEILING + 1), "application/octet-stream")},
    )
    _assert_413(resp)


def test_a_chunked_body_over_the_ceiling_is_refused_inside_a_route(admin_client):
    from app.body_limit import DEFAULT_CEILING

    def chunks():
        for _ in range(DEFAULT_CEILING // MiB + 2):
            yield b" " * MiB

    resp = admin_client.post(
        "/api/items/bulk-update", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert "content-length" not in resp.request.headers
    assert resp.status_code == 413


def test_the_htmx_refusal_raises_a_toast(admin_client):
    from app.body_limit import DEFAULT_CEILING

    big = b"x" * (DEFAULT_CEILING + 1)
    resp = admin_client.post("/api/items/bulk-update", content=big, headers={"HX-Request": "true"})
    _assert_htmx_413(resp, 6291456)
    plain = admin_client.post("/api/items/bulk-update", content=big)
    _assert_413(plain)
    assert "hx-trigger" not in plain.headers


def test_an_htmx_cover_upload_reports_the_cover_cap_not_the_ceiling(editor_client, db):
    from app.body_limit import ceiling_for
    from app.services import covers
    from tests.conftest import _insert_item

    item_id = _insert_item(db, title="Too big")
    db.commit()
    path = f"/api/items/{item_id}/cover-upload"
    resp = editor_client.post(
        path, content=b"x" * (ceiling_for("POST", path) + 1), headers={"HX-Request": "true"})
    _assert_htmx_413(resp, 10485760)
    assert covers.MAX_COVER_SIZE == 10485760  # the figure the route's own refusal names


def test_the_refusal_echoes_nothing_from_the_request(admin_client):
    from app.body_limit import DEFAULT_CEILING

    resp = admin_client.post("/api/items/bulk-update?marker=zz9", content=b"x" * (DEFAULT_CEILING + 1))
    _assert_413(resp)
    assert b"bulk-update" not in resp.content and b"zz9" not in resp.content


def test_an_upload_at_its_route_limit_is_not_refused(editor_client, db):
    from app.services import covers
    from tests.conftest import _insert_item

    item_id = _insert_item(db, title="At the limit")
    db.commit()
    resp = editor_client.post(
        f"/api/items/{item_id}/cover-upload",
        files={"cover": ("c.jpg", b"\xff\xd8\xff" + b"x" * (covers.MAX_COVER_SIZE - 3), "image/jpeg")},
    )
    assert resp.status_code != 413


# --- the middleware as a raw ASGI app ---------------------------------------

def _run(app, scope, chunks):
    sent, pulled = [], []

    async def receive():
        i = len(pulled)
        pulled.append(i)
        if i < len(chunks):
            return {"type": "http.request", "body": chunks[i], "more_body": i < len(chunks) - 1}
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return sent, pulled


def _scope(path="/login", headers=()):
    return {"type": "http", "method": "POST", "path": path, "headers": list(headers)}


async def _reads_whole_body(scope, receive, send):
    more = True
    while more:
        message = await receive()
        more = message.get("more_body", False)
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def test_a_chunked_body_stops_being_read_at_the_crossing_chunk():
    from app.body_limit import AUTH_FORM_CEILING, BodyLimitMiddleware

    chunk = b"x" * (64 * 1024)
    chunks = [chunk] * (AUTH_FORM_CEILING // len(chunk) + 5)
    sent, pulled = _run(BodyLimitMiddleware(_reads_whole_body), _scope(), chunks)
    assert len(pulled) == AUTH_FORM_CEILING // len(chunk) + 1
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    assert sent[0]["status"] == 413


def test_a_chunked_htmx_body_over_the_ceiling_carries_the_event():
    from app.body_limit import AUTH_FORM_CEILING, DEFAULT_CEILING, BodyLimitMiddleware

    chunks = [b"x" * MiB] * (DEFAULT_CEILING // MiB + 2)
    scope = _scope("/api/items/bulk-update", headers=[(b"hx-request", b"true")])
    sent, _ = _run(BodyLimitMiddleware(_reads_whole_body), scope, chunks)
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    assert sent[0]["status"] == 413
    headers = dict(sent[0]["headers"])
    assert json.loads(headers[b"hx-trigger"]) == {
        "shelfRefused": {"target": "body", "kind": "body", "limit_bytes": DEFAULT_CEILING}}
    assert headers[b"content-length"] == b"0"
    assert sent[1]["body"] == b""
    # The same stage at the auth ceiling, chunked: the event names that limit.
    sent, _ = _run(BodyLimitMiddleware(_reads_whole_body), _scope(headers=[(b"hx-request", b"true")]),
                   [b"x" * (64 * 1024)] * 3)
    assert json.loads(dict(sent[0]["headers"])[b"hx-trigger"])["shelfRefused"]["limit_bytes"] == AUTH_FORM_CEILING


def test_an_overflow_after_the_response_started_is_swallowed():
    from app.body_limit import BodyLimitMiddleware

    async def starts_then_reads(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        while (await receive()).get("more_body"):
            pass

    sent, _ = _run(BodyLimitMiddleware(starts_then_reads), _scope(), [b"x" * MiB, b"x"])
    assert [m["type"] for m in sent] == ["http.response.start"]
    assert sent[0]["status"] == 200


def test_a_declared_length_over_the_ceiling_never_calls_the_app():
    from app.body_limit import BodyLimitMiddleware

    async def app(scope, receive, send):
        raise AssertionError("app called")

    sent, pulled = _run(BodyLimitMiddleware(app), _scope(headers=[(b"content-length", b"999999")]), [b""])
    assert sent[0]["status"] == 413
    assert pulled == []


def test_a_lifespan_scope_passes_through():
    from app.body_limit import BodyLimitMiddleware

    seen = []

    async def app(scope, receive, send):
        seen.append(scope["type"])

    asyncio.run(BodyLimitMiddleware(app)({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]


@pytest.mark.parametrize(
    "path,constant",
    [
        ("/api/import/archive", "archive.MAX_IMPORT_UPLOAD_SIZE"),
        ("/api/import/archive/plan", "archive.MAX_IMPORT_UPLOAD_SIZE"),
        ("/api/settings/restore", "settings.MAX_RESTORE_SIZE"),
        ("/api/import/csv", "items_csv.MAX_CSV_UPLOAD_SIZE"),
        ("/api/items/1/cover-upload", "covers.MAX_COVER_SIZE"),
        ("/api/covers/review/1/cover-upload", "covers.MAX_COVER_SIZE"),
        ("/api/items/manual", "covers.MAX_COVER_SIZE"),
        ("/api/items/1", "covers.MAX_COVER_SIZE"),
        ("/api/intake/analyze", "vision.MAX_TOTAL_INTAKE_BYTES"),
    ],
)
def test_each_upload_route_gets_its_constant_plus_overhead(path, constant):
    from app import body_limit
    from app.routers import items_csv, settings  # noqa: F401
    from app.services import archive, covers, vision  # noqa: F401

    expected = eval(constant) + body_limit.MULTIPART_OVERHEAD
    assert body_limit.ceiling_for("POST", path) >= expected


def test_the_default_and_auth_ceilings_resolve():
    from app import body_limit

    assert body_limit.ceiling_for("POST", "/api/items/bulk-update") == body_limit.DEFAULT_CEILING
    assert body_limit.ceiling_for("GET", "/api/import/csv") == body_limit.DEFAULT_CEILING
    assert body_limit.ceiling_for("POST", "/login") == body_limit.AUTH_FORM_CEILING
    assert body_limit.ceiling_for("POST", "/setup") == body_limit.AUTH_FORM_CEILING
    assert body_limit.ceiling_for("POST", "/join/some-invite-token") == body_limit.AUTH_FORM_CEILING
    assert body_limit.ceiling_for("GET", "/join/some-invite-token") == body_limit.DEFAULT_CEILING


def test_limit_for_names_the_cap_the_user_can_act_on():
    from app import body_limit
    from app.services import covers

    # A table row: its ceiling without the multipart overhead.
    assert body_limit.limit_for("POST", "/api/items/1/cover-upload") == covers.MAX_COVER_SIZE
    assert body_limit.limit_for("POST", "/api/items/1/cover-upload") == (
        body_limit.ceiling_for("POST", "/api/items/1/cover-upload") - body_limit.MULTIPART_OVERHEAD)
    # The default and /login add no overhead, so the limit is the ceiling.
    assert body_limit.limit_for("POST", "/api/items/bulk-update") == body_limit.DEFAULT_CEILING
    assert body_limit.limit_for("POST", "/login") == body_limit.AUTH_FORM_CEILING


def test_a_chunked_login_form_over_the_ceiling_is_413_not_400(client, admin_user):
    from app.body_limit import AUTH_FORM_CEILING

    def chunks():
        yield b"username=admin&password="
        for _ in range(AUTH_FORM_CEILING // 4096 + 2):
            yield b"p" * 4096

    client.cookies.clear()
    resp = client.post("/login", content=chunks(),
                       headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert "content-length" not in resp.request.headers
    assert resp.status_code == 413
    assert "set-cookie" not in resp.headers
