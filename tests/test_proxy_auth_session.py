"""Header sign-in sets no session cookie and tops up the CSRF token (T6; plan G5).

Through the trusted proxy (proxy sign-in on and `shelf.peer_trusted`),
`set_auth_cookie` sets neither `access_token` nor `csrf_token`, whichever
route calls it. `AuthMiddleware` gives a header identity its double-submit
`csrf_token` when the request carries none, never on `/logout` and never
over a cookie the response already sets.

Raw `Set-Cookie` headers are read, because the httpx jar hides attributes
(G123). Seeded rows are committed before the first request (G48). A cookie
session and a header identity use two TestClients (G173).
"""

import pytest
from fastapi.testclient import TestClient

from app.database import get_db
from tests.conftest import PROXY_PEER, _create_user

DIRECT_PEER = "192.168.1.20"
HEADER = "Remote-User"
BASE = "/ingress/test"


def _cookies(resp):
    """[(name, value, {attr: value})] for every Set-Cookie on `resp`."""
    out = []
    for header in resp.headers.get_list("set-cookie"):
        first, *rest = header.split(";")
        name, _, value = first.partition("=")
        attrs = {}
        for part in rest:
            k, _, v = part.strip().partition("=")
            attrs[k.lower()] = v
        out.append((name.strip(), value, attrs))
    return out


def _names(resp):
    return [n for n, _, _ in _cookies(resp)]


def _token(user):
    from app.auth import create_token
    with get_db() as db:
        tv = db.execute("SELECT token_version FROM users WHERE id = ?", (user["id"],)).fetchone()[0]
    return create_token(user["id"], user["username"], user.get("role", "viewer"), user["display_name"], tv)


def _csrf(c, value="proxy-test-csrf"):
    c.cookies.set("csrf_token", value)
    return {"X-CSRF-Token": value}


def _direct(user):
    """A cookie session from a direct peer, with proxy sign-in still on."""
    from app.main import app
    c = TestClient(app, base_url="https://testserver", client=(DIRECT_PEER, 40000))
    c.cookies.set("access_token", _token(user))
    return c


@pytest.fixture
def member():
    return _create_user("member", "password123", "Member", "editor")


@pytest.fixture
def admins():
    """Two server admins, so one may demote themself (the last-admin guard)."""
    return (_create_user("admin", "password123", "Admin User", "admin"),
            _create_user("admin2", "password123", "Admin Two", "admin"))


@pytest.fixture
def csrf_probe():
    """A non-API probe route whose response already sets a `csrf_token`."""
    from starlette.requests import Request
    from starlette.responses import PlainTextResponse
    from app.auth import set_csrf_cookie
    from app.main import app

    async def _probe(request: Request):
        resp = PlainTextResponse("ok")
        set_csrf_cookie(request, resp, "route-chosen")
        return resp

    before = list(app.router.routes)
    app.router.add_api_route("/_sets_csrf", _probe, methods=["GET"])
    yield "/_sets_csrf"
    app.router.routes[:] = before


# --- the top-up ------------------------------------------------------------------

def test_a_header_get_gets_a_csrf_cookie_and_no_session(proxied_client, member):
    resp = proxied_client.get("/", headers={HEADER: "member"}, follow_redirects=False)
    assert resp.status_code == 200
    cookies = _cookies(resp)
    assert [n for n, _, _ in cookies] == ["csrf_token"]
    _, value, attrs = cookies[0]
    assert len(value) == 64
    assert attrs["path"] == "/"
    assert "httponly" not in attrs
    assert attrs["samesite"].lower() == "strict"
    assert "secure" in attrs


def test_a_header_post_without_a_token_is_refused_and_topped_up(proxied_client, member):
    resp = proxied_client.post("/api/account/display-name", data={"display_name": "M2"},
                               headers={HEADER: "member"})
    assert resp.status_code == 403
    assert resp.text == "CSRF token missing"
    assert _names(resp) == ["csrf_token"]

    # The retry with the topped-up cookie and the matching header succeeds.
    token = resp.cookies["csrf_token"]
    proxied_client.cookies.set("csrf_token", token)
    resp = proxied_client.post("/api/account/display-name", data={"display_name": "M2"},
                               headers={HEADER: "member", "X-CSRF-Token": token})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def test_a_request_with_the_cookie_gets_no_second_one(proxied_client, member):
    _csrf(proxied_client)
    resp = proxied_client.get("/", headers={HEADER: "member"}, follow_redirects=False)
    assert resp.status_code == 200
    assert _names(resp) == []


def test_a_response_that_sets_csrf_is_not_topped_up_over(proxied_client, member, csrf_probe):
    resp = proxied_client.get(csrf_probe, headers={HEADER: "member"})
    assert resp.status_code == 200
    assert [(n, v) for n, v, _ in _cookies(resp)] == [("csrf_token", "route-chosen")]


