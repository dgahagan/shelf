"""Identity from the trusted proxy's header (proxy sign-in, design §2–§3; T5).

`auth.identify` is the one resolver: `AuthMiddleware` and `/join/` both call
it. From the trusted proxy (proxy sign-in on and `shelf.peer_trusted`) the
header alone decides and the cookie is never read; from any other peer the
header is never read and the cookie decides, as before.

Seeded rows are committed before the first request (G48). Every test that
needs a cookie session and a header identity uses two TestClients, never the
shared `client` object for both (G173).
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.database import get_db
from tests.conftest import PROXY_PEER, _create_user, _insert_item

DIRECT_PEER = "192.168.1.20"
HEADER = "Remote-User"


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    for name in ("SHELF_DISABLE_RATE_LIMIT", "SHELF_DISABLE_COVER_ENRICH",
                 "SHELF_DISABLE_PRICE_ALERTS", "SHELF_DISABLE_RELEASE_RADAR"):
        monkeypatch.setenv(name, "1")


def _client(peer, cookie_user=None, *, token=None):
    """A TestClient whose socket peer is `peer`, optionally with a session cookie."""
    from app.main import app
    c = TestClient(app, base_url="https://testserver", client=(peer, 40000))
    if cookie_user is not None or token is not None:
        c.cookies.set("access_token", token or _token(cookie_user))
    return c


def _token(user):
    from app.auth import create_token
    with get_db() as db:
        tv = db.execute("SELECT token_version FROM users WHERE id = ?", (user["id"],)).fetchone()[0]
    return create_token(user["id"], user["username"], user.get("role", "viewer"), user["display_name"], tv)


def _csrf(c):
    """Seed a CSRF cookie and the matching header on `c` (the top-up is T6's)."""
    c.cookies.set("csrf_token", "proxy-test-csrf")
    return {"X-CSRF-Token": "proxy-test-csrf"}


def _user_count():
    with get_db() as db:
        return db.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def _me(resp):
    """The username a page was rendered for: read from the request state by a
    probe route, so the assertion names the identity, not a page marker."""
    return resp.json()["user"]


@pytest.fixture
def whoami():
    """A non-API probe route that echoes the resolved user and how it resolved.

    Removed at teardown so the registry lints never see it.
    """
    from starlette.requests import Request
    from app.main import app

    async def _probe(request: Request):
        user = request.state.user
        return {"user": user["username"] if user else None,
                "via": getattr(request.state, "auth_via", None),
                "proxy_peer": getattr(request.state, "proxy_peer", None)}

    before = list(app.router.routes)
    app.router.add_api_route("/_whoami", _probe, methods=["GET"])
    yield "/_whoami"
    app.router.routes[:] = before


@pytest.fixture
def server_admin():
    return _create_user("admin", "password123", "Admin User", "admin")


@pytest.fixture
def member():
    return _create_user("member", "password123", "Member", "editor")


# --- spoof: a direct peer never names a user by header -----------------------------

@pytest.mark.parametrize("switch", ["1", ""], ids=["feature-on", "feature-off"])
@pytest.mark.parametrize("trust, peer", [
    (PROXY_PEER, DIRECT_PEER),            # peer outside the list
    ("10.0.0.0/24", "10.0.0.7"),          # peer inside a listed network (off by D9)
], ids=["peer-outside-list", "peer-inside-network"])
@pytest.mark.parametrize("xff", [None, PROXY_PEER], ids=["no-xff", "xff-proxy"])
def test_a_direct_header_names_nobody(monkeypatch, server_admin, switch, trust, peer, xff):
    monkeypatch.setenv("SHELF_TRUST_PROXY", trust)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", switch)
    monkeypatch.setenv("SHELF_PROXY_AUTH_ADMINS", "1")
    headers = {HEADER: "admin"}
    if xff:
        headers["X-Forwarded-For"] = xff
    resp = _client(peer).get("/", headers=headers, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"


def test_a_direct_peer_with_a_cookie_is_the_cookies_user(monkeypatch, server_admin, member, whoami):
    monkeypatch.setenv("SHELF_TRUST_PROXY", PROXY_PEER)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", "1")
    monkeypatch.setenv("SHELF_PROXY_AUTH_ADMINS", "1")
    resp = _client(DIRECT_PEER, member).get(whoami, headers={HEADER: "admin"})
    assert resp.status_code == 200
    assert resp.json() == {"user": "member", "via": "cookie", "proxy_peer": False}


# --- header sign-in ----------------------------------------------------------------

@pytest.mark.parametrize("spelling", ["member", "MEMBER", "Member"])
def test_the_proxy_header_signs_a_member_in(proxied_client, member, whoami, spelling):
    resp = proxied_client.get(whoami, headers={HEADER: spelling})
    assert resp.status_code == 200
    assert resp.json() == {"user": "member", "via": "proxy", "proxy_peer": True}


def test_the_proxy_header_reaches_the_home_page(proxied_client, member):
    resp = proxied_client.get("/", headers={HEADER: "member"}, follow_redirects=False)
    assert resp.status_code == 200
    assert 'data-testid="account-menu-button"' in resp.text


def test_a_configured_header_name_is_the_one_read(proxied_client, monkeypatch, member, whoami):
    monkeypatch.setenv("SHELF_PROXY_AUTH_HEADER", "X-Auth-User")
    unread = proxied_client.get(whoami, headers={HEADER: "member"}, follow_redirects=False)
    assert unread.status_code == 303
    assert unread.headers["location"] == "/login"
    assert proxied_client.get(whoami, headers={"X-Auth-User": "member"}).json()["user"] == "member"


# --- each condition refuses on its own ------------------------------------------

def test_v1_never_reads_the_header(proxied_client, member):
    resp = proxied_client.get("/api/v1/stats", headers={HEADER: "member"}, follow_redirects=False)
    assert resp.status_code == 401
    assert resp.json()["message"] == "Sign in or send an API token"


def test_an_unknown_name_is_refused_and_creates_no_account(proxied_client, member):
    before = _user_count()
    resp = proxied_client.get("/", headers={HEADER: "stranger"}, follow_redirects=False)
    assert resp.status_code == 403
    assert "No Shelf account is linked to this sign-in" in resp.text
    assert "location" not in resp.headers
    assert _user_count() == before


def test_a_server_admin_needs_the_opt_in(proxied_client, monkeypatch, server_admin, whoami):
    resp = proxied_client.get("/", headers={HEADER: "admin"}, follow_redirects=False)
    assert resp.status_code == 403
    assert "Server admins" in resp.text

    monkeypatch.setenv("SHELF_PROXY_AUTH_ADMINS", "1")
    resp = proxied_client.get(whoami, headers={HEADER: "admin"})
    assert resp.status_code == 200
    assert resp.json()["user"] == "admin"


def test_a_refused_header_on_login_still_reaches_the_login_page(proxied_client, member):
    """`/login` is a skipped path: a refusal there is anonymous, not a 403."""
    resp = proxied_client.get("/login", headers={HEADER: "stranger"}, follow_redirects=False)
    assert resp.status_code == 200


# --- precedence -------------------------------------------------------------------

def test_the_header_wins_over_another_users_cookie(proxied_client, member, whoami):
    other = _create_user("other", "password123", "Other", "editor")
    proxied_client.cookies.set("access_token", _token(other))
    resp = proxied_client.get(whoami, headers={HEADER: "member"})
    assert resp.json() == {"user": "member", "via": "proxy", "proxy_peer": True}


@pytest.mark.parametrize("headers", [
    {},
    [(HEADER, "member"), (HEADER, "member")],
    {HEADER: ""},
    {HEADER: "a,b"},
], ids=["no-header", "duplicated", "empty", "comma"])
def test_through_the_proxy_a_cookie_alone_is_not_a_session(proxied_client, member, headers):
    proxied_client.cookies.set("access_token", _token(member))
    resp = proxied_client.get("/", headers=headers, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"


def test_a_direct_peer_with_a_cookie_is_signed_in(monkeypatch, member, whoami):
    monkeypatch.setenv("SHELF_TRUST_PROXY", PROXY_PEER)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", "1")
    resp = _client(DIRECT_PEER, member).get(whoami)
    assert resp.json() == {"user": "member", "via": "cookie", "proxy_peer": False}


# --- identify's result carries what later stages need --------------------------------

def _identify(headers, peer_trusted=True):
    from starlette.requests import Request
    from app import auth
    raw = [(k.lower().encode(), v.encode()) for k, v in headers]
    scope = {"type": "http", "method": "GET", "path": "/", "headers": raw,
             "query_string": b"", "shelf.peer_trusted": peer_trusted}
    return auth.identify(Request(scope))


def test_identify_reports_the_refusal_with_the_name(monkeypatch, member):
    monkeypatch.setenv("SHELF_TRUST_PROXY", PROXY_PEER)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", "1")
    ident = _identify([(HEADER, " stranger ")])
    assert (ident.user, ident.via, ident.refusal) == (None, None, "unknown_user")
    assert ident.proxy_peer is True
    assert ident.name == "stranger"
    assert ident.preview == " stranger "
    assert ident.header_problem is None


def test_identify_reports_a_bad_header_as_anonymous_with_its_preview(monkeypatch, member):
    monkeypatch.setenv("SHELF_TRUST_PROXY", PROXY_PEER)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", "1")
    ident = _identify([(HEADER, "a"), (HEADER, "b")])
    assert (ident.user, ident.refusal, ident.header_problem) == (None, None, "duplicated")
    assert ident.preview == "a, b"
    assert ident.name is None


def test_identify_never_reads_the_header_from_another_peer(monkeypatch, member):
    monkeypatch.setenv("SHELF_TRUST_PROXY", PROXY_PEER)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", "1")
    ident = _identify([(HEADER, "stranger")], peer_trusted=False)
    assert (ident.user, ident.via, ident.refusal, ident.proxy_peer) == (None, None, None, False)
    assert ident.name is None and ident.preview is None


def test_identify_writes_nothing(proxied_client, member):
    def snapshot():
        with get_db() as db:
            return [tuple(r) for r in db.execute("SELECT * FROM users ORDER BY id")]
    before = snapshot()
    for name in ("member", "stranger", "MEMBER"):
        proxied_client.get("/", headers={HEADER: name}, follow_redirects=False)
    assert snapshot() == before


# --- scope parity: header identity reaches exactly what the cookie does ------------

def _no_member():
    user = _create_user("loner", "password123", "Loner", "editor")
    with get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (user["id"],))
    return user


_KINDS = {
    "member": lambda: _create_user("member", "password123", "Member", "editor"),
    "viewer": lambda: _create_user("viewer", "password123", "Viewer", "viewer"),
    "no-library": _no_member,
}

# What each kind of user gets, written down so the pair cannot agree on nothing.
_EXPECTED = {
    ("member", "home"): 200, ("viewer", "home"): 200, ("no-library", "home"): 403,
    ("member", "write"): 200, ("viewer", "write"): 403, ("no-library", "write"): 403,
    ("member", "settings"): 303, ("viewer", "settings"): 303, ("no-library", "settings"): 403,
}


def _hit(c, target, item_id, headers):
    if target == "home":
        return c.get("/", headers=headers, follow_redirects=False)
    if target == "settings":
        return c.get("/settings", headers=headers, follow_redirects=False)
    return c.post("/api/items/bulk-tags", json={"item_ids": [item_id], "add": ["parity"]},
                  headers={**headers, **_csrf(c)}, follow_redirects=False)


def _shape(resp):
    marker = 'data-testid="no-library"' in resp.text
    return resp.status_code, resp.headers.get("location"), marker, resp.text if resp.status_code == 403 and not marker else None


@pytest.mark.parametrize("target", ["home", "write", "settings"])
@pytest.mark.parametrize("kind", list(_KINDS))
def test_header_identity_has_the_cookie_paths_scope(proxied_client, monkeypatch, db, kind, target):
    _create_user("owner", "password123", "Owner", "admin")  # someone owns library 1
    user = _KINDS[kind]()
    item_id = _insert_item(db)
    db.commit()

    by_cookie = _hit(_client(DIRECT_PEER, user), target, item_id, {})
    by_header = _hit(proxied_client, target, item_id, {HEADER: user["username"]})

    assert by_cookie.status_code == _EXPECTED[(kind, target)]
    assert _shape(by_header) == _shape(by_cookie)
    if kind == "no-library" and target in ("home", "settings"):
        assert 'data-testid="no-library"' in by_header.text


# --- /api/v1 is unchanged -----------------------------------------------------------

def test_v1_honours_a_cookie_from_the_proxy_peer(proxied_client, member):
    proxied_client.cookies.set("access_token", _token(member))
    resp = proxied_client.get("/api/v1/stats")
    assert resp.status_code == 200


def test_v1_bearer_still_decides_from_the_proxy_peer(proxied_client, member, db):
    from app.services import api_tokens
    created = api_tokens.create(db, member["id"], "dash", household_id=1)
    db.commit()
    ok = proxied_client.get("/api/v1/stats", headers={"Authorization": f"Bearer {created['token']}"})
    assert ok.status_code == 200
    bad = proxied_client.get("/api/v1/stats", headers={"Authorization": "Bearer nope", HEADER: "member"})
    assert bad.status_code == 401


# --- no refresh on the header path -------------------------------------------------

def _stale_token(user):
    import jwt as pyjwt
    from app.auth import get_secret_key
    from app.config import JWT_ALGORITHM, JWT_EXPIRY_SECONDS
    iat = datetime.now(timezone.utc) - timedelta(seconds=JWT_EXPIRY_SECONDS * 0.6)
    payload = {"sub": str(user["id"]), "username": user["username"], "role": "editor",
               "display_name": user["display_name"], "tv": 1,
               "iat": iat, "exp": iat + timedelta(seconds=JWT_EXPIRY_SECONDS)}
    return pyjwt.encode(payload, get_secret_key(), algorithm=JWT_ALGORITHM)


def _set_cookie_names(resp):
    return [h.split("=", 1)[0].strip() for h in resp.headers.get_list("set-cookie")]


def test_a_stale_cookie_mints_nothing_for_the_header_user(monkeypatch, proxied_client, member, whoami):
    import app.auth
    calls = []
    real = app.auth.should_refresh_token
    monkeypatch.setattr(app.auth, "should_refresh_token",
                        lambda *a, **k: calls.append(1) or real(*a, **k))
    other = _create_user("other", "password123", "Other", "editor")
    proxied_client.cookies.set("access_token", _stale_token(other))
    resp = proxied_client.get(whoami, headers={HEADER: "member"})
    assert resp.json()["user"] == "member"
    assert "access_token" not in _set_cookie_names(resp)
    # The middleware never asks: set_auth_cookie's own proxy return must not be
    # the only thing standing between a stale cookie and a minted token.
    assert calls == []


def test_the_stale_cookie_still_refreshes_directly(monkeypatch, member, whoami):
    """Control for the pin above: the same cookie from a direct peer refreshes."""
    monkeypatch.setenv("SHELF_TRUST_PROXY", PROXY_PEER)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", "1")
    resp = _client(DIRECT_PEER, token=_stale_token(member)).get(whoami)
    assert resp.json()["user"] == "member"
    assert "access_token" in _set_cookie_names(resp)


# --- zero users ----------------------------------------------------------------------

@pytest.mark.parametrize("name", ["admin", "stranger"])
def test_with_no_users_the_proxy_reaches_setup(proxied_client, name):
    resp = proxied_client.get("/", headers={HEADER: name}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/setup"


# --- the invite page (D11) -----------------------------------------------------------

LIB2 = "Second Shelf"
SIGNUP = {"username": "newbie", "display_name": "New Person",
          "password": "password123", "password_confirm": "password123"}


@pytest.fixture
def invite(server_admin):
    from app import household
    from app.services import invites
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, ?)", (LIB2,))
    with household.household_scope(None), get_db() as db:
        return invites.create(db, 2, "member", created_by=server_admin["id"])["token"]


def _unspent(token):
    from app.services.api_tokens import hash_token
    with get_db() as db:
        row = db.execute("SELECT used_at FROM household_invites WHERE token_hash = ?",
                         (hash_token(token),)).fetchone()
    return row["used_at"] is None


def test_a_header_signed_in_member_sees_accept(proxied_client, member, invite):
    resp = proxied_client.get(f"/join/{invite}", headers={HEADER: "member"})
    assert resp.status_code == 200
    assert 'data-testid="join-accept"' in resp.text
    assert 'data-testid="join-signup-form"' not in resp.text


def test_a_header_signed_in_member_accepts(proxied_client, member, invite):
    headers = {HEADER: "member", **_csrf(proxied_client)}
    resp = proxied_client.post(f"/join/{invite}", headers=headers, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"
    assert not _unspent(invite)


@pytest.mark.parametrize("headers", [{HEADER: "stranger"}, {}], ids=["unknown", "no-header"])
def test_through_the_proxy_the_invite_offers_no_signup(proxied_client, member, invite, headers):
    before = _user_count()
    resp = proxied_client.get(f"/join/{invite}", headers=headers, follow_redirects=False)
    assert resp.status_code == 403
    assert 'data-testid="join-signup-form"' not in resp.text
    assert _user_count() == before
    assert _unspent(invite)


@pytest.mark.parametrize("headers", [{HEADER: "stranger"}, {}, {HEADER: "admin"}],
                         ids=["unknown", "no-header", "admin-no-opt-in"])
def test_through_the_proxy_a_signup_post_creates_nothing(proxied_client, member, invite, headers):
    before = _user_count()
    resp = proxied_client.post(f"/join/{invite}", data=SIGNUP, headers=headers, follow_redirects=False)
    assert resp.status_code == 403
    assert _user_count() == before
    assert _unspent(invite)
    with get_db() as db:
        assert db.execute("SELECT 1 FROM users WHERE username = 'newbie'").fetchone() is None
    assert "access_token" not in _set_cookie_names(resp)


def test_through_the_proxy_a_cookie_does_not_accept_an_invite(proxied_client, member, invite):
    """A cookie alone is no session through the proxy, on /join/ too."""
    proxied_client.cookies.set("access_token", _token(member))
    resp = proxied_client.post(f"/join/{invite}", follow_redirects=False)
    assert resp.status_code == 403
    assert _unspent(invite)


def test_a_direct_peer_still_sees_signup(monkeypatch, member, invite):
    monkeypatch.setenv("SHELF_TRUST_PROXY", PROXY_PEER)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", "1")
    resp = _client(DIRECT_PEER).get(f"/join/{invite}", headers={HEADER: "member"})
    assert resp.status_code == 200
    assert 'data-testid="join-signup-form"' in resp.text

