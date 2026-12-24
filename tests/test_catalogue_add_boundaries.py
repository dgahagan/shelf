"""Request-boundary regressions for provider-backed catalogue adds."""

from unittest.mock import AsyncMock

import pytest

from app.routers import items_catalog
from tests.conftest import _insert_item, _insert_location
from tests.test_intake import _install_blind_once, _install_lock_probe


def _item_count(db, *, title=None, media_type=None):
    where = []
    params = []
    if title is not None:
        where.append("title = ?")
        params.append(title)
    if media_type is not None:
        where.append("media_type = ?")
        params.append(media_type)
    clause = " WHERE " + " AND ".join(where) if where else ""
    return db.execute(f"SELECT COUNT(*) FROM items{clause}", params).fetchone()[0]


def test_dvd_add_rejects_blank_title_without_inserting(editor_client, db):
    response = editor_client.post(
        "/api/dvds/add",
        data={"title": "   ", "publish_year": "2024"},
    )

    assert response.status_code == 200
    assert "Title is required" in response.text
    assert _item_count(db, media_type="dvd") == 0


def test_dvd_add_rejects_malformed_publish_year_without_inserting(editor_client, db):
    response = editor_client.post(
        "/api/dvds/add",
        data={"title": "Bad Year DVD", "publish_year": "twenty-twenty-four"},
    )

    assert response.status_code == 200
    assert "Invalid publish year" in response.text
    assert _item_count(db, title="Bad Year DVD", media_type="dvd") == 0


def test_game_add_rejects_unknown_platform_before_igdb(editor_client, db, monkeypatch):
    monkeypatch.setattr(items_catalog, "get_setting", lambda db, key: "configured")

    class _NoOutboundClient:
        def __init__(self, *args, **kwargs):
            raise AssertionError("IGDB HTTP client must not be created for an invalid platform")

    monkeypatch.setattr(items_catalog.httpx, "AsyncClient", _NoOutboundClient)

    response = editor_client.post(
        "/api/games/add",
        data={"igdb_id": "123", "platform": "not-a-real-platform"},
    )

    assert response.status_code == 200
    assert "Unrecognised game platform" in response.text
    assert _item_count(db, media_type="video_game") == 0


def test_game_add_rejects_a_deleted_location_without_inserting(editor_client, db, monkeypatch):
    """#54 T6: location_id goes through the funnel now — insert_item()
    raises UnknownLocationError, and the route renders it as an error card
    rather than tripping SQLite's foreign-key error."""
    monkeypatch.setattr(items_catalog, "get_setting", lambda db, key: "configured")
    loc_id = _insert_location(db, name="Gone")
    db.execute("DELETE FROM locations WHERE id = ?", (loc_id,))
    db.execute("COMMIT")

    monkeypatch.setattr(
        items_catalog.igdb, "lookup_game",
        AsyncMock(return_value={
            "title": "Test Game", "description": None, "publisher": None,
            "publish_year": None, "series_name": None, "cover_url": None,
        }),
    )

    response = editor_client.post(
        "/api/games/add",
        data={"igdb_id": "123", "location_id": str(loc_id)},
    )

    assert response.status_code == 200
    assert "data-scan-error" in response.text
    assert f"Location {loc_id} not found" in response.text
    assert _item_count(db, media_type="video_game") == 0


def test_dvd_add_rejects_a_deleted_location_without_inserting(editor_client, db):
    """#54 T6: same funnel boundary as the game add, for /api/dvds/add."""
    loc_id = _insert_location(db, name="Gone")
    db.execute("DELETE FROM locations WHERE id = ?", (loc_id,))
    db.execute("COMMIT")

    response = editor_client.post(
        "/api/dvds/add",
        data={"title": "Some DVD", "location_id": str(loc_id)},
    )

    assert response.status_code == 200
    assert "data-scan-error" in response.text
    assert f"Location {loc_id} not found" in response.text
    assert _item_count(db, media_type="dvd") == 0


