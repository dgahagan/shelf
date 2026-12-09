"""Cover selection must authorize the exact live item before download/file IO."""

import struct
import zlib

import httpx
import pytest
from fastapi.testclient import TestClient

from app import household
from app.auth import create_token
from app.base_path import BasePathHeadersMiddleware
from app.database import get_db
from app.row_ids import SQLITE_INT_MAX, SQLITE_INT_MIN
from app.services import covers
from tests.conftest import _create_user, _insert_item

URL = "https://covers.openlibrary.org/b/id/12345-L.jpg"


def _png(rgb):
    """A complete 20x20 RGB PNG above the real downloader's 1000-byte floor."""
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    scanlines = (b"\x00" + bytes(rgb) * 20) * 20
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 20, 20, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(scanlines, level=0))
            + chunk(b"IEND", b""))


OLD_IMAGE = _png((20, 40, 60))
NEW_IMAGE = _png((90, 120, 150))


@pytest.fixture(params=["", "/ingress/test"], ids=["root", "prefix"])
def deployment(request, client):
    if not request.param:
        return client, ""
    base = request.getfixturevalue("with_base_path")
    # Like a prefix-stripping proxy: routes receive bare paths, emitted headers
    # pass through the native prefix stage. Keep real auth and CSRF middleware.
    prefixed = TestClient(
        BasePathHeadersMiddleware(client.app, base_path=base),
        base_url="https://testserver", cookies=client.cookies, headers=client.headers,
    )
    return prefixed, base


@pytest.fixture
def library_b_editor(deployment):
    client, _ = deployment
    user = _create_user("cover-editor", "password123", "Cover Editor", "editor")
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Library B')")
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (user["id"],))
    client.cookies.set("access_token", create_token(
        user["id"], user["username"], user["role"], user["display_name"],
    ))
    return user


@pytest.fixture
def offline_image(monkeypatch):
    calls = []

    async def fetch(_client, url, **kwargs):
        calls.append(url)
        assert kwargs["max_bytes"] == covers.MAX_COVER_SIZE
        return httpx.Response(200, content=NEW_IMAGE, request=httpx.Request("GET", url)), NEW_IMAGE

    # Retain _download_to_item, _download, store_cover and os.replace. A fake
    # returned path would miss the cross-library filesystem overwrite entirely.
    monkeypatch.setattr(covers.outbound, "fetch_capped", fetch)
    return calls


def _seed_cover(*, library=2, visibility="public", trashed=False):
    with get_db() as db:
        item = _insert_item(
            db, title="Existing covered item", isbn=None, household_id=library,
            visibility=visibility, updated_at="2000-01-01 00:00:00",
            cover_edition_isbn="9780441172719", cover_edition_language="en",
            deleted_at="2000-01-02 00:00:00" if trashed else None,
        )
        path = covers.store_cover(f"{item}.jpg", OLD_IMAGE)
        assert path == f"covers/{item}.jpg"
        db.execute("UPDATE items SET cover_path = ? WHERE id = ?", (path, item))
    return item


def _row(item):
    # Observe persisted physical state even for a foreign/private/Trash row.
    with get_db() as db:
        row = db.execute("SELECT * FROM items WHERE id = ?", (item,)).fetchone()
        return dict(row) if row else None


def _files():
    return {path.name: path.read_bytes() for path in covers.COVERS_DIR.iterdir()}


def _assert_refused(response, item, before, files, calls, status=404):
    after = _row(item)
    current_files = _files()
    # Include every observation in RED output, not merely the first bad status.
    observed = {
        "status": response.status_code,
        "row_unchanged": after == before,
        "files_unchanged": current_files == files,
        "fetches": calls,
        "redirect": response.headers.get("HX-Redirect"),
        "trigger": response.headers.get("HX-Trigger"),
    }
    assert observed == {
        "status": status, "row_unchanged": True, "files_unchanged": True,
        "fetches": [], "redirect": None, "trigger": None,
    }


@pytest.mark.parametrize("visibility", ["public", "private"])
def test_foreign_item_refused_before_real_file_writer(
    deployment, library_b_editor, offline_image, visibility,
):
    item = _seed_cover(library=1, visibility=visibility)
    before, files = _row(item), _files()
    response = deployment[0].post(
        f"/api/items/{item}/cover-select",
        data={"url": URL, "edition_isbn": "9780140328721", "edition_language": "de"},
    )
    _assert_refused(response, item, before, files, offline_image)


@pytest.mark.parametrize("target", ["missing", "trash"])
def test_non_live_item_refused_before_real_file_writer(
    deployment, library_b_editor, offline_image, target,
):
    item = _seed_cover(trashed=True) if target == "trash" else 999999
    before, files = _row(item), _files()
    response = deployment[0].post(f"/api/items/{item}/cover-select", data={"url": URL})
    _assert_refused(response, item, before, files, offline_image)


