"""A stream refused by AuthMiddleware, a role gate or the request limit says why.

A page script can read neither the status nor the body of a refused
`EventSource`, so such a request (`auth.is_stream_request`) is answered with
200 and one error frame (G125). Only the form differs: the same requests are
refused, nothing starts and nothing is written. Every other request keeps its
answer.

Seeds are committed before the first request (G48).
"""

import json
from types import SimpleNamespace

import pytest

from app import household, i18n
from app.auth import PROXY_REFUSAL_TEXT, is_stream_request
from app.database import get_db
from tests.conftest import _create_user, _principal, signed_in
from tests.test_db_restore import _state
from tests.test_page_owner import STREAMS, _frames, _stream
from tests.test_page_owner import ran as ran, world as world
from tests.test_rate_limit_refusals import IP, RPM, _fill, _token, _token_key
from tests.test_rate_limit_refusals import limiter as limiter

ROLE = "You no longer have access here. Shelf refused this request."
SIGNED_OUT = "You are signed out, so nothing was started. Sign in in another tab, then try again here."
LIMIT = "Too many requests — try again in 13 s"
NO_LIBRARY = "You are not in any library yet. Ask an owner for an invite."
LIMIT_DE = "Zu viele Anfragen – in 13 s erneut versuchen"

SSE = {"Accept": "text/event-stream"}
STREAM = "/api/valuate/stream"
ROLE_GATED_POST = "/api/locations"
ACCESS_TRIGGER = {"shelfRefused": {"target": "body", "kind": "access"}}


@pytest.fixture(autouse=True)
def _english(monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "off")  # G166


def _execute(sql, *params):
    with household.household_scope(None), get_db() as db:
        assert db.execute(sql, params).rowcount > 0


def _demote(client, me):
    """The role and the server-admin flag are taken away in the same library."""
    _execute("UPDATE household_members SET role = 'viewer' WHERE user_id = ?", me)
    _execute("UPDATE users SET is_server_admin = 0 WHERE id = ?", me)


def _sign_out(client, me):
    client.cookies.clear()


def _leave(client, me):
    _execute("DELETE FROM household_members WHERE user_id = ?", me)


REFUSALS = [
    pytest.param(_demote, ROLE, id="role"),
    pytest.param(_sign_out, SIGNED_OUT, id="signed out"),
    pytest.param(_leave, NO_LIBRARY, id="no library"),
]


def _answers(client, **headers):
    """{stream: its frames}, for every stream of Shelf."""
    answers = {}
    for path in STREAMS:
        resp = client.get(path, headers=SSE | headers, follow_redirects=False)
        assert "hx-trigger" not in resp.headers
        answers[path] = _frames(resp)
    return answers


def _all(message):
    return {path: [{"type": "error", "message": message}] for path in STREAMS}


# --- the stream form ----------------------------------------------------------


@pytest.mark.parametrize("refuse, sentence", REFUSALS)
def test_a_refused_stream_says_why_and_does_nothing(client, world, ran, refuse, sentence):
    refuse(client, world["me"])
    before = _state()
    assert _answers(client) == _all(sentence)
    assert ran == []
    assert _state() == before


@pytest.mark.parametrize("name, kind", [("nobody", "unknown_user"), ("root", "admin_not_allowed")])
def test_a_stream_refused_by_the_proxy_sign_in_says_why(proxied_client, ran, name, kind):
    _create_user("root", "password123", "Root", "admin")
    before = _state()
    assert _answers(proxied_client, **{"Remote-User": name}) == _all(PROXY_REFUSAL_TEXT[kind])
    assert ran == []
    assert _state() == before


def test_a_stream_refused_by_a_role_says_why_to_htmx_too(client, world, ran):
    """The stream form is asked for first, so there is no `HX-Redirect`."""
    _demote(client, world["me"])
    resp = client.get(STREAM, headers=SSE | {"HX-Request": "true"}, follow_redirects=False)
    assert _frames(resp) == [{"type": "error", "message": ROLE}]
    assert "hx-redirect" not in resp.headers and "hx-trigger" not in resp.headers
    assert ran == []


def test_a_stream_refused_by_a_missing_sign_in_says_why_to_htmx_too(client, world, ran):
    """The error frame, and not htmx's 401 with its way to the sign-in page."""
    _sign_out(client, world["me"])
    resp = client.get(STREAM, headers=SSE | {"HX-Request": "true"}, follow_redirects=False)
    assert _frames(resp) == [{"type": "error", "message": SIGNED_OUT}]
    assert "hx-redirect" not in resp.headers and "hx-trigger" not in resp.headers
    assert ran == []