def test_game_add_reports_duplicate_without_inserting_a_second_row(editor_client, db, monkeypatch):
    """T3/issue #83: the guard now reads under the write lock instead of a
    separate pre-check block. Confirm the observable outcome is unchanged —
    a duplicate (title, platform) still renders as `status="duplicate"`
    naming the existing row, and no second row lands."""
    monkeypatch.setattr(items_catalog, "get_setting", lambda db, key: "configured")
    existing_id = _insert_item(
        db, title="Existing Game", isbn=None, media_type="video_game", platform="switch",
    )
    db.execute("COMMIT")

    monkeypatch.setattr(
        items_catalog.igdb, "lookup_game",
        AsyncMock(return_value={
            "title": "Existing Game", "description": None, "publisher": None,
            "publish_year": None, "series_name": None, "cover_url": None,
        }),
    )

    response = editor_client.post(
        "/api/games/add",
        data={"igdb_id": "123", "platform": "switch"},
    )

    assert response.status_code == 200
    assert "Already in collection" in response.text
    assert f'/item/{existing_id}"' in response.text
    assert _item_count(db, media_type="video_game") == 1


def test_game_add_without_platform_reports_duplicate_of_a_platformless_row(editor_client, db, monkeypatch):
    """A platform-less add matches a platform-less row (NULL-safe IS, not =)."""
    monkeypatch.setattr(items_catalog, "get_setting", lambda db, key: "configured")
    existing_id = _insert_item(
        db, title="Loose Game", isbn=None, media_type="video_game",
    )
    db.execute("COMMIT")

    monkeypatch.setattr(
        items_catalog.igdb, "lookup_game",
        AsyncMock(return_value={
            "title": "Loose Game", "description": None, "publisher": None,
            "publish_year": None, "series_name": None, "cover_url": None,
        }),
    )

    response = editor_client.post(
        "/api/games/add",
        data={"igdb_id": "123"},
    )

    assert response.status_code == 200
    assert "Already in collection" in response.text
    assert f'/item/{existing_id}"' in response.text
    assert _item_count(db, media_type="video_game") == 1


def test_game_add_with_platform_is_not_blocked_by_a_platformless_row(editor_client, db, monkeypatch):
    """A platformed add is a different row from a platform-less one."""
    monkeypatch.setattr(items_catalog, "get_setting", lambda db, key: "configured")
    _insert_item(
        db, title="Loose Game", isbn=None, media_type="video_game",
    )
    db.execute("COMMIT")

    monkeypatch.setattr(
        items_catalog.igdb, "lookup_game",
        AsyncMock(return_value={
            "title": "Loose Game", "description": None, "publisher": None,
            "publish_year": None, "series_name": None, "cover_url": None,
        }),
    )

    response = editor_client.post(
        "/api/games/add",
        data={"igdb_id": "123", "platform": "switch"},
    )

    assert response.status_code == 200
    assert 'data-scan-status="added"' in response.text
    assert _item_count(db, media_type="video_game") == 2


def test_game_add_without_platform_is_not_blocked_by_a_platformed_row(editor_client, db, monkeypatch):
    """A platform-less add is a different row from a platformed one."""
    monkeypatch.setattr(items_catalog, "get_setting", lambda db, key: "configured")
    _insert_item(
        db, title="Loose Game", isbn=None, media_type="video_game", platform="switch",
    )
    db.execute("COMMIT")

    monkeypatch.setattr(
        items_catalog.igdb, "lookup_game",
        AsyncMock(return_value={
            "title": "Loose Game", "description": None, "publisher": None,
            "publish_year": None, "series_name": None, "cover_url": None,
        }),
    )

    response = editor_client.post(
        "/api/games/add",
        data={"igdb_id": "123"},
    )

    assert response.status_code == 200
    assert 'data-scan-status="added"' in response.text
    assert _item_count(db, media_type="video_game") == 2


