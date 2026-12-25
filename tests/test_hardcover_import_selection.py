"""The Hardcover import stream reads the `statuses` choice literally.

A present-but-empty (or junk-only) selection answers one terminal `error`
frame before any provider call; an omitted parameter keeps the whole-library
contract.

The second half runs the import on a raw reply, through the client's own
parsing, for a book whose only number is an ISBN-10.
"""
import json
import logging
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from app import household
from app.database import get_db
from app.services import hardcover, item_write, provider_result, user_settings
from tests.conftest import _insert_item, hardcover_bound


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


# --- an edition with only an ISBN-10 --------------------------------------------

TEN, THIRTEEN, BAD_TEN = "0441013597", "9780441013593", "0441013590"


async def _import(db, admin_user, monkeypatch, isbn_10, chosen=None):
    """Import one book whose one edition holds only `isbn_10`; the `done` frame."""
    from app.routers import hardcover as hc_router

    user_settings.put(db, admin_user["id"], "hardcover_token", "tok")
    db.commit()
    reply = {"user_books": [{
        "id": 11, "book_id": 3, "status_id": 1, "rating": None, "edition_id": chosen,
        "user_book_reads": [],
        "book": {"id": 3, "title": "Dune", "editions": [{
            "id": 7, "isbn_13": None, "isbn_10": isbn_10, "pages": 412,
            "publisher": {"name": "Ace"}, "image": None}]}}]}
    monkeypatch.setattr(hardcover, "get_user_id", AsyncMock(return_value=1))
    monkeypatch.setattr(hardcover, "_graphql_outcome",
                        AsyncMock(return_value=provider_result.found("hardcover", reply)))
    monkeypatch.setattr(hc_router, "_download_cover_with_fallback", AsyncMock(return_value=None))
    request = Request({"type": "http", "query_string": b"overwrite=false"})
    with household.user_scope(admin_user["id"]):
        response = await hc_router.import_hardcover_stream(request, admin_user)
        events = [json.loads(row[6:]) async for row in response.body_iterator]
    done = events[-1]
    assert (done["type"], done["errors"], done["total"]) == ("done", 0, 1)
    return done


def _items():
    with get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT title, isbn, isbn10, publisher, page_count, hardcover_book_id "
            "FROM items ORDER BY id")]


@pytest.mark.parametrize("chosen", [None, 7])
async def test_an_isbn10_is_stored_with_its_isbn13(db, admin_user, monkeypatch, chosen):
    done = await _import(db, admin_user, monkeypatch, TEN, chosen)
    assert done["added"] == 1
    assert _items() == [("Dune", THIRTEEN, TEN, "Ace", 412, 3)]


async def test_an_item_with_that_isbn_is_matched(db, admin_user, monkeypatch):
    _insert_item(db, title="Duna", isbn=THIRTEEN)
    done = await _import(db, admin_user, monkeypatch, TEN)
    assert (done["added"], done["updated"]) == (0, 1)
    [(title, isbn, _ten, publisher, _pages, linked)] = _items()
    assert (title, isbn, publisher, linked) == ("Duna", THIRTEEN, "Ace", 3)


async def test_one_with_that_isbn_in_trash_is_counted_as_in_trash(db, admin_user, monkeypatch):
    item_id = _insert_item(db, title="Duna", isbn=THIRTEEN)
    item_write.trash_item(db, item_id)
    db.commit()
    before = _items()
    done = await _import(db, admin_user, monkeypatch, TEN)
    assert (done["added"], done["in_trash"]) == (0, 1)
    assert _items() == before


@pytest.mark.parametrize("chosen", [None, 7])
async def test_a_bad_isbn10_is_imported_without_one(db, admin_user, monkeypatch, caplog, chosen):
    """The reader's own edition is named in the log. Another is passed over."""
    with caplog.at_level(logging.WARNING):
        done = await _import(db, admin_user, monkeypatch, BAD_TEN, chosen)
    assert done["added"] == 1
    [(title, isbn, isbn10, *_rest)] = _items()
    assert (title, isbn, isbn10) == ("Dune", None, None)
    assert (BAD_TEN in caplog.text) == (chosen == 7)


async def test_a_13_digit_number_in_the_isbn10_field_matches_no_other_book(
        db, admin_user, monkeypatch):
    other = "9780140449136"
    _insert_item(db, title="Other", isbn=other)
    done = await _import(db, admin_user, monkeypatch, other)
    assert (done["added"], done["updated"]) == (1, 0)
    assert _items() == [("Other", other, None, None, None, None),
                        ("Dune", None, None, None, None, 3)]


# --- matching a book by its title ------------------------------------------------

HOBBIT = "The Hobbit: There and Back Again"
overwrites = pytest.mark.parametrize("overwrite", [False, True], ids=["fill", "overwrite"])


def _both_ways(*pairs):
    return [pair for a, b in pairs for pair in ((a, b), (b, a))]


def _import_title(db, title, authors, overwrite=False, **book):
    """Import one Hardcover book, by default with no ISBN and an id no item holds."""
    from app.routers import hardcover as hc_router

    db.commit()
    bound = hardcover_bound(household.current_user.get())
    status, _cover = hc_router._import_single_book_metadata(
        {"title": title, "authors": authors, "hardcover_book_id": 12, **book},
        overwrite, hc_router._build_title_index(), **bound)
    return status


