"""Hardcover's Paused (4) and Did Not Finish (5) map to Shelf's own states, both ways."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from app import household
from app.database import get_db
from app.routers import hardcover as hc_router
from app.services import hardcover as hc
from app.services import provider_result
from app.services.item_write import READING_STATUSES
from tests.conftest import _create_user, _insert_item, hardcover_bound, personal_state


def _raw_user_book(status_id, book_id=1):
    return {
        "id": 500 + book_id, "book_id": book_id, "status_id": status_id, "rating": None,
        "edition_id": None,
        "book": {"id": book_id, "title": f"Book {book_id}", "editions": []},
    }


# --- the map ---------------------------------------------------------------

def test_the_two_maps_are_inverses_covering_exactly_the_reading_statuses():
    assert set(hc.HC_TO_STATUS.values()) == set(READING_STATUSES)
    assert set(hc.STATUS_TO_HC) == set(READING_STATUSES)
    assert {hc.STATUS_TO_HC[v]: v for v in hc.HC_TO_STATUS.values()} == {
        k: v for k, v in hc.HC_TO_STATUS.items()}
    for hc_id, status in hc.HC_TO_STATUS.items():
        assert hc.STATUS_TO_HC[status] == hc_id


# --- pull: raw status_id through the real map -------------------------------

@pytest.mark.parametrize("status_id,expected", [
    (1, "want_to_read"), (2, "reading"), (3, "read"), (4, "paused"), (5, "dnf")])
def test_get_user_books_maps_the_raw_status_id(monkeypatch, status_id, expected):
    monkeypatch.setattr(hc, "_graphql_outcome", AsyncMock(
        return_value=provider_result.found("hardcover", {"user_books": [_raw_user_book(status_id)]})))
    books = asyncio.run(hc.get_user_books("tok", 1))
    assert [b["reading_status"] for b in books] == [expected]


# --- push ------------------------------------------------------------------

def _linked(db, user_id, **kw):
    item = _insert_item(db, title="Pushed", isbn="9780000000958", media_type="book",
                        hardcover_book_id=95, hardcover_user_book_id=96, state_user=user_id, **kw)
    db.commit()
    return item


@pytest.mark.parametrize("status,hc_id", [("dnf", 5), ("paused", 4)])
def test_the_toggle_push_sends_the_hardcover_id(admin_user, db, monkeypatch, status, hc_id):
    from app.routers.items import _push_status_to_hardcover

    monkeypatch.setenv("HARDCOVER_TOKEN", "instance-token")
    item = _linked(db, admin_user["id"], reading_status=status)  # the push sends the stored status (diff review B1)
    stub = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(hc, "update_user_book", stub)
    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=1))
    with household.household_scope(1), household.user_scope(admin_user["id"]):
        asyncio.run(_push_status_to_hardcover(item, status))
    stub.assert_awaited_once()  # G47: the push swallows errors, so assert the call itself
    assert stub.await_args.args[1] == 96
    assert stub.await_args.kwargs["status_id"] == hc_id


def test_the_item_push_sends_4_for_a_paused_item(monkeypatch):
    stub = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(hc, "update_user_book", stub)
    result = asyncio.run(hc.push_item_to_hardcover(
        "tok", {"hardcover_book_id": 9, "hardcover_user_book_id": 10,
                "reading_status": "paused"}, client=None, hc_user_id=1))
    assert result["ok"] is True
    stub.assert_awaited_once()
    assert stub.await_args.kwargs["status_id"] == 4


# --- sync correction --------------------------------------------------------

@pytest.mark.parametrize("stored,hc_status_id,expected", [
    ("read", 5, "dnf"), ("reading", 4, "paused")])
def test_the_periodic_pull_corrects_a_stored_status(reader, db, monkeypatch, stored, hc_status_id, expected):
    other = _create_user("other", "password123", "Other", "editor")
    item = _insert_item(db, title="Linked", isbn="9780000000101", hardcover_book_id=1,
                        reading_status=stored)
    db.commit()
    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=1))
    monkeypatch.setattr(hc, "_graphql_outcome", AsyncMock(
        return_value=provider_result.found("hardcover", {"user_books": [_raw_user_book(hc_status_id, 1)]})))
    with household.household_scope(1), household.user_scope(reader["id"]):
        result = asyncio.run(hc.sync_reading_statuses("token"))
    assert result["updated"] == 1
    with get_db() as check:
        assert personal_state(check, item, reader["id"])["reading_status"] == expected
        assert personal_state(check, item, other["id"])["reading_status"] is None


# --- stream import ----------------------------------------------------------

def test_import_fill_only_fills_dnf_on_an_item_with_no_status(reader, db):
    item = _insert_item(db, title="Blank Status", isbn="9780000000200", hardcover_book_id=7)
    db.commit()
    hc_router._import_single_book_metadata(
        {"title": "Blank Status", "isbn": "9780000000200", "hardcover_book_id": 7,
         "reading_status": "dnf"}, overwrite=False, title_index={},
        **hardcover_bound(reader["id"]))
    with get_db() as check:
        assert personal_state(check, item, reader["id"])["reading_status"] == "dnf"


def test_import_fill_only_keeps_an_existing_status(reader, db):
    item = _insert_item(db, title="Has Status", isbn="9780000000217", hardcover_book_id=8,
                        reading_status="read")
    db.commit()
    hc_router._import_single_book_metadata(
        {"title": "Has Status", "isbn": "9780000000217", "hardcover_book_id": 8,
         "reading_status": "dnf"}, overwrite=False, title_index={},
        **hardcover_bound(reader["id"]))
    with get_db() as check:
        assert personal_state(check, item, reader["id"])["reading_status"] == "read"


def test_import_overwrite_replaces_read_with_dnf(reader, db):
    item = _insert_item(db, title="Overwritten", isbn="9780000000224", hardcover_book_id=9,
                        reading_status="read")
    db.commit()
    hc_router._import_single_book_metadata(
        {"title": "Overwritten", "isbn": "9780000000224", "hardcover_book_id": 9,
         "reading_status": "dnf"}, overwrite=True, title_index={},
        **hardcover_bound(reader["id"]))
    with get_db() as check:
        assert personal_state(check, item, reader["id"])["reading_status"] == "dnf"
