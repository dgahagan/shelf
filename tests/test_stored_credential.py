"""A stored credential goes only to the address it was stored with.

Audiobookshelf, Komga, Kavita and RomM each keep an address and a credential. A
connection test must not send the stored credential to another address, and a
save must not point a kept credential at another server. The OpenAI-compatible
vision card follows the save rule too. Every case runs through the HTTP routes,
with the real client recorded at its transport.
"""
import json
import re
import sqlite3
from html import unescape

import httpx
import pytest

import app.config
from app.crypto import encrypt_value, get_encryption_key
from app.database import get_db, get_setting
from app.services import stored_credential

STORED = "stored-credential-aaa"
TYPED = "typed-credential-bbb"
PATH_URL = "https://media.example/base"
PUBLIC = "https://public.example"


class Service:
    """One integration: its routes, its setting keys and its exact messages."""

    def __init__(self, name, *, cred_field, cred_key, words):
        self.name = name
        self.url_key = f"{name}_url"
        self.public_key = f"{name}_public_url"
        self.cred_field = cred_field
        self.cred_key = cred_key
        self.test_refusal = (
            f"The saved {words} is only used with the saved address. "
            f"Enter the {words} to test a different one."
        )
        self.save_refusal = (
            f"Changing the address needs the {words} again. "
            f'Enter it, or tick "Remove saved {words}". Nothing was saved.'
        )

    @property
    def keys(self):
        return (self.url_key, self.public_key, self.cred_key)

    def test(self, client, **body):
        path = "/api/sync/audiobookshelf/test" if self.name == "abs" else f"/api/{self.name}/test"
        resp = client.post(path, json=body)
        assert resp.status_code == 200
        return resp.json()

    def save(self, client, *, url, cred="", public=PUBLIC, clear=False):
        """Save the card and answer whether it was accepted. A refusal must
        carry the exact message or address."""
        if self.name == "abs":
            data = {"abs_url": url, "abs_public_url": public, "abs_token": cred}
            if clear:
                data["clear_abs_token"] = "on"
            resp = client.post("/api/settings", data=data, follow_redirects=False)
            assert resp.status_code == 303
            if resp.headers["location"] == "/settings":
                return True
            assert resp.headers["location"] == "/settings?abs_url_error=token_needed"
            return False
        body = {"url": url, "public_url": public, self.cred_field: cred,
                f"clear_{self.cred_field}": clear}
        resp = client.post(f"/api/{self.name}/settings", json=body)
        assert resp.status_code == 200
        if resp.json()["ok"]:
            return True
        assert resp.json()["message"] == self.save_refusal
        return False


ABS = Service("abs", cred_field="token", cred_key="abs_token", words="token")
KOMGA = Service("komga", cred_field="api_key", cred_key="komga_api_key", words="API key")
KAVITA = Service("kavita", cred_field="api_key", cred_key="kavita_api_key", words="auth key")
ROMM = Service("romm", cred_field="token", cred_key="romm_token", words="token")


@pytest.fixture(params=[ABS, KOMGA, KAVITA, ROMM], ids=lambda s: s.name)
def service(request):
    return request.param


