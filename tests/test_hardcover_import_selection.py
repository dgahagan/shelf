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

from app import config, household
from app.database import get_db
from app.services import hardcover, item_write, provider_result, title_match, user_settings
from tests.conftest import _create_user, _insert_item, hardcover_bound
from tests.test_hardcover_push_state import _Fake, _push
from tests.test_title_match import COLONS, NO_SUBTITLE, attached_pairs, book_pairs, repeated_pairs, volume_pairs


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


# --- volumes named in the subtitle ------------------------------------------------

AUTHOR = "A. Kumar"
GRAPHIC = "Mistborn: The Graphic Edition, Volume {}"


def _hold(db, title, subtitle=None, **item):
    return _insert_item(db, title=title, subtitle=subtitle, isbn=None, authors=AUTHOR, **item)


def _import_run(db, *books, overwrite=False):
    """Import `books`, each a title or a dict, as one run: one title index, made
    before the first. A title alone gets a Hardcover id no other book has."""
    from app.routers import hardcover as hc_router

    db.commit()
    bound = hardcover_bound(household.current_user.get())
    index = hc_router._build_title_index()
    return [hc_router._import_single_book_metadata(
        {"authors": AUTHOR, "hardcover_book_id": 100 + n,
         **(book if isinstance(book, dict) else {"title": book})},
        overwrite, index, **bound)[0] for n, book in enumerate(books, start=1)]


def _held():
    """(title, Hardcover id) of every item, oldest first."""
    return [(r["title"], r["hardcover_book_id"]) for r in _rows()]


@overwrites
@pytest.mark.parametrize("ours,theirs", volume_pairs(one_book=False))
def test_another_volume_is_added(reader, db, ours, theirs, overwrite):
    _hold(db, *ours)
    db.commit()
    [before] = _rows()
    assert _import_title(db, theirs[0], AUTHOR, overwrite, subtitle=theirs[1],
                         publisher="Other") == "added"
    first, second = _rows()
    assert first == before
    # Two rows called "Saga" differ by the subtitle alone.
    assert (second["title"], second["subtitle"], second["hardcover_book_id"]) == (*theirs, 12)


@overwrites
@pytest.mark.parametrize("ours,theirs", volume_pairs(one_book=True))
def test_a_subtitle_that_names_no_other_volume_still_matches(reader, db, ours, theirs, overwrite):
    """A pin: these matched before the volumes were read."""
    _hold(db, *ours)
    assert _import_title(db, theirs[0], AUTHOR, overwrite, subtitle=theirs[1]) == "updated"
    [row] = _rows()
    assert row["hardcover_book_id"] == 12


@overwrites
@pytest.mark.parametrize("order", [(1, 2, 3), (3, 2, 1)])
def test_a_bare_title_takes_no_volume(reader, db, order, overwrite):
    _hold(db, "Saga")
    volumes = [f"Saga: Volume {n}" for n in order]
    assert _import_run(db, *volumes, overwrite=overwrite) == ["added"] * 3
    assert _held() == [("Saga", None), *zip(volumes, (101, 102, 103))]


@overwrites
@pytest.mark.parametrize("order", [(1, 2), (2, 1)])
@pytest.mark.parametrize("title,subtitle", [(GRAPHIC, None), ("Saga", "Volume {}")],
                         ids=["late-number", "stored-subtitle"])
def test_a_bare_title_takes_one_volume_at_most(reader, db, title, subtitle, order, overwrite):
    """The index is older than the first volume's id, so the id is read again."""
    bare = title.split(":")[0]
    _hold(db, bare)
    books = [{"title": title.format(n), "subtitle": subtitle and subtitle.format(n)}
             for n in order]
    assert _import_run(db, *books, overwrite=overwrite) == ["updated", "added"]
    assert _held() == [(bare, 101), (books[1]["title"], 102)]


@overwrites
@pytest.mark.parametrize("title,subtitle", [(GRAPHIC, None), ("Saga", "Volume {}")],
                         ids=["late-number", "stored-subtitle"])
def test_a_volume_without_a_hardcover_id_does_not_take_the_bare_title(
        reader, db, title, subtitle, overwrite):
    """It would leave no id behind, and the next volume would join it there. With
    two volumes known, the bare title takes neither."""
    bare = title.split(":")[0]
    _hold(db, bare)
    first, second = ({"title": title.format(n), "subtitle": subtitle and subtitle.format(n)}
                     for n in (1, 2))
    first["hardcover_book_id"] = None
    assert _import_run(db, first, second, overwrite=overwrite) == ["added", "added"]
    assert _held() == [(bare, None), (first["title"], None), (second["title"], 102)]


@overwrites
@pytest.mark.parametrize("title,subtitle", [(GRAPHIC, None), ("Saga", "Volume {}")],
                         ids=["late-number", "stored-subtitle"])
def test_a_volume_this_run_added_counts_for_the_next_book(reader, db, title, subtitle, overwrite):
    """The index is older than volume 2, and the bare title would take volume 1."""
    _hold(db, title.format(1), subtitle and subtitle.format(1))
    db.commit()
    [before] = _rows()
    bare = title.split(":")[0]
    sent = {"title": title.format(2), "subtitle": subtitle and subtitle.format(2)}
    assert _import_run(db, sent, bare, overwrite=overwrite) == ["added", "added"]
    assert _rows()[0] == before
    assert _held()[1:] == [(sent["title"], 101), (bare, 102)]


