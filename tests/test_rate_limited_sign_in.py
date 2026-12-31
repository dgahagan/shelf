"""A rate-limited sign-in gets its own page back, with the wait (design §4).

With the `login:` bucket full, `RateLimitMiddleware` flags the request
(`request.state.rate_limited`) and calls the route; `/login`, `/setup` and
`/join/…` render their own page at 429 with `Retry-After`. The middleware's
fail-closed guard turns any other answer into its plain 429 and strips
`Set-Cookie` from every flagged response (R7).

Buckets are seeded by writing timestamps into the live limiter (G151). The
client fixtures share one TestClient: anything an admin must create is created
before cookies are cleared (G173).
"""

import re
import time

import pytest

from app import household
from app.database import get_db
from app.services import invites
from tests.conftest import _create_user, signed_in
from tests.test_auth_routes import SetupForm
from tests.test_login_rate_limit import _limiter

IP = "203.0.113.77"
LIB2 = "Second Shelf"
EN_ERROR = "Too many attempts — try again in"
IT_ERROR = "Troppi tentativi: riprova tra"
PLAIN = "Rate limit exceeded"
SIGNUP = {"username": "  newbie ", "display_name": "New Person",
          "password": "password123", "password_confirm": "password123"}


@pytest.fixture(autouse=True)
def _english(monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "off")  # G166; the Italian tests turn it on


@pytest.fixture
def limiter(monkeypatch):
    """The live limiter, on, empty before and after; every request from IP."""
    monkeypatch.setattr("app.main.get_client_ip", lambda request: IP)
    node = _limiter()
    node._hits.clear()
    yield node
    node._hits.clear()


def _limit_on(monkeypatch):
    # After the client fixture, which switches the limiter off.
    monkeypatch.delenv("SHELF_DISABLE_RATE_LIMIT", raising=False)


def _fill_sign_in(limiter, oldest_age=30.0):
    """Fill this IP's sign-in bucket; the oldest hit leaves in 60 - age s."""
    from app.main import _network

    now = time.time()
    limiter._hits["login:" + _network(IP)] = [
        now - oldest_age + i * 0.001 for i in range(limiter.LOGIN_RPM)]


def _cookies(resp):
    return resp.headers.get_list("set-cookie")


def _assert_waits(resp):
    assert resp.status_code == 429
    assert 1 <= int(resp.headers["Retry-After"]) <= 60
    return int(resp.headers["Retry-After"])


def _users():
    with get_db() as db:
        return [r[0] for r in db.execute("SELECT username FROM users ORDER BY id")]


def _raise(*a, **k):
    raise AssertionError("bcrypt ran on a rate-limited sign-in")


# --- /login -------------------------------------------------------------------


@pytest.fixture
def full(client, limiter, monkeypatch):
    _limit_on(monkeypatch)
    _fill_sign_in(limiter)
    return client


@pytest.mark.parametrize("extra, kept", [
    ({}, []), ({"next": "start"}, ["start"]), ({"next": "location-7"}, ["location-7"]),
    ({"next": "location-07"}, []),
], ids=["plain", "start", "location", "near miss"])
def test_login_with_correct_credentials_gets_the_form_and_the_wait(
        full, admin_user, monkeypatch, extra, kept):
    monkeypatch.setattr("app.routers.auth_routes.verify_password", _raise)
    full.cookies.clear()
    resp = full.post("/login", data={"username": "admin", "password": "password123", **extra},
                     follow_redirects=False)
    # No cookie first: the consequence (G31).
    assert _cookies(resp) == []
    wait = _assert_waits(resp)
    assert 'name="password"' in resp.text
    assert f"{EN_ERROR} {wait} s" in resp.text
    # A launch of the installed app keeps its way to /start, a label its location.
    assert re.findall(r'<input type="hidden" name="next" value="([^"]*)">', resp.text) == kept
    assert resp.text.count('name="next"') == len(kept)


