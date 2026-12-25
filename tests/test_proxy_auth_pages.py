"""The page shown when a proxy sign-in is refused (T8).

Seeded rows are committed before the first request (G48).
"""

import json

import pytest

from app import household
from app.auth import PROXY_REFUSAL_TEXT
from app.database import get_db
from app.services import invites
from tests.conftest import _create_user

HEADER = "Remote-User"


@pytest.fixture(autouse=True)
def _english(monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "off")  # G166


@pytest.fixture
def server_admin():
    return _create_user("root", "password123", "Root", "admin")


def _users():
    with get_db() as db:
        return db.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def test_an_unknown_name_gets_the_notice_page(proxied_client, server_admin):
    r = proxied_client.get("/", headers={HEADER: "<b>x</b>"})
    assert r.status_code == 403
    assert r.headers["content-type"].startswith("text/html")
    assert 'data-kind="unknown_user"' in r.text
    assert "No Shelf account is linked to this sign-in. Ask an admin to create one." in r.text
    assert "<b>x</b>" not in r.text
    assert "&lt;b&gt;x&lt;/b&gt;" in r.text
    assert "<form" not in r.text and "<script" not in r.text
    assert "hx-trigger" not in r.headers


def test_an_admin_without_the_opt_in_gets_its_own_kind(proxied_client, server_admin):
    r = proxied_client.get("/", headers={HEADER: "root"})
    assert r.status_code == 403
    assert 'data-kind="admin_not_allowed"' in r.text
    assert "Open Shelf directly to sign in." in r.text


@pytest.mark.parametrize("name", ["nobody", "root"])
@pytest.mark.parametrize("extra", [{}, {"HX-Request": "true"}])
def test_api_and_htmx_keep_plain_text(proxied_client, server_admin, name, extra):
    path = "/api/items" if not extra else "/"
    r = proxied_client.get(path, headers={HEADER: name, **extra})
    assert r.status_code == 403
    assert r.headers["content-type"].startswith("text/plain")
    assert "proxy-notice" not in r.text
    assert r.text == PROXY_REFUSAL_TEXT["unknown_user" if name == "nobody" else "admin_not_allowed"]
    assert json.loads(r.headers["hx-trigger"]) == {
        "shelfRefused": {"target": "body", "kind": "access"}}


def test_the_page_follows_accept_language(proxied_client, server_admin, monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "on")
    r = proxied_client.get("/", headers={HEADER: "nobody", "Accept-Language": "de"})
    assert r.status_code == 403
    assert '<html lang="de"' in r.text


def test_health_and_sw_answer_for_a_refused_header(proxied_client, server_admin):
    for path in ("/health", "/sw.js"):
        r = proxied_client.get(path, headers={HEADER: "nobody"})
        assert r.status_code == 200, path
        assert "proxy-notice" not in r.text


def test_an_invite_through_the_proxy_with_an_unknown_header_is_refused(proxied_client, server_admin):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        token = invites.create(db, 2, "member", created_by=server_admin["id"])["token"]
    before = _users()
    r = proxied_client.get(f"/join/{token}", headers={HEADER: "nobody"})
    assert r.status_code == 403
    assert 'data-kind="unknown_user"' in r.text
    assert r.headers["Cache-Control"] == "no-store"
    assert _users() == before


# --- Login and logout through the proxy (T9) ---

from fastapi.testclient import TestClient  # noqa: E402

from tests.conftest import _TEST_CSRF_TOKEN  # noqa: E402

HANDLED = "Sign-in is handled by your proxy"
DIRECT_PEER = "192.168.1.20"


def _set_cookies(resp):
    return resp.headers.get_list("set-cookie")


@pytest.fixture
def member():
    return _create_user("member", "password123", "Member", "editor")


@pytest.mark.parametrize("path", ["/login", "/login?local=1"])
def test_login_through_the_proxy_is_the_message(proxied_client, server_admin, path):
    r = proxied_client.get(path)
    assert r.status_code == 200
    assert HANDLED in r.text
    assert "Sign in at your proxy, then open Shelf again." in r.text
    assert "<form" not in r.text and 'name="password"' not in r.text


def test_post_login_through_the_proxy_never_checks_the_password(proxied_client, server_admin, monkeypatch):
    calls = []
    monkeypatch.setattr("app.routers.auth_routes.verify_password",
                        lambda *a, **k: calls.append(a) or True)
    r = proxied_client.post("/login", data={"username": "root", "password": "password123"},
                            headers={"X-CSRF-Token": "x"}, follow_redirects=False)
    assert r.status_code == 403
    assert HANDLED in r.text
    assert _set_cookies(r) == [] or all("access_token" not in c for c in _set_cookies(r))
    assert calls == []


def _direct_client():
    from app.main import app
    c = TestClient(app, base_url="https://testserver", client=(DIRECT_PEER, 40000))
    c.cookies.set("csrf_token", _TEST_CSRF_TOKEN)
    c.headers.update({"X-CSRF-Token": _TEST_CSRF_TOKEN})
    return c


def test_a_direct_peer_keeps_the_form_and_signs_in(proxied_client, server_admin):
    c = _direct_client()
    for path in ("/login", "/login?local=1"):
        r = c.get(path)
        assert r.status_code == 200
        assert 'name="password"' in r.text and HANDLED not in r.text
    r = c.post("/login", data={"username": "root", "password": "password123"}, follow_redirects=False)
    assert r.status_code == 303
    assert sorted(h.split("=")[0] for h in _set_cookies(r)) == ["access_token", "csrf_token"]


def test_the_feature_off_keeps_todays_login(client, server_admin):
    r = client.get("/login")
    assert 'name="password"' in r.text and HANDLED not in r.text


def test_logout_under_a_header_identity_is_the_signed_out_page(proxied_client, member):
    r = proxied_client.post("/logout", headers={HEADER: "member", "X-CSRF-Token": "x"},
                            follow_redirects=False)
    assert r.status_code == 200
    assert 'data-kind="signed_out"' in r.text
    assert "Signed out of Shelf. Sign out of your proxy to end the session." in r.text
    cookies = sorted((h.split("=")[0], "path=/" in h.lower()) for h in _set_cookies(r))
    assert cookies == [("access_token", True), ("csrf_token", True)]
    assert all("max-age=0" in h.lower() for h in _set_cookies(r))


def test_logout_of_a_cookie_session_still_redirects(admin_client):
    r = admin_client.post("/logout", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login?signed_out=1"


def test_login_with_a_header_identity_redirects_home(proxied_client, member):
    r = proxied_client.get("/login", headers={HEADER: "member"}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/"


def _invite(server_admin):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        return invites.create(db, 2, "member", created_by=server_admin["id"])["token"]


@pytest.mark.parametrize("headers", [{}, {HEADER: ""}, {HEADER: "a\x01b"}])
def test_an_invite_through_the_proxy_with_no_usable_header_is_the_message(proxied_client, server_admin, headers):
    token = _invite(server_admin)
    before = _users()
    for call in (proxied_client.get, lambda u, **k: proxied_client.post(
            u, data={"username": "new", "password": "password123", "password_confirm": "password123"}, **k)):
        r = call(f"/join/{token}", headers=headers)
        assert r.status_code == 403
        assert HANDLED in r.text and "<form" not in r.text
        assert r.headers["Cache-Control"] == "no-store"
    assert _users() == before
    with get_db() as db:
        assert invites.peek(db, token) is not None
