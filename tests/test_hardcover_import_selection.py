"""The Hardcover import stream reads the `statuses` choice literally.

A present-but-empty (or junk-only) selection answers one terminal `error`
frame before any provider call; an omitted parameter keeps the whole-library
contract.
"""
import json
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from app import household
from app.services import hardcover, user_settings


async def _stream(db, admin_user, monkeypatch, query):
    from app.routers.hardcover import import_hardcover_stream

    user_settings.put(db, admin_user["id"], "hardcover_token", "tok")
    db.commit()
    monkeypatch.setattr(hardcover, "bind_account", AsyncMock(return_value=1))
    get_books = AsyncMock(return_value=[])
    monkeypatch.setattr(hardcover, "get_user_books", get_books)
    request = Request({"type": "http", "query_string": query.encode()})
    with household.user_scope(admin_user["id"]):
        response = await import_hardcover_stream(request, admin_user)
        events = [json.loads(row[6:]) async for row in response.body_iterator]
    return get_books, events


@pytest.mark.parametrize("query", ["statuses=&overwrite=false", "statuses=abc,,x&overwrite=false",
                                   "statuses=0,9",
                                   pytest.param("statuses=" + "9" * 30, id="30-digits"),
                                   pytest.param("statuses=" + "9" * 5000, id="5000-digits")])
async def test_no_recognised_status_fetches_nothing(db, admin_user, monkeypatch, query):
    get_books, events = await _stream(db, admin_user, monkeypatch, query)
    assert get_books.await_count == 0
    assert len(events) == 1
    assert events[-1]["type"] == "error"
    assert events[-1]["message"]


@pytest.mark.parametrize("sent,expected", [("3", [3]), ("1,2,3,4,5", [1, 2, 3, 4, 5]),
                                           pytest.param("3," + "9" * 5000, [3], id="5000-digits")])
async def test_chosen_statuses_reach_the_provider(db, admin_user, monkeypatch, sent, expected):
    get_books, events = await _stream(db, admin_user, monkeypatch, f"statuses={sent}")
    assert get_books.await_count == 1
    assert get_books.await_args.kwargs["status_ids"] == expected
    assert events[-1]["type"] == "done"


async def test_omitted_statuses_means_no_filter(db, admin_user, monkeypatch):
    get_books, events = await _stream(db, admin_user, monkeypatch, "overwrite=false")
    assert get_books.await_count == 1
    assert get_books.await_args.kwargs["status_ids"] is None
    assert events[-1]["type"] == "done"