def test_login_error_follows_accept_language(full, admin_user, monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "on")
    full.cookies.clear()
    resp = full.post("/login", data={"username": "admin", "password": "password123"},
                     headers={"Accept-Language": "it"}, follow_redirects=False)
    wait = _assert_waits(resp)
    assert f"{IT_ERROR} {wait} s" in resp.text


def test_a_live_session_is_not_refreshed_on_the_refusal(full, admin_user, monkeypatch):
    """R7: AuthMiddleware's sliding refresh would add an access_token after the route."""
    from app.auth import create_token

    full.cookies.set("access_token", create_token(
        admin_user["id"], admin_user["username"], admin_user["role"], admin_user["display_name"]))
    monkeypatch.setattr("app.auth.should_refresh_token", lambda request, user: create_token(
        admin_user["id"], admin_user["username"], admin_user["role"], admin_user["display_name"]))
    resp = full.post("/login", data={"username": "admin", "password": "password123"},
                     follow_redirects=False)
    assert _cookies(resp) == []
    _assert_waits(resp)
    assert 'name="password"' in resp.text  # the route's page, not the guard's


def test_login_through_the_proxy_is_the_proxy_page(proxied_client, admin_user, limiter, monkeypatch):
    _limit_on(monkeypatch)
    _fill_sign_in(limiter)
    monkeypatch.setattr("app.routers.auth_routes.verify_password", _raise)
    resp = proxied_client.post("/login", data={"username": "admin", "password": "password123"},
                               headers={"X-CSRF-Token": "x"}, follow_redirects=False)
    assert _cookies(resp) == []
    _assert_waits(resp)
    assert 'data-testid="proxy-handled"' in resp.text
    assert 'name="password"' not in resp.text


def test_a_login_missing_a_field_gets_the_plain_refusal(full, admin_user):
    resp = full.post("/login", data={"username": "admin"}, follow_redirects=False)
    _assert_waits(resp)
    assert resp.text == PLAIN


# --- /setup -------------------------------------------------------------------


def test_setup_keeps_the_form_profile_and_name(full, monkeypatch):
    monkeypatch.setattr("app.routers.auth_routes.hash_password", _raise)
    resp = full.post("/setup", data={
        "username": "root", "password": "password123", "password_confirm": "password123",
        "profile": "everything", "library_name": "  My Books  "}, follow_redirects=False)
    assert _users() == []
    assert _cookies(resp) == []
    wait = _assert_waits(resp)
    assert f"{EN_ERROR} {wait} s" in resp.text
    for name in ("minimal", "standard", "everything"):
        assert f'data-testid="setup-profile-{name}"' in resp.text
    checked = resp.text.split('data-testid="setup-profile-everything"', 1)[1].split(">", 1)[0]
    assert "checked" in checked
    assert 'value="My Books"' in resp.text


@pytest.mark.parametrize("typed, shown", [(' D & "E" ', 'D & "E"'), ("", "")])
def test_setup_gives_both_names_back_and_no_password(full, typed, shown):
    """The limit is checked before the route strips its values."""
    resp = full.post("/setup", data={
        "username": ' Al "Q" <b> ', "display_name": typed,
        "password": "zqfirst-8841", "password_confirm": "zqsecond-5520"}, follow_redirects=False)
    assert "zqfirst-8841" not in resp.text
    assert "zqsecond-5520" not in resp.text
    assert "<b>" not in resp.text
    _assert_waits(resp)
    fields = SetupForm(resp.text).fields
    assert fields["username"] == 'Al "Q" <b>'
    assert fields["display_name"] == shown


@pytest.mark.parametrize("box, kept", [({"updates": "1"}, "1"), ({}, None)])
def test_setup_keeps_the_update_check_tick(full, box, kept):
    resp = full.post("/setup", data={
        "username": "root", "password": "password123", "password_confirm": "password123", **box},
        follow_redirects=False)
    _assert_waits(resp)
    assert SetupForm(resp.text).fields.get("updates") == kept


