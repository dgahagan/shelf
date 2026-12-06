"""Shelf Fill filed an item but could not place it (issue #255a, plan T3).

Placement is a second transaction after the scan funnel committed, and the
funnel already wrote the chosen shelf to the item and its primary copy (G118).
The card says the placement is incomplete, never that the item is unshelved.
"""

import logging
import sqlite3
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.database import get_db
from app.routers import shelf_fill
from app.services import locations as location_svc
from app.services import musicbrainz, provider_result
from tests.test_scan_music import CODE, KEY, MBID, _release

ISBN = "9780306406157"
PATH = "/api/shelf-fill/scan"


@pytest.fixture
def shelf(db):
    room = location_svc.create_location(db, "Room")
    sid = location_svc.create_location(db, "Shelf 9", parent_id=room)
    db.commit()
    return sid


async def _lookup(isbn, hc_token, client, *, google_api_key=None):
    metadata = {"title": "Filed Book", "authors": "A. Author"}
    return metadata, "openlibrary", {}, provider_result.found("openlibrary", metadata)


def _scan(client, shelf):
    with patch("app.routers.items_common._lookup_metadata", new=AsyncMock(side_effect=_lookup)), \
            patch("app.routers.items.cover_queue.enqueue"):
        return client.post(PATH, data={"isbn": ISBN, "location_id": shelf, "media_type": "book"})


def _item(db):
    return db.execute("SELECT * FROM items WHERE isbn = ?", (ISBN,)).fetchone()


def _raising(exc):
    def _boom(db, item_id, location_id):
        raise exc
    return _boom


def test_a_shelf_deleted_after_filing_gives_the_incomplete_card(editor_client, db, shelf, monkeypatch):
    real = shelf_fill._place_item

    def delete_then_place(db_, item_id, location_id):
        with get_db() as other:
            location_svc.delete_location(other, location_id)
        return real(db_, item_id, location_id)

    monkeypatch.setattr(shelf_fill, "_place_item", delete_then_place)

    resp = _scan(editor_client, shelf)

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    assert "Filed, but Shelf Fill could not finish shelving it in order" in resp.text
    assert "placement incomplete" in resp.text
    assert "Shelf location no longer exists" in resp.text
    assert "Choose a shelf and scan it again" in resp.text
    assert f"/item/{_item(db)['id']}" in resp.text
    assert "hx-swap-oob" not in resp.text
    assert "data-scan-error" not in resp.text
    assert 'data-scan-status="error"' not in resp.text


def test_a_database_error_hides_the_exception_logs_it_and_keeps_the_shelf_summary(
        editor_client, db, shelf, monkeypatch, caplog):
    monkeypatch.setattr(shelf_fill, "_place_item", _raising(sqlite3.OperationalError("database is locked")))

    with caplog.at_level(logging.WARNING, logger="app.routers.shelf_fill"):
        resp = _scan(editor_client, shelf)

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    assert "Shelf could not save its place on the shelf." in resp.text
    assert "database is locked" not in resp.text
    item = _item(db)
    records = [r for r in caplog.records if r.levelno == logging.WARNING and "could not place" in r.getMessage()]
    assert len(records) == 1 and str(item["id"]) in records[0].getMessage()
    # The funnel's first transaction already put the item and its copy on the shelf.
    assert item["location_id"] == shelf
    copy = db.execute("SELECT location_id, position_order FROM item_copies WHERE item_id = ?",
                      (item["id"],)).fetchone()
    assert copy["location_id"] == shelf and copy["position_order"] is None
    # The summary is recomputed from that state and rides along out of band.
    assert 'id="shelf-fill-summary"' in resp.text
    assert 'hx-swap-oob="true"' in resp.text
    assert "1</strong> item on this shelf" in resp.text


PICK = "/api/shelf-fill/music-pick"


@pytest.fixture
def mb(monkeypatch):
    async def _lookup(release_id, client):
        return provider_result.found("musicbrainz", _release(release_id))

    async def _art(release_id, client):
        return provider_result.found("coverartarchive", [], status=404)

    monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)
    monkeypatch.setattr(musicbrainz, "cover_art", _art)


def _pick(client, shelf):
    return client.post(PICK, data={"release_id": MBID, "upc": CODE, "media_type": "cd",
                                   "mode": "add", "location_id": shelf})


def test_a_duplicate_with_a_vanished_shelf_is_todays_error_card(editor_client, db, shelf, mb, monkeypatch):
    assert 'data-scan-status="moved"' in _pick(editor_client, shelf).text
    monkeypatch.setattr(shelf_fill, "_place_item", _raising(ValueError("Shelf location no longer exists")))

    resp = _pick(editor_client, shelf)

    assert resp.status_code == 200
    assert 'data-scan-status="error"' in resp.text
    assert "Shelf location no longer exists" in resp.text
    assert "Filed, but" not in resp.text


def test_a_duplicate_with_a_database_error_still_raises(db, shelf, mb, monkeypatch, editor_user):
    from app.auth import create_token
    from app.main import app

    with TestClient(app, raise_server_exceptions=True) as c:
        c.cookies.set("access_token", create_token(
            editor_user["id"], editor_user["username"], editor_user["role"], editor_user["display_name"]))
        c.cookies.set("csrf_token", "t")
        c.headers["X-CSRF-Token"] = "t"
        assert 'data-scan-status="moved"' in _pick(c, shelf).text
        monkeypatch.setattr(shelf_fill, "_place_item", _raising(sqlite3.OperationalError("database is locked")))
        with pytest.raises(sqlite3.OperationalError):
            _pick(c, shelf)


def test_a_music_pick_with_a_placement_failure_is_the_incomplete_card(editor_client, db, shelf, mb, monkeypatch):
    monkeypatch.setattr(shelf_fill, "_place_item", _raising(ValueError("Shelf location no longer exists")))

    resp = _pick(editor_client, shelf)

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    assert "placement incomplete" in resp.text
    assert "Shelf location no longer exists" in resp.text
    assert db.execute("SELECT COUNT(*) FROM items WHERE upc = ?", (KEY,)).fetchone()[0] == 1


def test_a_real_placement_still_renders_the_result_with_the_summary(editor_client, db, shelf):
    resp = _scan(editor_client, shelf)

    assert resp.status_code == 200
    assert 'data-scan-status="moved"' in resp.text
    assert "Added and shelved at" in resp.text
    assert 'hx-swap-oob="true"' in resp.text
    assert "1</strong> item on this shelf" in resp.text
    assert "placement incomplete" not in resp.text
