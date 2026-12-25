"""One odd field from Hardcover costs that field: not the book, not the other
books beside it, and not the daily release check.

`_wire` answers at the HTTP layer, so `_graphql_outcome` runs too.
"""

import json
from datetime import date

import httpx
import pytest

import app.config
from app.services import hardcover as hc
from tests.conftest import _insert_item

ISBN = "9780306406157"
TODAY = date(2026, 10, 22)
BIG = 10**30


@pytest.fixture(autouse=True)
def unpaced(monkeypatch):
    monkeypatch.setitem(app.config.HOST_RATE_LIMITS, "api.hardcover.app", 0.0)


def _wire(*bodies):
    """A client that answers `{"data": body}` for each call, the last one for
    every call after it. The queries it saw are in `.sent`."""
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        body = bodies[min(len(sent), len(bodies)) - 1]
        return httpx.Response(200, content=json.dumps({"data": body}))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client.sent = sent
    return client


BOOK = {
    "id": 3, "title": "Dune", "subtitle": "A Novel", "description": "Sand.",
    "cached_image": {"url": "https://assets.test/book.jpg"}, "release_year": 1965,
    "contributions": [{"author": {"name": "Frank Herbert"}}],
    "book_series": [{"series": {"name": "Dune Saga"}, "position": 1}],
}
EDITION = {
    "id": 17, "isbn_13": ISBN, "isbn_10": "0306406152", "pages": 604,
    "release_date": "1984-01-01", "publisher": {"name": "Ace"},
    "image": {"url": "https://assets.test/edition.jpg"},
}
STORED = {
    "title": "Dune", "subtitle": "A Novel", "authors": "Frank Herbert", "publisher": "Ace",
    "publish_year": 1965, "page_count": 604, "description": "Sand.",
    "cover_url": "https://assets.test/edition.jpg", "series_name": "Dune Saga",
    "series_position": 1, "isbn10": "0306406152", "hardcover_book_id": 3,
    "hardcover_edition_id": 17,
}

AUTHORS = [
    (odd, None) for odd in (None, 5, "Frank Herbert", [], [None], {"author": {"name": "F"}},
                            [{}], [{"author": None}], [{"author": "F"}], [{"author": {"name": 5}}])
] + [([None, {"author": None}, {"author": {"name": "Frank Herbert"}}], "Frank Herbert")]

SERIES = [
    (odd, (None, None)) for odd in (None, 5, "Dune Saga", [], [None], {"position": 1})
] + [
    ([{"series": None, "position": 2}], (None, 2)),
    ([{"series": {"name": []}, "position": 2}], (None, 2)),
    ([{"series": {"name": "Dune Saga"}, "position": "2"}], ("Dune Saga", None)),
    ([{"series": {"name": "Dune Saga"}, "position": BIG}], ("Dune Saga", None)),
    ([None, {"series": {"name": "Dune Saga"}, "position": 1.5}], ("Dune Saga", 1.5)),
]

# (where the field is, its name, odd values, what is stored instead)
FIELDS = [
    ("book", "subtitle", [None, 5, [], {}], {"subtitle": None}),
    ("book", "description", [None, 5, [], {}], {"description": None}),
    ("book", "id", [None, "3", [], BIG], {"hardcover_book_id": None}),
    ("edition", "pages", [None, "604", [], BIG], {"page_count": None}),
    ("edition", "publisher", [None, 5, "Ace", [], {}, {"name": []}], {"publisher": None}),
    ("edition", "image", [None, 5, "x", [], {}, {"url": []}],
     {"cover_url": "https://assets.test/book.jpg"}),
]


def _entry(book=None, edition=None, **extra):
    return {"id": 11, "book_id": 3, "status_id": 3, "rating": 4.0, "edition_id": 17,
            "user_book_reads": [], "book": {**BOOK, **(book or {}), "editions": [
                {**EDITION, **(edition or {})}]}, **extra}


async def _lookup(book=None, edition=None):
    data = {"editions": [{**EDITION, "book": {**BOOK, **(book or {})}, **(edition or {})}]}
    async with _wire(data) as c:
        result = await hc.lookup_by_isbn(ISBN, c, token="t")
    assert result.outcome == "found", (book, edition)
    return result.payload