def test_dvd_add_reports_duplicate_without_inserting_a_second_row(editor_client, db):
    """T3/issue #83: same as the game case, for /api/dvds/add's title guard."""
    existing_id = _insert_item(
        db, title="Existing DVD", isbn=None, media_type="dvd",
    )
    db.execute("COMMIT")

    response = editor_client.post(
        "/api/dvds/add",
        data={"title": "Existing DVD"},
    )

    assert response.status_code == 200
    assert "Already in collection" in response.text
    assert f'/item/{existing_id}"' in response.text
    assert _item_count(db, media_type="dvd") == 1


def test_game_add_guard_reads_under_the_write_lock(editor_client, db, monkeypatch):
    """G18: a rival writer must not be able to take the write lock while the
    (title, platform) guard is being read — see `_install_lock_probe` in
    tests/test_intake.py for the mechanics."""
    monkeypatch.setattr(items_catalog, "get_setting", lambda db, key: "configured")
    monkeypatch.setattr(
        items_catalog.igdb, "lookup_game",
        AsyncMock(return_value={
            "title": "Lockable Game", "description": None, "publisher": None,
            "publish_year": None, "series_name": None, "cover_url": None,
        }),
    )

    probe_results = []

    def predicate(sql):
        return "media_type = 'video_game'" in sql

    _install_lock_probe(monkeypatch, items_catalog, predicate, probe_results)

    response = editor_client.post(
        "/api/games/add",
        data={"igdb_id": "123", "platform": "switch"},
    )

    assert response.status_code == 200
    assert probe_results, "the guard query never ran — the probe did not fire"
    assert probe_results[-1].startswith("locked"), (
        f"a rival writer could take the write lock while add_game_from_search's "
        f"duplicate guard was being read (got {probe_results[-1]!r}) — the route "
        "is missing its BEGIN IMMEDIATE, or takes it after the guard SELECT (G18)"
    )


def test_dvd_add_guard_reads_under_the_write_lock(editor_client, db, monkeypatch):
    """G18: same as the game case, for /api/dvds/add's title guard."""
    probe_results = []

    def predicate(sql):
        return "media_type = 'dvd'" in sql

    _install_lock_probe(monkeypatch, items_catalog, predicate, probe_results)

    response = editor_client.post(
        "/api/dvds/add",
        data={"title": "Lockable DVD"},
    )

    assert response.status_code == 200
    assert probe_results, "the guard query never ran — the probe did not fire"
    assert probe_results[-1].startswith("locked"), (
        f"a rival writer could take the write lock while add_dvd_from_search's "
        f"duplicate guard was being read (got {probe_results[-1]!r}) — the route "
        "is missing its BEGIN IMMEDIATE, or takes it after the guard SELECT (G18)"
    )


_BOOK_GUARD = "FROM items_live WHERE isbn = ? AND media_type = ?"


@pytest.mark.parametrize("lost_race", [False, True], ids=["first-guard", "after-the-lookup"])
def test_book_add_guards_read_under_the_write_lock(lost_race, editor_client, db, monkeypatch):
    """G18: both reads that can find a held wish are followed by the write that buys it."""
    _insert_item(db, title="Lockable Book", isbn="9780441013593", owned=0, wishlisted=True)
    db.commit()
    probe_results = []
    # The probe goes on first: the blinding wrapper then hides the first guard
    # from it, so what it records is the read after the failed insert.
    _install_lock_probe(monkeypatch, items_catalog, lambda sql: _BOOK_GUARD in sql, probe_results)
    if lost_race:
        monkeypatch.setattr(items_catalog.items_common, "_lookup_metadata", AsyncMock(return_value=(
            {"title": "Lockable Book"}, "openlibrary", {}, None)))
        _install_blind_once(monkeypatch, items_catalog, lambda sql: _BOOK_GUARD in sql)

    response = editor_client.post(
        "/api/books/add", data={"isbn": "9780441013593", "media_type": "book"})

    assert 'data-scan-status="promoted"' in response.text
    assert len(probe_results) == 1 and probe_results[0].startswith("locked"), probe_results