def test_setup_on_a_configured_server_gets_the_plain_refusal(full, admin_user):
    resp = full.post("/setup", data={
        "username": "root", "password": "password123", "password_confirm": "password123"},
        follow_redirects=False)
    _assert_waits(resp)
    assert resp.text == PLAIN
    assert "setup-profiles" not in resp.text
    assert _users() == ["admin"]


# --- /join/{token} ------------------------------------------------------------


@pytest.fixture
def owner():
    user = _create_user("own1", "password123", "Owner One", "admin")
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, ?)", (LIB2,))
    return user


def _invite(owner):
    with household.household_scope(None), get_db() as db:
        return invites.create(db, 2, "member", created_by=owner["id"])["token"]


def _unspent(token):
    with get_db() as db:
        return invites.peek(db, token) is not None


def _members(household_id):
    with get_db() as db:
        return sorted(r[0] for r in db.execute(
            "SELECT user_id FROM household_members WHERE household_id = ?", (household_id,)))


def test_join_signup_keeps_the_form_and_spends_nothing(client, limiter, owner, monkeypatch):
    token = _invite(owner)
    client.cookies.clear()
    _limit_on(monkeypatch)
    _fill_sign_in(limiter)
    monkeypatch.setattr("app.routers.join.hash_password", _raise)
    resp = client.post(f"/join/{token}", data=SIGNUP, follow_redirects=False)
    assert _cookies(resp) == []
    wait = _assert_waits(resp)
    assert resp.headers["cache-control"] == "no-store"
    assert 'data-testid="join-signup-form"' in resp.text
    assert 'value="newbie"' in resp.text
    assert 'data-testid="join-error"' in resp.text
    assert f"{EN_ERROR} {wait} s" in resp.text
    assert _users() == ["own1"]
    assert _unspent(token)


def test_join_accept_shows_the_wait_in_the_users_language(client, limiter, owner, monkeypatch):
    token = _invite(owner)
    bob = _create_user("bob", "password123", "Bob", "editor")
    with get_db() as db:
        db.execute("UPDATE users SET language = 'it' WHERE id = ?", (bob["id"],))
    signed_in(client, bob)
    before = _members(2)
    monkeypatch.setenv("SHELF_I18N", "on")
    _limit_on(monkeypatch)
    _fill_sign_in(limiter)
    resp = client.post(f"/join/{token}", headers={"Accept-Language": "en"}, follow_redirects=False)
    assert all(not c.startswith("access_token=") for c in _cookies(resp))
    wait = _assert_waits(resp)
    assert 'data-testid="join-accept-form"' in resp.text
    assert 'data-testid="join-error"' in resp.text
    # The only control gets the focus, and with it the reason is read.
    assert 'data-testid="join-accept" autofocus aria-describedby="form-error"' in resp.text
    assert f"{IT_ERROR} {wait} s" in resp.text
    assert _members(2) == before
    assert _unspent(token)


def test_join_accept_in_english(client, limiter, owner, monkeypatch):
    token = _invite(owner)
    signed_in(client, _create_user("bob", "password123", "Bob", "editor"))
    _limit_on(monkeypatch)
    _fill_sign_in(limiter)
    resp = client.post(f"/join/{token}", follow_redirects=False)
    wait = _assert_waits(resp)
    assert 'data-testid="join-accept-form"' in resp.text
    assert f"{EN_ERROR} {wait} s" in resp.text
    assert _unspent(token)


def test_join_already_is_the_same_page_without_the_error(client, limiter, owner, monkeypatch):
    token = _invite(owner)
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (2, ?, 'owner')",
                   (owner["id"],))
    signed_in(client, owner)
    _limit_on(monkeypatch)
    _fill_sign_in(limiter)
    resp = client.post(f"/join/{token}", follow_redirects=False)
    _assert_waits(resp)
    assert 'data-testid="join-already"' in resp.text
    assert EN_ERROR not in resp.text


