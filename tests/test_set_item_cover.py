"""`covers.set_item_cover`, the one writer of `items.cover_path` (T5).

Case 4 of the plan (a Cover Review select keeps the queue order) is pinned by
`tests/test_cover_review.py::TestTheSeekSurvivesTheWrite`; the last test here
pins the stamp that ordering depends on.

G14: `app.main` is never imported at module scope.
"""
from unittest.mock import AsyncMock

from app.services import covers
from tests.conftest import _insert_item, cover_download


def _seed_edition(db, **kwargs):
    item_id = _insert_item(db, **kwargs)
    db.execute(
        "UPDATE items SET cover_path = 'covers/old.jpg', cover_edition_isbn = '9780000000026', "
        "cover_edition_language = 'eng', updated_at = '2020-01-01 00:00:00' WHERE id = ?",
        (item_id,),
    )
    db.commit()
    return item_id


def _row(db, item_id):
    return db.execute(
        "SELECT cover_path, cover_edition_isbn, cover_edition_language, updated_at "
        "FROM items WHERE id = ?", (item_id,)
    ).fetchone()


def test_touch_true_sets_path_clears_edition_and_stamps(db):
    item_id = _seed_edition(db)
    covers.set_item_cover(db, item_id, f"covers/{item_id}.jpg", touch=True)
    row = _row(db, item_id)
    assert row["cover_path"] == f"covers/{item_id}.jpg"
    assert row["cover_edition_isbn"] is None
    assert row["cover_edition_language"] is None
    assert row["updated_at"] != "2020-01-01 00:00:00"


def test_touch_false_leaves_updated_at_alone(db):
    item_id = _seed_edition(db)
    covers.set_item_cover(db, item_id, f"covers/{item_id}.jpg", touch=False)
    row = _row(db, item_id)
    assert row["cover_path"] == f"covers/{item_id}.jpg"
    assert row["cover_edition_isbn"] is None
    assert row["cover_edition_language"] is None
    assert row["updated_at"] == "2020-01-01 00:00:00"


def test_retry_cover_on_a_non_book_clears_the_edition_columns(editor_client, db, monkeypatch):
    item_id = _insert_item(db, title="A Movie", isbn="012345678905", media_type="dvd")
    db.execute(
        "UPDATE items SET cover_path = NULL, cover_edition_isbn = '9780000000026', "
        "cover_edition_language = 'eng', updated_at = '2020-01-01 00:00:00' WHERE id = ?",
        (item_id,),
    )
    db.commit()  # G48: the db fixture yields inside get_db(); uncommitted seeds are invisible
    monkeypatch.setattr(
        covers, "download_cover", cover_download(f"covers/{item_id}.jpg"))
    resp = editor_client.post(f"/api/items/{item_id}/retry-cover")
    assert resp.json()["ok"] is True
    row = _row(db, item_id)
    assert row["cover_path"] == f"covers/{item_id}.jpg"
    assert row["cover_edition_isbn"] is None
    assert row["cover_edition_language"] is None
    assert row["updated_at"] != "2020-01-01 00:00:00"


def test_a_cover_review_select_stamps_the_item(admin_client, db, monkeypatch):
    item_id = _insert_item(db, title="Aaa", isbn=None)
    db.execute("UPDATE items SET updated_at = '2020-01-01 00:00:00' WHERE id = ?", (item_id,))
    db.commit()
    monkeypatch.setattr(
        covers, "_download_to_item", AsyncMock(return_value=f"covers/{item_id}.jpg"))
    admin_client.post(
        f"/api/covers/review/{item_id}/cover-select",
        data={"url": "https://covers.openlibrary.org/b/id/1-L.jpg", "pos": "1", "total": "1"},
    )
    assert _row(db, item_id)["updated_at"] != "2020-01-01 00:00:00"


import pytest


@pytest.mark.parametrize("touch", [True, False])
@pytest.mark.parametrize("blank", ["", "  "])
def test_a_blank_path_is_stored_as_null(db, touch, blank):
    item_id = _seed_edition(db)
    covers.set_item_cover(db, item_id, blank, touch=touch)
    assert _row(db, item_id)["cover_path"] is None
