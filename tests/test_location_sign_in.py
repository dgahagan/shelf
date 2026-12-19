"""A signed-out visit to a location signs in and ends on that location.

`next` is a word, `location-<id>`, never an address. Every redirect is compared
by equality (G102). The rate-limited case is in
tests/test_rate_limited_sign_in.py, and the word `start` in
tests/test_start_page_sign_in.py.
"""

import pytest

from app import sign_in_return
from app.base_path import BasePathHeadersMiddleware
from tests.conftest import _insert_location, signed_in

FIELD = '<input type="hidden" name="next" value="location-7">'
GOOD = {"username": "admin", "password": "password123"}
BIGGEST = "9223372036854775807"
TOO_BIG = "9223372036854775808"
XS = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "cross-site"}

NEAR_PATHS = [
    "/location/", "/location/0", "/location/07", "/location/-1", "/location/7/",
    "/location/7/labels", "/location/7%0a", "/location/%D9%A7", f"/location/{TOO_BIG}",
    "/location/12345678901234567890", "/location", "/Location/7", "//location/7",
    "/location/7%2f..%2fx", "/location/7%3fx", "/x/location/7",
]
NEAR_WORDS = [
    "location-0", "location-07", "location-7 ", " location-7", "Location-7", "location-",
    "location--1", "location-7/../x", "location-7\n", "location-٧", f"location-{TOO_BIG}",
    "location-12345678901234567890", "/location/7", "//evil.example",
    "location-7//evil.example",
]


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


def _get(client, path, **kw):
    # Absolute, so `//location/7` is sent as a path and not read as a host.
    return client.get(f"https://testserver{path}", follow_redirects=False, **kw)


def _post(client, **data):
    return client.post("/login", data={**GOOD, **data}, follow_redirects=False)


# --- the middleware's redirect ------------------------------------------------


@pytest.mark.parametrize("path, number", [
    ("/location/7", "7"),
    ("/location/7?next=/browse", "7"),
    (f"/location/{BIGGEST}", BIGGEST),
])
def test_a_signed_out_visit_carries_the_word(signed_out, path, number):
    _lands(_get(signed_out, path), f"/login?next=location-{number}")


@pytest.mark.parametrize("path", NEAR_PATHS)
def test_every_other_path_keeps_the_bare_login(signed_out, path):
    _lands(_get(signed_out, path), "/login")


@pytest.mark.parametrize("method", ["HEAD", "POST"])
def test_only_a_get_carries_the_word(signed_out, method):
    _lands(signed_out.request(method, "/location/7", follow_redirects=False), "/login")


@pytest.mark.parametrize("path", ["/location/7", "/start"])
def test_an_htmx_request_carries_no_word(signed_out, path):
    resp = _get(signed_out, path, headers={"HX-Request": "true"})
    assert resp.status_code == 401
    assert resp.headers["hx-redirect"] == "/login"
    assert "location" not in resp.headers


def test_with_no_users_a_location_goes_to_setup(client):
    _lands(_get(client, "/location/7"), "/setup")


def test_a_cross_site_arrival_is_asked_again(signed_out):
    resp = _get(signed_out, "/location/7", headers=XS)
    assert resp.status_code == 200
    assert resp.headers["refresh"] == "0;url=/location/7"


# --- GET /login ---------------------------------------------------------------


def test_the_form_carries_the_word(signed_out):
    resp = signed_out.get("/login?next=location-7")
    assert resp.status_code == 200
    assert resp.text.count(FIELD) == 1
    # Inside the form, or it is never posted.
    assert FIELD in resp.text.split("<form", 1)[1].split("</form>", 1)[0]


def test_the_page_does_not_say_whether_the_location_exists(signed_out, db):
    real = _insert_location(db, "Attic box")
    db.commit()
    missing = 999999
    visits = [_get(signed_out, f"/location/{n}") for n in (real, missing)]
    _lands(visits[0], f"/login?next=location-{real}")
    _lands(visits[1], f"/login?next=location-{missing}")
    here, gone = (signed_out.get(v.headers["location"]).text for v in visits)
    assert here.count(f"location-{real}") == 1
    assert here.replace(f"location-{real}", "location-N") == gone.replace(
        f"location-{missing}", "location-N")


def test_a_live_session_goes_straight_on(client, admin_user):
    signed_in(client, admin_user)
    _lands(client.get("/login?next=location-7", follow_redirects=False), "/location/7")


# --- POST /login --------------------------------------------------------------


@pytest.mark.parametrize("number", ["7", BIGGEST])
def test_a_sign_in_with_the_word_ends_on_the_location(signed_out, number):
    resp = _post(signed_out, next=f"location-{number}")
    _lands(resp, f"/location/{number}")
    assert "access_token" in resp.cookies


@pytest.mark.parametrize("bad", [{"password": "wrong"}, {"username": "nobody"}],
                         ids=["wrong password", "unknown user"])
def test_a_failed_attempt_keeps_the_word(signed_out, bad):
    resp = _post(signed_out, next="location-7", **bad)
    assert resp.status_code == 401
    assert resp.text.count(FIELD) == 1
    _lands(_post(signed_out, next="location-7"), "/location/7")


# --- anything but the word ----------------------------------------------------


@pytest.mark.parametrize("value", NEAR_WORDS)
def test_a_near_miss_ends_on_home(signed_out, value):
    _lands(_post(signed_out, next=value), "/")


@pytest.mark.parametrize("value", NEAR_WORDS)
def test_a_near_miss_with_a_live_session_ends_on_home(client, admin_user, value):
    signed_in(client, admin_user)
    _lands(client.get("/login", params={"next": value}, follow_redirects=False), "/")


@pytest.mark.parametrize("value", NEAR_WORDS)
def test_a_near_miss_is_never_rendered(signed_out, value):
    pages = [signed_out.get("/login", params={"next": value}),
             _post(signed_out, next=value, password="wrong")]
    assert [p.status_code for p in pages] == [200, 401]
    for page in pages:
        assert 'name="password"' in page.text
        assert 'name="next"' not in page.text
        assert value not in page.text


# The form parser may normalise a newline on its way in, so the module is
# asked directly too.
@pytest.mark.parametrize("value", NEAR_WORDS)
def test_the_module_refuses_a_near_word(value):
    assert sign_in_return.landing(value) is None


@pytest.mark.parametrize("path", ["/location/7\n", "/location/٧", "/location/7\r\nX: 1", "/start\n"])
def test_the_module_refuses_a_near_path(path):
    assert sign_in_return.word_for(path) is None


# --- under a base path --------------------------------------------------------


def test_the_way_back_keeps_the_base_path(signed_out, with_base_path):
    from starlette.testclient import TestClient

    # The header stage is installed at import only when a base path is set.
    outer = TestClient(BasePathHeadersMiddleware(signed_out.app, with_base_path),
                       base_url="https://testserver")
    outer.cookies.update(signed_out.cookies)
    outer.headers.update({"X-CSRF-Token": signed_out.headers["X-CSRF-Token"]})
    _lands(_get(outer, "/location/7"), f"{with_base_path}/login?next=location-7")
    _lands(_post(outer, next="location-7"), f"{with_base_path}/location/7")
