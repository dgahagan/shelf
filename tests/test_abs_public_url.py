"""Regression coverage for the optional browser-facing Audiobookshelf URL.

Originally contributed by @sudo-rpaisley in PR #80. Rebased onto the shared
`/api/settings` form, which replaced the dedicated card and route the PR added.
"""

import pytest

from app.database import get_setting
from app.services.audiobookshelf import get_playback_url
from tests.conftest import _insert_item


def _set(db, key: str, value: str):
    db.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    db.commit()


class TestAbsPublicUrlSetting:
    def test_settings_renders_browser_url_field(self, admin_client):
        html = admin_client.get("/settings").text

        assert 'name="abs_public_url"' in html
        assert "Leave blank to use the URL above." in html

    def test_save_normalizes_public_url_without_touching_api_url(
        self, admin_client, db
    ):
        _set(db, "abs_url", "http://audiobookshelf:80")

        response = admin_client.post(
            "/api/settings",
            data={"abs_public_url": "  https://audio.example.test/  "},
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/settings"
        assert get_setting(db, "abs_url") == "http://audiobookshelf:80"
        assert get_setting(db, "abs_public_url") == "https://audio.example.test"

        html = admin_client.get("/settings").text
        assert 'value="https://audio.example.test"' in html

    def test_invalid_public_url_is_rejected_without_overwriting_saved_value(
        self, admin_client, db
    ):
        _set(db, "abs_public_url", "https://audio.example.test")

        response = admin_client.post(
            "/api/settings",
            data={"abs_public_url": "ftp://audio.example.test"},
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/settings?abs_public_url_error=invalid"
        assert get_setting(db, "abs_public_url") == "https://audio.example.test"

        html = admin_client.get(response.headers["location"]).text
        assert 'data-testid="abs-public-url-error"' in html
        assert "must be a valid http:// or https:// URL" in html

    def test_invalid_public_url_does_not_write_the_rest_of_the_form(
        self, admin_client, db
    ):
        """The whole submission is refused, not partially applied."""
        _set(db, "abs_url", "http://audiobookshelf:80")

        admin_client.post(
            "/api/settings",
            data={
                "abs_url": "http://changed:9999",
                "abs_public_url": "ftp://audio.example.test",
            },
            follow_redirects=False,
        )

        assert get_setting(db, "abs_url") == "http://audiobookshelf:80"

    def test_blank_public_url_clears_override_and_restores_fallback(
        self, admin_client, db
    ):
        _set(db, "abs_url", "http://audiobookshelf:80")
        _set(db, "abs_public_url", "https://audio.example.test")

        response = admin_client.post(
            "/api/settings",
            data={"abs_public_url": "   "},
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert get_setting(db, "abs_public_url") == ""
        assert get_playback_url("http://audiobookshelf:80", "li_123", "") == (
            "http://audiobookshelf:80/item/li_123"
        )

    def test_a_form_without_the_field_leaves_the_saved_value_alone(
        self, admin_client, db
    ):
        """Each integration card posts its own form; one must not blank another."""
        _set(db, "abs_public_url", "https://audio.example.test")

        admin_client.post(
            "/api/settings",
            data={"hardcover_token": "hc_token"},
            follow_redirects=False,
        )

        assert get_setting(db, "abs_public_url") == "https://audio.example.test"


class TestAbsUrlSetting:
    """The server address becomes a link on the item page when no browser URL
    is set, so it gets the same check."""

    INVALID = "/settings?tab=integrations&abs_url_error=invalid#abs_url"

    def _save(self, client, **data):
        r = client.post("/api/settings", data=data, follow_redirects=False)
        assert r.status_code == 303
        return r.headers["location"]

    @pytest.mark.parametrize("url", [
        "javascript:alert(1)", "ftp://x", "media.local:13378", "http://", "http://x:port",
        "/", "///", " // "])
    def test_a_bad_address_saves_nothing(self, admin_client, db, url):
        _set(db, "abs_url", "http://audiobookshelf:80")

        location = self._save(admin_client, abs_url=url,
                              abs_public_url="https://audio.example.test", hardcover_token="tok")

        assert location == self.INVALID
        assert get_setting(db, "abs_url") == "http://audiobookshelf:80"
        assert get_setting(db, "abs_public_url") == ""
        assert get_setting(db, "hardcover_token") == ""

        html = admin_client.get(location.split("#")[0]).text
        assert html.count('data-testid="abs-url-error"') == 1
        assert "Audiobookshelf URL must be a valid http:// or https:// URL. Nothing was saved." in html

    @pytest.mark.parametrize("url", ["/", "///", " // "])
    def test_a_browser_address_of_only_slashes_saves_nothing(self, admin_client, db, url):
        _set(db, "abs_public_url", "https://audio.example.test")
        location = self._save(admin_client, abs_public_url=url, hardcover_token="tok")
        assert location == "/settings?abs_public_url_error=invalid"
        assert get_setting(db, "abs_public_url") == "https://audio.example.test"
        assert get_setting(db, "hardcover_token") == ""

    def test_a_bad_address_beside_a_saved_token_is_called_invalid(self, admin_client, db):
        assert self._save(admin_client, abs_url="http://a.example", abs_token="t") == "/settings"
        assert self._save(admin_client, abs_url="ftp://a.example") == self.INVALID

    @pytest.mark.parametrize("url,stored", [
        ("http://192.168.1.9:13378", "http://192.168.1.9:13378"),
        ("http://localhost:13378/", "http://localhost:13378"),
        ("  https://media.example/abs/ ", "https://media.example/abs"),
        ("", ""), ("   ", "")])
    def test_a_good_or_blank_address_saves(self, admin_client, db, url, stored):
        _set(db, "abs_url", "http://audiobookshelf:80")
        assert self._save(admin_client, abs_url=url) == "/settings"
        assert get_setting(db, "abs_url") == stored

    def test_an_address_from_the_environment_is_not_judged(self, admin_client, db, monkeypatch):
        """The card posts `ABS_URL` back, whatever it holds."""
        monkeypatch.setenv("ABS_URL", "media.local:13378/")
        assert self._save(admin_client, abs_url="media.local:13378/",
                          abs_public_url="https://audio.example.test") == "/settings"
        assert get_setting(db, "abs_public_url") == "https://audio.example.test"
        assert self._save(admin_client, abs_url="other.local:13378") == self.INVALID


class TestAbsPublicPlaybackLinks:
    def test_abs_item_uses_public_url_for_browser_link(self, admin_client, db):
        item_id = _insert_item(
            db,
            title="Public Link Audiobook",
            isbn="9780000000904",
            media_type="audiobook",
            abs_id="li_public",
        )
        _set(db, "abs_url", "http://audiobookshelf:80")
        _set(db, "abs_public_url", "https://audio.example.test")

        html = admin_client.get(f"/item/{item_id}").text

        assert "Listen on Audiobookshelf" in html
        assert 'href="https://audio.example.test/item/li_public"' in html
        assert "http://audiobookshelf:80/item/li_public" not in html

    def test_abs_item_falls_back_to_api_url_when_public_url_is_blank(
        self, admin_client, db
    ):
        item_id = _insert_item(
            db,
            title="Fallback Link Audiobook",
            isbn="9780000000911",
            media_type="audiobook",
            abs_id="li_fallback",
        )
        _set(db, "abs_url", "http://audiobookshelf:80")

        html = admin_client.get(f"/item/{item_id}").text

        assert 'href="http://audiobookshelf:80/item/li_fallback"' in html

    def test_linked_physical_item_uses_public_url_for_abs_copy(
        self, admin_client, db
    ):
        book = _insert_item(
            db,
            title="Linked Public Book",
            isbn="9780000000928",
            media_type="book",
        )
        audio = _insert_item(
            db,
            title="Linked Public Book",
            isbn="9780000000935",
            media_type="audiobook",
            abs_id="li_linked",
        )
        db.execute(
            "INSERT INTO item_links (item_a_id, item_b_id) VALUES (?, ?)",
            (min(book, audio), max(book, audio)),
        )
        db.commit()
        _set(db, "abs_url", "http://audiobookshelf:80")
        _set(db, "abs_public_url", "https://audio.example.test")

        html = admin_client.get(f"/item/{book}").text

        assert 'data-testid="edition-open-audiobookshelf"' in html
        assert 'href="https://audio.example.test/item/li_linked"' in html

    def test_sync_traffic_still_uses_the_api_url(self, db, monkeypatch):
        """The browser URL must never leak into server-side API calls."""
        from app.services import audiobookshelf

        _set(db, "abs_url", "http://audiobookshelf:80")
        _set(db, "abs_public_url", "https://audio.example.test")

        calls = []

        class _FakeResponse:
            status_code = 200

            def json(self):
                return {"libraries": []}

        class _FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def get(self, url, **kwargs):
                calls.append(url)
                return _FakeResponse()

        monkeypatch.setattr(
            audiobookshelf.httpx, "AsyncClient", lambda *a, **kw: _FakeClient()
        )

        import asyncio

        asyncio.run(audiobookshelf.sync("http://audiobookshelf:80", "token"))

        assert calls
        assert all(url.startswith("http://audiobookshelf:80") for url in calls)
