"""Regression tests for issue #21 — static assets must revalidate.

The /static and /covers mounts send Cache-Control: no-cache so browsers
revalidate on every use instead of falling back to heuristic freshness
(which served stale JS for weeks after an upgrade). The existing
ETag/Last-Modified validators turn each check into a cheap 304.
"""

import pytest


class TestStaticCacheControl:
    def test_static_asset_sends_no_cache_and_etag(self, client):
        resp = client.get("/static/js/components.js")
        assert resp.status_code == 200
        assert "no-cache" in resp.headers["cache-control"]
        assert resp.headers.get("etag")

    def test_conditional_request_returns_304_with_no_cache(self, client):
        first = client.get("/static/js/components.js")
        etag = first.headers["etag"]
        resp = client.get(
            "/static/js/components.js", headers={"If-None-Match": etag}
        )
        assert resp.status_code == 304
        assert "no-cache" in resp.headers["cache-control"]

    def test_covers_mount_sends_private_no_cache(self, admin_client, db):
        """Covers need a session (SR-covers), so they are `private` as well.

        Households 1a: covers are a household-scoped route now, which serves
        an item's own stored cover, so the test seeds a real item cover."""
        from app.services import covers
        from tests.conftest import _insert_item

        item = _insert_item(db, title="Cached", isbn=None, upc="000000000909")
        covers.set_item_cover(
            db, item, covers.store_cover(f"{item}.jpg", b"\xff\xd8\xff\xe0" + b"\x02" * 3000),
            touch=False)
        db.commit()
        resp = admin_client.get(f"/covers/{item}.jpg")
        assert resp.status_code == 200
        cc = resp.headers["cache-control"]
        assert "no-cache" in cc and "private" in cc

    def test_static_mount_is_not_private(self, client):
        resp = client.get("/static/js/components.js")
        assert resp.status_code == 200
        assert "private" not in resp.headers["cache-control"]

    def test_html_pages_unchanged(self, admin_client):
        # Guard against the header leaking onto app routes: HTML responses
        # must not pick up the static mounts' no-cache.
        resp = admin_client.get("/browse")
        assert resp.status_code == 200
        assert "no-cache" not in resp.headers.get("cache-control", "")


_SHARED_FILES = ["css/app.css", "js/shelf-url.js", "js/scanner-engine.js", "js/announce.js"]


@pytest.mark.parametrize("name", _SHARED_FILES)
class TestLiveStaticMount:
    """/static/live serves the same directory at an address no worker caches."""

    def test_same_bytes_etag_and_no_cache(self, client, name):
        plain = client.get(f"/static/{name}")
        live = client.get(f"/static/live/{name}")
        assert live.status_code == 200
        assert live.content == plain.content
        assert live.headers["etag"] == plain.headers["etag"]
        assert "no-cache" in live.headers["cache-control"]

    def test_conditional_request_returns_304(self, client, name):
        etag = client.get(f"/static/live/{name}").headers["etag"]
        resp = client.get(f"/static/live/{name}", headers={"If-None-Match": etag})
        assert resp.status_code == 304

    def test_missing_file_is_404(self, client, name):
        assert client.get(f"/static/live/{name}.missing").status_code == 404
