"""Manual cover URL route and public-network boundary."""

import asyncio
import ipaddress
import socket
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services import provider_result
from tests.conftest import _insert_item


def test_cover_picker_exposes_manual_url(editor_client, db, monkeypatch):
    from app.services import covers

    item_id = _insert_item(db, title="Manual cover", isbn="9780900011001")
    db.commit()
    monkeypatch.setattr(
        covers,
        "search_covers",
        AsyncMock(return_value=provider_result.found("openlibrary", [])),
    )

    resp = editor_client.get(f"/api/items/{item_id}/cover-search")

    assert resp.status_code == 200
    assert 'data-testid="cover-url"' in resp.text
    assert f'hx-post="/api/items/{item_id}/cover-url"' in resp.text
    assert "Public HTTPS image links only" in resp.text


def test_item_detail_url_form_keeps_its_own_swap(editor_client, db, monkeypatch):
    """The queue's swap/target/pos wiring must not leak into item detail."""
    from app.services import covers

    item_id = _insert_item(db, title="Manual cover", isbn="9780900011003")
    db.commit()
    monkeypatch.setattr(
        covers,
        "search_covers",
        AsyncMock(return_value=provider_result.found("openlibrary", [])),
    )

    html = editor_client.get(f"/api/items/{item_id}/cover-search").text
    mark = html.index('data-testid="cover-url"')
    form = html[html.rindex("<form", 0, mark):html.index("</form>", mark)]
    assert 'hx-swap="none"' in form
    assert "hx-target" not in form
    assert 'name="pos"' not in form


def test_manual_url_updates_cover(editor_client, db, monkeypatch):
    from app.services import manual_cover

    item_id = _insert_item(db, title="Manual cover", isbn="9780900011002")
    db.commit()
    download = AsyncMock(return_value=f"covers/{item_id}.jpg")
    monkeypatch.setattr(manual_cover, "download", download)

    resp = editor_client.post(
        f"/api/items/{item_id}/cover-url",
        data={"url": "https://images.example.test/cover.jpg"},
    )

    assert resp.status_code == 200
    assert resp.headers.get("HX-Redirect") == f"/item/{item_id}"
    row = db.execute("SELECT cover_path FROM items WHERE id = ?", (item_id,)).fetchone()
    assert row["cover_path"] == f"covers/{item_id}.jpg"
    download.assert_awaited_once_with(item_id, "https://images.example.test/cover.jpg")


def test_failed_manual_url_keeps_existing_cover(editor_client, db, monkeypatch):
    from app.services import manual_cover

    item_id = _insert_item(
        db,
        title="Keep cover",
        isbn="9780900011003",
        cover_path="covers/existing.jpg",
    )
    db.commit()
    monkeypatch.setattr(manual_cover, "download", AsyncMock(return_value=None))

    resp = editor_client.post(
        f"/api/items/{item_id}/cover-url",
        data={"url": "https://images.example.test/not-an-image"},
    )

    assert resp.status_code == 200
    assert "HX-Redirect" not in resp.headers
    assert "error" in resp.headers.get("HX-Trigger", "")
    row = db.execute("SELECT cover_path FROM items WHERE id = ?", (item_id,)).fetchone()
    assert row["cover_path"] == "covers/existing.jpg"


def test_manual_url_unknown_item_is_404(editor_client):
    resp = editor_client.post(
        "/api/items/999999/cover-url",
        data={"url": "https://images.example.test/cover.jpg"},
    )
    assert resp.status_code == 404


def test_manual_url_requires_editor(viewer_client, db):
    item_id = _insert_item(db, title="Viewer cover", isbn="9780900011004")
    db.commit()
    resp = viewer_client.post(
        f"/api/items/{item_id}/cover-url",
        data={"url": "https://images.example.test/cover.jpg"},
    )
    assert resp.status_code in (401, 403)


def test_http_credentials_and_private_targets_are_rejected(monkeypatch):
    from app.services import manual_cover

    async def resolve_private(_host, _port):
        return [ipaddress.ip_address("10.0.0.5")]

    monkeypatch.setattr(manual_cover, "_resolve_addresses", resolve_private)

    async def run():
        assert await manual_cover._public_target("http://example.com/a.jpg") is None
        assert await manual_cover._public_target("https://user:pass@example.com/a.jpg") is None
        assert await manual_cover._public_target("https://example.com/a.jpg") is None
        assert await manual_cover._public_target("https://127.0.0.1/a.jpg") is None

    asyncio.run(run())


def test_mixed_public_private_dns_answer_is_rejected(monkeypatch):
    from app.services import manual_cover

    async def resolve(_host, _port):
        return [ipaddress.ip_address("8.8.8.8"), ipaddress.ip_address("192.168.1.10")]

    monkeypatch.setattr(manual_cover, "_resolve_addresses", resolve)
    assert asyncio.run(manual_cover._public_target("https://covers.example.test/a.jpg")) is None


def test_public_dns_answer_is_pinned_for_the_actual_request():
    from app.services.manual_cover import _PinnedIPTransport

    seen = {}

    async def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["host"] = request.headers["host"]
        seen["sni"] = request.extensions.get("sni_hostname")
        return httpx.Response(200, content=b"ok", request=request)

    async def run():
        transport = _PinnedIPTransport(
            "203.0.113.10",
            transport=httpx.MockTransport(handler),
        )
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get("https://covers.example.test/image.jpg")

    asyncio.run(run())

    assert seen["url"] == "https://203.0.113.10/image.jpg"
    assert seen["host"] == "covers.example.test"
    assert seen["sni"] == "covers.example.test"


