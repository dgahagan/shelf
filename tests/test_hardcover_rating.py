"""The Hardcover pull fills a missing rating and never overwrites one (R6, R8)."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from app import household
from app.database import get_db
from app.routers import hardcover as hc_router
from app.services import hardcover as hc
from tests.conftest import _create_user, _insert_item, hardcover_bound, personal_state


def _pull(monkeypatch, records, user_id):
    async def fake_books(token, uid, status_ids=None, client=None):
        return records

    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=1))
    monkeypatch.setattr(hc, "get_user_books", fake_books)
    with household.household_scope(1), household.user_scope(user_id):
        return asyncio.run(hc.sync_reading_statuses("token"))


def _rating(item_id, user_id):
    with get_db() as db:
        return personal_state(db, item_id, user_id)["rating"]


def _book(bid, rating):
    return {"hardcover_book_id": bid, "reading_status": None, "rating": rating}


def test_periodic_pull_fills_a_missing_rating_on_the_syncing_user_only(reader, db, monkeypatch):
    other = _create_user("other", "password123", "Other", "editor")
    item = _insert_item(db, title="Unrated", isbn="9780000000101", hardcover_book_id=1)
    db.commit()
    _pull(monkeypatch, [_book(1, 3.5)], reader["id"])
    assert _rating(item, reader["id"]) == 7
    assert _rating(item, other["id"]) is None


def test_periodic_pull_keeps_an_existing_rating(reader, db, monkeypatch):
    item = _insert_item(db, title="Rated", isbn="9780000000118", hardcover_book_id=2, rating=8)
    db.commit()
    _pull(monkeypatch, [_book(2, 2.0)], reader["id"])
    assert _rating(item, reader["id"]) == 8


@pytest.mark.parametrize("hc_rating", [None, 0, 0.0, 5.5])
def test_periodic_pull_writes_nothing_for_an_unusable_rating(reader, db, monkeypatch, hc_rating):
    item = _insert_item(db, title="Blank", isbn="9780000000125", hardcover_book_id=3)
    db.commit()
    _pull(monkeypatch, [_book(3, hc_rating)], reader["id"])
    assert _rating(item, reader["id"]) is None


def test_stream_import_of_a_new_book_is_rated(reader, db):
    result, _ = hc_router._import_single_book_metadata(
        {"title": "New Rated", "isbn": "9780000000132", "hardcover_book_id": 4, "rating": 4.5},
        overwrite=False, title_index={}, **hardcover_bound(reader["id"]),
    )
    assert result == "added"
    item = db.execute("SELECT id FROM items WHERE title = 'New Rated'").fetchone()["id"]
    assert _rating(item, reader["id"]) == 9


@pytest.mark.parametrize("overwrite", [False, True])
def test_stream_import_never_overwrites_a_rating_but_fills_a_missing_one(reader, db, overwrite):
    rated = _insert_item(db, title="Has Rating", isbn="9780000000149", hardcover_book_id=5,
                         rating=4, reading_status="want_to_read")
    unrated = _insert_item(db, title="No Rating", isbn="9780000000156", hardcover_book_id=6)
    db.commit()
    for bid, title, isbn in ((5, "Has Rating", "9780000000149"), (6, "No Rating", "9780000000156")):
        hc_router._import_single_book_metadata(
            {"title": title, "isbn": isbn, "hardcover_book_id": bid, "rating": 5.0,
             "reading_status": "read"},
            overwrite=overwrite, title_index={}, **hardcover_bound(reader["id"]),
        )
    assert _rating(rated, reader["id"]) == 4
    assert _rating(unrated, reader["id"]) == 10
    if overwrite:
        with get_db() as check:
            assert personal_state(check, rated, reader["id"])["reading_status"] == "read"


# --- a rating-only fill is counted as an update (gemini-F4) ---------------------


def test_stream_import_counts_a_rating_only_fill_as_updated(reader, db):
    """Matched by ISBN, no Hardcover ids and nothing else new: the rating is the change."""
    item = _insert_item(db, title="Only A Rating", isbn="9780000000163")
    db.commit()
    result, _ = hc_router._import_single_book_metadata(
        {"title": "Only A Rating", "isbn": "9780000000163", "rating": 3.0},
        overwrite=False, title_index={}, **hardcover_bound(reader["id"]),
    )
    assert _rating(item, reader["id"]) == 6
    assert result == "updated"
    # The same pull again fills nothing, so it is a skip.
    again, _ = hc_router._import_single_book_metadata(
        {"title": "Only A Rating", "isbn": "9780000000163", "rating": 3.0},
        overwrite=False, title_index={}, **hardcover_bound(reader["id"]),
    )
    assert again == "skipped"


def test_periodic_pull_counts_a_rating_only_fill_as_updated(reader, db, monkeypatch):
    _insert_item(db, title="Fill Me", isbn="9780000000170", hardcover_book_id=7)
    _insert_item(db, title="Keep Me", isbn="9780000000187", hardcover_book_id=8, rating=4)
    db.commit()
    result = _pull(monkeypatch, [_book(7, 2.5), _book(8, 2.5)], reader["id"])
    assert result == {"updated": 1, "unchanged": 1, "total": 2}
