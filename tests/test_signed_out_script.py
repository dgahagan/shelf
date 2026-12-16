"""Only a page that follows a sign-out clears this device's Store data.

`static/js/signed-out.js` removes the offline library list. An expired session
also lands on `/login`, so that page must load the script only after a real
sign-out. The browser half is `tests/e2e/test_sign_out.py`.
"""
import re
from pathlib import Path

import pytest

from tests.conftest import _create_user

HEADER = "Remote-User"
STATIC = Path(__file__).resolve().parent.parent / "static"

_SCRIPT = re.compile(r'<script[^>]*\bsrc="([^"]*)"')
_CLEANUP = ["/static/live/js/shelf-url.js", "/static/live/js/signed-out.js"]


def _scripts(resp):
    """The page's scripts, in load order: shelfUrl() must exist before its caller."""
    assert resp.text.count("<script") == len(_SCRIPT.findall(resp.text))
    return _SCRIPT.findall(resp.text)


@pytest.fixture(autouse=True)
def _english(monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "off")  # G166


@pytest.fixture
def member():
    return _create_user("member", "password123", "Member", "editor")


@pytest.fixture
def server_admin():
    return _create_user("root", "password123", "Root", "admin")


# --- the pages that clear the device ------------------------------------------------

def test_the_page_after_a_sign_out_loads_the_script(client, admin_user):
    # A real sign-in, so the cookie jar obeys the sign-out's deletions.
    client.post("/login", data={"username": "admin", "password": "password123"})
    resp = client.post("/logout")
    assert resp.status_code == 200
    assert (resp.url.path, resp.url.query) == ("/login", b"signed_out=1")
    assert _scripts(resp) == _CLEANUP
    assert '<meta name="shelf-base" content="">' in resp.text


def test_the_sub_path_reaches_the_script(client, admin_user, with_base_path):
    resp = client.get("/login?signed_out=1")
    assert _scripts(resp) == [with_base_path + path for path in _CLEANUP]
    assert f'<meta name="shelf-base" content="{with_base_path}">' in resp.text


def test_a_cookie_session_signing_out_through_the_proxy_loads_it(proxied_client, member):
    """With no identity header the answer is the proxy's form of the login page."""
    resp = proxied_client.post("/logout")
    assert resp.status_code == 200
    assert 'data-testid="proxy-handled"' in resp.text
    assert _scripts(resp) == _CLEANUP


def test_the_proxy_signed_out_notice_loads_it(proxied_client, member):
    resp = proxied_client.post("/logout", headers={HEADER: "member"}, follow_redirects=False)
    assert resp.status_code == 200
    assert 'data-kind="signed_out"' in resp.text
    assert _scripts(resp) == _CLEANUP
    assert '<meta name="shelf-base" content="">' in resp.text


# --- the pages that must not --------------------------------------------------------

@pytest.mark.parametrize("path", ["/login", "/login?signed_out=0", "/login?signed_out=", "/login?local=1"])
def test_an_ordinary_login_page_loads_no_script(client, admin_user, path):
    resp = client.get(path)
    assert resp.status_code == 200
    assert 'name="password"' in resp.text
    assert "<script" not in resp.text


def test_an_expired_session_lands_on_a_login_page_with_no_script(client, admin_user):
    resp = client.get("/store")
    assert (resp.url.path, resp.url.query) == ("/login", b"")
    assert "<script" not in resp.text


def test_a_failed_sign_in_loads_no_script(client, admin_user):
    resp = client.post("/login", data={"username": "admin", "password": "wrongpassword"})
    assert resp.status_code == 401
    assert 'name="password"' in resp.text
    assert "<script" not in resp.text


@pytest.mark.parametrize("name, kind", [("nobody", "unknown_user"), ("root", "admin_not_allowed")])
def test_a_refused_proxy_sign_in_loads_no_script(proxied_client, server_admin, name, kind):
    resp = proxied_client.get("/", headers={HEADER: name})
    assert resp.status_code == 403
    assert f'data-kind="{kind}"' in resp.text
    assert "<script" not in resp.text


def test_a_live_session_never_reaches_the_script(admin_client):
    """A forged link cannot clear the device of somebody who is signed in."""
    resp = admin_client.get("/login?signed_out=1", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"


# --- the names agree with the code that writes them ---------------------------------

def _literal(source, name):
    found = re.findall(rf"\bvar {name} = '([^']+)';", source)
    assert len(found) == 1, (name, found)
    return found[0]


def test_the_prefixes_are_the_ones_the_store_and_the_worker_use():
    script = (STATIC / "js" / "signed-out.js").read_text()
    store = (STATIC / "js" / "store.js").read_text()
    worker = (STATIC / "sw.js").read_text()

    listed = re.search(r"var DATA_PREFIXES = \[([^\]]*)\];", script).group(1)
    prefixes = re.findall(r"'([^']+)'", listed)
    assert prefixes == [_literal(store, "DATA_PREFIX"), _literal(store, "ELSEWHERE_PREFIX")]

    cache_prefix = _literal(script, "CACHE_PREFIX")
    assert re.findall(r"const CACHE = `([^$`]*)\$\{SW_VERSION\}`;", worker) == [cache_prefix]

    # The unsent scans stay on the device.
    queue_key = _literal(store, "QUEUE_KEY")
    assert not any(queue_key.startswith(p) for p in prefixes)


def test_the_worker_does_not_precache_the_script():
    assert "signed-out" not in (STATIC / "sw.js").read_text()
