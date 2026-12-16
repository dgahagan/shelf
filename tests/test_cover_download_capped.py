"""SR-covers T3 — every downloaded cover is capped while streaming and image-checked.

One block per fetcher: the provider downloader (`covers._download`), the scan
preview (`items_common._fetch_preview_cover`) and the Audiobookshelf sync.
Each pins: a body streaming past MAX_COVER_SIZE is aborted early, a 200 HTML
body writes nothing (so `cover_path` stays NULL and the G29 sweeps can retry),
and a real image is written.
"""
import asyncio
import json

import httpx
import pytest
import respx

CHUNK = 64 * 1024
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 4000
HTML = b"<!doctype html><title>Error</title>" + b"x" * 4000
ISBN = "9780441172719"


class Endless(httpx.AsyncByteStream):
    """A JPEG-looking body far past the cap, counting the chunks pulled."""

    def __init__(self, total: int):
        self.total = total
        self.pulled = 0

    async def __aiter__(self):
        sent = 0
        while sent < self.total:
            self.pulled += 1
            sent += CHUNK
            yield (b"\xff\xd8\xff" + b"\x00" * (CHUNK - 3)) if self.pulled == 1 else b"\x00" * CHUNK

    async def aclose(self):
        pass


@pytest.fixture(autouse=True)
def _unpaced(monkeypatch):
    from app.services import outbound

    async def _now(_host):
        return None

    async def _nosleep(_):
        return None

    monkeypatch.setattr(outbound, "acquire", _now)
    monkeypatch.setattr(outbound, "_sleep", _nosleep)


def _cap():
    from app.services import covers
    return covers.MAX_COVER_SIZE


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _covers_dir():
    from app.services import covers
    return covers.COVERS_DIR


def _files():
    d = _covers_dir()
    return sorted(p.name for p in d.iterdir()) if d.exists() else []


class TestProviderDownload:
    URL = "https://covers.openlibrary.org/b/id/1-L.jpg"

    async def test_body_past_the_cap_is_aborted_early(self):
        from app.services import covers

        body = Endless(10 * _cap())
        async with _client(lambda r: httpx.Response(200, stream=body)) as c:
            assert await covers._download(self.URL, "1.jpg", c) is False
        offered = 10 * _cap() // CHUNK
        assert body.pulled <= _cap() // CHUNK + 1 < offered
        assert _files() == []

    async def test_html_200_writes_nothing(self):
        from app.services import covers

        async with _client(lambda r: httpx.Response(200, content=HTML)) as c:
            assert await covers._download(self.URL, "1.jpg", c) is False
        assert _files() == []

    async def test_image_is_written(self):
        from app.services import covers

        async with _client(lambda r: httpx.Response(200, content=JPEG)) as c:
            assert await covers._download(self.URL, "1.jpg", c) is True
        assert (_covers_dir() / "1.jpg").read_bytes() == JPEG

    async def test_redirect_off_the_allowlist_writes_nothing(self):
        """G11: a redirect target is checked before it is requested."""
        from app.services import covers

        requested = []

        def handler(request):
            requested.append(str(request.url))
            if request.url.host == "covers.openlibrary.org":
                return httpx.Response(302, headers={"location": "https://evil.example/x.jpg"})
            return httpx.Response(200, content=JPEG)

        async with _client(handler) as c:
            assert await covers._download(self.URL, "1.jpg", c) is False
        assert requested == [self.URL]
        assert _files() == []

    async def test_download_cover_leaves_cover_path_null_on_html(self, db):
        """G29: a non-image never becomes a cover, so the item stays retryable."""
        from app.services import covers

        from tests.conftest import _insert_item

        item_id = _insert_item(db, title="Dune", isbn=ISBN)
        db.commit()
        async with _client(lambda r: httpx.Response(200, content=HTML)) as c:
            assert await covers.download_cover(item_id, ISBN, None, None, c) is None
        assert db.execute("SELECT cover_path FROM items WHERE id = ?", (item_id,)).fetchone()[0] is None
        assert _files() == []


class TestScanPreview:
    async def test_body_past_the_cap_is_aborted_early(self):
        from app.routers import items_common

        body = Endless(10 * _cap())
        async with _client(lambda r: httpx.Response(200, stream=body)) as c:
            assert await items_common._fetch_preview_cover(ISBN, c) is None
        assert body.pulled <= _cap() // CHUNK + 1
        assert _files() == []

    async def test_html_200_writes_nothing(self):
        from app.routers import items_common

        async with _client(lambda r: httpx.Response(200, content=HTML)) as c:
            assert await items_common._fetch_preview_cover(ISBN, c) is None
        assert _files() == []

    async def test_image_is_written(self):
        from app.routers import items_common

        async with _client(lambda r: httpx.Response(200, content=JPEG)) as c:
            assert await items_common._fetch_preview_cover(ISBN, c) == f"covers/preview_{ISBN}.jpg"
        assert (_covers_dir() / f"preview_{ISBN}.jpg").read_bytes() == JPEG


ABS = "http://abs.example:13378"


class TestAudiobookshelfSync:
    def _mock_library(self, cover_response):
        respx.get(f"{ABS}/api/libraries").mock(return_value=httpx.Response(200, json={
            "libraries": [{"id": "lib_audio", "name": "Audiobooks", "mediaType": "book"}]}))
        respx.get(f"{ABS}/api/libraries/lib_audio/items").mock(return_value=httpx.Response(200, json={
            "results": [{"id": "li_1", "media": {"metadata": {"title": "Real Book"},
                                                  "ebookFormat": "pdf", "numAudioFiles": 0}}]}))
        respx.get(f"{ABS}/api/items/li_1/cover").mock(return_value=cover_response)

    def _sync(self, db):
        from app.services.audiobookshelf import sync

        db.execute(
            "INSERT INTO settings (key, value) VALUES ('abs_excluded_libraries', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (json.dumps([]),))
        db.execute("COMMIT")
        asyncio.run(sync(ABS, "token"))
        return db.execute("SELECT id, cover_path FROM items").fetchone()

    @respx.mock
    def test_body_past_the_cap_is_aborted_early(self, db):
        body = Endless(10 * _cap())
        self._mock_library(httpx.Response(200, stream=body))
        row = self._sync(db)
        assert body.pulled <= _cap() // CHUNK + 1
        assert row["cover_path"] is None
        assert _files() == []

    @respx.mock
    def test_html_200_writes_nothing(self, db):
        self._mock_library(httpx.Response(200, content=HTML))
        row = self._sync(db)
        assert row["cover_path"] is None
        assert _files() == []

    @respx.mock
    def test_image_is_written(self, db):
        self._mock_library(httpx.Response(200, content=JPEG))
        row = self._sync(db)
        assert row["cover_path"] == f"covers/{row['id']}.jpg"
        assert (_covers_dir() / f"{row['id']}.jpg").read_bytes() == JPEG
