"""MusicBrainz and Cover Art Archive base URLs are overridable, read at call time."""

import httpx
import pytest
import respx

from app import config
from app.services import musicbrainz, outbound

RID = "11111111-1111-1111-1111-111111111111"


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    async def fake_sleep(delay):
        return None

    async def fake_acquire(host):
        return None

    monkeypatch.setattr(outbound, "_sleep", fake_sleep)
    monkeypatch.setattr(outbound, "acquire", fake_acquire)


def test_defaults_when_unset():
    assert config.musicbrainz_url() == "https://musicbrainz.org/ws/2"
    assert config.coverart_url() == "https://coverartarchive.org"


def test_empty_value_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("SHELF_MUSICBRAINZ_URL", "")
    assert config.musicbrainz_url() == config.MUSICBRAINZ_URL_DEFAULT


@respx.mock
@pytest.mark.asyncio
async def test_override_set_after_import_reaches_all_three_calls(monkeypatch):
    monkeypatch.setenv("SHELF_MUSICBRAINZ_URL", "http://127.0.0.1:9/musicbrainz")
    monkeypatch.setenv("SHELF_COVERART_URL", "http://127.0.0.1:9/coverart")
    search = respx.get("http://127.0.0.1:9/musicbrainz/release/").mock(
        return_value=httpx.Response(200, json={"releases": []})
    )
    lookup = respx.get(f"http://127.0.0.1:9/musicbrainz/release/{RID}").mock(
        return_value=httpx.Response(404)
    )
    art = respx.get(f"http://127.0.0.1:9/coverart/release/{RID}").mock(
        return_value=httpx.Response(404)
    )
    async with httpx.AsyncClient() as client:
        await musicbrainz.search_releases("", client, barcode="0123456789012")
        await musicbrainz.lookup_release(RID, client)
        await musicbrainz.cover_art(RID, client)
    assert search.called and lookup.called and art.called


@respx.mock
@pytest.mark.asyncio
async def test_unset_uses_public_hosts():
    route = respx.get(f"https://musicbrainz.org/ws/2/release/{RID}").mock(
        return_value=httpx.Response(404)
    )
    async with httpx.AsyncClient() as client:
        await musicbrainz.lookup_release(RID, client)
    assert route.called


@pytest.mark.asyncio
async def test_barcode_search_is_stubbed_offline(musicbrainz_barcode_calls):
    async with httpx.AsyncClient() as client:
        result = await musicbrainz.search_by_barcode("0123456789012", client)
    assert result.outcome == "no_match"
    assert musicbrainz_barcode_calls == ["0123456789012"]