@pytest.mark.parametrize("item_id,status", [
    (str(SQLITE_INT_MAX + 1), 404),
    (str(SQLITE_INT_MIN - 1), 404),
    ("not-an-id", 422),
], ids=["above-sqlite", "below-sqlite", "non-numeric"])
def test_native_row_id_validation_still_precedes_cover_io(
    deployment, library_b_editor, offline_image, item_id, status,
):
    item = _seed_cover()
    before, files = _row(item), _files()
    response = deployment[0].post(f"/api/items/{item_id}/cover-select", data={"url": URL})
    _assert_refused(response, item, before, files, offline_image, status=status)


@pytest.mark.parametrize("visibility", ["public", "private"])
def test_active_library_viewer_cannot_select_cover(
    deployment, library_b_editor, offline_image, visibility,
):
    item = _seed_cover(visibility=visibility)
    # The JWT still says editor; current active-library membership is authority.
    with get_db() as db:
        db.execute("UPDATE household_members SET role = 'viewer' WHERE user_id = ?",
                   (library_b_editor["id"],))
    before, files = _row(item), _files()
    response = deployment[0].post(f"/api/items/{item}/cover-select", data={"url": URL})
    _assert_refused(response, item, before, files, offline_image, status=403)


@pytest.mark.parametrize("csrf", ["missing", "wrong", "cross-site"])
def test_csrf_refusal_precedes_cover_io(deployment, library_b_editor, offline_image, csrf):
    client, _ = deployment
    item = _seed_cover()
    before, files = _row(item), _files()
    if csrf == "missing":
        client.headers.pop("X-CSRF-Token")
    elif csrf == "wrong":
        client.headers["X-CSRF-Token"] = "not-the-cookie"
    else:
        client.headers["Origin"] = "https://other.example.test"
    response = client.post(f"/api/items/{item}/cover-select", data={"url": URL})
    _assert_refused(response, item, before, files, offline_image, status=403)


@pytest.mark.parametrize("visibility", ["public", "private"])
@pytest.mark.parametrize("edition_language,provenance", [
    ("en", ("9780140328721", "en")),
    ("de", (None, None)),  # Native selected_provenance accepts English only.
])
def test_same_library_selection_still_publishes_cover_and_provenance(
    deployment, library_b_editor, offline_image, visibility, edition_language, provenance,
):
    client, base = deployment
    item = _seed_cover(visibility=visibility)
    before = _row(item)
    response = client.post(
        f"/api/items/{item}/cover-select",
        data={"url": URL, "edition_isbn": "9780140328721", "edition_language": edition_language},
    )
    assert response.status_code == 200
    assert response.text == ""
    assert response.headers["HX-Redirect"] == f"{base}/item/{item}"
    assert "Cover updated" in response.headers["HX-Trigger"]
    assert offline_image == [URL]
    assert _files() == {f"{item}.jpg": NEW_IMAGE}
    after = _row(item)
    assert after["cover_path"] == f"covers/{item}.jpg"
    assert after["updated_at"] != before["updated_at"]
    assert (after["cover_edition_isbn"], after["cover_edition_language"]) == provenance


def test_plain_form_csrf_still_works_before_publishing(deployment, library_b_editor, offline_image):
    client, base = deployment
    item = _seed_cover()
    csrf = client.headers.pop("X-CSRF-Token")
    response = client.post(f"/api/items/{item}/cover-select", data={"url": URL, "_csrf": csrf})
    assert response.status_code == 200
    assert response.headers["HX-Redirect"] == f"{base}/item/{item}"
    assert "Cover updated" in response.headers["HX-Trigger"]
    assert _files() == {f"{item}.jpg": NEW_IMAGE}
    assert offline_image == [URL]


def test_core_cover_select_remains_available_with_optional_features_off(
    deployment, library_b_editor, offline_image,
):
    from app.features import apply_profile

    with get_db() as db:
        apply_profile(db, "minimal")
    item = _seed_cover()
    response = deployment[0].post(f"/api/items/{item}/cover-select", data={"url": URL})
    assert response.status_code == 200
    assert "Cover updated" in response.headers["HX-Trigger"]
    assert _files() == {f"{item}.jpg": NEW_IMAGE}
    assert offline_image == [URL]
    assert _row(item)["cover_edition_isbn"] is None
    assert _row(item)["cover_edition_language"] is None


def test_active_library_not_another_membership_decides_target(
    deployment, library_b_editor, offline_image,
):
    client, _ = deployment
    item = _seed_cover(library=1)
    with get_db() as db:
        db.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'member')",
                   (library_b_editor["id"],))
    client.cookies.set(household.LIBRARY_COOKIE, "2")
    before, files = _row(item), _files()
    response = client.post(f"/api/items/{item}/cover-select", data={"url": URL})
    _assert_refused(response, item, before, files, offline_image)