SERVER_ADMIN_STREAMS = {"/api/komga/sync/stream", "/api/kavita/sync/stream", "/api/romm/sync/stream",
                        "/api/sync/audiobookshelf/stream"}
EDITOR_STREAMS = {"/api/hardcover/export/stream", "/api/hardcover/import/stream"}


@pytest.mark.parametrize("role, server_admin, allowed", [
    ("viewer", True, SERVER_ADMIN_STREAMS),
    ("admin", False, set(STREAMS) - SERVER_ADMIN_STREAMS),
    ("editor", False, EDITOR_STREAMS),
    ("viewer", False, set()),
], ids=["server admin who is a viewer", "owner", "member", "viewer"])
def test_who_may_open_a_stream_has_not_changed(client, ran, role, server_admin, allowed):
    signed_in(client, _principal("pat", role, server_admin=server_admin))
    for path in STREAMS:
        resp = _stream(client, path)
        if path in allowed:
            assert resp.text == "ran", path
        else:
            assert _frames(resp) == [{"type": "error", "message": ROLE}], path
    assert set(ran) == allowed and len(ran) == len(allowed)


# --- what is no stream keeps its answer, whatever it accepts --------------------


def _answer(resp):
    return resp.status_code, resp.text, resp.headers.get("location")


@pytest.mark.parametrize("headers", [SSE, {}], ids=["accepts a stream", "plain"])
def test_a_refused_write_never_reads_as_done(client, world, headers):
    def post():
        return client.post(ROLE_GATED_POST, data={"name": "Attic"}, headers=headers, follow_redirects=False)

    before = _state()
    _demote(client, world["me"])
    assert _answer(post()) == (403, "Forbidden", None)
    _leave(client, world["me"])
    assert _answer(post()) == (403, "No library membership", None)
    _sign_out(client, world["me"])
    assert _answer(post()) == (303, "", "/login")
    assert _state()[1]["locations"] == before[1]["locations"]


@pytest.mark.parametrize("headers", [SSE, {}], ids=["accepts a stream", "plain"])
def test_the_api_for_machines_and_the_pages_keep_their_answers(client, world, headers):
    def get(path):
        return client.get(path, headers=headers, follow_redirects=False)

    _demote(client, world["me"])
    assert _answer(get("/settings")) == (303, "", "/browse")
    _leave(client, world["me"])
    assert _answer(get("/api/v1/stats")) == (403, "No library membership", None)
    page = get("/browse")
    assert page.status_code == 403 and page.headers["content-type"].startswith("text/html")
    _sign_out(client, world["me"])
    v1 = get("/api/v1/stats")
    assert v1.status_code == 401 and v1.json()["error"] == "unauthorized"
    assert _answer(get("/browse")) == (303, "", "/login")
    login = get("/login")
    assert login.status_code == 200 and login.headers["content-type"].startswith("text/html")


def test_a_foreign_stream_request_stays_403(client, world, ran):
    resp = client.get(STREAM, headers=SSE | {"Sec-Fetch-Site": "same-site"}, follow_redirects=False)
    assert _answer(resp) == (403, "Cross-site request refused", None)
    assert ran == []


def test_a_stream_before_the_first_account_still_leads_to_setup(client):
    assert _answer(_stream(client, STREAM)) == (303, "", "/setup")


# --- a stream path asked for without the header ---------------------------------


@pytest.mark.parametrize("refuse, plain, htmx", [
    pytest.param(_demote, (403, "Forbidden", None, None, None), (403, "", None, "/login", None), id="role"),
    pytest.param(_sign_out, (303, "", "/login", None, None), (401, "", None, "/login", None), id="signed out"),
    pytest.param(_leave, (403, "No library membership", None, None, ACCESS_TRIGGER),
                 (403, "No library membership", None, None, ACCESS_TRIGGER), id="no library"),
])
def test_without_the_header_a_refusal_is_as_before(client, world, ran, refuse, plain, htmx):
    def answers(**headers):
        found = []
        for path in STREAMS:
            resp = client.get(path, headers=headers, follow_redirects=False)
            assert not resp.headers.get("content-type", "").startswith("text/event-stream")
            trigger = resp.headers.get("hx-trigger")
            answer = (*_answer(resp), resp.headers.get("hx-redirect"), trigger and json.loads(trigger))
            if answer not in found:
                found.append(answer)
        return found

    refuse(client, world["me"])
    assert answers() == [plain]
    assert answers(**{"HX-Request": "true"}) == [htmx]
    assert ran == []