def test_a_book_this_run_added_is_no_match_for_the_next(reader, db):
    """A pin: two records of one title stay two items on a first import."""
    assert _import_run(db, "Dune", "Dune: A Novel") == ["added", "added"]


@overwrites
@pytest.mark.parametrize("order", [("One", "Two", "Three"), ("Three", "Two", "One")])
def test_a_bare_title_takes_one_volume_in_words(reader, db, order, overwrite):
    _hold(db, "Saga")
    volumes = [f"Saga: Volume {n}" for n in order]
    assert _import_run(db, *volumes, overwrite=overwrite) == ["updated", "added", "added"]
    assert _held() == [("Saga", 101), (volumes[1], 102), (volumes[2], 103)]


@overwrites
@pytest.mark.parametrize("sent,done", [
    (("Saga: Volume 1", "Saga: Volume Two"), ["updated", "added"]),
    (("Saga: Volume Two", "Saga: Volume 1"), ["added", "updated"]),
], ids=["1-then-two", "two-then-1"])
def test_a_volume_in_words_takes_only_its_own_number(reader, db, sent, done, overwrite):
    _hold(db, "Saga: Volume One")
    assert _import_run(db, *sent, overwrite=overwrite) == done
    ids = {title: 101 + n for n, title in enumerate(sent)}
    assert _held() == [("Saga: Volume One", ids["Saga: Volume 1"]),
                       ("Saga: Volume Two", ids["Saga: Volume Two"])]


# A title that names a part, in words and in digits, over a stored volume.
PARTS = pytest.mark.parametrize("part", ["Saga: Part One", "Saga: The Graphic Edition, Part 1"],
                                ids=["words", "digits"])


def _volume(part, n):
    return {"title": part, "subtitle": f"Volume {n}"}


@overwrites
@PARTS
def test_a_shared_part_hides_no_stored_volume(reader, db, part, overwrite):
    _hold(db, part, "Volume 1")
    sent = {**_volume(part, 2), "hardcover_book_id": 902}
    assert [_import_run(db, sent, overwrite=overwrite) for _ in range(2)] == [["added"], ["updated"]]
    assert [(r["subtitle"], r["hardcover_book_id"]) for r in _rows()] == [
        ("Volume 1", None), ("Volume 2", 902)]


@overwrites
@PARTS
@pytest.mark.parametrize("order", [(1, 2), (2, 1)])
def test_a_bare_title_takes_one_stored_volume_of_a_part(reader, db, part, order, overwrite):
    _hold(db, "Saga")
    books = [_volume(part, n) for n in order]
    assert _import_run(db, *books, overwrite=overwrite) == ["updated", "added"]
    assert _held() == [("Saga", 101), (part, 102)]


@overwrites
@PARTS
@pytest.mark.parametrize("bare", ["Saga", "part"])
def test_no_volume_of_a_part_takes_a_title_without_one(reader, db, part, bare, overwrite):
    """Neither the bare title nor the part alone says which of the two it is."""
    for n in (1, 2):
        _hold(db, part, f"Volume {n}")
    db.commit()
    before = _rows()
    assert _import_run(db, part if bare == "part" else bare, overwrite=overwrite) == ["added"]
    assert _rows()[:2] == before


@overwrites
@PARTS
@pytest.mark.parametrize("bare", ["Saga", "part"])
def test_a_stored_volume_this_run_added_counts_for_the_next_book(reader, db, part, bare, overwrite):
    """Volume 1 is held; volume 2, another record of it and the bare title come in."""
    _hold(db, part, "Volume 1")
    db.commit()
    [before] = _rows()
    books = [_volume(part, 2), _volume(part, 2), part if bare == "part" else bare]
    assert _import_run(db, *books, overwrite=overwrite) == ["added"] * 3
    assert _rows()[0] == before


@PARTS
def test_a_part_alone_is_not_taken_by_another_volume(reader, db, part):
    """Volume 2 is held, so the part without a volume may be either."""
    _hold(db, part)
    _hold(db, part, "Volume 2")
    assert _import_run(db, _volume(part, 1), _volume(part, 2)) == ["added", "updated"]
    assert [r["hardcover_book_id"] for r in _rows()] == [None, 102, 101]


def test_the_series_place_of_another_volume_does_not_count(reader, db):
    """A pin: the title says which volume it is, whatever volume 2 has stored."""
    _hold(db, "Saga: Volume 2", "Book 2 of the Saga")
    _hold(db, "Saga: Volume 1")
    assert _import_run(db, {"title": "Saga: Volume 1", "subtitle": "Book 1 of the Saga"}) == ["updated"]
    assert _held() == [("Saga: Volume 2", None), ("Saga: Volume 1", 101)]


def test_a_volume_without_a_hardcover_id_still_finds_its_own_item(reader, db):
    """A pin: only the match that cannot be told is refused."""
    _hold(db, "Saga: Volume 1")
    sent = {"title": "Saga: Vol. 1", "hardcover_book_id": None, "publisher": "Image"}
    assert _import_run(db, sent) == ["updated"]
    assert len(_rows()) == 1


@overwrites
def test_a_bare_title_is_not_placed_among_two_volumes(reader, db, overwrite):
    for n in (1, 2):
        _hold(db, GRAPHIC.format(n))
    db.commit()
    before = _rows()
    assert _import_run(db, "Mistborn", overwrite=overwrite) == ["added"]
    assert _rows()[:2] == before


