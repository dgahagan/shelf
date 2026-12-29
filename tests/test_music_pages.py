"""Only visible local releases count towards the pages of Your music."""

import re
from unittest.mock import ANY, AsyncMock

import pytest

from app.config import MAX_PAGE, MUSIC_MEDIA_TYPES
from app.services import music_catalog, musicbrainz, provider_result
from tests.conftest import _insert_item, signed_in


def _album(db, title="Same", artist="Artist", kind="cd", **fields):
    return _insert_item(db, title=title, authors=artist, isbn=None, media_type=kind, **fields)


def _ids(response):
    assert response.status_code == 200
    return [int(value) for value in re.findall(r'href="/music/item/(\d+)"', response.text)]


def test_all_formats_and_tied_titles_cross_page_boundaries_once(viewer_client, db, monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(musicbrainz, "search_releases", lookup)
    kinds = sorted(MUSIC_MEDIA_TYPES)
    last = _album(db, artist="Zed")
    tied = [_album(db, "Same" if i % 2 else "SAME", "artist" if i % 3 else "Artist", kinds[i % len(kinds)])
            for i in range(498)]
    earlier = _album(db, "Earlier")
    first = _album(db, artist=None)
    db.commit()

    one = viewer_client.get("/music")
    two = viewer_client.get("/music?page=2")
    three = viewer_client.get("/music?page=3")
    assert _ids(one) == [first, earlier, *tied[:248]]
    assert _ids(two) == tied[248:]
    assert _ids(three) == [last]
    assert "1–250 of 501" in one.text and 'rel="prev"' not in one.text
    assert "251–500 of 501" in two.text and 'rel="prev"' in two.text and 'rel="next"' in two.text
    assert "501 of 501" in three.text and 'rel="next"' not in three.text

    db.execute("UPDATE items SET deleted_at = CURRENT_TIMESTAMP WHERE id = ?", (last,))
    db.commit()
    stale = viewer_client.get("/music?page=3")
    assert _ids(stale) == tied[248:]
    assert "251–500 of 500" in stale.text and 'rel="next"' not in stale.text
    lookup.assert_not_awaited()


def test_only_visible_music_counts_at_the_cut_off(viewer_client, editor_user, db):
    other = db.execute("INSERT INTO households (name) VALUES ('Other library')").lastrowid
    _album(db, "Elsewhere", household_id=other)
    _album(db, "Removed", deleted_at="2026-01-01")
    _album(db, "Book", kind="book")
    private = _album(db, "Private pressing", artist="Zed", visibility="private")
    music_catalog.save_release(db, private, {"catalog_number": "PRIVATE-123"})
    visible = [_album(db) for _ in range(250)]  # No MusicBrainz metadata.
    db.commit()

    page = viewer_client.get("/music?page=2")
    assert _ids(page) == visible
    assert "250 shown" in page.text and 'rel="next"' not in page.text
    assert "Private pressing" not in page.text and "PRIVATE-123" not in page.text
    editor = signed_in(viewer_client, editor_user)
    page = editor.get("/music?page=2")
    assert _ids(page) == [private]
    assert "251 of 251" in page.text and "PRIVATE-123" in page.text


def test_mounted_links_leave_the_search_behind(editor_client, db, monkeypatch, with_base_path):
    lookup = AsyncMock(return_value=provider_result.no_match("musicbrainz"))
    monkeypatch.setattr(musicbrainz, "search_releases", lookup)
    ids = [_album(db) for _ in range(300)]
    db.commit()
    search = editor_client.get("/music?q=Unmatched&artist=Name&catalog_number=ABC")
    assert search.status_code == 200 and "No matching releases were found." in search.text
    path = f"{with_base_path}/music"
    assert f'href="{path}?page=2#music-catalogue-title"' in search.text
    assert f'hx-get="{path}?page=2"' in search.text
    owner = search.context["page_owner"]
    assert f'"X-Shelf-Page-Owner": "{owner}"' in search.text
    headers = {"HX-Request": "true", "HX-Target": "music-catalogue", "X-Shelf-Page-Owner": owner}
    two = editor_client.get("/music?page=2", headers=headers)
    assert two.status_code == 200 and "251–300 of 300" in two.text
    assert f'href="{path}/item/{ids[250]}"' in two.text
    assert f'href="{path}?page=1#music-catalogue-title"' in two.text
    assert f'hx-get="{path}?page=1"' in two.text
    assert "music-catalogue-title" in two.headers["HX-Trigger-After-Settle"]
    lookup.assert_awaited_once()


@pytest.mark.parametrize("mount", ["", "/ingress/test", "/music"])
def test_a_page_turn_after_switching_users_replaces_the_whole_page(viewer_client, editor_user, db, monkeypatch, mount):
    monkeypatch.setattr("app.config.BASE_PATH", mount)
    _album(db, "Private pressing", visibility="private")
    db.commit()
    owner = viewer_client.get("/music").context["page_owner"]
    editor = signed_in(viewer_client, editor_user)
    response = editor.get("/music?page=2", headers={
        "HX-Request": "true", "HX-Target": "music-catalogue", "X-Shelf-Page-Owner": owner})
    assert response.headers["HX-Redirect"] == f"{mount}/music?page=2"
    assert "Private pressing" not in response.text


def test_empty_catalogue_handles_a_stale_bookmark(viewer_client):
    page = viewer_client.get(f"/music?page={MAX_PAGE}")
    assert _ids(page) == []
    assert "No music releases are catalogued yet" in page.text and "0 shown" in page.text
    assert 'rel="prev"' not in page.text and 'rel="next"' not in page.text


@pytest.mark.parametrize("page", ["abc", str(MAX_PAGE + 1), str(2 ** 63), str(-(2 ** 63) - 1)])
def test_invalid_page_is_rejected_before_lookup(viewer_client, monkeypatch, page):
    lookup = AsyncMock()
    monkeypatch.setattr(musicbrainz, "search_releases", lookup)
    assert viewer_client.get("/music", params={"q": "Release", "page": page}).status_code == 422
    lookup.assert_not_awaited()


@pytest.mark.parametrize("page", [0, -1, -(2 ** 63)])
def test_non_positive_catalogue_pages_open_the_first_page(viewer_client, db, monkeypatch, page):
    lookup = AsyncMock()
    monkeypatch.setattr(musicbrainz, "search_releases", lookup)
    ids = [_album(db) for _ in range(251)]
    db.commit()

    first = viewer_client.get("/music", params={"page": page})
    assert _ids(first) == ids[:250]
    assert "1–250 of 251" in first.text and 'rel="prev"' not in first.text
    assert 'data-music-address="/music?page=1"' in first.text
    assert 'href="/music?page=2#music-catalogue-title"' in first.text
    headers = {"HX-Request": "true", "HX-Target": "music-catalogue", "X-Shelf-Page-Owner": "another-reader"}
    redirect = viewer_client.get("/music", params={"page": page}, headers=headers)
    assert redirect.headers["HX-Redirect"] == "/music?page=1"
    headers["X-Shelf-Page-Owner"] = first.context["page_owner"]
    turn = viewer_client.get("/music", params={"page": page}, headers=headers)
    assert _ids(turn) == ids[:250]
    assert 'data-music-address="/music?page=1"' in turn.text
    assert "music-catalogue-title" in turn.headers["HX-Trigger-After-Settle"]
    lookup.assert_not_awaited()


@pytest.mark.parametrize("page", ["abc", MAX_PAGE + 1, -(2 ** 63) - 1])
def test_local_paging_still_checks_both_bounds(viewer_client, page):
    assert viewer_client.get("/music", params={"page": page}).status_code == 422


@pytest.mark.parametrize("field,value", [("artist", "Band"), ("barcode", "5050505050531"), ("catalog_number", "CD1")])
def test_a_bad_page_cannot_trigger_a_provider_search(viewer_client, monkeypatch, field, value):
    lookup = AsyncMock()
    monkeypatch.setattr(musicbrainz, "search_releases", lookup)
    assert viewer_client.get("/music", params={field: value, "page": "abc"}).status_code == 422
    lookup.assert_not_awaited()


@pytest.mark.parametrize("page", [0, -1])
@pytest.mark.parametrize("field,value", [
    ("q", "Release"), ("artist", "Band"), ("barcode", "5050505050531"), ("catalog_number", "CD1"),
])
def test_search_with_a_non_positive_page_starts_on_page_one(viewer_client, db, monkeypatch, field, value, page):
    lookup = AsyncMock(return_value=provider_result.found("musicbrainz", [{"title": "Distinct pressing"}]))
    monkeypatch.setattr(musicbrainz, "search_releases", lookup)
    ids = [_album(db) for _ in range(251)]
    db.commit()

    search = {field: value}
    first = viewer_client.get("/music", params={**search, "page": page})
    assert _ids(first) == ids[:250]
    assert "Matching releases" in first.text and "Distinct pressing" in first.text
    assert "1–250 of 251" in first.text and 'rel="prev"' not in first.text
    assert 'data-music-address="/music?page=1"' in first.text
    assert 'href="/music?page=2#music-catalogue-title"' in first.text and 'hx-get="/music?page=2"' in first.text

    # Even if a client sends the search fields again, a page turn is local.
    headers = {"HX-Request": "true", "HX-Target": "music-catalogue", "X-Shelf-Page-Owner": first.context["page_owner"]}
    second = viewer_client.get("/music", params={**search, "page": 2}, headers=headers)
    assert _ids(second) == ids[250:]
    assert "Distinct pressing" not in second.text
    lookup.assert_awaited_once_with(
        search.get("q", ""), ANY, artist=search.get("artist"), barcode=search.get("barcode"),
        catalog_number=search.get("catalog_number"), limit=20,
    )
