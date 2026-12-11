"""Refuse an oversized request body before any stage reads it.

Nothing else limits a body at the edge: Starlette's urlencoded form parser
accumulates without a cap, `CSRFMiddleware` buffers a multipart body to find
its `_csrf` field, and auth skips /login. One anonymous POST could exhaust
memory. This stage answers 413 first.

Each request gets one ceiling. An upload route's comes from the constant the
route itself enforces, plus multipart overhead, so the two cannot disagree;
POST /login, /setup and /join/… get a small one; everything else gets the default.
`tests/test_body_limit_table.py` holds the table to the routes in both
directions. A route missing from it fails closed, with a 413 at the default.

Pure ASGI rather than `BaseHTTPMiddleware`, for the reasons `base_path.py`
gives: it never buffers and never reads the body itself (G9) — it counts the
`http.request` messages as the app pulls them — and it never touches response
messages, so an SSE stream passes unbuffered. It imports nothing from `app` at
load; the table is built on first use.
"""
from __future__ import annotations

import functools
import json
import re


MiB = 1024 * 1024
MULTIPART_OVERHEAD = 1 * MiB
AUTH_FORM_CEILING = 64 * 1024
# Measured 2026-11-29 at the 1,117-item dev DB: the largest non-upload body is
# POST /api/intake/confirm at 1.41 MB (a worst case of 4,500 rows at the
# collection's longest title and author); bulk-update/merge/bulk-tags with
# every id are ~6 KB. Four times the largest, rounded up to a whole MiB.
# Probe: .devdocs/plan-request-edge-hardening-probes/ (not committed).
DEFAULT_CEILING = 6 * MiB

_BODY = b"Request body too large"


@functools.cache
def _table() -> tuple[tuple[re.Pattern, int], ...]:
    """(pattern, ceiling) for every POST route that accepts a file upload."""
    from app.routers import items_csv, settings
    from app.services import archive, covers, vision

    cover = covers.MAX_COVER_SIZE + MULTIPART_OVERHEAD
    rows = [
        (r"/api/import/archive(/plan)?", archive.MAX_IMPORT_UPLOAD_SIZE + MULTIPART_OVERHEAD),
        (r"/api/settings/restore", settings.MAX_RESTORE_SIZE + MULTIPART_OVERHEAD),
        (r"/api/import/csv", items_csv.MAX_CSV_UPLOAD_SIZE + MULTIPART_OVERHEAD),
        (r"/api/items/\d+/cover-upload", cover),
        (r"/api/covers/review/\d+/cover-upload", cover),
        (r"/api/items/manual", cover),
        (r"/api/items/\d+", cover),
        # The total, not the per-photo cap: one request carries every photo.
        (r"/api/intake/analyze", vision.MAX_TOTAL_INTAKE_BYTES + MULTIPART_OVERHEAD),
    ]
    return tuple((re.compile(p), c) for p, c in rows)


def reset_cache() -> None:
    """Drop the built table (G13: tests isolate every module cache)."""
    _table.cache_clear()


def _lookup(method: str, path: str) -> tuple[int, bool]:
    """(ceiling, whether it is an upload row that adds multipart overhead).

    The one row lookup, shared by `ceiling_for` and `limit_for` so the two
    cannot disagree about which row a request falls in.
    """
    if method == "POST":
        if path in ("/login", "/setup") or path.startswith("/join/"):
            return AUTH_FORM_CEILING, False
        for pattern, ceiling in _table():
            if pattern.fullmatch(path):
                return ceiling, True
    return DEFAULT_CEILING, False


def ceiling_for(method: str, path: str) -> int:
    """The byte count past which the request is refused."""
    return _lookup(method, path)[0]


def limit_for(method: str, path: str) -> int:
    """The limit to show the user: an upload row's ceiling without the
    multipart overhead — the route's own cap, the figure its own refusal and
    the docs give — else the ceiling itself."""
    ceiling, upload = _lookup(method, path)
    return ceiling - MULTIPART_OVERHEAD if upload else ceiling


def _refusal(scope) -> tuple[list[tuple[bytes, bytes]], bytes]:
    """The 413's headers and body, for both refusal paths.

    An htmx request gets no English text: an empty body and a `shelfRefused`
    event that `static/js/app.js` renders in the page's own catalog language
    (G145: htmx reads `HX-Trigger` before its no-swap rule for a 4xx, so the
    event fires). This stage sits outside `AuthMiddleware` and cannot know the
    user's chosen locale. The fixed `target` makes htmx dispatch on
    `document.body`, so the toast shows even when a swap removed the control
    that sent the request. Every other caller keeps the plain-text body.
    """
    headers = [
        (b"x-content-type-options", b"nosniff"),
        (b"cache-control", b"no-store"),
        (b"connection", b"close"),
    ]
    if any(k == b"hx-request" and v == b"true" for k, v in scope.get("headers", [])):
        event = {"shelfRefused": {"target": "body", "kind": "body",
                                  "limit_bytes": limit_for(scope["method"], scope["path"])}}
        headers += [(b"content-length", b"0"), (b"hx-trigger", json.dumps(event).encode())]
        return headers, b""
    headers += [
        (b"content-type", b"text/plain; charset=utf-8"),
        (b"content-length", str(len(_BODY)).encode()),
    ]
    return headers, _BODY


class BodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        ceiling = ceiling_for(scope["method"], scope["path"])

        async def refuse():
            headers, body = _refusal(scope)
            await send({"type": "http.response.start", "status": 413, "headers": headers})
            await send({"type": "http.response.body", "body": body})

        declared = next((v for k, v in scope.get("headers", []) if k == b"content-length"), None)
        if declared is not None:
            try:
                if int(declared) > ceiling:
                    await refuse()
                    return
            except ValueError:
                pass  # unparseable: fall through to counting

        received = 0
        started = False
        cut = False

        # A chunked body has no length to check, so count it as the app pulls
        # it. On the chunk that crosses the ceiling, answer 413 (when nothing
        # was sent yet) and tell the app the client left. Raising here instead
        # does not work: BaseHTTPMiddleware wraps `receive` in task groups, so
        # an exception arrives as a nested ExceptionGroup, and FastAPI turns
        # one raised while parsing a form into a 400.
        async def counting_receive():
            nonlocal received, cut
            if cut:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > ceiling:
                    cut = True
                    if not started:
                        await refuse()
                    return {"type": "http.disconnect"}
            return message

        async def tracking_send(message):
            nonlocal started
            if cut:
                return  # the 413 (or the cut-off response) is all the client gets
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except Exception:
            if not cut:
                raise
            # What the app made of the disconnect (ClientDisconnect, a 400
            # from FastAPI's form parsing) is moot: the client has its answer.
