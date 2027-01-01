"""A key that no HTTP header can hold never reaches a log, a page or an answer.

The HTTP library puts such a header, and so the key, into the text of its error.
A mocked transport checks no header, so every request here goes through the real
one, to a small server on this machine.
"""
import json
import logging
import threading
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from app.database import get_db, get_setting
from tests.conftest import _insert_item

HALVES = ("MARKERFIRST", "MARKERSECOND")
BROKEN = "\n".join(HALVES)
CURLY = "\u2019".join(HALVES)
ABS = "http://abs.example"


class _Service(BaseHTTPRequestHandler):
    """Every service at once: a small JSON answer to whatever is asked."""

    seen: list = []
    answers: dict = {}

    def _answer(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.seen.append(self.path)
        body = json.dumps(self.answers.get(self.path.split("?")[0], {})).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _answer

    def log_message(self, *args):
        pass


@pytest.fixture
def wire(monkeypatch):
    """The real transport, with every request sent to the server above."""
    server = HTTPServer(("127.0.0.1", 0), _Service)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(_Service, "seen", [])
    monkeypatch.setattr(_Service, "answers", {})
    real = httpx.AsyncHTTPTransport.handle_async_request

    async def to_this_machine(self, request):
        request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=server.server_port)
        return await real(self, request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", to_this_machine)
    from app.services import outbound
    monkeypatch.setattr(outbound, "_interval", lambda host: 0.0)
    yield _Service
    server.shutdown()
    server.server_close()


@pytest.fixture
def nowhere(caplog, capfd):
    """Fails when half a key is in an answer, a log record or the stored log."""
    caplog.set_level(logging.DEBUG)

    def check(*answers):
        out, err = capfd.readouterr()
        with get_db() as db:
            stored = "\n".join(r["message"] for r in db.execute("SELECT message FROM log_entries"))
        logged = "\n".join(caplog.handler.format(r) for r in caplog.records)
        places = {"answer": repr(answers), "log": logged, "stored log": stored, "console": out + err}
        assert [name for name, text in places.items() if any(h in text for h in HALVES)] == []
    return check


def _save(key, value):
    from app.services import server_settings
    from app.crypto import SENSITIVE_KEYS
    with get_db() as db:
        if key in SENSITIVE_KEYS or key.endswith(("_token", "_key")):
            server_settings.write_secret(db, key, value)
        else:
            server_settings.write(db, key, value)


def _events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


# --- the Audiobookshelf token ------------------------------------------------


@pytest.fixture(params=["environment", "setting"])
def source(request):
    return request.param


@pytest.fixture(params=[BROKEN, CURLY], ids=["line-break", "curly-quote"])
def abs_token(request, source, wire, monkeypatch):
    _save("abs_url", ABS)
    _save("abs_sync_interval", "daily")
    _save("abs_excluded_libraries", '["lib"]')
    if source == "environment":
        monkeypatch.setenv("ABS_TOKEN", request.param)
    else:
        _save("abs_token", request.param)
    return request.param


def _says_why(text, token):
    return ("line break" if "\n" in token else "character") in text and "log" not in text


async def test_the_periodic_sync(abs_token, nowhere, caplog):
    from app.main import _abs_sync_pass, _server_backoffs
    assert await _abs_sync_pass() is False
    nowhere()
    assert _says_why(caplog.text, abs_token)
    assert "Traceback" not in caplog.text
    with get_db() as db:
        used = get_setting(db, "abs_url"), get_setting(db, "abs_token")
    assert _server_backoffs.of("abs", *used).failures == 1


def test_sync_now(abs_token, admin_client, nowhere):
    (event,) = _events(admin_client.get("/api/sync/audiobookshelf/stream"))
    nowhere(event)
    assert _says_why(event.get("error") or event.get("message"), abs_token)


def test_the_plain_sync_route(abs_token, admin_client, nowhere):
    answer = admin_client.post("/api/sync/audiobookshelf").json()
    nowhere(answer)
    assert _says_why(answer["error"], abs_token)


@pytest.mark.parametrize("method,path,body", [
    ("POST", "/api/sync/audiobookshelf/test", {}),
    ("GET", "/api/sync/audiobookshelf/libraries", None),
    ("POST", "/api/sync/audiobookshelf/libraries/cleanup", {}),
])
def test_the_other_uses(abs_token, admin_client, nowhere, method, path, body):
    answer = admin_client.request(method, path, json=body).json()
    nowhere(answer)
    assert answer["ok"] is False and _says_why(answer["message"], abs_token)


def test_a_typed_token(wire, admin_client, nowhere):
    answer = admin_client.post("/api/sync/audiobookshelf/test",
                               json={"url": ABS, "token": BROKEN}).json()
    nowhere(answer)
    assert answer["ok"] is False and "line break" in answer["message"]


async def test_a_readers_own_key(wire, nowhere):
    """Saving one with such a character is refused, so this is a second line."""
    from app.services import audiobookshelf
    for key in (BROKEN, CURLY):
        assert await audiobookshelf.finished_listens(ABS, key) == audiobookshelf.AbsFailure("refused")
    nowhere()
    assert wire.seen == []


# --- keys from the environment ----------------------------------------------


def test_white_space_around_a_key_from_the_environment_is_taken_off(wire, admin_client, monkeypatch):
    monkeypatch.setenv("ABS_URL", f" {ABS}\n")
    monkeypatch.setenv("ABS_TOKEN", "\tgood-token \r\n")
    with get_db() as db:
        assert (get_setting(db, "abs_url"), get_setting(db, "abs_token")) == (ABS, "good-token")
    assert admin_client.post("/api/sync/audiobookshelf/test", json={}).json()["ok"] is True


def test_only_white_space_in_the_environment_counts_as_not_set(db, monkeypatch):
    from app import config
    monkeypatch.setenv("ABS_TOKEN", " \n")
    _save("abs_token", "the-saved-one")
    assert get_setting(db, "abs_token") == "the-saved-one"
    assert not config.is_env_override("abs_token")


# --- every other service -----------------------------------------------------


@pytest.mark.parametrize("key", [BROKEN, CURLY], ids=["line-break", "curly-quote"])
@pytest.mark.parametrize("path,settings", [
    ("/api/valuate/test-key", ["isbndb_api_key"]),
    ("/api/tmdb/test-key", ["tmdb_api_key"]),
    ("/api/igdb/test-key", ["igdb_client_id", "igdb_client_secret"]),
    ("/api/settings/google-books/test", ["google_books_api_key"]),
    ("/api/hardcover/test", ["hardcover_token"]),
    ("/api/kavita/test", ["kavita_api_key", "kavita_url"]),
    ("/api/komga/test", ["komga_api_key", "komga_url"]),
    ("/api/romm/test", ["romm_token", "romm_url"]),
])
def test_the_test_button_of_a_service_says_what_is_wrong(wire, admin_client, nowhere, path, settings, key):
    wire.answers["/oauth2/token"] = {"access_token": "granted"}
    for name in settings:
        _save(name, "http://server.example" if name.endswith("_url") else key)
    response = admin_client.post(path, json={})
    nowhere(response.text)
    answer = response.json()
    assert answer["ok"] is False and _says_why(answer["message"], key)
    assert wire.seen == [], "the key must not leave Shelf"


@pytest.mark.parametrize("name", ["komga", "romm", "kavita"])
def test_sync_now_of_the_other_servers(wire, admin_client, nowhere, name):
    _save(f"{name}_url", "http://server.example")
    _save("romm_token" if name == "romm" else f"{name}_api_key", CURLY)
    event = _events(admin_client.get(f"/api/{name}/sync/stream"))[-1]
    nowhere(event)
    assert event["type"] == "error" and _says_why(event["message"], CURLY)


async def test_igdb_with_only_a_bad_client_id(wire, nowhere):
    """The id is in a form field first, so the service may accept it there."""
    from app.services import igdb
    wire.answers["/oauth2/token"] = {"access_token": "granted"}
    async with httpx.AsyncClient() as client:
        answer = await igdb.test_credentials(BROKEN, "secret", client)
        nowhere(answer)
        assert "line break" in answer["message"]
        assert (await igdb.search_games("Zelda", BROKEN, "secret", client)).outcome == "rejected"
    nowhere()


def _lookups():
    from app.services import bgg, discogs, gameupc, googlebooks, hardcover, tmdb
    return {
        "tmdb": lambda c: tmdb.lookup_by_title("Alien", BROKEN, c),
        "googlebooks": lambda c: googlebooks.lookup("9780306406157", c, api_key=BROKEN),
        "discogs": lambda c: discogs.test_connection(BROKEN, c),
        "bgg": lambda c: bgg.search_games("Catan", BROKEN, c),
        "gameupc": lambda c: gameupc.lookup("0123456789", c, api_key=BROKEN),
        "hardcover": lambda c: hardcover.lookup_by_isbn("9780306406157", c, token=BROKEN),
    }


@pytest.mark.parametrize("name", ["tmdb", "googlebooks", "discogs", "bgg", "gameupc", "hardcover"])
async def test_a_lookup_answers_that_the_key_was_refused(wire, nowhere, name):
    """Not "no answer": then the person would look for a fault in the network."""
    async with httpx.AsyncClient() as client:
        result = await _lookups()[name](client)
    nowhere(result)
    assert result.outcome == "rejected"
    assert wire.seen == []


async def test_isbndb_in_the_nightly_pass(wire, nowhere):
    from app.services import isbndb
    async with httpx.AsyncClient() as client:
        with pytest.raises(isbndb.LookupFailed) as failed:
            await isbndb.lookup_price("9780306406157", BROKEN, client, {}, raise_on_failure=True)
    nowhere(str(failed.value))
    assert failed.value.status == 401 and wire.seen == []


@pytest.mark.parametrize("path", ["/api/valuate/all", "/api/valuate/{id}"])
def test_valuation(wire, admin_client, db, nowhere, path):
    item = _insert_item(db, title="Priced", isbn="9780306406157")
    db.commit()
    _save("isbndb_api_key", BROKEN)
    answer = admin_client.post(path.format(id=item)).json()
    nowhere(answer)
    assert answer["ok"] is False and "line break" in answer["message"]


@pytest.mark.parametrize("key", [BROKEN, CURLY], ids=["line-break", "curly-quote"])
@pytest.mark.parametrize("provider", ["anthropic", "openai"])
async def test_photo_intake(wire, nowhere, provider, key):
    from app.services import vision
    with pytest.raises(vision.VisionError) as failed:
        await vision.detect_spines([(b"jpeg", "image/jpeg")],
                                   {"vision_provider": provider, f"{provider}_api_key": key})
    nowhere(str(failed.value))
    assert _says_why(str(failed.value), key)


async def test_the_hardcover_sync(admin_user, wire, nowhere, caplog):
    from app.main import _hardcover_sync_pass
    _save("hc_sync_interval", "daily")
    _save("hardcover_token", BROKEN)
    assert await _hardcover_sync_pass() is False
    nowhere()
    assert "line break" in caplog.text


@pytest.mark.parametrize("url", [
    f"http://user:{HALVES[0]}/x@ntfy.example/topic",  # the port is half a password
    f"http://ntfy.example/{BROKEN}",
])
async def test_a_notification_address(wire, nowhere, url):
    from app.services import notify
    assert await notify.send_notification(url, "Title", "Text") is False
    nowhere()


def test_a_proxy_address_with_a_bad_password(monkeypatch, admin_client, nowhere):
    """`/` inside the password ends the host, so the error names half of it."""
    _save("abs_url", ABS)
    _save("abs_token", "good")
    monkeypatch.setenv("HTTP_PROXY", f"http://user:{HALVES[0]}/x@proxy.example:3128")
    nowhere(admin_client.get("/api/sync/audiobookshelf/stream").text)


# --- the last line: no log line holds the text of such an error --------------


def _raised(make):
    try:
        try:
            raise make()
        except Exception as exc:
            raise RuntimeError(f"wrapped: {exc}") from exc
    except RuntimeError as exc:
        return exc


_REQUEST = httpx.Request("GET", f"http://x.example/?api_key={HALVES[0]}")


@pytest.mark.parametrize("make", [
    lambda: httpx.LocalProtocolError(f"Illegal header value b'Bearer {HALVES[0]}'"),
    lambda: httpx.InvalidURL(f"Invalid port: '{HALVES[0]}'"),
    lambda: httpx.HTTPStatusError(f"Client error '404' for url '{_REQUEST.url}'\nFor more: x",
                                  request=_REQUEST, response=httpx.Response(404)),
], ids=["header", "address", "status"])
def test_a_traceback_keeps_its_frames_and_loses_the_text(nowhere, caplog, make):
    import app.main  # noqa: F401  installs it
    exc = _raised(make)
    assert HALVES[0] in "".join(traceback.format_exception(exc)), "the sample holds no key"
    log = logging.getLogger("app.test_unsendable_keys")
    log.error("It failed", exc_info=exc)
    log.warning("It failed: %s", exc.__cause__)
    nowhere()
    assert "_raised" in caplog.text and type(exc.__cause__).__name__ in caplog.text


def test_other_errors_are_logged_in_full(caplog):
    import app.main  # noqa: F401
    log = logging.getLogger("app.test_unsendable_keys")
    log.error("It failed", exc_info=_raised(lambda: httpx.ConnectError("certificate has expired")))
    assert caplog.text.count("certificate has expired") == 2


@pytest.mark.parametrize("key", [BROKEN, CURLY], ids=["line-break", "curly-quote"])
async def test_a_librarything_token_is_sent_in_coded_form_and_is_in_no_log(key, caplog):
    """The one key that is part of an address. The changelog names this exception."""
    from app.services import librarything
    asked = []

    def refuse(request):
        asked.append(str(request.url))
        return httpx.Response(401)

    with caplog.at_level("DEBUG"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
            answer = await librarything.related_isbns("9780306406157", key, client)
    (url,) = asked
    assert url.isascii() and url.isprintable() and "%" in url
    assert answer.outcome == "rejected"
    assert not [half for half in HALVES if half in caplog.text]
