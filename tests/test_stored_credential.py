"""A stored credential goes only to the address it was stored with.

Audiobookshelf, Komga and RomM each keep an address and a credential. A
connection test must not send the stored credential to another address, and a
save must not point a kept credential at another server. Every case runs
through the HTTP routes, with the real client recorded at its transport.
"""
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
ROMM = Service("romm", cred_field="token", cred_key="romm_token", words="token")


@pytest.fixture(params=[ABS, KOMGA, ROMM], ids=lambda s: s.name)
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


@pytest.mark.parametrize("service", [KOMGA, ROMM], ids=lambda s: s.name)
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
        name = {"komga": "Komga", "romm": "RomM"}[service.name]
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

    def test_remove_is_offered_for_a_token_that_does_not_decrypt(self, admin_client):
        _store(abs_url=PATH_URL, abs_token=encrypt_value(STORED, "some-other-secret-key"))
        with get_db() as db:
            assert get_setting(db, "abs_token") == ""

        assert 'name="clear_abs_token"' in admin_client.get("/settings").text

    def test_remove_is_not_offered_without_a_token_row(self, admin_client, monkeypatch):
        monkeypatch.setenv("ABS_TOKEN", "env-credential-ccc")
        _store(abs_url=PATH_URL, abs_token="")

        assert 'name="clear_abs_token"' not in admin_client.get("/settings").text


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