@pytest.mark.parametrize("name, kind", [("nobody", "unknown_user"), ("root", "admin_not_allowed")])
def test_without_the_header_the_proxy_text_stays_english(proxied_client, stub_catalog, name, kind):
    _create_user("root", "password123", "Root", "admin")
    resp = proxied_client.get(STREAM, headers={"Remote-User": name, "Accept-Language": "de"})
    assert _answer(resp) == (403, PROXY_REFUSAL_TEXT[kind], None)
    assert resp.headers["content-type"].startswith("text/plain")
    assert json.loads(resp.headers["hx-trigger"]) == ACCESS_TRIGGER


# --- language -------------------------------------------------------------------


@pytest.fixture
def stub_catalog(monkeypatch):
    """A catalog that marks what goes through it, and in which language. A test
    with it does not wait for the translators."""
    monkeypatch.setenv("SHELF_I18N", "on")
    monkeypatch.setattr(i18n, "_catalog", lambda domain, lang: SimpleNamespace(
        gettext=lambda message: f"{domain}/{lang}: {message}"))


@pytest.mark.parametrize("refuse, sentence", [
    pytest.param(_demote, ROLE, id="role"), pytest.param(_leave, NO_LIBRARY, id="no library")])
def test_a_signed_in_refusal_is_in_the_saved_language(client, world, ran, stub_catalog, refuse, sentence):
    _execute("UPDATE users SET language = 'de' WHERE id = ?", world["me"])
    refuse(client, world["me"])
    assert _answers(client, **{"Accept-Language": "it"}) == _all(f"messages/de: {sentence}")


def test_a_signed_out_refusal_is_in_the_browsers_language(client, world, ran, stub_catalog):
    _execute("UPDATE users SET language = 'it' WHERE id = ?", world["me"])
    _sign_out(client, world["me"])
    assert _answers(client, **{"Accept-Language": "de"}) == _all(f"messages/de: {SIGNED_OUT}")


@pytest.mark.parametrize("name, kind", [("nobody", "unknown_user"), ("root", "admin_not_allowed")])
def test_the_proxy_refusal_has_the_words_of_the_notice_page(proxied_client, name, kind):
    """The page's sentences are translated, so the frame's are too."""
    _create_user("root", "password123", "Root", "admin")
    page = proxied_client.get("/", headers={"Remote-User": name})
    assert page.status_code == 403
    assert f">{PROXY_REFUSAL_TEXT[kind]}</p>" in page.text


@pytest.mark.parametrize("name, kind", [("nobody", "unknown_user"), ("root", "admin_not_allowed")])
def test_the_proxy_refusal_is_translated_in_a_stream(proxied_client, ran, stub_catalog, name, kind):
    _create_user("root", "password123", "Root", "admin")
    answers = _answers(proxied_client, **{"Remote-User": name, "Accept-Language": "de"})
    assert answers == _all(f"messages/de: {PROXY_REFUSAL_TEXT[kind]}")


# --- the request limit ----------------------------------------------------------

# `limiter` comes after `world` in every signature: the client fixture switches
# the limiter off (G151). A bucket whose oldest hit is 47.3 s old frees in 13 s.


@pytest.mark.parametrize("extra", [{}, {"HX-Request": "true"}], ids=["stream", "htmx too"])
def test_a_stream_over_the_limit_says_how_long_to_wait(client, world, ran, limiter, extra):
    before = _state()
    for path in STREAMS:
        _fill(limiter, IP, oldest_age=47.3)
        hits = {key: list(times) for key, times in limiter._hits.items()}
        resp = client.get(path, headers=SSE | extra, follow_redirects=False)
        assert _frames(resp) == [{"type": "error", "message": LIMIT}], path
        assert "retry-after" not in resp.headers and "hx-trigger" not in resp.headers
        assert limiter._hits == hits  # the refusal is not charged
    assert ran == []
    assert _state() == before


def test_a_stream_with_room_in_the_bucket_still_runs(client, world, ran, limiter):
    _fill(limiter, IP, n=RPM - 1)
    assert _stream(client, STREAM).text == "ran"
    assert len(limiter._hits[IP]) == RPM
    assert _frames(_stream(client, STREAM))[0]["type"] == "error"
    assert ran == [STREAM]