def test_logout_under_a_header_identity_sets_no_fresh_csrf(proxied_client, member):
    resp = proxied_client.post("/logout", headers={HEADER: "member"}, follow_redirects=False)
    assert resp.status_code == 200  # T9: the signed-out page, not the redirect
    # Only clear_auth_cookie's deletions: every csrf_token Set-Cookie expires it.
    csrf = [(v, a) for n, v, a in _cookies(resp) if n == "csrf_token"]
    assert csrf
    assert all(a.get("max-age") == "0" for _, a in csrf)
    assert all(v in ("", '""') for v, _ in csrf)


def test_no_top_up_for_an_anonymous_or_refused_proxy_request(proxied_client, member):
    assert _names(proxied_client.get("/", follow_redirects=False)) == []
    refused = proxied_client.get("/", headers={HEADER: "stranger"}, follow_redirects=False)
    assert refused.status_code == 403
    assert _names(refused) == []


def test_no_top_up_for_a_direct_cookie_session(monkeypatch, member):
    monkeypatch.setenv("SHELF_TRUST_PROXY", PROXY_PEER)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", "1")
    resp = _direct(member).get("/", headers={HEADER: "member"}, follow_redirects=False)
    assert resp.status_code == 200
    assert "csrf_token" not in _names(resp)


def test_the_topped_up_cookie_is_scoped_to_the_base_path(proxied_client, member, with_base_path):
    resp = proxied_client.get("/", headers={HEADER: "member"}, follow_redirects=False)
    assert resp.status_code == 200
    cookies = _cookies(resp)
    assert [(n, a["path"]) for n, _, a in cookies] == [("csrf_token", BASE)]


# --- no access_token on the header path (G5) ---------------------------------------

def _display_name(c, headers):
    return c.post("/api/account/display-name", data={"display_name": "Renamed"}, headers=headers)


def _password(c, headers):
    return c.post("/api/account/password",
                  data={"current_password": "password123", "new_password": "password456"},
                  headers=headers)


def _self_demote(c, headers, user):
    return c.post(f"/api/users/{user['id']}/server-admin", data={"server_admin": "0"},
                  headers=headers)


@pytest.mark.parametrize("edit", ["display-name", "password", "self-demotion"])
def test_account_edits_under_a_header_identity_set_no_session(
        proxied_client, monkeypatch, admins, edit):
    monkeypatch.setenv("SHELF_PROXY_AUTH_ADMINS", "1")
    admin = admins[0]
    headers = {HEADER: "admin", **_csrf(proxied_client)}
    if edit == "display-name":
        resp = _display_name(proxied_client, headers)
    elif edit == "password":
        resp = _password(proxied_client, headers)
    else:
        resp = _self_demote(proxied_client, headers, admin)
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert _names(resp) == []


@pytest.mark.parametrize("edit", ["display-name", "password", "self-demotion"])
def test_the_same_edits_under_a_cookie_session_still_set_it(monkeypatch, admins, edit):
    """Proxy sign-in on, but the request is from a direct peer: today's behaviour."""
    monkeypatch.setenv("SHELF_TRUST_PROXY", PROXY_PEER)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", "1")
    admin = admins[0]
    c = _direct(admin)
    headers = _csrf(c)
    if edit == "display-name":
        resp = _display_name(c, headers)
    elif edit == "password":
        resp = _password(c, headers)
    else:
        resp = _self_demote(c, headers, admin)
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert sorted(_names(resp)) == ["access_token", "csrf_token"]


def test_setup_through_the_proxy_sets_no_cookie(proxied_client):
    """With zero users the wizard is reachable through the proxy (G6); the
    account is created, and neither cookie of the pair is set."""
    resp = proxied_client.post("/setup", data={
        "username": "first", "password": "password123", "password_confirm": "password123",
    }, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"
    assert _names(resp) == []
    with get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1


def test_set_auth_cookie_sets_nothing_for_the_proxy_peer(monkeypatch):
    """The helper itself, for every caller (`/join/` signup included)."""
    from starlette.requests import Request
    from starlette.responses import Response
    from app.auth import set_auth_cookie

    monkeypatch.setenv("SHELF_TRUST_PROXY", PROXY_PEER)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", "1")

    def request(trusted):
        return Request({"type": "http", "method": "GET", "path": "/", "headers": [],
                        "scheme": "https", "server": ("testserver", 443), "query_string": b"",
                        "shelf.peer_trusted": trusted})

    proxied, direct = Response(), Response()
    set_auth_cookie(request(True), proxied, "jwt")
    set_auth_cookie(request(False), direct, "jwt")
    assert proxied.headers.getlist("set-cookie") == []
    assert sorted(h.split("=", 1)[0] for h in direct.headers.getlist("set-cookie")) == [
        "access_token", "csrf_token"]


def test_with_proxy_sign_in_off_the_trusted_peer_still_gets_cookies(monkeypatch, member):
    """Forwarding trust alone is not proxy sign-in: a password login from the
    trusted peer with the feature off sets the pair as today."""
    from app.main import app
    monkeypatch.setenv("SHELF_TRUST_PROXY", PROXY_PEER)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", "")
    c = TestClient(app, base_url="https://testserver", client=(PROXY_PEER, 40000))
    resp = c.post("/login", data={"username": "member", "password": "password123"},
                  follow_redirects=False)
    assert resp.status_code == 303
    assert sorted(_names(resp)) == ["access_token", "csrf_token"]
