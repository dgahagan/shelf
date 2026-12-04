"""The request edge: PeerCapture keeps the socket peer, then applies SHELF_TRUST_PROXY.

`app/proxy_trust.py` moved uvicorn's forwarded-header rewrite into the app. The
composition tests drive `PeerCapture` around a recording probe; the rest go
through the real app. Every scheme-dependent request names its scheme (G123).
"""
from __future__ import annotations

import asyncio
import logging

import pytest
from starlette.testclient import TestClient

from app.proxy_trust import PeerCapture

TWO_HOPS = "203.0.113.9, 198.51.100.7"


class _Probe:
    """An ASGI app that records the scope it was called with."""

    def __init__(self):
        self.scope = None

    async def __call__(self, scope, receive, send):
        self.scope = dict(scope)


def _run(scope_overrides=None, *, headers=(), peer=("127.0.0.1", 40000), scope_type="http"):
    probe = _Probe()
    scope = {
        "type": scope_type,
        "scheme": "http",
        "path": "/",
        "headers": [(k.lower().encode("latin1"), v.encode("latin1")) for k, v in headers],
        "client": peer,
    }
    if scope_type == "lifespan":
        scope = {"type": "lifespan"}
    scope.update(scope_overrides or {})

    async def receive():  # pragma: no cover - never awaited
        return {"type": "http.disconnect"}

    async def send(message):  # pragma: no cover - never awaited
        pass

    asyncio.run(PeerCapture(probe)(scope, receive, send))
    return probe.scope


# --- composition on a probe -------------------------------------------------


def test_a_trusted_peer_is_rewritten_and_its_socket_peer_kept():
    seen = _run(headers=[("X-Forwarded-For", TWO_HOPS)], peer=("127.0.0.1", 40000))
    assert seen["client"] == ("198.51.100.7", 0)
    assert seen["shelf.socket_peer"] == ("127.0.0.1", 40000)
    assert seen["shelf.peer_trusted"] is True


def test_an_untrusted_peer_is_not_rewritten():
    seen = _run(
        headers=[("X-Forwarded-For", TWO_HOPS), ("X-Forwarded-Proto", "https")],
        peer=("192.0.2.50", 40000),
    )
    assert seen["client"] == ("192.0.2.50", 40000)
    assert seen["scheme"] == "http"
    assert seen["shelf.socket_peer"] == ("192.0.2.50", 40000)
    assert seen["shelf.peer_trusted"] is False


def test_a_socket_peer_set_by_an_outer_wrapper_is_overwritten():
    seen = _run(
        {"shelf.socket_peer": ("10.0.0.5", 1), "shelf.peer_trusted": True},
        peer=("192.0.2.50", 40000),
    )
    assert seen["shelf.socket_peer"] == ("192.0.2.50", 40000)
    assert seen["shelf.peer_trusted"] is False


def test_no_client_gives_no_peer_and_no_trust():
    seen = _run(headers=[("X-Forwarded-For", TWO_HOPS)], peer=None)
    assert seen["shelf.socket_peer"] is None
    assert seen["shelf.peer_trusted"] is False
    assert seen["client"] is None


def test_a_websocket_scope_is_captured_too():
    seen = _run(headers=[("X-Forwarded-For", TWO_HOPS)], scope_type="websocket")
    assert seen["shelf.socket_peer"] == ("127.0.0.1", 40000)
    assert seen["client"] == ("198.51.100.7", 0)


def test_a_lifespan_scope_reaches_the_app_untouched():
    seen = _run(scope_type="lifespan")
    assert seen == {"type": "lifespan"}


@pytest.mark.parametrize(
    "raw,peer,trusted",
    [
        (None, "127.0.0.1", True),        # unset -> uvicorn's default
        (None, "10.0.0.5", False),
        ("", "127.0.0.1", True),          # empty is unset
        ("1", "127.0.0.1", False),        # legacy 1 is a literal that matches nobody
        ("1", "10.0.0.5", False),
        ("*", "192.0.2.50", True),
        ("*", "127.0.0.1", True),
        ("10.0.0.5, 172.17.0.0/16", "10.0.0.5", True),
        ("10.0.0.5, 172.17.0.0/16", "172.17.3.4", True),
        ("10.0.0.5, 172.17.0.0/16", "127.0.0.1", False),
        ("10.0.0.5, 172.17.0.0/16", "10.0.0.6", False),
    ],
)
def test_the_trust_list(monkeypatch, raw, peer, trusted):
    if raw is None:
        monkeypatch.delenv("SHELF_TRUST_PROXY", raising=False)
    else:
        monkeypatch.setenv("SHELF_TRUST_PROXY", raw)
    seen = _run(headers=[("X-Forwarded-For", TWO_HOPS)], peer=(peer, 40000))
    assert seen["shelf.peer_trusted"] is trusted
    assert seen["shelf.socket_peer"] == (peer, 40000)
    if not trusted:
        assert seen["client"] == (peer, 40000)
    elif raw == "*":
        # uvicorn's rule: with every hop trusted the leftmost entry is the client.
        assert seen["client"] == ("203.0.113.9", 0)
    else:
        assert seen["client"] == ("198.51.100.7", 0)