async def _library(book=None, edition=None):
    async with _wire({"user_books": [_entry(book, edition)]}) as c:
        [got] = await hc.get_user_books("t", 1, client=c)
    return {k: got[k] for k in STORED}


both = pytest.mark.parametrize("read", [_lookup, _library])


@both
async def test_a_whole_answer_is_read_as_before(read):
    assert await read() == STORED


@both
@pytest.mark.parametrize("odd, authors", AUTHORS)
async def test_odd_authors_keep_the_book(read, odd, authors):
    assert await read({"contributions": odd}) == {**STORED, "authors": authors}


@both
@pytest.mark.parametrize("odd, series", SERIES)
async def test_an_odd_series_keeps_the_book(read, odd, series):
    assert await read({"book_series": odd}) == {
        **STORED, "series_name": series[0], "series_position": series[1]}


@both
@pytest.mark.parametrize("where, field, odd, instead", FIELDS)
async def test_an_odd_field_costs_only_itself(read, where, field, odd, instead):
    for value in odd:
        assert await read(**{where: {field: value}}) == {**STORED, **instead}, value


@both
@pytest.mark.parametrize("image, cover", [
    ({"url": "https://a.test/x"}, "https://a.test/x"), ("https://a.test/x", "https://a.test/x"),
    (None, None), (5, None), ([], None), ({}, None), ({"url": 5}, None),
])
async def test_the_book_cover_is_an_object_or_an_address(read, image, cover):
    got = await read({"cached_image": image}, {"image": None})
    assert got == {**STORED, "cover_url": cover}


@pytest.mark.parametrize("year", [None, "1965", [], BIG])
async def test_an_odd_release_year_falls_back_to_the_editions_date(year):
    assert (await _lookup({"release_year": year}))["publish_year"] == 1984
    assert (await _lookup({"release_year": year}, {"release_date": []})) == {
        **STORED, "publish_year": None}


@pytest.mark.parametrize("editions", [
    None, 5, {}, [], [None], [{"id": None, "book": BOOK}], [{"book": BOOK}]])
async def test_no_usable_edition_still_asks_for_the_isbn10(editions):
    """An edition without an id is no edition, so the retry runs (codex-R8)."""
    good = {"editions": [{**EDITION, "book": BOOK}]}
    async with _wire({"editions": editions}, good) as c:
        result = await hc.lookup_by_isbn(ISBN, c, token="t")
    assert result.payload == STORED
    assert [s["variables"]["isbn"] for s in c.sent] == [ISBN, "0306406152"]
    async with _wire({"editions": editions}) as c:
        assert (await hc.lookup_by_isbn(ISBN, c, token="t")).outcome == "no_match"
    assert len(c.sent) == 2


@pytest.mark.parametrize("book", [None, 5, [], {}, {**BOOK, "title": None}, {**BOOK, "title": 5}])
async def test_an_edition_without_a_titled_book_is_no_match(book):
    async with _wire({"editions": [{**EDITION, "book": book}]}) as c:
        assert (await hc.lookup_by_isbn(ISBN, c, token="t")).outcome == "no_match"


@pytest.mark.parametrize("data", [[{}], [], "x", 5, True])
async def test_data_that_is_not_an_object_is_no_match_on_every_leg(data):
    """codex-R6: checked once, in `_graphql_outcome`."""
    async with _wire(data) as c:
        assert (await hc._graphql_outcome("q", token="t", client=c)).outcome == "no_match"
        assert (await hc.lookup_by_isbn(ISBN, c, token="t")).outcome == "no_match"
        assert await hc.get_user_books("t", 1, client=c) is None
        assert await hc.get_series_books("Dune", "t", c) is None
        assert (await hc.get_series_upcoming("Dune", "t", c, today=TODAY)).outcome == "no_match"


async def test_null_data_is_still_a_found_answer():
    async with _wire(None) as c:
        result = await hc._graphql_outcome("q", token="t", client=c)
    assert (result.outcome, result.payload) == ("found", None)


async def test_a_bad_second_leg_keeps_the_answer_of_the_first():
    async with _wire([{}], {"editions": [{**EDITION, "book": BOOK}]}) as c:
        assert (await hc.lookup_by_isbn(ISBN, c, token="t")).payload == STORED


