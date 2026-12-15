"""Choose artwork for exactly the saved pressing, using the real paced client."""

import json
from html import unescape
import re
import sqlite3
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from app import features
from app.services import covers, music_cover_picker, outbound
from tests.conftest import _insert_item

RID = "c0de0000-0000-4000-8000-000000000220"
OTHER = "c0de0000-0000-4000-8000-000000000221"
INDEX = f"https://coverartarchive.org/release/{RID}"
ARCHIVE = f"https://dn710309.ca.archive.org/0/items/mbid-{RID}"
IMAGE = b"\xff\xd8\xff" + b"o" * 1100
NEW = b"\xff\xd8\xff" + b"n" * 1100
BACK = f"{INDEX}/2-1200.jpg"
ART = {"images": [
    {"image": f"{INDEX}/1.jpg", "front": True},
    {"image": f"{INDEX}/2.jpg", "back": True, "comment": "<b>O'Neil</b>",
     "thumbnails": {"500": f"{INDEX}/2-500.jpg", "1200": BACK}},
    {"image": f"{INDEX}/3.jpg", "types": ["Medium"]},
]}


@pytest.fixture
def item(db):
    iid = _insert_item(db, title="Local title", media_type="vinyl", isbn=None)
    db.execute("INSERT INTO music_releases(item_id, musicbrainz_release_id, label) VALUES (?, ?, 'Signed')",
               (iid, RID))
    covers.set_item_cover(db, iid, covers.store_cover(f"{iid}.jpg", IMAGE), touch=False)
    db.commit()
    return iid


@pytest.fixture
def archive(monkeypatch):
    monkeypatch.setattr(outbound, "acquire", AsyncMock())
    monkeypatch.setattr(outbound, "_sleep", AsyncMock())
    with respx.mock(assert_all_called=False, assert_all_mocked=True) as stub:
        stub.get(INDEX).respond(200, json=ART)
        stub.get(BACK).respond(200, content=NEW)
        yield stub


def _search(client, item):
    return client.get(f"/api/items/{item}/cover-search", params={"query": "Not a book"})


def _choices(response):
    assert response.status_code == 200
    return [json.loads(v) for v in re.findall(r"hx-vals='([^']+)'", response.text)]


def _back(client, item):
    return next(c for c in _choices(_search(client, item)) if c["url"] == BACK)


def _select(client, item, data):
    return client.post(f"/api/items/{item}/cover-select", data=data, headers={"HX-Request": "true"})


def _files():
    return {p.name: p.read_bytes() for p in covers.COVERS_DIR.iterdir()}


def _metadata(db, item):
    row = dict(db.execute("SELECT * FROM items WHERE id=?", (item,)).fetchone())
    del row["updated_at"]
    return row, dict(db.execute("SELECT * FROM music_releases WHERE item_id=?", (item,)).fetchone())


def test_exact_release_escaped_labels_one_derivative_and_no_metadata_write(editor_client, db, item, archive):
    before = _metadata(db, item)
    archive.get(INDEX).respond(307, headers={"Location": ARCHIVE + "/index.json"})
    archive.get(ARCHIVE + "/index.json").respond(200, json=ART)
    response = _search(editor_client, item)
    assert response.headers["cache-control"] == "no-store"
    assert "cover-query-" not in response.text
    assert all(text in response.text for text in ("Front", "Back", "Disc", "&lt;b&gt;", "2-500.jpg"))
    assert "<b>O'Neil" not in response.text
    choices = _choices(response)
    assert len(choices) == 3
    choice = next(c for c in choices if c["url"] == BACK)
    archive.get(BACK).respond(307, headers={"Location": ARCHIVE + "/2.jpg"})
    archive.get(ARCHIVE + "/2.jpg").respond(200, content=NEW)
    response = _select(editor_client, item, dict(choice, edition_isbn="9780140328721", edition_language="en"))
    assert response.headers["HX-Redirect"] == f"/item/{item}"
    assert "Cover updated" in response.headers["HX-Trigger"]
    assert _files() == {f"{item}.jpg": NEW}
    assert _metadata(db, item) == before
    assert [str(c.request.url) for c in archive.calls] == [INDEX, ARCHIVE + "/index.json", BACK, ARCHIVE + "/2.jpg"]
    assert outbound.acquire.await_count >= 3
    assert _select(editor_client, item, choice).status_code == 409
    assert len(archive.calls) == 4


