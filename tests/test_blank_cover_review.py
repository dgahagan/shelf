"""The human queue and dashboard agree; blank paths are not rewritten."""

import pytest

from app.config import MEDIA_TYPES
from tests.conftest import _insert_item


@pytest.mark.parametrize("cover", [None, "", "   ", "\t", "\n", "covers/real.jpg"])
@pytest.mark.parametrize("dismissed", [False, True])
@pytest.mark.parametrize("media", sorted(MEDIA_TYPES))
def test_queue_and_dashboard_share_missing_cover_definition(admin_client, db, cover, dismissed, media):
    from app.routers.cover_review import queue_total
    from app.services.home_dashboard import dashboard_summary

    item = _insert_item(db, title="Queue sample", isbn=None, media_type=media, cover_path=cover)
    db.execute("UPDATE items SET cover_review_dismissed = ? WHERE id = ?", (int(dismissed), item))
    db.commit()
    before = tuple(db.execute("SELECT * FROM items WHERE id = ?", (item,)).fetchone())
    expected = int(not dismissed and (cover is None or not cover.strip(" ")))
    assert dashboard_summary(db)["missing_cover_count"] == expected
    assert queue_total(db) == expected
    page = admin_client.get("/cover-review")
    assert page.status_code == 200
    assert ("Queue sample" in page.text) is bool(expected)
    settings = admin_client.get("/settings")
    assert settings.status_code == 200
    assert settings.context["missing_covers"] == expected
    assert tuple(db.execute("SELECT * FROM items WHERE id = ?", (item,)).fetchone()) == before


def test_blank_rows_follow_the_same_deterministic_keyset_and_skip_is_read_only(editor_client, db):
    from app.routers.cover_review import next_after, queue_total

    ids = [_insert_item(db, title=f"Blank {i}", isbn=None, cover_path=cover)
           for i, cover in enumerate((None, "", "   "))]
    db.execute("UPDATE items SET updated_at = '2026-01-01 00:00:00'")
    db.commit()
    before = [tuple(r) for r in db.execute("SELECT * FROM items ORDER BY id")]
    ordered = []
    item = next_after(db, None)
    while item is not None:
        ordered.append(item["id"])
        item = next_after(db, item["id"])
    assert ordered == list(reversed(ids))
    response = editor_client.get(f"/api/covers/review/next?after={ids[0]}&pos=3&total=3")
    assert response.status_code == 200
    assert "cover-review-exhausted" in response.text
    assert "3 items you skipped" in response.text
    assert queue_total(db) == 3
    assert [tuple(r) for r in db.execute("SELECT * FROM items ORDER BY id")] == before


def test_blank_cover_dismiss_is_still_explicit_without_normalizing_paths(editor_client, db):
    from app.routers.cover_review import queue_total

    item = _insert_item(db, title="Blank to dismiss", isbn=None, cover_path=" ")
    db.commit()
    assert queue_total(db) == 1
    response = editor_client.post(f"/api/covers/review/{item}/dismiss", data={"pos": "1", "total": "1"})
    assert response.status_code == 200
    assert queue_total(db) == 0
    assert db.execute("SELECT cover_path FROM items WHERE id = ?", (item,)).fetchone()[0] == " "


def test_other_library_blank_rows_stay_out_of_queue(two_households):
    from app import household
    from app.database import get_db
    from app.routers.cover_review import queue_total

    foreign = two_households["h1"]["item"]
    with household.household_scope(None), get_db() as connection:
        connection.execute("UPDATE items SET cover_path = '', cover_review_dismissed = 0 WHERE id = ?", (foreign,))
        connection.execute("UPDATE items SET cover_path = 'covers/owned.jpg' WHERE household_id = 2")
    with household.household_scope(2), get_db() as connection:
        assert queue_total(connection) == 0
    response = two_households["client"].get("/cover-review")
    assert response.status_code == 200
    assert "MARKH1" not in response.text
