"""SR-covers T6 — share-page covers through GET /share/{token}/cover/{item_id}.

The route serves a cover only for an item inside the link's own scope, and
every miss answers with the share page's unknown-token bytes. It is exempt
from the per-address /share/ limiter, because one page lazily loads up to
SHARE_PAGE_SIZE covers; the page itself stays charged.
"""
import re

import pytest

from tests.conftest import _insert_item

JPEG = b"\xff\xd8\xff\xe0" + b"\x01" * 3000
_SRC = re.compile(r'<img src="([^"]*)"')


def _link(admin_client, scope):
    resp = admin_client.post("/api/share", data={"scope": scope, "label": "L"},
                             follow_redirects=False)
    assert resp.status_code == 303
    from app.database import get_db
    with get_db() as db:
        return dict(db.execute("SELECT * FROM share_links ORDER BY id DESC LIMIT 1").fetchone())


def _with_cover(db, item_id, body=JPEG):
    from app.services import covers
    path = covers.store_cover(f"{item_id}.jpg", body)
    covers.set_item_cover(db, item_id, path, touch=False)
    return path


_n = iter(range(1, 10_000))


def _owned(db, title="Owned Book", **kw):
    return _insert_item(db, title=title, isbn=None, upc=f"00000000{next(_n):04d}", owned=1, **kw)


def _snap(client, url, method="GET"):
    r = client.request(method, url)
    return r.status_code, r.content, r.headers.get("x-robots-tag")


def _anon(admin_client):
    """The same TestClient, signed out. `client` and `admin_client` are one
    object, so this must come after every admin request the test makes."""
    admin_client.cookies.clear()
    return admin_client


class TestServes:
    def test_in_scope_cover_is_served(self, admin_client, db):
        item_id = _owned(db)
        _with_cover(db, item_id)
        db.commit()
        token = _link(admin_client, "collection")["token"]
        anon = _anon(admin_client)

        r = anon.get(f"/share/{token}/cover/{item_id}")
        assert r.status_code == 200
        assert r.content == JPEG
        assert r.headers["content-type"] == "image/jpeg"
        assert r.headers["x-robots-tag"] == "noindex"
        cc = r.headers["cache-control"]
        assert "private" in cc and "no-cache" in cc

    def test_head_answers_like_get(self, admin_client, db):
        """codex-R2: the /covers/ mount answered HEAD, so the route does too."""
        item_id = _owned(db)
        _with_cover(db, item_id)
        db.commit()
        token = _link(admin_client, "collection")["token"]
        anon = _anon(admin_client)

        r = anon.head(f"/share/{token}/cover/{item_id}")
        assert r.status_code == 200
        assert r.content == b""
        assert r.headers["content-type"] == "image/jpeg"