@pytest.mark.parametrize("rid", [None, "", "invalid", RID + "/front", "0" * 36, "00000000-0000-0000-0000-000000000000"])
def test_no_release_never_uses_title_or_isbn(editor_client, db, item, archive, rid):
    if rid is None:
        db.execute("DELETE FROM music_releases WHERE item_id=?", (item,))
    else:
        db.execute("UPDATE music_releases SET musicbrainz_release_id=? WHERE item_id=?", (rid, item))
    db.commit()
    response = _search(editor_client, item)
    assert "No valid MusicBrainz release" in response.text and not _choices(response)
    assert "cover-url" in response.text and "cover-upload" in response.text
    assert not archive.calls
    assert _files() == {f"{item}.jpg": IMAGE}


@pytest.mark.parametrize("status,body,expected", [
    (200, {"images": []}, "No artwork found"),
    (404, {}, "No artwork found"),
    (200, [], "unavailable"),
    (200, {"images": 1}, "unavailable"),
    (200, dict(ART, release=f"https://musicbrainz.org/release/{OTHER}"), "unavailable"),
    (503, {}, "unavailable"),
    (429, {}, "unavailable"),
])
def test_empty_and_unavailable_are_distinct(editor_client, item, archive, status, body, expected):
    archive.get(INDEX).respond(status, json=body)
    response = _search(editor_client, item)
    assert expected in response.text and not _choices(response)
    assert "cover-url" in response.text and "cover-upload" in response.text
    assert archive.calls and all(str(c.request.url) == INDEX for c in archive.calls)


def test_malformed_candidates_are_not_offered(editor_client, item, archive):
    archive.get(INDEX).respond(200, json={"images": [
        None, {"image": 42}, {"image": BACK, "thumbnails": 2}, {"image": BACK, "types": 1},
        {"image": BACK.replace(RID, OTHER)}, {"image": "https://covers.openlibrary.org/1.jpg"},
        {"image": BACK, "thumbnails": {"500": "https://example.invalid/x.jpg"}},
        *([ART["images"][1]] * 2),
    ]})
    assert [c["url"] for c in _choices(_search(editor_client, item))] == [BACK]


def test_preview_is_read_only_and_cannot_authorise_a_selection(editor_client, item, archive):
    from urllib.parse import parse_qs, urlsplit

    response = _search(editor_client, item)
    url = unescape(re.search(r'src="([^"]*cover-thumbnail\?[^"]*)"', response.text).group(1))
    params = parse_qs(urlsplit(url).query)
    archive.get(INDEX + "/1.jpg").respond(200, content=NEW)
    assert editor_client.get(url).content == NEW
    assert _select(editor_client, item, {"url": params["url"][0], "artwork": params["preview"][0]}).status_code == 409
    assert _files() == {f"{item}.jpg": IMAGE}
    assert len(archive.calls) == 2


@pytest.mark.parametrize("preview", [True, False])
async def test_image_follows_exact_archive_download_then_storage_host(archive, preview):
    intermediate = f"https://archive.org/download/mbid-{RID}/mbid-{RID}-2_thumb1200.jpg"
    archive.get(BACK).respond(307, headers={"Location": intermediate})
    archive.get(intermediate).respond(302, headers={"Location": ARCHIVE + "/2.jpg"})
    archive.get(ARCHIVE + "/2.jpg").respond(200, content=NEW)
    assert await music_cover_picker.download(BACK, RID, preview=preview) == NEW
    assert [str(c.request.url) for c in archive.calls] == [BACK, intermediate, ARCHIVE + "/2.jpg"]