@overwrites
def test_the_same_volume_wins_over_the_bare_title(reader, db, overwrite):
    for title in ("Saga", "Saga: Volume 1", "Saga: Volume 2"):
        _hold(db, title)
    assert _import_run(db, "Saga: Vol. 2", overwrite=overwrite) == ["updated"]
    assert _held() == [("Saga", None), ("Saga: Volume 1", None), ("Saga: Volume 2", 101)]


def test_the_same_volume_wins_over_one_that_cannot_be_told(reader, db):
    _hold(db, "Saga")
    _hold(db, "Saga", "Volume 2")
    assert _import_run(db, {"title": "Saga", "subtitle": "Vol. 2"}) == ["updated"]
    assert _held() == [("Saga", None), ("Saga", 101)]


@overwrites
@pytest.mark.parametrize("bare", ["One Piece", "One Piece: A Novel"])
@pytest.mark.parametrize("linked", [None, 7], ids=["unlinked", "linked"])
def test_a_volume_with_more_words_wins_over_the_bare_title(reader, db, linked, bare, overwrite):
    """The words cannot tell either item, and the numbers can. When volume one is
    linked already, the book is added: the older bare title does not get it."""
    _hold(db, bare)
    _hold(db, "One Piece: Volume One: Romance Dawn", hardcover_book_id=linked)
    status = _import_title(db, "One Piece: Volume One", AUTHOR, overwrite)
    assert status == ("added" if linked else "updated")
    assert _held()[:2] == [(bare, None), ("One Piece: Volume One: Romance Dawn", linked or 12)]


def test_two_records_of_an_unnumbered_book_still_share_one_item(reader, db):
    """A pin: an id on the item stops only a match that cannot be told."""
    _hold(db, "Dune", hardcover_book_id=11)
    assert _import_title(db, "Dune: A Novel", AUTHOR) == "updated"
    assert _held() == [("Dune", 12)]


@pytest.mark.parametrize("held", [{"isbn": None, "hardcover_book_id": 12}, {"isbn": THIRTEEN}],
                         ids=["hardcover-id", "isbn"])
def test_the_id_and_the_isbn_match_whatever_the_volume(reader, db, held):
    """A pin: both are looked at before any title."""
    _insert_item(db, title="Saga: Volume 1", authors=AUTHOR, **held)
    assert _import_title(db, "Saga: Volume 2", AUTHOR, isbn=THIRTEEN) == "updated"
    assert len(_rows()) == 1


# --- two volumes that an earlier import put in one item ---------------------------

def _hc_read(read_id, start, end):
    return {"id": read_id, "started_at": start, "finished_at": end, "precision": None}


VOLUME_1 = {"title": "Saga: Volume 1", "hardcover_book_id": 9001, "hardcover_user_book_id": 51}
VOLUME_2 = {"title": "Saga: Volume 2", "hardcover_book_id": 9002, "hardcover_user_book_id": 52,
            "reading_status": "read", "reads": [_hc_read(700, "2026-01-02", "2026-01-05")]}
ORDERS = pytest.mark.parametrize("first,then,runs", [
    (VOLUME_1, VOLUME_2, [["updated", "added"], ["updated", "updated"]]),
    # Volume 2 is found by its id first, so its own item comes a run later.
    (VOLUME_2, VOLUME_1, [["updated", "updated"], ["added", "updated"]]),
], ids=["1-then-2", "2-then-1"])


def _reads(item_id, user_id=None):
    """(start, end, outcome, Hardcover id) of a reader's reads of an item, oldest first."""
    with get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT started_at, ended_at, outcome, hardcover_read_id FROM user_reads "
            "WHERE user_id = ? AND item_id = ? ORDER BY id",
            (user_id or household.current_user.get(), item_id))]


def _merged(db):
    """Volume 1's item as the old import left it: volume 2's ids, read and dates."""
    item = _hold(db, "Saga: Volume 1", description="Mine", hardcover_book_id=9002,
                 hardcover_user_book_id=52, rating=8, reading_status="read",
                 date_started="2026-01-02", date_finished="2026-01-05")
    db.execute("UPDATE user_reads SET hardcover_read_id = 700 WHERE item_id = ?", (item,))
    db.commit()
    return item


def _undated_rows():
    """`_rows` without `updated_at`, which every import writes."""
    return [{k: v for k, v in row.items() if k != "updated_at"} for row in _rows()]


def _state(item_id):
    with get_db() as db:
        return tuple(db.execute(
            "SELECT rating, reading_status, date_started, date_finished FROM user_item_state "
            "WHERE user_id = ? AND item_id = ?", (household.current_user.get(), item_id)).fetchone())


@ORDERS
def test_a_merged_volume_gets_its_own_item_and_its_read(reader, db, first, then, runs):
    old = _merged(db)
    state = _state(old)
    assert [_import_run(db, first, then) for _ in range(2)] == runs
    one, two = _rows()
    assert (one["id"], one["title"], one["hardcover_book_id"]) == (old, "Saga: Volume 1", 9001)
    assert (two["title"], two["hardcover_book_id"]) == ("Saga: Volume 2", 9002)
    assert one["description"] == "Mine"
    assert _state(old) == state == (8, "read", "2026-01-02", "2026-01-05")
    # The old item keeps the read and its dates, and only volume 2's has the link.
    assert _reads(old) == [("2026-01-02", "2026-01-05", "finished", None)]
    assert _reads(two["id"]) == [("2026-01-02", "2026-01-05", "finished", 700)]
    assert _state(two["id"])[1:] == ("read", "2026-01-02", "2026-01-05")
    # Nothing more changes, in either order.
    done = _undated_rows(), _reads(old), _reads(two["id"])
    assert _import_run(db, then, first) == ["updated", "updated"]
    assert (_undated_rows(), _reads(old), _reads(two["id"])) == done