def test_join_unknown_token_is_the_invalid_page_with_the_wait(client, limiter, owner, monkeypatch):
    client.cookies.clear()
    _limit_on(monkeypatch)
    _fill_sign_in(limiter)
    resp = client.post("/join/nope", data=SIGNUP, follow_redirects=False)
    _assert_waits(resp)
    assert resp.headers["cache-control"] == "no-store"
    assert 'data-testid="join-invalid"' in resp.text
    assert EN_ERROR not in resp.text


def test_join_invalid_answers_below_the_limit_stay_identical(client, owner):
    """D8: one 404 body on GET and POST, unchanged by the flag's context key."""
    client.cookies.clear()
    get = client.get("/join/nope")
    post = client.post("/join/nope", data=SIGNUP, follow_redirects=False)
    assert get.status_code == post.status_code == 404
    assert get.content == post.content
    assert "Retry-After" not in get.headers and "Retry-After" not in post.headers


def test_join_anonymous_through_the_proxy_gets_the_plain_refusal(
        proxied_client, limiter, owner, monkeypatch):
    token = _invite(owner)
    _limit_on(monkeypatch)
    _fill_sign_in(limiter)
    resp = proxied_client.post(f"/join/{token}", data=SIGNUP, follow_redirects=False)
    _assert_waits(resp)
    assert resp.text == PLAIN
    assert "<form" not in resp.text
    assert _unspent(token)


# --- the guard, in a small app ------------------------------------------------


def _stub_app(monkeypatch):
    """`RateLimitMiddleware` over two stubs that ignore the flag (G14: imported here)."""
    from starlette.applications import Starlette
    from starlette.responses import RedirectResponse, Response
    from starlette.routing import Route

    from app.main import RateLimitMiddleware

    async def signs_in(request):
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie("access_token", "minted")
        return resp

    async def refuses(request):
        resp = Response("its own page", status_code=429)
        resp.set_cookie("access_token", "minted")
        return resp

    app = Starlette(routes=[Route("/login", signs_in, methods=["POST"]),
                            Route("/setup", refuses, methods=["POST"])])
    app.add_middleware(RateLimitMiddleware)
    monkeypatch.delenv("SHELF_DISABLE_RATE_LIMIT", raising=False)
    monkeypatch.setattr("app.main.get_client_ip", lambda request: IP)
    from starlette.testclient import TestClient

    client = TestClient(app, base_url="https://testserver")
    app.middleware_stack = app.build_middleware_stack()  # G151: the instance served
    node = app.middleware_stack
    while not isinstance(node, RateLimitMiddleware):
        node = node.app
    return client, node


def test_the_guard_refuses_a_route_that_ignores_the_flag(monkeypatch):
    client, node = _stub_app(monkeypatch)
    _fill_sign_in(node)
    resp = client.post("/login", follow_redirects=False)
    assert _cookies(resp) == []
    _assert_waits(resp)
    assert resp.text == PLAIN


def test_the_guard_keeps_a_429_page_and_drops_its_cookie(monkeypatch):
    client, node = _stub_app(monkeypatch)
    _fill_sign_in(node)
    resp = client.post("/setup", follow_redirects=False)
    assert _cookies(resp) == []
    _assert_waits(resp)  # the stub's 429 names no wait; the guard adds it
    assert resp.text == "its own page"


def test_below_the_limit_both_stubs_pass_through(monkeypatch):
    client, node = _stub_app(monkeypatch)
    resp = client.post("/login", follow_redirects=False)
    assert resp.status_code == 303
    assert [c.split(";")[0] for c in _cookies(resp)] == ["access_token=minted"]
    resp = client.post("/setup", follow_redirects=False)
    assert resp.status_code == 429 and resp.text == "its own page"
    assert "Retry-After" not in resp.headers
    assert [c.split(";")[0] for c in _cookies(resp)] == ["access_token=minted"]