def _rows():
    with get_db() as db:
        return [dict(r) for r in db.execute("SELECT * FROM items ORDER BY id")]


@overwrites
@pytest.mark.parametrize("ours,theirs", _both_ways(
    ("???", "!!!"),
    ("\u0930\u093e\u092e", "\u0930\u094b\u092e"),  # Ram, Rom: one vowel sign apart
))
def test_another_title_by_the_same_author_is_added(reader, db, ours, theirs, overwrite):
    _insert_item(db, title=ours, isbn=None, authors="A. Kumar")
    db.commit()
    [before] = _rows()
    assert _import_title(db, theirs, "A. Kumar", overwrite, publisher="Other") == "added"
    first, second = _rows()
    assert first == before
    assert second["title"] == theirs


@overwrites
@pytest.mark.parametrize("ours,theirs", _both_ways(
    ("\u00c9t\u00e9", "Ete"),
    ("Чёрный обелиск", "Черный обелиск"),
))
def test_an_accent_does_not_hide_the_item(reader, db, ours, theirs, overwrite):
    _insert_item(db, title=ours, isbn=None, authors="A. Martin")
    assert _import_title(db, theirs, "A. Martin", overwrite) == "updated"
    [row] = _rows()
    assert row["hardcover_book_id"] == 12


@pytest.mark.parametrize("ours,theirs", _both_ways((HOBBIT, "Hobbit")))
@pytest.mark.parametrize("author,status,count", [
    ("John Tolkien", "updated", 1), ("Jane Other", "added", 2)])
def test_the_subtitle_and_the_surname_rules_stay(reader, db, ours, theirs, author, status, count):
    _insert_item(db, title=ours, isbn=None, authors="J.R.R. Tolkien")
    assert _import_title(db, theirs, author) == status
    assert len(_rows()) == count


@overwrites
def test_the_exact_title_wins_over_one_without_its_accents(reader, db, overwrite):
    """Both items share a title key and a surname, and the wrong one comes first."""
    first = _insert_item(db, title="Ete", isbn=None, authors="A. Martin", hardcover_book_id=11)
    second = _insert_item(db, title="\u00c9t\u00e9", isbn=None, authors="B. Martin")
    assert _import_title(db, " \u00c9T\u00c9 ", "B. Martin", overwrite) == "updated"
    assert {r["id"]: r["hardcover_book_id"] for r in _rows()} == {first: 11, second: 12}


@overwrites
@pytest.mark.parametrize("accented_first", [False, True], ids=["plain-first", "accented-first"])
@pytest.mark.parametrize("theirs", [
    "\u00c9t\u00e9", "\u00c9t\u00e9: A Novel", "The \u00c9t\u00e9", "E\u0301te\u0301",
], ids=["same", "subtitle", "article", "decomposed"])
def test_the_accents_decide_without_the_article_and_the_subtitle(
        reader, db, theirs, accented_first, overwrite):
    items = [("Ete", "A. Martin", 11), ("\u00c9t\u00e9", "B. Martin", None)]
    for title, authors, linked in reversed(items) if accented_first else items:
        _insert_item(db, title=title, isbn=None, authors=authors, hardcover_book_id=linked)
    assert _import_title(db, theirs, "B. Martin", overwrite) == "updated"
    assert {r["authors"]: r["hardcover_book_id"] for r in _rows()} == {
        "A. Martin": 11, "B. Martin": 12}


@overwrites
def test_the_whole_title_wins_over_one_with_another_subtitle(reader, db, overwrite):
    first = _insert_item(db, title="Saga: Volume 1", isbn=None, authors="B. Vaughan")
    second = _insert_item(db, title="Saga: Volume 2", isbn=None, authors="B. Vaughan")
    assert _import_title(db, "Saga: Volume 2", "B. Vaughan", overwrite) == "updated"
    assert {r["id"]: r["hardcover_book_id"] for r in _rows()} == {first: None, second: 12}


@pytest.mark.parametrize("ours,theirs", [
    (", Foo", "Frank Herbert"), (" ", "Frank Herbert"),
    ("Frank Herbert", ", Foo"), ("Frank Herbert", " "),
    (", Foo", ", Foo"), (" ", " "),
])
def test_an_author_with_no_name_matches_nothing(reader, db, ours, theirs):
    _insert_item(db, title="Dune", isbn=None, authors=ours)
    assert _import_title(db, "Dune", theirs) == "added"
    assert len(_rows()) == 2


@pytest.mark.parametrize("held,sent", [
    ({"isbn": None, "hardcover_book_id": 12}, {}),
    ({"isbn": THIRTEEN}, {"isbn": THIRTEEN}),
], ids=["hardcover-id", "isbn"])
@pytest.mark.parametrize("title", ["???", "Duna"])
def test_the_id_and_the_isbn_match_whatever_the_title(reader, db, held, sent, title):
    _insert_item(db, title=title, authors="Someone Else", **held)
    assert _import_title(db, "!!!", "Frank Herbert", publisher="Ace", **sent) == "updated"
    [row] = _rows()
    assert (row["title"], row["publisher"]) == (title, "Ace")
