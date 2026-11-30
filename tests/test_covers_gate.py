"""SR-covers T7 — /covers/ needs a session of any role.

Before this, `/covers/` was in the auth skip list and anyone who could reach
the port could walk `/covers/1.jpg … /covers/N.jpg` (trashed and never-shared
items included) and probe `preview_<isbn13>.jpg` for unsaved scans.
"""
import pytest

from tests.conftest import _insert_item

JPEG = b"\xff\xd8\xff\xe0" + b"\x02" * 3000
MAGIC = (b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"RIFF")


@pytest.fixture(autouse=True)
def _mount_serves_this_tests_dir(monkeypatch):
    """Point the /covers mount at this test's COVERS_DIR.

    The mount freezes its directory at the first import of app.main (the
    "Config import trap" in CLAUDE.md; tests/test_static_caching.py resolves
    it the same way), so without this the files `_seed` writes are not the
    ones served once another test file has imported the app first.
    """
    from app.main import app
    from app.services import covers

    mount = next(r for r in app.routes if getattr(r, "name", None) == "covers").app
    monkeypatch.setattr(mount, "directory", covers.COVERS_DIR)
    monkeypatch.setattr(mount, "all_directories", [covers.COVERS_DIR])


def _seed(db):
    """An item cover, a trashed item's cover and a scan preview, all on disk."""
    from app.services import covers, item_write

    live = _insert_item(db, title="Live", isbn=None, upc="000000000101")
    covers.set_item_cover(db, live, covers.store_cover(f"{live}.jpg", JPEG), touch=False)
    trashed = _insert_item(db, title="Trashed", isbn=None, upc="000000000102")
    covers.set_item_cover(db, trashed, covers.store_cover(f"{trashed}.jpg", JPEG), touch=False)
    item_write.trash_item(db, trashed)
    covers.store_cover("preview_9780441172719.jpg", JPEG)
    db.commit()
    return [f"/covers/{live}.jpg", f"/covers/{trashed}.jpg", "/covers/preview_9780441172719.jpg"]


class TestAnonymous:
    def test_every_cover_redirects_to_login_with_no_image(self, client, admin_user, db):
        for url in _seed(db):
            r = client.get(url, follow_redirects=False)
            assert r.status_code == 303, url
            assert r.headers["location"] == "/login"
            assert not r.content.startswith(MAGIC)

    def test_with_no_users_it_redirects_to_setup(self, client, db):
        url = _seed(db)[0]
        r = client.get(url, follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/setup"
        assert not r.content.startswith(MAGIC)


class TestSignedIn:
    @pytest.mark.parametrize("role_client", ["viewer_client", "editor_client", "admin_client"])
    def test_any_role_gets_the_bytes_privately(self, request, role_client, db):
        c = request.getfixturevalue(role_client)
        url = _seed(db)[0]
        r = c.get(url)
        assert r.status_code == 200
        assert r.content == JPEG
        cc = r.headers["cache-control"]
        assert "private" in cc and "no-cache" in cc

    def test_revalidation_still_answers_304(self, admin_client, db):
        url = _seed(db)[0]
        first = admin_client.get(url)
        again = admin_client.get(url, headers={"If-None-Match": first.headers["etag"]})
        assert again.status_code == 304

    def test_post_is_still_refused_by_the_static_mount(self, admin_client, db):
        """The CSRF skip list split changed no mutating behaviour: 405, as on main."""
        url = _seed(db)[0]
        assert admin_client.post(url).status_code == 405


def test_the_skip_lists_are_separate_and_neither_holds_covers():
    """Each middleware reads its own list. (Equal constant tuples are interned,
    so identity proves nothing; which name each stage reads is the decision.)"""
    import inspect

    from app import main

    assert "/covers/" not in main._SKIP_AUTH_PREFIXES
    assert "/covers/" not in main._SKIP_CSRF_PREFIXES
    auth = inspect.getsource(main.AuthMiddleware.dispatch)
    csrf = inspect.getsource(main.CSRFMiddleware.dispatch)
    assert "_SKIP_AUTH_PREFIXES" in auth and "_SKIP_CSRF_PREFIXES" not in auth
    assert "_SKIP_CSRF_PREFIXES" in csrf and "_SKIP_AUTH_PREFIXES" not in csrf