async def test_archive_download_does_not_follow_another_release(archive):
    archive.get(BACK).respond(307, headers={"Location": f"https://archive.org/download/mbid-{OTHER}/2.jpg"})
    assert await music_cover_picker.download(BACK, RID) is None
    assert len(archive.calls) == 1


def test_first_cover_and_manual_replacement(editor_client, db, item, archive):
    covers.set_item_cover(db, item, None, touch=False)
    db.commit()
    (covers.COVERS_DIR / f"{item}.jpg").unlink()
    assert _select(editor_client, item, _back(editor_client, item)).headers["HX-Redirect"] == f"/item/{item}"
    assert _files() == {f"{item}.jpg": NEW}
    assert _metadata(db, item)[0]["cover_path"] == f"covers/{item}.jpg"
    response = editor_client.post(f"/api/items/{item}/cover-upload", files={"cover": ("old.jpg", IMAGE, "image/jpeg")})
    assert response.status_code == 200 and _files() == {f"{item}.jpg": IMAGE}


@pytest.mark.parametrize("change", ["unsigned", "different URL", "expired", "editor", "release", "title", "new file"])
def test_stale_choice_refused_before_download(editor_client, db, item, archive, change, monkeypatch, admin_user):
    choice = _back(editor_client, item)
    if change == "unsigned":
        del choice["artwork"]
    elif change == "different URL":
        choice["url"] = f"{INDEX}/1.jpg"
    elif change == "expired":
        from types import SimpleNamespace
        monkeypatch.setattr(music_cover_picker, "time", SimpleNamespace(time=lambda: 10**11))
    elif change == "editor":
        from app.auth import create_token
        editor_client.cookies.set("access_token", create_token(admin_user["id"], admin_user["username"], "admin"))
    elif change == "release":
        db.execute("UPDATE music_releases SET musicbrainz_release_id=? WHERE item_id=?", (OTHER, item))
    elif change == "title":
        db.execute("UPDATE items SET title='Revised' WHERE id=?", (item,))
    else:
        covers.store_cover(f"{item}.jpg", NEW)
    db.commit()
    before = _files(), _metadata(db, item)
    response = _select(editor_client, item, choice)
    assert response.status_code == 409 and "HX-Trigger" in response.headers
    assert len(archive.calls) == 1 and (_files(), _metadata(db, item)) == before


@pytest.mark.parametrize("change", ["release", "trash", "different type", "role", "disabled", "new cover"])
def test_changes_during_download_preserve_newer_state(editor_client, editor_user, db, item, archive, change):
    from app.database import get_db

    def concurrent_edit(request):
        with get_db() as other:
            if change == "release":
                other.execute("UPDATE music_releases SET musicbrainz_release_id=? WHERE item_id=?", (OTHER, item))
            elif change == "trash":
                other.execute("UPDATE items SET deleted_at=CURRENT_TIMESTAMP WHERE id=?", (item,))
            elif change == "different type":
                other.execute("UPDATE items SET media_type='book' WHERE id=?", (item,))
            elif change == "role":
                other.execute("UPDATE household_members SET role='viewer' WHERE user_id=?", (editor_user["id"],))
            elif change == "disabled":
                features.set_feature_enabled(other, "music", False)
            else:
                covers.store_cover(f"{item}.jpg", IMAGE + b"edited")
        return httpx.Response(200, content=NEW)

    archive.get(BACK).mock(side_effect=concurrent_edit)
    response = _select(editor_client, item, _back(editor_client, item))
    assert response.status_code in (403, 404, 409)
    assert len(archive.calls) == 2 and "HX-Redirect" not in response.headers
    assert _files() == {f"{item}.jpg": IMAGE + (b"edited" if change == "new cover" else b"")}