# --- the library ------------------------------------------------------------


async def test_odd_entries_do_not_hide_the_rest_of_the_library():
    other = _entry({"title": "Dune Messiah", "id": 4})
    no_id = _entry({"title": "Loose", "id": 5}, {"id": None})
    async with _wire({"user_books": [None, 5, {"book": None}, {"book": {"title": 5}},
                                     no_id, other]}) as c:
        books = await hc.get_user_books("t", 1, client=c)
    assert [(b["title"], b["isbn"]) for b in books] == [("Loose", None), ("Dune Messiah", ISBN)]


@pytest.mark.parametrize("status", [None, "3", [], {}, True])
async def test_an_odd_status_is_no_status(status):
    async with _wire({"user_books": [_entry(status_id=status, id=[], edition_id=[])]}) as c:
        [book] = await hc.get_user_books("t", 1, client=c)
    assert (book["title"], book["isbn"], book["isbn10"]) == ("Dune", ISBN, "0306406152")
    assert (book["reading_status"], book["hardcover_user_book_id"]) == (None, None)


@pytest.mark.parametrize("editions", [None, 5, {}, [], [None], [{"isbn_13": ISBN}]])
async def test_a_library_book_without_a_usable_edition(editions):
    entry = _entry()
    entry["book"]["editions"] = editions
    async with _wire({"user_books": [entry]}) as c:
        [book] = await hc.get_user_books("t", 1, client=c)
    assert (book["title"], book["isbn"], book["cover_url"]) == (
        "Dune", None, "https://assets.test/book.jpg")


async def test_a_bad_isbn10_still_comes_through_as_it_is():
    """The import logs it (0.155.1)."""
    entry = _entry(edition={"isbn_13": [], "isbn_10": "12345"})
    async with _wire({"user_books": [entry]}) as c:
        [book] = await hc.get_user_books("t", 1, client=c)
    assert (book["isbn"], book["isbn10"]) == (None, "12345")


async def test_odd_reads_are_dropped_beside_the_good_ones():
    """codex-R7. None and [] keep their own meanings (G87)."""
    good = {"id": 1, "started_at": "2024-01-01", "finished_at": "2024-02-01",
            "finished_at_precision": 1}
    assert hc._parse_reads([
        None, 5, {"id": BIG}, {"id": "2"}, {"id": True}, good,
        {"id": 3, "started_at": [], "finished_at": "2024-03-01", "finished_at_precision": []},
    ]) == [
        {"id": 1, "started_at": "2024-01-01", "finished_at": "2024-02-01", "precision": 1},
        {"id": 3, "started_at": None, "finished_at": "2024-03-01", "precision": None},
    ]
    assert hc._parse_reads([]) == []
    assert hc._parse_reads({}) is None


async def test_the_status_sync_survives_an_odd_read(admin_client, db, monkeypatch):
    """codex-R7: every linked book shares one transaction, so one odd read
    used to undo the status of the books before it."""
    from app import household

    first = _insert_item(db, title="Dune", isbn=None, hardcover_book_id=3)
    second = _insert_item(db, title="Dune Messiah", isbn=None, hardcover_book_id=4)
    db.commit()
    uid = db.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()[0]
    odd = [{"id": 1, "started_at": None, "finished_at": "2024-03-01", "finished_at_precision": []},
           {"id": BIG, "started_at": None, "finished_at": "2024-03-01"}]

    async def answer(query, variables=None, token=None, client=None):
        return hc.provider_result.found("hardcover", {"user_books": [
            _entry(), _entry({"id": 4, "title": "Dune Messiah"}, user_book_reads=odd)]})

    async def bound(token, user_id):
        return 1

    monkeypatch.setattr(hc, "_graphql_outcome", answer)
    monkeypatch.setattr(hc, "bind_account", bound)
    monkeypatch.setattr(hc, "ids_still_bound", lambda *a: True)
    with household.user_scope(uid):
        stats = await hc.sync_reading_statuses("t")
    assert stats == {"updated": 2, "unchanged": 0, "total": 2}
    statuses = db.execute(
        "SELECT item_id, reading_status FROM user_item_state WHERE user_id = ? ORDER BY item_id",
        (uid,)).fetchall()
    assert [tuple(r) for r in statuses] == [(first, "read"), (second, "read")]
    reads = db.execute("SELECT item_id, ended_at FROM user_reads WHERE hardcover_read_id = 1")
    assert [tuple(r) for r in reads] == [(second, "2024-03-01")]


