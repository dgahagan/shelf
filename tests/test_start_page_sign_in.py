"""A signed-out launch of the installed app signs in and ends on /start.

`next` is the one literal word `start`, never an address. Every redirect is
compared by equality (G102). The rate-limited case is in
tests/test_rate_limited_sign_in.py.
"""

import pytest

from tests.conftest import signed_in

FIELD = '<input type="hidden" name="next" value="start">'
GOOD = {"username": "admin", "password": "password123"}
# "start " and "START" are near misses: the word is matched exactly.
OTHER = ["/browse", "//evil.example", "https://evil.example/", "START", "start ", ""]


@pytest.fixture(autouse=True)
def _english(monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "off")


@pytest.fixture
def signed_out(client, admin_user):
    client.cookies.delete("access_token")
    return client


def _lands(resp, path):
    assert resp.status_code == 303
    assert resp.headers["location"] == path


def _post(client, **data):
    return client.post("/login", data={**GOOD, **data}, follow_redirects=False)


# --- the middleware's redirect ------------------------------------------------


def test_a_signed_out_launch_carries_the_word(signed_out):
    _lands(signed_out.get("/start", follow_redirects=False), "/login?next=start")


def test_the_launch_query_is_not_copied(signed_out):
    _lands(signed_out.get("/start?next=/browse", follow_redirects=False), "/login?next=start")


@pytest.mark.parametrize("path", ["/browse", "/store", "/start/", "/"])
def test_every_other_path_keeps_the_bare_login(signed_out, path):
    _lands(signed_out.get(path, follow_redirects=False), "/login")


def test_with_no_users_start_goes_to_setup(client):
    _lands(client.get("/start", follow_redirects=False), "/setup")


def test_a_cross_site_launch_is_asked_again_with_its_query(signed_out):
    resp = signed_out.get("/login?next=start", follow_redirects=False, headers={
        "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "cross-site"})
    assert resp.headers["refresh"] == "0;url=/login?next=start"


# --- GET /login ---------------------------------------------------------------


def test_the_form_carries_the_word(signed_out):
    resp = signed_out.get("/login?next=start")
    assert resp.status_code == 200
    assert resp.text.count(FIELD) == 1
    # Inside the form, or it is never posted.
    assert FIELD in resp.text.split("<form", 1)[1].split("</form>", 1)[0]


def test_a_plain_visit_has_no_field(signed_out):
    resp = signed_out.get("/login")
    assert 'name="password"' in resp.text
    assert 'name="next"' not in resp.text


def test_a_live_session_goes_straight_on(client, admin_user):
    signed_in(client, admin_user)
    _lands(client.get("/login?next=start", follow_redirects=False), "/start")
    _lands(client.get("/login", follow_redirects=False), "/")
    _lands(client.get("/login?next=/browse", follow_redirects=False), "/")


# --- POST /login --------------------------------------------------------------


def test_a_sign_in_with_the_word_ends_on_start(signed_out):
    resp = _post(signed_out, next="start")
    _lands(resp, "/start")
    assert "access_token" in resp.cookies


def test_a_sign_in_without_the_field_ends_on_home(signed_out):
    _lands(_post(signed_out), "/")


@pytest.mark.parametrize("bad", [{"password": "wrong"}, {"username": "nobody"}],
                         ids=["wrong password", "unknown user"])
def test_a_failed_attempt_keeps_the_word(signed_out, bad):
    resp = _post(signed_out, next="start", **bad)
    assert resp.status_code == 401
    assert resp.text.count(FIELD) == 1
    resp = _post(signed_out, **bad)
    assert resp.status_code == 401
    assert 'name="next"' not in resp.text


# --- anything but the word ----------------------------------------------------


@pytest.mark.parametrize("value", OTHER)
def test_any_other_value_ends_on_home(signed_out, value):
    _lands(_post(signed_out, next=value), "/")


@pytest.mark.parametrize("value", OTHER)
def test_any_other_value_is_never_rendered(signed_out, value):
    pages = [signed_out.get("/login", params={"next": value}),
             _post(signed_out, next=value, password="wrong")]
    assert [p.status_code for p in pages] == [200, 401]
    for page in pages:
        assert 'name="password"' in page.text
        assert 'name="next"' not in page.text
        if value:
            assert value not in page.text