def test_viewer_cannot_open_or_pick(viewer_client, item, archive):
    assert _search(viewer_client, item).status_code == 403
    assert _select(viewer_client, item, {"url": BACK}).status_code == 403
    assert not archive.calls


def test_feature_off_keeps_manual_controls_and_refuses_choice(editor_client, db, item, archive):
    choice = _back(editor_client, item)
    features.set_feature_enabled(db, "music", False)
    db.commit()
    response = _search(editor_client, item)
    assert not _choices(response) and "turned off" in response.text
    assert "cover-url" in response.text and "cover-upload" in response.text
    assert _select(editor_client, item, choice).status_code == 403
    assert len(archive.calls) == 1


def test_csrf_precedes_download(editor_client, item, archive):
    choice = _back(editor_client, item)
    editor_client.headers.pop("X-CSRF-Token")
    assert _select(editor_client, item, choice).status_code == 403
    assert len(archive.calls) == 1


@pytest.mark.parametrize("failure", ["html", "tiny", "large", "redirect", "transport"])
def test_bad_download_rerenders_without_touching_the_cover(editor_client, db, item, archive, failure, monkeypatch):
    before = _files(), _metadata(db, item)
    choice = _back(editor_client, item)
    route = archive.get(BACK)
    if failure == "redirect":
        route.respond(307, headers={"Location": "https://other.example.invalid/image.jpg"})
    elif failure == "transport":
        route.mock(side_effect=httpx.ReadTimeout("timeout"))
    elif failure == "large":
        monkeypatch.setattr(covers, "MAX_COVER_SIZE", 1100)
        route.respond(200, content=NEW)
    else:
        route.respond(200, content=b"<html>" * 400 if failure == "html" else NEW[:999])
    response = _select(editor_client, item, choice)
    assert "Failed to download cover" in response.headers["HX-Trigger"]
    assert len(_choices(response)) == 3 and "Failed" in response.text
    assert (_files(), _metadata(db, item)) == before
    assert [str(c.request.url) for c in archive.calls] == [INDEX, BACK, INDEX]


def test_failed_catalogue_update_keeps_original_bytes(editor_client, db, item, archive, monkeypatch):
    before = _files(), _metadata(db, item)

    def fail(*args, **kwargs):
        raise sqlite3.IntegrityError("test failure")

    monkeypatch.setattr(covers, "set_item_cover", fail)
    response = _select(editor_client, item, _back(editor_client, item))
    assert response.status_code == 409
    assert (_files(), _metadata(db, item)) == before


@pytest.mark.parametrize("existing", [True, False])
def test_commit_failure_restores_preimage_and_removes_staging(existing):
    if existing:
        covers.store_cover("1.jpg", IMAGE)

    def fail():
        assert (covers.COVERS_DIR / "1.jpg").read_bytes() == NEW
        raise sqlite3.OperationalError("failed commit")

    with pytest.raises(sqlite3.OperationalError, match="failed commit"):
        covers.store_cover("1.jpg", NEW, commit=fail)
    assert _files() == ({"1.jpg": IMAGE} if existing else {})


async def test_free_text_music_search_never_contacts_a_book_catalogue(archive):
    async with httpx.AsyncClient() as client:
        result = await covers.search_covers({"media_type": "cd"}, "A book", client, creds={})
    assert not result.found and not archive.calls


@pytest.mark.parametrize("existing", [True, False])
def test_commit_failure_never_rolls_back_a_newer_upload(existing):
    if existing:
        covers.store_cover("1.jpg", IMAGE)
    upload = NEW + b"another edit"

    def fail():
        assert covers.save_uploaded_cover(1, upload) == "covers/1.jpg"
        raise sqlite3.OperationalError("failed commit")

    with pytest.raises(sqlite3.OperationalError, match="failed commit"):
        covers.store_cover("1.jpg", NEW, commit=fail)
    assert _files() == {"1.jpg": upload}