def test_the_list_is_read_per_request(monkeypatch):
    """One PeerCapture instance follows a changed env value (no frozen list)."""
    probe = _Probe()
    stage = PeerCapture(probe)

    def call(peer):
        scope = {"type": "http", "headers": [], "client": (peer, 1), "scheme": "http"}
        asyncio.run(stage(scope, None, None))
        return probe.scope["shelf.peer_trusted"]

    monkeypatch.setenv("SHELF_TRUST_PROXY", "10.0.0.5")
    assert call("10.0.0.5") is True
    monkeypatch.setenv("SHELF_TRUST_PROXY", "10.0.0.9")
    assert call("10.0.0.5") is False


def test_explicit_records_whether_the_operator_named_a_list(monkeypatch):
    from app import proxy_trust

    monkeypatch.delenv("SHELF_TRUST_PROXY", raising=False)
    assert proxy_trust.current().explicit is False
    assert "127.0.0.1" in proxy_trust.current().hosts
    monkeypatch.setenv("SHELF_TRUST_PROXY", " 127.0.0.1 ")
    assert proxy_trust.current().explicit is True
    assert proxy_trust.current().raw == "127.0.0.1"


# --- through the real app -----------------------------------------------------


def _peer_client(peer_host):
    from app.main import app  # G14

    c = TestClient(app, base_url="https://testserver", client=(peer_host, 50000))
    c.cookies.set("csrf_token", "test-csrf-token-fixed")
    c.headers.update({"X-CSRF-Token": "test-csrf-token-fixed"})
    return c


def test_a_failed_login_logs_the_rewritten_client(client, admin_user, caplog):
    c = _peer_client("127.0.0.1")
    with caplog.at_level(logging.WARNING):
        resp = c.post(
            "https://testserver/login",
            data={"username": "admin", "password": "wrong-password"},
            headers={"X-Forwarded-For": TWO_HOPS},
            follow_redirects=False,
        )
    assert resp.status_code == 401
    failed = [r.getMessage() for r in caplog.records if "Failed login attempt" in r.getMessage()]
    assert failed and failed[-1].endswith("from 198.51.100.7")


def _is_secure(resp, name):
    for header in resp.headers.get_list("set-cookie"):
        if header.split("=", 1)[0].strip() == name:
            return any(p.strip().lower() == "secure" for p in header.split(";"))
    raise AssertionError(f"no {name} cookie set")


@pytest.mark.parametrize(
    "peer,url,secure",
    [
        ("127.0.0.1", "http://testserver/login", True),     # trusted: the proxy says https
        ("192.0.2.50", "http://testserver/login", False),   # untrusted: the claim is ignored
        ("127.0.0.1", "https://testserver/login", True),    # control: https needs no header
    ],
)
def test_forwarded_proto_sets_secure_only_for_a_trusted_peer(client, admin_user, peer, url, secure):
    c = _peer_client(peer)
    resp = c.post(
        url,
        data={"username": "admin", "password": "password123"},
        headers={"X-Forwarded-Proto": "https"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert _is_secure(resp, "access_token") is secure


def test_peer_capture_is_outside_the_body_limit():
    from app.body_limit import BodyLimitMiddleware
    from app.main import app  # G14

    if app.middleware_stack is None:  # G151: build once and assign
        app.middleware_stack = app.build_middleware_stack()
    order = []
    node = app.middleware_stack
    while node is not None:
        order.append(type(node))
        node = getattr(node, "app", None)
    assert PeerCapture in order and BodyLimitMiddleware in order
    assert order.index(PeerCapture) < order.index(BodyLimitMiddleware)
    outer = order[: order.index(PeerCapture)]
    from app.base_path import BasePathHeadersMiddleware
    assert BasePathHeadersMiddleware not in outer