def test_redirect_target_is_validated_as_a_new_hop(monkeypatch):
    from app.services import manual_cover

    calls = []

    async def fetch(url):
        calls.append(url)
        if len(calls) == 1:
            return 302, "https://127.0.0.1/private.jpg", None
        return None

    monkeypatch.setattr(manual_cover, "_fetch_once", fetch)
    assert asyncio.run(manual_cover.download(1, "https://covers.example.test/start.jpg")) is None
    assert calls == [
        "https://covers.example.test/start.jpg",
        "https://127.0.0.1/private.jpg",
    ]


def test_manual_url_from_edit_preserves_unsaved_edit_page(editor_client, db, monkeypatch):
    from app.services import manual_cover

    item_id = _insert_item(db, title="Edit manual cover", isbn="9780900011005")
    db.commit()
    monkeypatch.setattr(
        manual_cover,
        "download",
        AsyncMock(return_value=f"covers/{item_id}.jpg"),
    )

    resp = editor_client.post(
        f"/api/items/{item_id}/cover-url",
        data={
            "url": "https://images.example.test/edit-cover.jpg",
            "return_to": "edit",
        },
    )

    assert resp.status_code == 200
    assert "HX-Redirect" not in resp.headers
    assert "Cover updated" in resp.headers.get("HX-Trigger", "")
    row = db.execute("SELECT cover_path FROM items WHERE id = ?", (item_id,)).fetchone()
    assert row["cover_path"] == f"covers/{item_id}.jpg"


# --- the whole download, with only the name lookup and the connection replaced ---

MB = 1024 * 1024
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 4000
PUBLIC = "93.184.216.34"
NAMES = {"covers.example.test": PUBLIC, "inside.example.test": "10.0.0.5"}
START = "https://covers.example.test/art/start.jpg"


class Pieces(httpx.AsyncByteStream):
    """A response body that counts the pieces taken from it."""

    def __init__(self, *pieces):
        self.pieces = pieces
        self.pulled = 0

    async def __aiter__(self):
        for piece in self.pieces:
            self.pulled += 1
            yield piece


@pytest.fixture
def web(monkeypatch):
    """`web(handler)` puts the handler behind every connection that `download`
    opens, and returns the list of requests that reached one."""

    def getaddrinfo(host, port, *args, **kwargs):
        if host not in NAMES:
            raise socket.gaierror(f"no such host: {host}")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (NAMES[host], port))]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    def install(handler):
        seen = []

        def answer(request):
            seen.append(request)
            return handler(request)

        monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda: httpx.MockTransport(answer))
        return seen

    return install


async def _download():
    """(what `download` returns, the names of the stored files)"""
    from app.services import covers, manual_cover

    result = await manual_cover.download(7, START)
    return result, sorted(p.name for p in covers.COVERS_DIR.iterdir())


NOTHING = (None, [])


async def test_a_downloaded_cover_is_stored_from_the_checked_address(web):
    from app.services import covers

    seen = web(lambda request: httpx.Response(200, content=JPEG))

    assert await _download() == ("covers/7.jpg", ["7.jpg"])
    assert (covers.COVERS_DIR / "7.jpg").read_bytes() == JPEG
    [request] = seen
    assert str(request.url) == f"https://{PUBLIC}/art/start.jpg"
    assert request.headers["host"] == "covers.example.test"
    assert request.extensions["sni_hostname"] == "covers.example.test"


async def test_a_declared_size_over_the_limit_is_not_read(web):
    body = Pieces(JPEG)
    web(lambda request: httpx.Response(
        200, headers={"content-length": str(10 * MB + 1)}, stream=body))

    assert await _download() == NOTHING
    assert body.pulled == 0


async def test_an_undeclared_size_stops_at_the_first_piece_over_the_limit(web):
    body = Pieces(JPEG.ljust(MB, b"\x00"), *[b"\x00" * MB] * 29)
    web(lambda request: httpx.Response(200, stream=body))

    assert await _download() == NOTHING
    assert body.pulled == 11


async def test_a_relative_redirect_is_followed_on_the_same_host(web):
    def handler(request):
        if request.url.path == "/art/start.jpg":
            return httpx.Response(302, headers={"location": "../full/cover.jpg"})
        return httpx.Response(200, content=JPEG)

    seen = web(handler)

    assert await _download() == ("covers/7.jpg", ["7.jpg"])
    assert [(r.headers["host"], r.url.path) for r in seen] == [
        ("covers.example.test", "/art/start.jpg"), ("covers.example.test", "/full/cover.jpg")]


@pytest.mark.parametrize("target", ["inside.example.test", "10.0.0.5"], ids=["name", "literal"])
async def test_a_redirect_to_a_private_address_is_never_connected_to(web, target):
    def handler(request):
        if request.url.path == "/art/start.jpg":
            return httpx.Response(302, headers={"location": f"https://{target}/cover.jpg"})
        return httpx.Response(200, content=JPEG)

    seen = web(handler)

    assert await _download() == NOTHING
    assert [r.url.host for r in seen] == [PUBLIC]


async def test_an_endless_redirect_is_given_up_after_six_requests(web):
    seen = web(lambda request: httpx.Response(302, headers={"location": "/again.jpg"}))

    assert await _download() == NOTHING
    assert len(seen) == 6


async def test_an_error_page_that_is_a_picture_is_not_stored(web):
    seen = web(lambda request: httpx.Response(404, content=JPEG))

    assert await _download() == NOTHING
    assert len(seen) == 1