class TestEveryMissIsTheUnknownTokenAnswer:
    def test_misses(self, admin_client, db):
        from app.services import covers, item_write
        from tests.test_features_gate import off

        in_scope = _owned(db, "In Scope")
        _with_cover(db, in_scope)
        wishlist_only = _insert_item(db, title="Wanted", isbn=None, upc="000000009998", owned=0,
                                     wishlisted=True)
        _with_cover(db, wishlist_only)
        trashed = _owned(db, "Trashed")
        _with_cover(db, trashed)
        item_write.trash_item(db, trashed)
        no_cover = _owned(db, "No Cover")
        missing_file = _owned(db, "Gone")
        _with_cover(db, missing_file)
        (covers.COVERS_DIR / f"{missing_file}.jpg").unlink()
        db.commit()

        token = _link(admin_client, "collection")["token"]
        wish_token = _link(admin_client, "wishlist")["token"]
        revoked = _link(admin_client, "collection")
        admin_client.post(f"/api/share/{revoked['id']}/delete", follow_redirects=False)
        anon = _anon(admin_client)

        baseline = _snap(anon, f"/share/nope/cover/{in_scope}")
        assert baseline[0] == 404
        assert baseline[2] == "noindex"
        # The cover route and the page refuse with the same bytes.
        assert _snap(anon, "/share/nope") == baseline

        assert _snap(anon, f"/share/{wish_token}/cover/{in_scope}") == baseline   # owned, wishlist link
        assert _snap(anon, f"/share/{token}/cover/{wishlist_only}") == baseline   # unowned, collection link
        assert _snap(anon, f"/share/{token}/cover/{trashed}") == baseline
        assert _snap(anon, f"/share/{token}/cover/{no_cover}") == baseline
        assert _snap(anon, f"/share/{token}/cover/{missing_file}") == baseline
        assert _snap(anon, f"/share/{token}/cover/999999") == baseline
        assert _snap(anon, f"/share/{revoked['token']}/cover/{in_scope}") == baseline

        # The in-scope cover is served right up to the moment Sharing is off.
        assert anon.get(f"/share/{token}/cover/{in_scope}").status_code == 200
        off("share")
        assert _snap(anon, f"/share/{token}/cover/{in_scope}") == baseline

    @pytest.mark.parametrize("stored", ["covers/../shelf.db", "covers/x.png", "/etc/passwd",
                                        "covers/1.jpg/../../shelf.db"])
    def test_a_stored_path_outside_the_pattern_is_refused(self, admin_client, db, stored):
        from app.services import covers

        item_id = _owned(db)
        covers.store_cover("1.jpg", JPEG)  # a real file the traversal could aim at
        db.execute("UPDATE items SET cover_path = ? WHERE id = ?", (stored, item_id))
        db.commit()
        token = _link(admin_client, "collection")["token"]
        anon = _anon(admin_client)

        assert _snap(anon, f"/share/{token}/cover/{item_id}") == _snap(anon, "/share/nope/cover/1")


class TestThePage:
    def test_every_cover_points_at_the_scoped_route(self, admin_client, db):
        ids = []
        for t in ("A", "B", "C"):
            item_id = _owned(db, t)
            _with_cover(db, item_id)
            ids.append(item_id)
        db.commit()
        token = _link(admin_client, "collection")["token"]
        anon = _anon(admin_client)

        html = anon.get(f"/share/{token}").text
        srcs = _SRC.findall(html)
        assert len(srcs) == 3
        assert "/covers/" not in html
        assert sorted(srcs) == sorted(f"/share/{token}/cover/{i}" for i in ids)


class TestTheLimiter:
    @pytest.fixture
    def limited(self, monkeypatch):
        """The live RateLimitMiddleware with the limiter ON (G151)."""
        from tests.test_login_rate_limit import _limiter

        monkeypatch.delenv("SHELF_DISABLE_RATE_LIMIT", raising=False)
        limiter = _limiter()
        limiter._hits.clear()
        yield limiter
        limiter._hits.clear()

    def test_a_page_of_70_covers_loads_and_the_page_stays_charged(self, admin_client, db, limited):
        for k in range(70):
            _with_cover(db, _owned(db, f"Book {k:02d}"))
        db.commit()
        token = _link(admin_client, "collection")["token"]
        anon = _anon(admin_client)
        limited._hits.clear()  # the admin's own setup requests

        page = anon.get(f"/share/{token}")
        assert page.status_code == 200
        srcs = _SRC.findall(page.text)
        assert len(srcs) == 70

        for src in srcs:
            r = anon.get(src)
            assert r.status_code == 200, src
            assert r.content == JPEG

        statuses = [anon.get(f"/share/{token}").status_code for _ in range(61)]
        assert 429 in statuses


class TestRouteOrder:
    def test_cover_route_and_page_resolve_to_their_handlers(self):
        """G119: the first FULL match is the handler meant."""
        from starlette.routing import Match

        from app.main import app
        from app.routers import share

        def first(path):
            scope = {"type": "http", "method": "GET", "path": path, "root_path": ""}
            for route in app.router.routes:
                if route.matches(scope)[0] == Match.FULL:
                    return route.endpoint
            return None

        assert first("/share/abc/cover/1") is share.share_cover
        assert first("/share/abc") is share.share_page