@ORDERS
def test_merged_volumes_in_words_get_their_own_items(reader, db, first, then, runs):
    """The digits test above covers the reads and their dates."""
    _hold(db, "Saga: Volume One", hardcover_book_id=9002)
    in_words = {9001: "Saga: Volume One", 9002: "Saga: Volume Two"}
    books = [{**book, "title": in_words[book["hardcover_book_id"]]} for book in (first, then)]
    assert [_import_run(db, *books) for _ in range(2)] == runs
    assert _held() == [("Saga: Volume One", 9001), ("Saga: Volume Two", 9002)]


def test_a_push_of_the_old_item_leaves_the_other_volumes_read_alone(reader, db, monkeypatch):
    old = _merged(db)
    user_settings.put(db, reader["id"], "hardcover_token", "tok")
    assert _import_run(db, VOLUME_1, VOLUME_2) == ["updated", "added"]
    fake = _Fake(monkeypatch)
    _push(reader["id"], old)
    assert "update_user_book(id: 51" in fake.sent("update_user_book")[0][1]
    assert not fake.sent("update_user_book_read")


def _assert_only_volume_2_holds_the_read(old, new):
    assert _reads(old) == [("2026-01-02", "2026-01-05", "finished", None)]
    assert [r[3] for r in _reads(new)] == [700]
    assert _state(new)[1:] == ("read", "2026-01-02", "2026-01-05")


def test_a_second_member_repairs_their_own_read(reader, db, monkeypatch):
    """The first member's import made volume 2's item, so this one only updates it."""
    old = _merged(db)
    other = _create_user("other", "password123", "Other", "editor")["id"]
    user_settings.put(db, reader["id"], "hardcover_token", "tok")
    with household.user_scope(other):
        assert _import_run(db, VOLUME_1, {**VOLUME_2, "reads": None}) == ["updated", "added"]
    assert _import_run(db, VOLUME_1, VOLUME_2) == ["updated", "updated"]
    _assert_only_volume_2_holds_the_read(old, _rows()[1]["id"])
    # A new finish date for volume 1 does not go to volume 2's read.
    with get_db() as conn:
        item_write.update_item_fields(conn, old, {"date_finished": "2026-02-09"})
    fake = _Fake(monkeypatch)
    _push(reader["id"], old)
    assert "update_user_book(id: 51" in fake.sent("update_user_book")[0][1]
    assert not fake.sent("update_user_book_read")


def test_reads_that_come_a_run_later_move_too(reader, db):
    old = _merged(db)
    assert _import_run(db, VOLUME_1, {**VOLUME_2, "reads": None}) == ["updated", "added"]
    assert _import_run(db, VOLUME_1, VOLUME_2) == ["updated", "updated"]
    _assert_only_volume_2_holds_the_read(old, _rows()[1]["id"])


def test_a_read_leaves_the_bare_title_for_its_volume(reader, db):
    """The numbers cannot tell these two apart. The volume was found by its id."""
    old = _merged(db)
    db.execute("UPDATE items SET title = 'Mistborn', hardcover_book_id = 9001 WHERE id = ?", (old,))
    new = _hold(db, GRAPHIC.format(2), hardcover_book_id=9002)
    assert _import_run(db, {**VOLUME_2, "title": GRAPHIC.format(2)}) == ["updated"]
    _assert_only_volume_2_holds_the_read(old, new)


def test_another_readers_link_stays_on_the_old_item(reader, db):
    old = _merged(db)
    other = _create_user("other", "password123", "Other", "editor")["id"]
    db.execute("INSERT INTO user_reads (user_id, item_id, ended_at, outcome, hardcover_read_id) "
               "VALUES (?, ?, '2026-01-05', 'finished', 700)", (other, old))
    assert _import_run(db, VOLUME_1, VOLUME_2) == ["updated", "added"]
    assert _reads(old, other) == [(None, "2026-01-05", "finished", 700)]
    assert _reads(old)[0][3] is None


