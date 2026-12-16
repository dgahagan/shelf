"""A signed-in page carries `Cache-Control: no-store`.

Without it, Back after sign-out shows the last page from the browser's cache.
`AuthMiddleware` adds the header to an HTML answer for a signed-in user, and
only when the route set no `Cache-Control` of its own. The browser half is
`tests/e2e/test_sign_out.py`.
"""
import pytest
from starlette.responses import HTMLResponse

from tests.conftest import _insert_item

HEADER = "Remote-User"


def _no_store(resp):
    """True when the answer carries exactly one Cache-Control, `no-store`."""
    return resp.headers.get_list("cache-control") == ["no-store"]


@pytest.fixture
def item(db):
    item_id = _insert_item(db, title="Kept Off The Disk")
    db.commit()
    return item_id


@pytest.fixture
def own_header_route():
    """A probe page with a Cache-Control of its own, removed at teardown."""
    from app.main import app

    async def _probe():
        return HTMLResponse("<p>probe</p>", headers={"Cache-Control": "private, max-age=5"})

    before = list(app.router.routes)
    app.router.add_api_route("/_own_cache_control", _probe, methods=["GET"])
    yield "/_own_cache_control"
    app.router.routes[:] = before


@pytest.mark.parametrize("path", ["/", "/browse", "/item/{item}", "/store", "/api/search"])
def test_a_signed_in_page_is_not_stored(viewer_client, item, path):
    resp = viewer_client.get(path.format(item=item))
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert _no_store(resp), resp.headers.get_list("cache-control")


def test_the_proxy_headers_user_gets_it_too(proxied_client, viewer_user, item):
    resp = proxied_client.get("/browse", headers={HEADER: "viewer"})
    assert resp.status_code == 200
    assert _no_store(resp)


def test_the_proxy_sign_out_page_is_not_stored(proxied_client, viewer_user):
    """The route sets `request.state.user` to None, so this pins the local `user`."""
    resp = proxied_client.post("/logout", headers={HEADER: "viewer"}, follow_redirects=False)
    assert resp.status_code == 200
    assert 'data-kind="signed_out"' in resp.text
    assert _no_store(resp)


# --- what does not change ----------------------------------------------------------

def test_the_signed_out_login_page_is_unchanged(client, viewer_user):
    resp = client.get("/login")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert "cache-control" not in resp.headers


@pytest.mark.parametrize("path, content_type", [
    ("/api/store/data", "application/json"),
    ("/api/export/csv", "text/csv"),
])
def test_an_answer_that_is_not_a_page_is_unchanged(viewer_client, item, path, content_type):
    resp = viewer_client.get(path)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith(content_type)
    assert "cache-control" not in resp.headers


def test_a_static_file_keeps_its_own(viewer_client):
    resp = viewer_client.get("/static/css/app.css")
    assert resp.headers.get_list("cache-control") == ["no-cache"]


def test_a_cover_keeps_its_own(viewer_client, item, db):
    from app.services import covers
    path = covers.store_cover(f"{item}.jpg", b"\xff\xd8\xff\xe0" + b"\x01" * 3000)
    covers.set_item_cover(db, item, path, touch=False)
    db.commit()
    resp = viewer_client.get(f"/{path}" if path.startswith("covers/") else f"/covers/{path}")
    assert resp.status_code == 200
    assert resp.headers.get_list("cache-control") == ["private, no-cache"]


def test_a_route_with_its_own_header_keeps_it_once(viewer_client, own_header_route):
    resp = viewer_client.get(own_header_route)
    assert resp.status_code == 200
    assert resp.headers.get_list("cache-control") == ["private, max-age=5"]


def test_a_share_page_is_unchanged_for_a_signed_in_user(admin_client, item, db):
    """Auth skips /share/: the page is public and sets no Cache-Control."""
    admin_client.post("/api/share", data={"scope": "collection", "label": "L"},
                      follow_redirects=False)
    token = db.execute("SELECT token FROM share_links ORDER BY id DESC LIMIT 1").fetchone()[0]
    resp = admin_client.get(f"/share/{token}")
    assert resp.status_code == 200
    assert resp.headers["x-robots-tag"] == "noindex"
    assert "cache-control" not in resp.headers