@pytest.fixture(autouse=True)
def _no_abs_env(monkeypatch):
    for name in ("ABS_URL", "ABS_PUBLIC_URL", "ABS_TOKEN"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def outbound(monkeypatch):
    """Every request that would leave the process, as the transport saw it."""
    sent = []

    async def handle(self, request):
        sent.append(request)
        payload = {"libraries": []} if request.url.path.endswith("/api/libraries") else []
        return httpx.Response(200, json=payload, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return sent


def _store(**values):
    with get_db() as db:
        for key, value in values.items():
            db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )


def _store_service(service, *, url=PATH_URL, cred=STORED):
    _store(**{
        service.url_key: url,
        service.public_key: PUBLIC,
        service.cred_key: encrypt_value(cred, get_encryption_key()),
    })


def _rows(service):
    """The raw rows, so a re-encrypted credential counts as a change too."""
    with get_db() as db:
        return {
            r["key"]: r["value"]
            for r in db.execute(
                "SELECT key, value FROM settings WHERE key IN (?, ?, ?)", service.keys
            )
        }


def _carries(request, credential):
    return any(credential in value for value in request.headers.values())


class TestConnectionTest:
    @pytest.mark.parametrize("sent", [
        None,
        "",
        "   ",
        PATH_URL,
        PATH_URL + "/",
        f"  {PATH_URL}  ",
        "https://MEDIA.EXAMPLE/base",
        "https://media.example:443/base",
    ])
    @pytest.mark.parametrize("cred", ["", "   "])
    def test_stored_address_uses_the_stored_credential(
        self, admin_client, outbound, service, sent, cred
    ):
        _store_service(service)

        data = service.test(admin_client, **{"url": sent, service.cred_field: cred})

        assert data["ok"] is True
        assert len(outbound) == 1
        assert str(outbound[0].url).startswith(PATH_URL + "/api/")
        assert _carries(outbound[0], STORED)

    @pytest.mark.parametrize("sent", [
        "https://other.example/base",
        "https://media.example:8443/base",
        "http://media.example/base",
        "https://media.example/elsewhere",
        "https://media.example",
    ])
    @pytest.mark.parametrize("cred", ["", "   "])
    def test_another_address_without_a_credential_is_refused(
        self, admin_client, outbound, service, sent, cred
    ):
        _store_service(service)

        data = service.test(admin_client, **{"url": sent, service.cred_field: cred})

        assert outbound == []
        assert data == {"ok": False, "message": service.test_refusal}

    def test_no_stored_address_is_another_address(self, admin_client, outbound, service):
        _store_service(service, url="")

        data = service.test(admin_client, url=PATH_URL)

        assert outbound == []
        assert data == {"ok": False, "message": service.test_refusal}

    def test_a_typed_credential_goes_where_the_caller_asks(
        self, admin_client, outbound, service
    ):
        _store_service(service)

        data = service.test(
            admin_client, **{"url": "http://other.example:99", service.cred_field: TYPED}
        )

        assert data["ok"] is True
        assert len(outbound) == 1
        assert str(outbound[0].url).startswith("http://other.example:99/api/")
        assert _carries(outbound[0], TYPED)
        assert not any(_carries(r, STORED) for r in outbound)

    def test_abs_compares_with_the_environment_pair(self, admin_client, outbound, monkeypatch):
        """The rows name another server, so reading them would let this out."""
        _store_service(ABS, url="https://other.example")
        monkeypatch.setenv("ABS_URL", PATH_URL)
        monkeypatch.setenv("ABS_TOKEN", "env-credential-ccc")

        refused = ABS.test(admin_client, url="https://other.example")

        assert outbound == []
        assert refused == {"ok": False, "message": ABS.test_refusal}

        assert ABS.test(admin_client, url=PATH_URL)["ok"] is True
        assert len(outbound) == 1
        assert _carries(outbound[0], "env-credential-ccc")


class TestSave:
    def test_another_address_without_a_credential_writes_nothing(self, admin_client, service):
        _store_service(service)
        before = _rows(service)
        assert len(before) == 3

        accepted = service.save(
            admin_client, url="https://other.example", public="https://changed.example"
        )

        assert accepted is False
        assert _rows(service) == before

    def test_the_stored_address_keeps_the_credential(self, admin_client, service):
        _store_service(service)
        before = _rows(service)

        assert service.save(
            admin_client, url="https://MEDIA.example:443/base/", public="https://changed.example"
        )

        after = _rows(service)
        assert after[service.cred_key] == before[service.cred_key]
        assert after[service.public_key] == "https://changed.example"

    def test_another_address_with_a_credential_is_saved(self, admin_client, service, outbound):
        _store_service(service)

        assert service.save(admin_client, url="https://other.example", cred=TYPED)

        assert _rows(service)[service.url_key] == "https://other.example"
        service.test(admin_client)
        assert len(outbound) == 1 and _carries(outbound[0], TYPED)

    def test_another_address_with_remove_ticked_is_saved(self, admin_client, service):
        _store_service(service)

        assert service.save(admin_client, url="https://other.example", clear=True)

        after = _rows(service)
        assert after[service.url_key] == "https://other.example"
        assert after[service.cred_key] == ""

    def test_clearing_the_address_then_setting_one_needs_the_credential(
        self, admin_client, service
    ):
        _store_service(service)

        assert service.save(admin_client, url="")
        cleared = _rows(service)
        assert cleared[service.url_key] == ""
        assert cleared[service.cred_key]

        assert service.save(admin_client, url="https://other.example") is False
        assert _rows(service) == cleared

    def test_the_check_runs_under_the_write_lock(self, admin_client, service, monkeypatch):
        """A rival save must not store a credential after the check (G18)."""
        _store_service(service)
        real, seen = stored_credential.save_would_move, []

        def probe(*args, **kwargs):
            rival = sqlite3.connect(app.config.DATABASE_PATH, timeout=0)
            try:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    rival.execute("BEGIN IMMEDIATE")
                seen.append(True)
            finally:
                rival.close()
            return real(*args, **kwargs)

        monkeypatch.setattr(stored_credential, "save_would_move", probe)

        assert service.save(admin_client, url="https://other.example") is False
        assert seen == [True]

    def test_abs_environment_token_does_not_block_a_new_address(self, admin_client, monkeypatch):
        """The page cannot change an environment token, so a refusal would lock
        the address for good."""
        monkeypatch.setenv("ABS_TOKEN", "env-credential-ccc")
        _store(abs_url=PATH_URL)

        assert ABS.save(admin_client, url="https://other.example")

        assert _rows(ABS)["abs_url"] == "https://other.example"

    def test_abs_the_environment_address_is_not_a_change(self, admin_client, monkeypatch):
        """The form shows ABS_URL when it is set, so saving the card posts it
        even when the row holds an older address."""
        _store_service(ABS)
        before = _rows(ABS)
        monkeypatch.setenv("ABS_URL", "http://from-env:13378")
        resp = admin_client.post("/api/settings", data={
            "abs_url": "http://from-env:13378", "abs_public_url": "https://books.example", "abs_token": "",
        }, follow_redirects=False)
        assert resp.headers["location"] == "/settings"
        # The address row stays with its token; the other fields are saved.
        assert _rows(ABS) == {**before, "abs_public_url": "https://books.example"}

        page = admin_client.get("/settings").text
        assert 'value="http://from-env:13378"' in page
        assert 'name="clear_abs_token"' in page

    def test_abs_a_hidden_token_stays_with_its_address_after_the_overrides_go(
        self, admin_client, outbound, monkeypatch
    ):
        _store_service(ABS)
        before = _rows(ABS)
        monkeypatch.setenv("ABS_URL", "https://second.example")
        monkeypatch.setenv("ABS_TOKEN", "env-credential-ccc")
        assert ABS.save(admin_client, url="https://second.example")

        monkeypatch.delenv("ABS_URL")
        monkeypatch.delenv("ABS_TOKEN")
        assert ABS.test(admin_client)["ok"] is True

        assert len(outbound) == 1
        assert str(outbound[0].url).startswith(PATH_URL + "/api/")
        assert _carries(outbound[0], STORED)
        assert _rows(ABS) == before

    def test_abs_a_third_address_is_refused_while_the_environment_sets_one(
        self, admin_client, monkeypatch
    ):
        _store_service(ABS)
        before = _rows(ABS)
        monkeypatch.setenv("ABS_URL", "https://second.example")

        assert ABS.save(
            admin_client, url="https://third.example", public="https://changed.example"
        ) is False
        assert _rows(ABS) == before

    @pytest.mark.parametrize("change", [{"cred": TYPED}, {"clear": True}], ids=["typed", "removed"])
    def test_abs_the_environment_address_is_stored_with_a_typed_or_removed_token(
        self, admin_client, monkeypatch, change
    ):
        _store_service(ABS)
        before = _rows(ABS)
        monkeypatch.setenv("ABS_URL", "https://second.example")

        assert ABS.save(admin_client, url="https://second.example", **change)

        after = _rows(ABS)
        assert after["abs_url"] == "https://second.example"
        assert after["abs_token"] != before["abs_token"]

    def test_abs_remove_without_the_token_field_does_not_count(self, admin_client):
        """The save loop skips an absent key, so the token would be kept."""
        _store_service(ABS)
        before = _rows(ABS)

        resp = admin_client.post(
            "/api/settings",
            data={"abs_url": "https://other.example", "clear_abs_token": "on"},
            follow_redirects=False,
        )

        assert resp.headers["location"] == "/settings?abs_url_error=token_needed"
        assert _rows(ABS) == before

    def test_abs_another_card_is_not_checked(self, admin_client):
        _store_service(ABS)
        before = _rows(ABS)

        resp = admin_client.post(
            "/api/settings", data={"hardcover_token": "hc"}, follow_redirects=False
        )

        assert resp.headers["location"] == "/settings"
        assert _rows(ABS) == before


@pytest.mark.parametrize("service", [KOMGA, KAVITA, ROMM], ids=lambda s: s.name)
@pytest.mark.parametrize("bad", ["http://[::1", "http://host:abc", "http://host:99999"])
class TestMalformedAddress:
    @pytest.mark.parametrize("route", ["test", "settings"])
    def test_it_is_refused_and_nothing_is_sent_or_saved(
        self, admin_client, outbound, service, bad, route
    ):
        _store_service(service)
        before = _rows(service)

        resp = admin_client.post(f"/api/{service.name}/{route}", json={"url": bad})

        assert resp.status_code == 200
        name = {"komga": "Komga", "kavita": "Kavita", "romm": "RomM"}[service.name]
        assert resp.json() == {"ok": False, "message": f"{name} URL is invalid"}
        assert outbound == []
        assert _rows(service) == before

    def test_a_malformed_browser_address_is_refused_too(self, admin_client, service, bad):
        _store_service(service)
        before = _rows(service)

        resp = admin_client.post(
            f"/api/{service.name}/settings", json={"url": PATH_URL, "public_url": bad})

        assert resp.status_code == 200
        assert resp.json()["ok"] is False
        assert _rows(service) == before


def _all_settings():
    with get_db() as db:
        return dict(db.execute("SELECT key, value FROM settings").fetchall())


class TestAbsSettingsPage:
    def test_the_refusal_is_shown_by_the_address_field(self, admin_client):
        _store_service(ABS)
        resp = admin_client.post(
            "/api/settings",
            data={"abs_url": "https://other.example", "abs_token": ""},
            follow_redirects=False,
        )
        assert resp.status_code == 303
        assert resp.headers["location"] == "/settings?abs_url_error=token_needed"

        page = admin_client.get(resp.headers["location"]).text
        assert 'data-testid="abs-url-error"' in page
        assert ABS.save_refusal in unescape(page)

        plain = admin_client.get("/settings").text
        assert 'data-testid="abs-url-error"' not in plain
        assert ABS.save_refusal not in unescape(plain)

    REFUSALS = {
        "token_needed": ({"abs_url": "https://third.example", "abs_public_url": "https://audio.new"},
                         ABS.save_refusal, "abs-url-error"),
        "invalid": ({"abs_url": "foo", "abs_token": TYPED},
                    "Audiobookshelf URL must be a valid http:// or https:// URL. Nothing was saved.",
                    "abs-url-error"),
        "public_invalid": ({"abs_url": PATH_URL, "abs_public_url": "ftp://third.example",
                            "abs_token": TYPED, "clear_abs_token": "on"},
                           "Browser URL must be a valid http:// or https:// URL.", "abs-public-url-error"),
    }

    @pytest.mark.parametrize("case", list(REFUSALS))
    def test_an_htmx_save_gets_the_refusal_alone(self, admin_client, monkeypatch, case):
        """No token comes back, nothing is stored, and the answer is drawn when
        the write lock is gone: the page's own reads must not run inside it."""
        _store_service(ABS)
        before = _all_settings()
        data, says, testid = self.REFUSALS[case]
        templates = admin_client.app.state.templates
        real, seen = templates.TemplateResponse, []

        def probe(*args, **kwargs):
            rival = sqlite3.connect(app.config.DATABASE_PATH, timeout=0)
            try:
                rival.execute("BEGIN IMMEDIATE")
                rival.rollback()
                seen.append(True)
            finally:
                rival.close()
            return real(*args, **kwargs)

        monkeypatch.setattr(templates, "TemplateResponse", probe)
        resp = admin_client.post("/api/settings", data=data,
                                 headers={"HX-Request": "true"}, follow_redirects=False)

        assert resp.status_code == 200
        assert seen == [True]
        assert "location" not in resp.headers and "hx-redirect" not in resp.headers
        text = unescape(resp.text)
        assert says in text
        assert text.count('role="alert"') == 1 and f'data-testid="{testid}"' in text
        for word in (STORED, TYPED, before["abs_token"], "third.example", "audio.new", "foo", "<input"):
            assert word not in text
        assert _all_settings() == before

    def test_an_htmx_save_that_works_loads_settings_again(self, admin_client):
        _store_service(ABS)
        resp = admin_client.post(
            "/api/settings",
            data={"abs_url": "https://third.example", "abs_public_url": "https://audio.new/",
                  "abs_token": TYPED},
            headers={"HX-Request": "true"}, follow_redirects=False)
        assert resp.status_code == 200
        assert resp.headers["hx-redirect"] == "/settings"
        assert "location" not in resp.headers and resp.text == ""
        with get_db() as db:
            assert [get_setting(db, k) for k in ("abs_url", "abs_public_url", "abs_token")] == [
                "https://third.example", "https://audio.new", TYPED]

    # What the card on screen is told after a save: an address, a token. The page
    # load after the save may be stopped, and Sync Now stands on that card.
    @pytest.mark.parametrize("row,env,data,url,token", [
        (None, {}, {"abs_url": PATH_URL, "abs_token": TYPED}, True, True),
        (None, {}, {"abs_url": PATH_URL, "abs_token": ""}, True, False),
        (STORED, {}, {"abs_url": PATH_URL, "abs_token": ""}, True, True),
        (STORED, {}, {"abs_url": "", "abs_token": "", "clear_abs_token": "on"}, False, False),
        (STORED, {}, {"abs_url": PATH_URL, "abs_token": "", "clear_abs_token": "on"}, True, False),
        (None, {"ABS_URL": PATH_URL}, {"abs_url": "", "abs_token": TYPED}, True, True),
        (None, {"ABS_TOKEN": STORED}, {"abs_url": PATH_URL, "abs_token": ""}, True, True),
        (STORED, {"ABS_TOKEN": TYPED}, {"abs_url": PATH_URL, "abs_token": "", "clear_abs_token": "on"}, True, True),
        ("undecryptable", {}, {"abs_url": PATH_URL, "abs_token": ""}, True, False),
    ], ids=["both", "address-only", "token-kept", "both-removed", "token-removed", "address-from-env",
            "token-from-env", "removed-but-in-env", "token-does-not-decrypt"])
    def test_a_save_tells_the_card_what_is_available(
            self, admin_client, monkeypatch, row, env, data, url, token):
        if row == "undecryptable":
            _store(abs_url=PATH_URL, abs_token=encrypt_value(STORED, "some-other-secret-key"))
        elif row:
            _store_service(ABS)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        resp = admin_client.post("/api/settings", data=data, headers={"HX-Request": "true"},
                                 follow_redirects=False)
        assert resp.headers["hx-redirect"] == "/settings"
        assert json.loads(resp.headers["hx-trigger"]) == {
            "shelf-abs-saved": {"target": "body", "url": url, "token": token}}
        for word in (PATH_URL, "media.example", STORED, TYPED):
            assert word not in resp.text and word not in str(resp.headers)
        # The page says the same when it does load.
        card = re.search(r'x-data="absSync".*?data-abs-saved="[^"]*"', admin_client.get("/settings").text, re.S)[0]
        assert ('data-abs-url-present="1"' in card, 'data-abs-saved="1"' in card) == (url, token)

    def test_only_a_save_of_this_card_by_htmx_tells_it(self, admin_client):
        _store_service(ABS)
        for data, headers in (
            ({"abs_url": "foo"}, {"HX-Request": "true"}),
            ({"abs_url": "https://third.example"}, {"HX-Request": "true"}),
            ({"abs_url": PATH_URL}, {}),
            ({"hardcover_token": "tok"}, {"HX-Request": "true"}),
        ):
            resp = admin_client.post("/api/settings", data=data, headers=headers, follow_redirects=False)
            assert "hx-trigger" not in resp.headers, data

    def test_another_form_on_the_route_still_gets_its_redirect(self, admin_client):
        resp = admin_client.post("/api/settings", data={"hardcover_token": "tok"},
                                 follow_redirects=False)
        assert (resp.status_code, resp.headers["location"]) == (303, "/settings")
        assert "hx-redirect" not in resp.headers

    def test_only_this_card_and_the_vision_card_are_sent_by_htmx(self, admin_client):
        page = admin_client.get("/settings").text
        forms = re.findall(r'<form action="/api/settings(?:/vision)?"[^>]*>', page)
        kept = [f for f in forms if "hx-post" in f]
        assert len(kept) == 2 and all("data-keep-edits" in f for f in kept)
        assert len(forms) > 2
        assert sum("novalidate" in f for f in forms) == 1

    @pytest.mark.parametrize("query", ["abs_url_error=other", "abs_public_url_error=token_needed",
                                       "abs_url_error=public_invalid"])
    def test_an_unknown_query_value_shows_nothing(self, admin_client, query):
        page = admin_client.get(f"/settings?{query}").text
        assert "abs-url-error" not in page and "abs-public-url-error" not in page

    def test_remove_is_offered_for_a_token_that_does_not_decrypt(self, admin_client):
        _store(abs_url=PATH_URL, abs_token=encrypt_value(STORED, "some-other-secret-key"))
        with get_db() as db:
            assert get_setting(db, "abs_token") == ""

        assert 'name="clear_abs_token"' in admin_client.get("/settings").text

    def test_remove_is_not_offered_without_a_token_row(self, admin_client, monkeypatch):
        monkeypatch.setenv("ABS_TOKEN", "env-credential-ccc")
        _store(abs_url=PATH_URL, abs_token="")

        assert 'name="clear_abs_token"' not in admin_client.get("/settings").text


OPENAI_DEFAULT = "https://api.openai.com/v1"
OPENAI_OTHER = "https://llm.example/v1"
OPENAI_REFUSAL = (
    "Changing the OpenAI base URL needs the API key again. "
    'Enter it, or tick "Remove saved key". Nothing was saved.'
)
VISION_KEYS = (
    "vision_provider", "anthropic_api_key", "anthropic_vision_model",
    "openai_base_url", "openai_api_key", "openai_vision_model", "openai_ingest_long_edge",
    "ollama_url", "ollama_model", "ollama_ingest_long_edge",
)

SAME_OPENAI_SERVER = [
    ("", ""),
    ("", OPENAI_DEFAULT),
    ("", OPENAI_DEFAULT + "/"),
    (OPENAI_DEFAULT, ""),
    (OPENAI_OTHER, OPENAI_OTHER),
    (OPENAI_OTHER, OPENAI_OTHER + "/"),
    (OPENAI_OTHER, "https://LLM.Example/v1"),
    (OPENAI_OTHER, "https://llm.example:443/v1"),
]
OTHER_OPENAI_SERVER = [
    ("", OPENAI_OTHER),
    (OPENAI_OTHER, ""),
    (OPENAI_OTHER, "/"),  # saved as a blank
    (OPENAI_OTHER, OPENAI_DEFAULT),
    (OPENAI_OTHER, "https://llm.example/v2"),
    (OPENAI_DEFAULT, "https://api.openai.com/v2"),
]


class TestVisionSave:
    """A blank OpenAI address is a real server here: OpenAI itself."""

    def _store(self, url, key=STORED, secret=None):
        secret = secret or get_encryption_key()
        _store(
            vision_provider="anthropic",
            anthropic_api_key=encrypt_value("anthropic-old", secret),
            anthropic_vision_model="claude-old",
            openai_base_url=url,
            openai_api_key=encrypt_value(key, secret) if key else "",
            openai_vision_model="gpt-old",
            openai_ingest_long_edge="2048",
            ollama_url="http://ollama-old:11434",
            ollama_model="gemma-old",
            ollama_ingest_long_edge="1024",
        )

    def _rows(self):
        marks = ", ".join("?" * len(VISION_KEYS))
        with get_db() as db:
            rows = {r["key"]: r["value"] for r in db.execute(
                f"SELECT key, value FROM settings WHERE key IN ({marks})", VISION_KEYS)}
        assert len(rows) == len(VISION_KEYS)
        return rows

    def _save(self, client, url, *, key="", clear=False):
        """Save the card with every other field changed too. Answer whether it
        was accepted."""
        data = {
            "vision_provider": "ollama",
            "anthropic_api_key": "anthropic-new",
            "anthropic_vision_model": "claude-new",
            "openai_base_url": url,
            "openai_api_key": key,
            "openai_vision_model": "gpt-new",
            "openai_ingest_long_edge": "1111",
            "ollama_url": "http://ollama-new:11434",
            "ollama_model": "gemma-new",
            "ollama_ingest_long_edge": "999",
        }
        if clear:
            data["clear_openai_api_key"] = "on"
        resp = client.post("/api/settings/vision", data=data, follow_redirects=False)
        assert resp.status_code == 303
        if resp.headers["location"] == "/settings":
            return True
        assert resp.headers["location"] == "/settings?openai_url_error=key_needed"
        return False

    @pytest.mark.parametrize("stored,saved", SAME_OPENAI_SERVER)
    def test_the_same_server_keeps_the_key(self, admin_client, stored, saved):
        self._store(stored)
        before = self._rows()

        assert self._save(admin_client, saved)

        after = self._rows()
        assert after["openai_base_url"] == saved.rstrip("/")
        assert after["openai_api_key"] == before["openai_api_key"]
        assert after["vision_provider"] == "ollama"

    @pytest.mark.parametrize("stored,saved", OTHER_OPENAI_SERVER)
    def test_another_server_writes_nothing(self, admin_client, stored, saved):
        self._store(stored)
        before = self._rows()

        accepted = self._save(admin_client, saved)

        assert self._rows() == before
        assert accepted is False

    @pytest.mark.parametrize("change", ["typed", "removed", "no-key"])
    @pytest.mark.parametrize("stored,saved", SAME_OPENAI_SERVER + OTHER_OPENAI_SERVER)
    def test_every_address_is_saved_when_no_key_is_kept(
        self, admin_client, stored, saved, change
    ):
        self._store(stored, key="" if change == "no-key" else STORED)

        assert self._save(
            admin_client, saved, key=TYPED if change == "typed" else "",
            clear=change == "removed",
        )

        assert self._rows()["openai_base_url"] == saved.rstrip("/")
        with get_db() as db:
            assert get_setting(db, "openai_api_key") == (TYPED if change == "typed" else "")

    def test_the_check_runs_under_the_write_lock(self, admin_client, monkeypatch):
        """A rival save must not store a key after the check (G18)."""
        self._store(OPENAI_OTHER)
        real, seen = stored_credential.save_would_move, []

        def probe(*args, **kwargs):
            rival = sqlite3.connect(app.config.DATABASE_PATH, timeout=0)
            try:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    rival.execute("BEGIN IMMEDIATE")
                seen.append(True)
            finally:
                rival.close()
            return real(*args, **kwargs)

        monkeypatch.setattr(stored_credential, "save_would_move", probe)

        assert self._save(admin_client, "https://third.example/v1") is False
        assert seen == [True]

    def test_a_key_that_does_not_decrypt_can_be_removed(self, admin_client):
        self._store(OPENAI_OTHER, secret="some-other-secret-key")
        with get_db() as db:
            assert get_setting(db, "openai_api_key") == ""
        before = self._rows()

        assert self._save(admin_client, "https://third.example/v1") is False
        assert self._rows() == before
        page = admin_client.get("/settings?openai_url_error=key_needed").text
        assert 'name="clear_openai_api_key"' in page

        assert self._save(admin_client, "https://third.example/v1", clear=True)
        after = self._rows()
        assert after["openai_base_url"] == "https://third.example/v1"
        assert after["openai_api_key"] == ""

    def test_remove_is_not_offered_without_a_key(self, admin_client):
        self._store(OPENAI_OTHER, key="")

        assert 'name="clear_openai_api_key"' not in admin_client.get("/settings").text

    def test_the_refusal_is_shown_above_the_provider(self, admin_client):
        page = unescape(admin_client.get("/settings?openai_url_error=key_needed").text)
        form = page.index('action="/api/settings/vision"')
        assert form < page.index(OPENAI_REFUSAL) < page.index('id="vision_provider"')
        tag = re.search(r'<p [^>]*data-testid="openai-url-error"[^>]*>', page)
        assert 'role="alert"' in tag.group()

        plain = unescape(admin_client.get("/settings").text)
        assert 'data-testid="openai-url-error"' not in plain
        assert OPENAI_REFUSAL not in plain


    def test_an_htmx_save_gets_the_refusal_alone(self, admin_client, monkeypatch):
        """No key comes back, and the answer is drawn after the write lock is
        gone: the page's own reads must not run inside it."""
        self._store(OPENAI_OTHER)
        before = self._rows()
        templates = admin_client.app.state.templates
        real, seen = templates.TemplateResponse, []

        def probe(*args, **kwargs):
            rival = sqlite3.connect(app.config.DATABASE_PATH, timeout=0)
            try:
                rival.execute("BEGIN IMMEDIATE")
                rival.rollback()
                seen.append(True)
            finally:
                rival.close()
            return real(*args, **kwargs)

        monkeypatch.setattr(templates, "TemplateResponse", probe)
        resp = admin_client.post(
            "/api/settings/vision",
            data={"vision_provider": "openai", "anthropic_api_key": TYPED,
                  "openai_base_url": "https://third.example/v1"},
            headers={"HX-Request": "true"}, follow_redirects=False,
        )

        assert resp.status_code == 200
        assert seen == [True]
        assert "location" not in resp.headers and "hx-redirect" not in resp.headers
        text = unescape(resp.text)
        assert OPENAI_REFUSAL in text
        assert text.count('role="alert"') == 1
        assert 'data-testid="openai-url-error"' in text
        for word in (STORED, TYPED, "anthropic-old", "third.example", "llm.example",
                     before["openai_api_key"], before["anthropic_api_key"]):
            assert word not in text
        assert self._rows() == before


class TestPredicates:
    def test_an_address_without_an_origin_is_still_itself(self):
        """Audiobookshelf saves the address unchecked, so a row may lack a
        scheme. Sending it back unchanged moves nothing."""
        stored = "media.example:13378"
        assert stored_credential.may_use_stored(stored, stored)
        assert not stored_credential.may_use_stored(stored, "other.example:13378")
        assert not stored_credential.save_would_move(
            stored, stored, stored=True, typed=False, cleared=False
        )