def test_a_link_in_another_household_stays_there(reader, db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    away = _hold(db, "Saga: Volume 2", household_id=2)
    db.execute("INSERT INTO user_reads (user_id, item_id, ended_at, outcome, hardcover_read_id) "
               "VALUES (?, ?, '2026-01-05', 'finished', 700)", (reader["id"], away))
    assert _import_run(db, VOLUME_2) == ["added"]
    assert _reads(away) == [(None, "2026-01-05", "finished", 700)]


def test_only_the_added_books_reads_are_released(reader, db):
    """A read of volume 1's own stays linked, and so does one on another book."""
    old = _merged(db)
    dune = _hold(db, "Dune")
    for item, read_id in ((old, 600), (dune, 800)):
        db.execute("INSERT INTO user_reads (user_id, item_id, ended_at, outcome, "
                   "hardcover_read_id) VALUES (?, ?, '2025-01-05', 'finished', ?)",
                   (reader["id"], item, read_id))
    assert _import_run(db, VOLUME_1, VOLUME_2) == ["updated", "added"]
    assert [r[3] for r in _reads(old)] == [None, 600]
    assert [r[3] for r in _reads(dune)] == [800]


def test_two_records_of_one_book_do_not_add_a_read_each_time(reader, db):
    """A pin: they swap ids at each import, and an update must release no link."""
    _hold(db, "Dune")
    books = [{"title": title, "hardcover_book_id": n, "reading_status": "dnf",
              "reads": [_hc_read(700 + n, "2026-01-02", None)]}
             for n, title in enumerate(("Dune", "Dune: A Novel"), start=1)]
    for _ in range(3):
        assert _import_run(db, *books) == ["updated", "updated"]
    [row] = _rows()
    assert sorted(r[3] for r in _reads(row["id"])) == [701, 702]


# --- two books under one series name ----------------------------------------------

RINGS = "The Lord of the Rings"
# Each book keeps its Hardcover id, whatever the order it is sent in.
FELLOWSHIP, TOWERS, RETURN = (
    {"title": f"{RINGS}: {name}", "hardcover_book_id": hc_id} for name, hc_id in (
        ("The Fellowship of the Ring", 101), ("The Two Towers", 102), ("The Return of the King", 103)))
RINGS_ORDERS = pytest.mark.parametrize("books", [
    (FELLOWSHIP, TOWERS, RETURN), (TOWERS, FELLOWSHIP, RETURN), (RETURN, TOWERS, FELLOWSHIP),
    (FELLOWSHIP, RETURN, TOWERS), (TOWERS, RETURN, FELLOWSHIP), (RETURN, FELLOWSHIP, TOWERS),
], ids=["123", "213", "321", "132", "231", "312"])
EACH_ITS_OWN = {(book["title"], book["hardcover_book_id"]) for book in (FELLOWSHIP, TOWERS, RETURN)}


@overwrites
@pytest.mark.parametrize("linked", [False, True], ids=["unlinked", "linked"])
@pytest.mark.parametrize("ours,theirs,one_book,shares_linked", book_pairs())
def test_a_subtitle_tells_two_books_apart(
        reader, db, ours, theirs, one_book, shares_linked, linked, overwrite):
    """Every row that is one book was one before: those are pins."""
    _hold(db, *ours, hardcover_book_id=7 if linked else None)
    db.commit()
    [before] = _rows()
    status = _import_title(db, theirs[0], AUTHOR, overwrite, subtitle=theirs[1], publisher="Other")
    if shares_linked if linked else one_book:
        assert status == "updated"
        [row] = _rows()
        assert row["hardcover_book_id"] == 12
    else:
        assert status == "added"
        first, second = _rows()
        assert first == before
        assert (second["title"], second["subtitle"], second["hardcover_book_id"]) == (*theirs, 12)


@overwrites
@pytest.mark.parametrize("ours,theirs,one_book", attached_pairs())
def test_a_name_written_against_its_edition_or_number_counts(
        reader, db, ours, theirs, one_book, overwrite):
    _hold(db, ours)
    assert _import_title(db, theirs, AUTHOR, overwrite) == ("updated" if one_book else "added")
    assert _held() == ([(ours, 12)] if one_book else [(ours, None), (theirs, 12)])


@overwrites
@pytest.mark.parametrize("ours,theirs,one_book", repeated_pairs())
def test_a_stored_subtitle_that_repeats_the_title_says_nothing(
        reader, db, ours, theirs, one_book, overwrite):
    _hold(db, *ours)
    assert _import_title(db, theirs[0], AUTHOR, overwrite, subtitle=theirs[1]) == (
        "updated" if one_book else "added")
    assert len(_rows()) == (1 if one_book else 2)


def test_a_chinese_or_japanese_colon_starts_the_subtitle():
    from app.routers.hardcover import _normalize_title

    for title, spaced in COLONS:
        assert _normalize_title(title) == title_match.title_key(spaced.split(":")[0]), title
    for title in NO_SUBTITLE:
        assert _normalize_title(title) == title_match.title_key(title), title
    # Only the format links read a full-width colon after a Latin letter: a pin.
    assert _normalize_title("Saga： Volume 1") == "saga volume 1"


@overwrites
@RINGS_ORDERS
@pytest.mark.parametrize("held", [None, 102], ids=["unlinked", "linked"])
def test_a_held_book_takes_only_its_own_record(reader, db, held, books, overwrite):
    _hold(db, TOWERS["title"], hardcover_book_id=held)
    assert _import_run(db, *books, overwrite=overwrite) == [
        "updated" if book is TOWERS else "added" for book in books]
    assert _held()[0] == (TOWERS["title"], 102)
    assert set(_held()) == EACH_ITS_OWN and len(_held()) == 3
    done = _undated_rows()
    assert _import_run(db, *books, overwrite=overwrite) == ["updated"] * 3
    assert _undated_rows() == done


@overwrites
@RINGS_ORDERS
def test_the_series_name_alone_takes_one_book_at_most(reader, db, books, overwrite):
    _hold(db, RINGS)
    assert _import_run(db, *books, overwrite=overwrite) == ["updated", "added", "added"]
    first, *others = books
    assert _held() == [(RINGS, first["hardcover_book_id"]),
                       *((book["title"], book["hardcover_book_id"]) for book in others)]
    done = _undated_rows()
    assert _import_run(db, *books, overwrite=overwrite) == ["updated"] * 3
    assert _undated_rows() == done


@overwrites
@RINGS_ORDERS
def test_the_linked_series_name_takes_none(reader, db, books, overwrite):
    _hold(db, RINGS, hardcover_book_id=7)
    assert _import_run(db, *books, overwrite=overwrite) == ["added"] * 3
    assert _held()[0] == (RINGS, 7)
    assert set(_held()[1:]) == EACH_ITS_OWN and len(_held()) == 4
    assert _import_run(db, *books, overwrite=overwrite) == ["updated"] * 3
    assert len(_held()) == 4


@RINGS_ORDERS
def test_an_empty_library_gets_each_book_once(reader, db, books):
    """A pin."""
    assert [_import_run(db, *books) for _ in range(2)] == [["added"] * 3, ["updated"] * 3]
    assert set(_held()) == EACH_ITS_OWN and len(_held()) == 3


@overwrites
def test_the_series_name_is_not_placed_among_two_books(reader, db, overwrite):
    _hold(db, TOWERS["title"])
    _hold(db, FELLOWSHIP["title"])
    assert _import_title(db, RINGS, AUTHOR, overwrite) == "added"
    assert _held() == [(TOWERS["title"], None), (FELLOWSHIP["title"], None), (RINGS, 12)]


@overwrites
def test_a_book_this_run_added_counts_for_the_series_name(reader, db, overwrite):
    """The index is older than *Fellowship*, and the bare name would take *Towers*."""
    _hold(db, TOWERS["title"])
    bare = {"title": RINGS, "hardcover_book_id": 9}
    assert _import_run(db, FELLOWSHIP, bare, overwrite=overwrite) == ["added", "added"]
    assert _held() == [(TOWERS["title"], None), (FELLOWSHIP["title"], 101), (RINGS, 9)]


@overwrites
@pytest.mark.parametrize("bare_first", [False, True])
def test_the_exact_title_wins_over_the_series_name(reader, db, bare_first, overwrite):
    """A pin when nothing else is held."""
    for title in sorted((RINGS, TOWERS["title"]), reverse=not bare_first):
        _hold(db, title)
    assert _import_run(db, TOWERS, overwrite=overwrite) == ["updated"]
    assert dict(_held()) == {RINGS: None, TOWERS["title"]: 102}


@overwrites
def test_a_longer_subtitle_finds_its_book_and_not_the_series_name(reader, db, overwrite):
    _hold(db, RINGS)
    _hold(db, TOWERS["title"])
    being = {**TOWERS, "subtitle": "Being the Second Part of The Lord of the Rings"}
    assert _import_run(db, FELLOWSHIP, being, overwrite=overwrite) == ["added", "updated"]
    assert _held() == [(RINGS, None), (TOWERS["title"], 102), (FELLOWSHIP["title"], 101)]


@overwrites
def test_a_book_without_a_hardcover_id_does_not_take_the_series_name(reader, db, overwrite):
    """It would leave no id behind, and the next book would join it there."""
    _hold(db, RINGS)
    first = {**FELLOWSHIP, "hardcover_book_id": None}
    assert _import_run(db, first, TOWERS, overwrite=overwrite) == ["added", "added"]
    assert _held() == [(RINGS, None), (FELLOWSHIP["title"], None), (TOWERS["title"], 102)]


@RINGS_ORDERS
@pytest.mark.parametrize("own,other", [(FELLOWSHIP, TOWERS), (TOWERS, FELLOWSHIP)],
                         ids=["fellowship", "towers"])
def test_an_item_that_swallowed_books_gets_them_back_as_items(reader, db, own, other, books):
    """The old import left the other book's id, and its read, on the item. The book
    whose id it is comes a run later when it is sent before the item's own."""
    book_ids = {"hardcover_book_id": other["hardcover_book_id"], "hardcover_user_book_id": 52}
    old = _hold(db, own["title"], description="Mine", rating=8, reading_status="read",
                date_started="2026-01-02", date_finished="2026-01-05", **book_ids)
    db.execute("UPDATE user_reads SET hardcover_read_id = 700 WHERE item_id = ?", (old,))
    db.commit()
    state = _state(old)
    sent = [{**book, "hardcover_user_book_id": 52, "reading_status": "read",
             "reads": [_hc_read(700, "2026-01-02", "2026-01-05")]} if book is other else book
            for book in books]
    first, second = (_import_run(db, *sent) for _ in range(2))
    late = books.index(other) < books.index(own)
    assert first == ["updated" if book is own or (late and book is other) else "added" for book in books]
    assert second == ["added" if late and book is other else "updated" for book in books]
    rows = {row["title"]: row for row in _rows()}
    assert len(_rows()) == 3
    assert {(t, r["hardcover_book_id"]) for t, r in rows.items()} == EACH_ITS_OWN
    kept, found = rows[own["title"]], rows[other["title"]]
    assert (kept["id"], kept["description"]) == (old, "Mine")
    assert _state(old) == state == (8, "read", "2026-01-02", "2026-01-05")
    assert _reads(old) == [("2026-01-02", "2026-01-05", "finished", None)]
    assert _reads(found["id"]) == [("2026-01-02", "2026-01-05", "finished", 700)]
    done = _undated_rows(), _reads(old), _reads(found["id"])
    assert _import_run(db, *sent) == ["updated"] * 3
    assert (_undated_rows(), _reads(old), _reads(found["id"])) == done


# --- whose book it is, and what changed since the run began ------------------------

A, B, ANDREW = "A. Martin", "B. Martin", "Andrew Martin"


def _dune(db, authors, linked=None, title="Dune"):
    return _insert_item(db, title=title, isbn=None, authors=authors, hardcover_book_id=linked)


@overwrites
@pytest.mark.parametrize("held,theirs,chosen", [
    ([(A, 11), (B, None)], B, 1),
    ([(A, 11)], B, None),
    ([(A, 11)], ANDREW, 0),
    ([(A, 11), (A, None)], A, 1),
    ([(A, None), (B, None)], B, 1),
    ([(A, None)], B, 0),
    ([(f"{A}, {B}", 11)], B, None),
    ([(f"{A}, {B}", None)], B, 0),
    ([(A, 11), (ANDREW, 13), (B, None)], "Bea Martin", 2),
], ids=["linked-and-free", "linked-only", "same-person", "free-before-linked", "both-free",
        "free-only", "co-author-linked", "co-author-free", "three"])
def test_the_given_name_decides_between_items_of_one_title(
        reader, db, held, theirs, chosen, overwrite):
    """`chosen` is the place of the held item that is updated, None for a new one."""
    ids = [_dune(db, *item) for item in held]
    db.commit()
    before = _rows()

    status = _import_title(db, "Dune", theirs, overwrite, publisher="Ace")

    after = _rows()
    assert status == ("added" if chosen is None else "updated")
    assert len(after) == len(held) + (chosen is None)
    written = after[-1] if chosen is None else after[chosen]
    assert (written["hardcover_book_id"], written["publisher"]) == (12, "Ace")
    for item_id, old, new in zip(ids, before, after):
        if new is not written:
            assert new == old, item_id


@overwrites
def test_a_longer_title_still_updates_the_linked_item_of_its_author(reader, db, overwrite):
    _dune(db, A, 11)
    assert _import_title(db, "Dune: A Novel", A, overwrite) == "updated"
    assert _held() in ([("Dune", 12)], [("Dune: A Novel", 12)])


def _import_after(db, change, overwrite=False, **book):
    """Import "Dune" by A. Martin. `change(db)` is saved after the run read the
    titles and before it comes to the book."""
    from app.routers import hardcover as hc_router

    db.commit()
    bound = hardcover_bound(household.current_user.get())
    index = hc_router._build_title_index()
    with get_db() as other:
        change(other)
    before = _rows()
    status, cover_job = hc_router._import_single_book_metadata(
        {"title": "Dune", "authors": A, "hardcover_book_id": 12, "publisher": "Ace", **book},
        overwrite, index, **bound)
    return status, before, _rows(), cover_job


@overwrites
@pytest.mark.parametrize("sql", [
    "UPDATE items SET title = 'Emma'",
    "UPDATE items SET authors = 'J. Austen'",
    "UPDATE items SET authors = 'B. Martin', hardcover_book_id = 11",
    "UPDATE items SET deleted_at = datetime('now')",
    "DELETE FROM items",
], ids=["renamed", "other-author", "linked-to-another", "trashed", "deleted"])
def test_an_item_that_changed_during_the_run_is_not_the_book(reader, db, sql, overwrite):
    _dune(db, A)
    status, before, after, _ = _import_after(db, lambda other: other.execute(sql), overwrite)
    assert status == "added"
    assert after[:-1] == before
    assert (after[-1]["title"], after[-1]["hardcover_book_id"]) == ("Dune", 12)


@overwrites
def test_an_item_linked_during_the_run_comes_after_a_free_one(reader, db, overwrite):
    first = _dune(db, A)
    _dune(db, A)
    status, before, after, _ = _import_after(
        db, lambda other: other.execute("UPDATE items SET hardcover_book_id = 11 WHERE id = ?",
                                        (first,)), overwrite)
    assert status == "updated"
    assert after[0] == before[0] and after[1]["hardcover_book_id"] == 12


@overwrites
@pytest.mark.parametrize("held", [0, 1], ids=["empty-library", "with-another-book"])
def test_an_item_added_during_the_run_is_found(reader, db, held, overwrite):
    if held:
        _dune(db, A, title="Emma")
    status, _, after, _ = _import_after(db, lambda other: _dune(other, A), overwrite)
    assert status == "updated"
    assert [r["hardcover_book_id"] for r in after] == [None] * held + [12]


def test_an_item_linked_and_added_during_the_run_stays_its_own_book(reader, db):
    status, before, after, _ = _import_after(db, lambda other: _dune(other, A, 11))
    assert status == "added" and after[:-1] == before


def test_a_cover_saved_during_the_run_needs_no_cover_job(reader, db):
    _dune(db, A)
    status, _, _, cover_job = _import_after(
        db, lambda other: other.execute("UPDATE items SET cover_path = 'covers/1.jpg'"))
    assert (status, cover_job) == ("updated", None)


@overwrites
@pytest.mark.parametrize("first_id", [11, None], ids=["linked", "no-usable-id"])
@pytest.mark.parametrize("held", [0, 1], ids=["empty-library", "with-another-book"])
def test_a_book_the_run_added_does_not_take_the_next_record_of_its_title(
        reader, db, held, first_id, overwrite):
    """Hardcover can send a book with an id Shelf cannot use. It is no item a
    person added during the run."""
    if held:
        _dune(db, A, title="Emma")
    books = [{"title": "Dune", "authors": A, "isbn": THIRTEEN, "hardcover_book_id": first_id},
             {"title": "Dune", "authors": A, "isbn": "9780306406157", "hardcover_book_id": 12}]
    assert _import_run(db, *books, overwrite=overwrite) == ["added", "added"]
    assert [(r["isbn"], r["hardcover_book_id"]) for r in _rows()[held:]] == [
        (THIRTEEN, first_id), ("9780306406157", 12)]


def test_an_item_added_early_in_the_run_is_found_for_a_later_book(reader, db):
    """The books in between take in the new items; none may be dropped."""
    from app.routers import hardcover as hc_router

    db.commit()
    bound = hardcover_bound(household.current_user.get())
    index = hc_router._build_title_index()

    def run(title, book_id):
        return hc_router._import_single_book_metadata(
            {"title": title, "authors": A, "hardcover_book_id": book_id}, False, index, **bound)[0]

    with get_db() as other:
        _dune(other, A)
    assert [run("Emma", 1), run("Persuasion", 2), run("Dune", 12)] == ["added", "added", "updated"]
    assert _held() == [("Dune", 12), ("Emma", 1), ("Persuasion", 2)]


@overwrites
@pytest.mark.parametrize("first_id", [11, None], ids=["linked", "no-usable-id"])
def test_an_added_volume_counts_and_is_no_match_itself(reader, db, first_id, overwrite):
    """Volume 1 is held. The run adds volume 2, then meets a second record of it
    and the bare title: each gets its own item."""
    _hold(db, "Saga: Volume 1")
    db.commit()
    [before] = _rows()
    volume = {"title": "Saga: Volume 2", "hardcover_book_id": first_id}
    assert _import_run(db, volume, {"title": "Saga: Volume 2"}, "Saga",
                       overwrite=overwrite) == ["added"] * 3
    assert _rows()[0] == before
    assert _held()[1:] == [("Saga: Volume 2", first_id), ("Saga: Volume 2", 102), ("Saga", 103)]


@pytest.mark.parametrize("other,status", [("B. Kumar", "updated"), ("Anil Kumar", "added")])
def test_only_the_authors_own_added_volume_counts(reader, db, other, status):
    _hold(db, "Mistborn: The Graphic Edition, Volume 1")
    assert _import_run(db, {"title": "Mistborn: The Graphic Edition, Volume 2", "authors": other},
                       "Mistborn") == ["added", status]


# --- which media types answer for a book -------------------------------------------

BOOK_FAMILY = {"book", "audiobook", "ebook", "comic", "manga"}
media_types = pytest.mark.parametrize("media", config.MEDIA_TYPES)
#: How an item can look like the book: by its number, or by title and author.
LIKE_THE_BOOK = pytest.mark.parametrize("by", ["isbn", "title"])


def _look_alike(db, by, media, **fields):
    """An item and the Hardcover book that only `by` ties to it."""
    held = {"isbn": {"title": "Mine", "authors": "S. Omeone", "isbn": THIRTEEN},
            "title": {"title": "Dune", "authors": A, "isbn": None}}[by]
    return _insert_item(db, media_type=media, **{**held, **fields})


def _import_dune(db, by, overwrite=False):
    return _import_title(db, "Dune", A, overwrite, **({"isbn": THIRTEEN} if by == "isbn" else {}))


@LIKE_THE_BOOK
@overwrites
@media_types
def test_only_the_book_family_answers_in_the_import(reader, db, media, overwrite, by):
    _look_alike(db, by, media)
    db.commit()
    before = _rows()

    status = _import_dune(db, by, overwrite)

    if media in BOOK_FAMILY:
        assert status == "updated"
        assert [r["hardcover_book_id"] for r in _rows()] == [12]
    else:
        assert status == "added"
        [old, new] = _rows()
        assert [old] == before
        assert (new["title"], new["media_type"], new["hardcover_book_id"]) == ("Dune", "book", 12)


@LIKE_THE_BOOK
def test_an_ebook_answers_before_an_older_film(reader, db, by):
    _look_alike(db, by, "dvd")
    _look_alike(db, by, "ebook")
    assert _import_dune(db, by) == "updated"
    assert [(r["media_type"], r["hardcover_book_id"]) for r in _rows()] == [("dvd", None), ("ebook", 12)]


@pytest.mark.parametrize("held,chosen", [
    ([("ebook", THIRTEEN), ("book", TEN)], 1),
    ([("book", TEN), ("ebook", THIRTEEN)], 0),
    ([("ebook", TEN), ("audiobook", THIRTEEN)], 1),
    ([("ebook", THIRTEEN), ("audiobook", THIRTEEN)], 0),
])
def test_a_book_answers_first_then_the_isbn_13_then_the_oldest(reader, db, held, chosen):
    for media, isbn in held:
        _look_alike(db, "isbn", media, isbn=isbn)
    assert _import_dune(db, "isbn") == "updated"
    assert [r["hardcover_book_id"] for r in _rows()] == [12 if n == chosen else None for n in (0, 1)]


@overwrites
def test_a_film_that_is_linked_still_answers(reader, db, overwrite):
    """The link was set by a person or an earlier import, not guessed."""
    _insert_item(db, title="Mine", isbn=None, media_type="dvd", hardcover_book_id=12)
    assert _import_dune(db, "isbn", overwrite) == "updated"
    assert len(_rows()) == 1


@LIKE_THE_BOOK
def test_a_book_turned_into_a_film_during_the_run_no_longer_answers(reader, db, by):
    _look_alike(db, by, "book", upc="0012345678905")
    status, before, after, _job = _import_after(
        db, lambda other: other.execute("UPDATE items SET media_type = 'dvd'"),
        **({"isbn": THIRTEEN} if by == "isbn" else {}))
    assert status == "added" and after[:-1] == before


def test_a_film_does_not_hide_that_the_book_is_in_trash(reader, db):
    _look_alike(db, "isbn", "dvd")
    item_write.trash_item(db, _look_alike(db, "isbn", "book"))
    db.commit()
    before = _rows()
    assert _import_dune(db, "isbn") == "in_trash"
    assert _rows() == before
