"""MusicBrainz client: a 5xx is a transport failure carrying its status."""

import httpx
import pytest
import respx

from app.services import musicbrainz, outbound

URL = "https://musicbrainz.org/ws/2/release/11111111-1111-1111-1111-111111111111"


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    async def fake_sleep(delay):
        return None

    async def fake_acquire(host):
        return None

    monkeypatch.setattr(outbound, "_sleep", fake_sleep)
    monkeypatch.setattr(outbound, "acquire", fake_acquire)


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("status", [500, 503])
async def test_a_5xx_is_transport_failed_with_its_status(status):
    respx.get(URL).mock(return_value=httpx.Response(status))
    async with httpx.AsyncClient() as client:
        result = await musicbrainz._request_json(client, URL)
    assert result.outcome == "transport_failed"
    assert result.status == status


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("body", [None, [], ["x"], "x"])
async def test_a_search_answered_with_a_non_object_is_a_miss_not_a_500(body):
    """diff review codex-B3: HTTP 200 with JSON `null` or `[]` must not raise."""
    respx.get(url__regex=r"https://musicbrainz\.org/ws/2/release/\?.*").mock(
        return_value=httpx.Response(200, json=body))
    async with httpx.AsyncClient() as client:
        result = await musicbrainz.search_releases("", client, barcode="0123456789012")
    assert not result.found


RID = "e3b64649-e018-3e20-9b50-ca95ebed28ec"
CAA = f"https://coverartarchive.org/release/{RID}"
IA = f"https://dn710309.ca.archive.org/0/items/mbid-{RID}/index.json"


@respx.mock
@pytest.mark.asyncio
async def test_cover_art_follows_the_archive_redirect_and_names_https_images():
    """Test drive Observation 1: the live archive answers 307 to its Internet
    Archive item, and its JSON names images over http://. Unfollowed, every
    release filed without artwork; unupgraded, the https-only cover allowlist
    refused every image."""
    respx.get(CAA).mock(return_value=httpx.Response(307, headers={"Location": IA}))
    respx.get(IA).mock(return_value=httpx.Response(200, json={"images": [{
        "image": f"http://coverartarchive.org/release/{RID}/1623246869.jpg",
        "thumbnails": {"500": f"http://coverartarchive.org/release/{RID}/1623246869-500.jpg",
                       "1200": f"http://coverartarchive.org/release/{RID}/1623246869-1200.jpg"},
        "front": True,
    }]}))
    async with httpx.AsyncClient() as client:
        result = await musicbrainz.cover_art(RID, client)
    assert result.found
    assert result.payload[0]["url"] == f"https://coverartarchive.org/release/{RID}/1623246869.jpg"
    assert result.payload[0]["thumbnail"].startswith("https://")
    # The cover downloads the 1200px derivative, not the original.
    assert result.payload[0]["cover_url"] == f"https://coverartarchive.org/release/{RID}/1623246869-1200.jpg"


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("max_bytes", [None, 100_000])
async def test_a_merged_release_is_followed_to_the_one_that_replaced_it(max_bytes):
    """The live service answers a merged id with a 301 (checked 2026-12-23).
    Unfollowed, it reads as "no such release", so neither an add nor a refresh
    of a merged release ever reached the item that holds the new one."""
    merged = "11111111-2222-4333-8444-555555555555"
    api = "https://musicbrainz.org/ws/2/release"
    respx.get(url__startswith=f"{api}/{merged}").mock(return_value=httpx.Response(
        301, headers={"Location": f"{api}/{RID}?inc=media&fmt=json"}))
    respx.get(url__startswith=f"{api}/{RID}").mock(
        return_value=httpx.Response(200, json={"id": RID, "title": "Kept"}))
    async with httpx.AsyncClient() as client:
        result = await musicbrainz.lookup_release(merged, client, max_bytes=max_bytes)
    assert result.found
    assert result.payload["musicbrainz_release_id"] == RID


def test_the_archive_image_hosts_are_allowed_cover_hosts():
    from app.services.covers import is_allowed_cover_url
    assert is_allowed_cover_url(f"https://coverartarchive.org/release/{RID}/1.jpg")
    assert is_allowed_cover_url(f"https://dn710309.ca.archive.org/0/items/mbid-{RID}/x_thumb500.jpg")
    assert not is_allowed_cover_url("https://fake-ca.archive.org/a.jpg")
    assert not is_allowed_cover_url(f"http://coverartarchive.org/release/{RID}/1.jpg")


@pytest.mark.asyncio
async def test_release_artwork_downloads_the_cover_derivative_not_the_original(db, monkeypatch):
    from app.routers import music
    from app.services import provider_result
    from tests.conftest import _insert_item
    item_id = _insert_item(db, title="Artwork Probe", media_type="cd")
    db.commit()
    asked = []

    async def _art(rid, client):
        return provider_result.found("coverartarchive", [{
            "url": "https://coverartarchive.org/release/x/1.jpg",
            "cover_url": "https://coverartarchive.org/release/x/1-1200.jpg", "front": True}])

    async def _download(iid, url, client, *, into):
        asked.append(url)
        return None

    monkeypatch.setattr(musicbrainz, "cover_art", _art)
    monkeypatch.setattr(music.covers, "_download_to_item", _download)
    await music._apply_release_artwork(item_id, "x")
    assert asked == ["https://coverartarchive.org/release/x/1-1200.jpg"]


_RID = "c0de0000-0000-4000-8000-000000000a01"


@pytest.mark.parametrize("archive, shown", [
    ({"artwork": True, "count": 2, "front": True, "back": True, "darkened": False}, True),
    ({"artwork": True, "count": 1, "front": False, "back": True, "darkened": False}, False),
    ({"artwork": True, "count": 1, "front": True, "back": False, "darkened": True}, False),
    ({"front": "true"}, False), ("front", False), (None, False),
])
def test_the_front_cover_is_named_only_when_the_lookup_says_there_is_one(archive, shown):
    release = musicbrainz.normalise_release({"id": _RID, "title": "Sap", "cover-art-archive": archive})
    assert musicbrainz.front_cover_url(release) == (
        f"https://coverartarchive.org/release/{_RID}/front-250" if shown else None)


def test_no_front_cover_without_a_release_or_from_a_search_answer():
    summary = musicbrainz._search_summary({"id": _RID, "cover-art-archive": {"front": True}})
    for release in (None, {}, {"front_cover": True}, summary):
        assert musicbrainz.front_cover_url(release) is None


def test_the_picture_stays_at_the_public_archive(monkeypatch):
    """A stand-in for the server's calls is http, which a page may not load."""
    monkeypatch.setenv("SHELF_COVERART_URL", "http://127.0.0.1:9")
    url = musicbrainz.front_cover_url({"musicbrainz_release_id": "../x?y", "front_cover": True})
    assert url == "https://coverartarchive.org/release/..%2Fx%3Fy/front-250"