# --- a series ---------------------------------------------------------------


def _row(bid, title, pos, **book):
    return {"position": pos, "book": {
        "id": bid, "title": title, "release_date": "2027-01-01", "release_year": 2027,
        "cached_image": None, "canonical_id": None, "compilation": False, "users_count": 10,
        "contributions": [{"author": {"name": "Frank Herbert"}}], **book}}


async def _books(rows):
    async with _wire(rows) as c:
        return await hc.get_series_books("Dune", "t", c)


async def _upcoming(rows):
    async with _wire(rows) as c:
        result = await hc.get_series_upcoming("Dune", "t", c, today=TODAY)
    return result.payload


series = pytest.mark.parametrize("read", [_books, _upcoming])


@series
@pytest.mark.parametrize("odd, authors", AUTHORS)
async def test_a_series_row_with_odd_authors_is_kept(read, odd, authors):
    rows = await read({"book_series": [_row(1, "Dune", 1, contributions=odd), _row(2, "Next", 2)]})
    assert [(r["title"], r["authors"]) for r in rows] == [
        ("Dune", authors), ("Next", "Frank Herbert")]


@series
async def test_odd_series_rows_are_skipped_and_odd_numbers_left_out(read):
    rows = await read({"book_series": [
        None, 5, {"book": None}, {"book": 5}, _row([], "No id", 9), _row(BIG, "Too big", 9),
        _row("7", "Text id", 9), _row(8, [], 9),
        _row(1, "Dune", 1),
        _row(2, "Odd position", "2", users_count="many", release_year=[], cached_image=5),
        _row(3, "List position", [], users_count=[]),
        _row(4, "Later", 4.5, cached_image="https://a.test/4"),
    ]})
    if read is _books:
        # A row nobody shelved is under the floor in the completeness check.
        assert [(r["title"], r["series_position"]) for r in rows] == [("Dune", 1), ("Later", 4.5)]
    else:
        assert [(r["title"], r["series_position"]) for r in rows] == [
            ("Dune", 1), ("Later", 4.5), ("Odd position", None), ("List position", None)]
        assert [r["cover_url"] for r in rows] == [None, "https://a.test/4", None, None]
        assert [r["release_year"] for r in rows] == [2027, 2027, None, 2027]


@series
@pytest.mark.parametrize("field, value, kept", [
    *[("canonical_id", v, True) for v in (None, "7", "", [], [7], {}, True, 1.5)],
    *[("compilation", v, True) for v in (None, False, "false", "true", "", [], [1], {"a": 1}, 0, 1)],
    ("canonical_id", 7, False), ("compilation", True, False),
])
async def test_only_a_real_id_or_true_drops_a_translation_or_box_set(read, field, value, kept):
    """Diff review codex-B2: a value of the wrong type counts as absent."""
    rows = await read({"book_series": [_row(1, "Dune", 1, **{field: value}), _row(2, "Next", 2)]})
    assert [r["title"] for r in rows] == (["Dune", "Next"] if kept else ["Next"])


@series
@pytest.mark.parametrize("first", [None, 5, {}, [], [None], "x"])
async def test_no_usable_row_asks_the_second_way(read, first):
    good = {"series": [{"name": "Dune", "book_series": [_row(1, "Dune", 1)]}]}
    if read is _books:
        async with _wire({"book_series": first}, good) as c:
            rows = await hc.get_series_books("Dune", "t", c)
    else:
        async with _wire({"book_series": first}, good) as c:
            rows = (await hc.get_series_upcoming("Dune", "t", c, today=TODAY)).payload
    assert [r["title"] for r in rows] == ["Dune"]
    assert len(c.sent) == 2


@pytest.mark.parametrize("found", [None, 5, {}, [], [None], "x"])
async def test_an_odd_second_answer_is_no_series(found):
    async with _wire({"series": found}) as c:
        assert await hc.get_series_books("Dune", "t", c) is None
        assert (await hc.get_series_upcoming("Dune", "t", c, today=TODAY)).outcome == "no_match"