@pytest.mark.parametrize("flag, sentence", [("on", LIMIT_DE), ("off", LIMIT)])
def test_the_limits_sentence_is_in_the_browsers_language(client, world, limiter, monkeypatch, flag, sentence):
    monkeypatch.setenv("SHELF_I18N", flag)
    _execute("UPDATE users SET language = 'it' WHERE id = ?", world["me"])
    _fill(limiter, IP, oldest_age=47.3)
    resp = client.get(STREAM, headers=SSE | {"Accept-Language": "de"}, follow_redirects=False)
    assert _frames(resp) == [{"type": "error", "message": sentence}]


def test_the_limiter_puts_the_language_back(monkeypatch):
    from app.main import _refusal

    monkeypatch.setenv("SHELF_I18N", "on")
    request = _request("GET", STREAM, "text/event-stream")
    request.headers["accept-language"] = "de"
    token = i18n.current_locale.set("it")
    try:
        assert json.loads(_refusal(request, 13).body.removeprefix(b"data: "))["message"] == LIMIT_DE
        assert i18n.current_locale.get() == "it"
    finally:
        i18n.current_locale.reset(token)


def _assert_plain_429(resp):
    assert _answer(resp) == (429, "Rate limit exceeded", None)
    assert resp.headers["retry-after"] == "13"
    assert "hx-trigger" not in resp.headers


@pytest.mark.parametrize("full", ["ip", "token"])
def test_a_program_over_its_limit_keeps_the_429(client, viewer_user, db, limiter, full):
    token = _token(db, viewer_user)
    _fill(limiter, IP if full == "ip" else _token_key(token), oldest_age=47.3)
    _assert_plain_429(client.get("/api/v1/stats", headers=SSE | {"Authorization": f"Bearer {token}"}))


def test_a_bearer_never_gets_the_frame_whatever_its_path():
    """`/api/v1` alone would keep it out today; `htmx=False` is the rule."""
    from app.main import _refusal

    resp = _refusal(_request("GET", STREAM, "text/event-stream"), 13, htmx=False)
    assert (resp.status_code, resp.body, resp.headers["retry-after"]) == (429, b"Rate limit exceeded", "13")


@pytest.mark.parametrize("headers", [SSE, {}], ids=["accepts a stream", "plain"])
def test_a_write_over_the_limit_keeps_the_429(client, world, limiter, headers):
    before = _state()
    _fill(limiter, IP, oldest_age=47.3)
    _assert_plain_429(client.post(ROLE_GATED_POST, data={"name": "Attic"}, headers=headers, follow_redirects=False))
    assert _state() == before


def test_a_sign_in_over_its_limit_keeps_its_page(client, world, limiter):
    _fill(limiter, "login:" + IP, oldest_age=47.3, n=limiter.LOGIN_RPM)
    resp = client.post("/login", data={"username": "olive", "password": "password123"},
                       headers=SSE, follow_redirects=False)
    assert resp.status_code == 429 and 'name="password"' in resp.text
    assert resp.headers["retry-after"] == "13" and "set-cookie" not in resp.headers


def test_without_the_header_a_stream_over_the_limit_is_as_before(client, world, ran, limiter):
    for path in STREAMS:
        _fill(limiter, IP, oldest_age=47.3)
        _assert_plain_429(client.get(path, follow_redirects=False))
    assert ran == []


# --- the predicate --------------------------------------------------------------


def _request(method, path, accept):
    return SimpleNamespace(method=method, url=SimpleNamespace(path=path),
                           headers={} if accept is None else {"accept": accept})


PATHS = {"/api/x": True, "/api/v10/x": True, "/api/v1x": True, STREAM: True,
         "/api": False, "/api/v1": False, "/api/v1/": False, "/api/v1/stats": False,
         "/login": False, "/": False, "/apix": False}


@pytest.mark.parametrize("path, under_api", PATHS.items(), ids=list(PATHS))
def test_what_counts_as_a_stream_request(path, under_api):
    from app.main import _is_v1
    for accept in ("text/event-stream", "application/json, text/event-stream;q=0.9"):
        assert is_stream_request(_request("GET", path, accept)) is under_api
        for method in ("HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"):
            assert is_stream_request(_request(method, path, accept)) is False
    for accept in (None, "", "*/*", "text/html"):
        assert is_stream_request(_request("GET", path, accept)) is False
    assert under_api is (path.startswith("/api/") and not _is_v1(path))


def test_the_header_is_read_before_the_method():
    """The gate census asks the gates with a request that has no method."""
    assert is_stream_request(SimpleNamespace(headers={}, url=SimpleNamespace(path="/x"))) is False
