"""One odd field from a provider costs that field, not the book.

The readers first, then each client: every field gets a null, a wrong type, an
empty list and a wrong entry beside a good one. The assertions are on the
fields the book is stored with, not only on the outcome (G45).
"""

import json

import httpx
import pytest

import app.config
from app.services import book_cover_search, googlebooks, neodb, openlibrary, periodical_google
from app.services import provider_fields as pf

ISBN = "9780306406157"
BIG = 10**30


@pytest.fixture(autouse=True)
def unpaced(monkeypatch):
    for host in ("openlibrary.org", "www.googleapis.com"):
        monkeypatch.setitem(app.config.HOST_RATE_LIMITS, host, 0.0)


@pytest.mark.parametrize("reader, good, empty", [
    (pf.text, [" as it came ", "x"], None),
    (pf.whole, [0, -3, 2**63 - 1, -(2**63)], None),
    (pf.number, [0, 1.5, -2.0, 2**63 - 1], None),
    (pf.record, [{"a": 1}], {}),
    (pf.objects, [[{"a": 1}]], []),
    (pf.texts, [["a", "b"]], []),
    (pf.first_text, [], None),
    (pf.first_whole, [], None),
])
def test_a_reader_returns_its_own_type_and_nothing_else(reader, good, empty):
    for value in good:
        assert reader(value) == value
    odd = [None, 7, 7.5, "text", "", "  ", True, [], [None], {}, {"a": 1}, BIG,
           2**63, float("nan"), float("inf"), 1e300]
    accepted = {
        pf.text: ["text"], pf.whole: [7], pf.number: [7, 7.5], pf.record: [{}, {"a": 1}],
    }.get(reader, [])
    for value in odd:
        if any(type(value) is type(a) and value == a for a in accepted):
            continue
        assert reader(value) == empty, value


def test_the_list_readers_skip_a_wrong_entry():
    mixed = [None, 3, True, " ", [], "a", {"k": 1}, BIG, "b"]
    assert pf.objects(mixed) == [{"k": 1}]
    assert pf.texts(mixed) == ["a", "b"]
    assert pf.first_text(mixed) == "a"
    assert pf.first_whole([None, True, "4", BIG, 5, 6]) == 5


def test_a_text_loses_its_lone_surrogates():
    for odd in ("\ud800Dune", "Du\udc00ne", "Dune\udfff"):
        assert pf.text(odd) == "Dune"
        assert pf.texts([odd]) == ["Dune"]
        assert pf.first_text([odd]) == "Dune"
    for nothing in ("\ud800", "\udc00 \ud800"):
        assert pf.text(nothing) is None
        assert pf.texts([nothing, "Dune"]) == ["Dune"]
        assert pf.first_text([nothing, "Dune"]) == "Dune"
    # A whole pair is one character, and stays.
    for kept in (" as it came ", "Dune \U0001f600"):
        assert pf.text(kept) == kept
        assert pf.texts([kept]) == [kept]


# --- the clients ------------------------------------------------------------


def _client(answers):
    """`answers` is one JSON body for every request, or a dict of them by path."""
    def handler(request):
        body = answers
        if isinstance(answers, dict) and any(k.startswith("/") for k in answers):
            if request.url.path not in answers:
                return httpx.Response(404)
            body = answers[request.url.path]
        return httpx.Response(200, content=body if isinstance(body, bytes) else json.dumps(body))
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


EDITION = {
    "title": "Dune", "subtitle": "A Novel", "publishers": ["Ace"], "number_of_pages": 604,
    "isbn_10": ["0306406152"], "publish_date": "June 1965", "covers": [11],
    "languages": [{"key": "/languages/ger"}],
}
EDITION_FIELDS = {
    "title": "Dune", "subtitle": "A Novel", "publisher": "Ace", "page_count": 604,
    "isbn10": "0306406152", "publish_year": 1965, "cover_id": 11, "language": "de",
}


@pytest.mark.parametrize("field, stored, odd, kept", [
    ("subtitle", "subtitle", [None, 5, [], {}], None),
    ("publishers", "publisher", [None, 5, "Ace", [], [None], {}], None),
    ("publishers", "publisher", [[None, 5, "Ace"]], "Ace"),
    ("number_of_pages", "page_count", [None, "604", [], {}, BIG], None),
    ("isbn_10", "isbn10", [None, 5, "0306406152", [], [None]], None),
    ("isbn_10", "isbn10", [[7, "0306406152"]], "0306406152"),
    ("publish_date", "publish_year", [None, 1965, [], {}], None),
    ("covers", "cover_id", [None, 5, "11", [], [None], {}], None),
    ("covers", "cover_id", [[None, "x", 11]], 11),
    ("languages", "language", [None, 5, "ger", [], [None], [{"key": 5}], {}], None),
    ("languages", "language", [["ger", {"key": None}, {"key": "/languages/ger"}]], "de"),
    ("works", "authors", [None, 5, [], [None], [{"key": 5}], {}], None),
    ("authors", "authors", [None, 5, [], [None], [{"key": 5}], {}], None),
])
async def test_open_library_lookup_drops_only_the_odd_field(field, stored, odd, kept):
    for value in odd:
        async with _client({f"/isbn/{ISBN}.json": {**EDITION, field: value}}) as c:
            result = await openlibrary.lookup(ISBN, c)
        assert result.outcome == "found", value
        want = {k: v for k, v in EDITION_FIELDS.items() if k != stored}
        got = {k: v for k, v in result.payload.items() if k != stored}
        assert got == want, value
        assert result.payload.get(stored) == kept, value


@pytest.mark.parametrize("title", [None, "", "  ", 5, [], {}])
async def test_without_a_title_there_is_no_book(title):
    async with _client({**EDITION, "title": title}) as c:
        assert (await openlibrary.lookup(ISBN, c)).outcome == "no_match"
    async with _client({"docs": [{**DOC, "title": title}]}) as c:
        assert (await openlibrary.search_books("x", c)).outcome == "no_match"
    async with _client(_volume(title=title)) as c:
        assert (await googlebooks.lookup(ISBN, c)).outcome == "no_match"
    async with _client(_volume(title=title)) as c:
        assert await googlebooks.search_by_title_author("x", None, c) == []


@pytest.mark.parametrize("body", [b"<html>", b"[]", b"5", b"null", b"[" * 100_000])
async def test_an_unreadable_body_is_still_no_match(body):
    async with _client(body) as c:
        assert (await openlibrary.lookup(ISBN, c)).outcome == "no_match"
        assert (await openlibrary.search_books("x", c)).outcome == "no_match"
        assert (await googlebooks.lookup(ISBN, c)).outcome == "no_match"
        assert await googlebooks.search_by_title_author("x", None, c) == []
        assert await openlibrary.get_work_description("/works/OL1W", c) is None


AUTHOR = {"/authors/OL1A.json": {"name": "Frank Herbert"}}


@pytest.mark.parametrize("authors", [5, "OL1A", {}, [None, 5, {"author": 5}]])
async def test_open_library_odd_work_authors_keep_the_description(authors):
    async with _client({
        f"/isbn/{ISBN}.json": {**EDITION, "works": [{"key": "/works/OL1W"}]},
        "/works/OL1W.json": {"authors": authors, "description": "Sand."},
        **AUTHOR,
    }) as c:
        result = await openlibrary.lookup(ISBN, c)
    assert result.payload == {**EDITION_FIELDS, "description": "Sand."}


@pytest.mark.parametrize("description", [None, 5, [], ["Sand."], {}, {"value": 5}, "  "])
async def test_open_library_odd_description_keeps_the_authors(description):
    async with _client({
        f"/isbn/{ISBN}.json": {**EDITION, "works": [None, {"key": 3}, {"key": "/works/OL1W"}]},
        "/works/OL1W.json": {
            "authors": [None, {"author": {"key": 5}}, {"author": {"key": "/authors/OL1A"}}],
            "description": description,
        },
        **AUTHOR,
    }) as c:
        result = await openlibrary.lookup(ISBN, c)
    assert result.payload == {**EDITION_FIELDS, "authors": "Frank Herbert"}


@pytest.mark.parametrize("works", [None, 5, [], [None], [{"key": 5}], [{"key": "/works/x"}]])
async def test_open_library_without_a_usable_work_reads_the_editions_authors(works):
    async with _client({
        f"/isbn/{ISBN}.json": {**EDITION, "works": works, "authors": [{"key": "/authors/OL1A"}]},
        **AUTHOR,
    }) as c:
        result = await openlibrary.lookup(ISBN, c)
    assert result.payload == {**EDITION_FIELDS, "authors": "Frank Herbert"}


async def test_odd_author_keys_do_not_use_up_the_cap():
    bad = [{"author": {"key": f"/authors/bad{n}"}} for n in range(openlibrary.MAX_AUTHORS)]
    assert openlibrary._author_keys(
        {"works": [{"key": "/works/OL1W"}]},
        {"authors": [*bad, {"author": {"key": "/authors/OL1A"}}]},
    ) == ["/authors/OL1A"]


HIT_EDITION = {"isbn": ["9780441172719"], "publisher": ["Ace"], "publish_year": [1990],
               "language": ["eng"], "cover_i": 12}
DOC = {
    "title": "Dune", "key": "/works/OL1W", "language": ["tur"], "author_name": ["Frank Herbert"],
    "first_publish_year": 1965, "publisher": ["Ithaki"], "cover_i": 11, "isbn": ["9780306406157"],
    "number_of_pages_median": 604,
    "edition_count": 156, "editions": {"docs": [HIT_EDITION]},
}
DOC_FIELDS = {
    "titles": ["Dune"], "isbn_titles": ["Dune"], "other_titles": [],
    "edition_contradicts_work": False,
    "isbns": ["9780441172719", "9780306406157"],
    "title": "Dune", "work_key": "/works/OL1W", "languages": ["eng"], "authors": "Frank Herbert",
    "publish_year": 1990, "publisher": "Ace", "page_count": None, "isbn": "9780441172719",
    "cover_url": "https://covers.openlibrary.org/b/id/12-M.jpg",
    "first_published": 1965, "work_cover_url": "https://covers.openlibrary.org/b/id/11-M.jpg",
    "edition_title": None,
}
# A hit whose edition has no ISBN keeps one of the work's, and nothing beside it.
OF_NO_EDITION = {"publish_year": None, "publisher": None, "languages": [], "cover_url": None,
                 "isbn": "9780306406157", "isbns": ["9780306406157"]}


@pytest.mark.parametrize("field, stored, odd, kept", [
    ("key", "work_key", [None, 5, [], {}], None),
    ("author_name", "authors", [None, 5, "Frank Herbert", [], [None], {"name": "F"}], None),
    ("author_name", "authors", [[None, "Frank Herbert"]], "Frank Herbert"),
    ("first_publish_year", "first_published", [None, "1965", [], BIG], None),
    ("cover_i", "work_cover_url", [None, "11", [], {}, BIG], None),
    ("edition_count", "page_count", [None, "1", [], BIG], None),
    ("editions", "isbn", [None, 5, "x", [], {}, {"docs": None}, {"docs": 5}, {"docs": [None]},
                          {"docs": [{"isbn": None}]}, {"docs": [{"isbn": 5}]},
                          {"docs": [{"isbn": [None, 5]}]}], "9780306406157"),
    ("editions", "isbn", [{"docs": [{**HIT_EDITION, "isbn": [None, "0441172717", "9780441172719"]}]}],
     "9780441172719"),
])
async def test_open_library_search_drops_only_the_odd_field(field, stored, odd, kept):
    """And the result beside it stays, whatever the odd one holds."""
    want = {**DOC_FIELDS, stored: kept}
    if stored == "isbn" and kept == "9780306406157":
        want |= OF_NO_EDITION  # the edition's ISBN is gone, so the rest of it too
    elif stored == "isbn":
        want["isbns"] = ["0441172717", "9780441172719", "9780306406157"]
    neighbour = {"title": "Dune Messiah", "isbn": ["9780441172696"]}
    for value in odd:
        async with _client({"docs": [None, 5, {**DOC, field: value}, neighbour]}) as c:
            result = await openlibrary.search_books("dune", c)
        assert result.outcome == "found", value
        first, second = result.payload
        assert first == want, value
        assert (second["title"], second["isbn"]) == ("Dune Messiah", "9780441172696")


@pytest.mark.parametrize("field, stored, odd, kept", [
    ("language", "languages", [None, 5, "eng", [], [None], {}], []),
    ("language", "languages", [[5, "eng"]], ["eng"]),
    ("publish_year", "publish_year", [None, 1990, "1990", [], ["1990"], [BIG]], None),
    ("publish_year", "publish_year", [[None, 1990]], 1990),
    ("publisher", "publisher", [None, 5, "Ace", [], [None], {}], None),
    ("publisher", "publisher", [[None, "Ace"]], "Ace"),
    ("cover_i", "cover_url", [None, "12", [], {}, BIG], None),
])
async def test_open_library_search_drops_only_the_odd_field_of_an_edition(field, stored, odd, kept):
    for value in odd:
        async with _client({"docs": [{**DOC, "editions": {"docs": [{**HIT_EDITION, field: value}]}}]}) as c:
            result = await openlibrary.search_books("dune", c)
        assert result.payload == [{**DOC_FIELDS, stored: kept}], value


@pytest.mark.parametrize("isbn", [None, 5, "9780306406157", [], [None, 5]])
async def test_open_library_search_without_any_usable_isbn(isbn):
    async with _client({"docs": [{**DOC, "editions": None, "isbn": isbn}]}) as c:
        result = await openlibrary.search_books("dune", c)
    assert result.payload == [{**DOC_FIELDS, **OF_NO_EDITION, "isbn": None, "isbns": []}]


@pytest.mark.parametrize("edition, other_titles", [
    ({"title": "Der Wüstenplanet"}, ["Der Wüstenplanet"]),
    ({"title": "Dune", "subtitle": "House Atreides"}, ["Dune: House Atreides"]),
    ({"title": "Dune", "subtitle": 5}, ["Dune"]),
    ({"subtitle": "House Atreides"}, []),
    ({"title": ["Dune"]}, []),
    ({}, []), (None, []), (5, []),
])
async def test_open_library_search_gives_an_editions_fullest_name(edition, other_titles):
    async with _client({"docs": [{**DOC, "editions": {"docs": [edition]}}]}) as c:
        (found,) = (await openlibrary.search_books("dune", c)).payload
    assert found["other_titles"] == other_titles


@pytest.mark.parametrize("edition, work, isbns", [
    (["1", "2"], ["2", "3"], ["1", "2", "3"]),
    ([None, "1", 5], [{}, "3"], ["1", "3"]),
    (None, ["3"], ["3"]), ("1", ["3"], ["3"]), (["1"], None, ["1"]), (["1"], "3", ["1"]),
    (5, {}, []),
])
async def test_open_library_search_gives_every_isbn_once(edition, work, isbns):
    async with _client({"docs": [{**DOC, "isbn": work, "editions": {"docs": [{"isbn": edition}]}}]}) as c:
        (found,) = (await openlibrary.search_books("dune", c)).payload
    assert found["isbns"] == isbns


VOLUME = {
    "title": "Dune", "subtitle": "A Novel", "authors": ["Frank Herbert"], "publisher": "Ace",
    "pageCount": 604, "description": "Sand.", "publishedDate": "1965-06",
    "imageLinks": {"thumbnail": "http://books.google.com/t?zoom=1"},
    "industryIdentifiers": [
        {"type": "ISBN_10", "identifier": "0306406152"},
        {"type": "ISBN_13", "identifier": "9780306406157"},
    ],
    "language": "de-DE", "seriesInfo": {"title": "Dune Saga", "bookDisplayNumber": "1"},
}
VOLUME_FIELDS = {
    "title": "Dune", "subtitle": "A Novel", "authors": "Frank Herbert", "publisher": "Ace",
    "page_count": 604, "description": "Sand.", "publish_year": 1965,
    "cover_url": "https://books.google.com/t?zoom=2", "isbn10": "0306406152",
    "isbn": "9780306406157", "language": "de", "series_name": "Dune Saga", "series_position": 1,
}


def _volume(**fields):
    return {"items": [{"volumeInfo": {**VOLUME, **fields}}]}


@pytest.mark.parametrize("field, stored, odd, kept", [
    ("subtitle", ["subtitle"], [None, 5, [], {}], [None]),
    ("authors", ["authors"], [None, 5, "Frank Herbert", [], [None], {"name": "F"}], [None]),
    ("authors", ["authors"], [[None, "Frank Herbert"]], ["Frank Herbert"]),
    ("publisher", ["publisher"], [None, 5, [], {}], [None]),
    ("pageCount", ["page_count"], [None, "604", [], BIG], [None]),
    ("description", ["description"], [None, 5, [], {}], [None]),
    ("publishedDate", ["publish_year"], [None, 1965, [], {}], [None]),
    ("imageLinks", ["cover_url"], [None, 5, "x", [], {}, {"thumbnail": None}], [None]),
    ("imageLinks", ["cover_url"], [{"large": 5, "thumbnail": "http://x.test/t"}],
     ["https://x.test/t"]),
    ("industryIdentifiers", ["isbn10", "isbn"], [None, 5, "x", [], [None], [{}],
                                                 [{"identifier": "0306406152"}],
                                                 [{"type": "ISBN_13"}],
                                                 [{"type": "ISBN_13", "identifier": 5}],
                                                 [{"type": [], "identifier": "x"}]], [None, None]),
    ("industryIdentifiers", ["isbn10", "isbn"],
     [[None, {}, {"type": "ISBN_13", "identifier": "9780306406157"}]], [None, "9780306406157"]),
    ("language", ["language"], [None, 5, [], ["de"], {}], [None]),
    ("seriesInfo", ["series_name", "series_position"], [None, 5, "x", [], {}], [None, None]),
    ("seriesInfo", ["series_name", "series_position"],
     [{"title": 5, "bookDisplayNumber": 2.5}], [None, 2.5]),
    ("seriesInfo", ["series_name", "series_position"],
     [{"title": "Dune Saga", "bookDisplayNumber": []}], ["Dune Saga", None]),
])
async def test_google_books_lookup_drops_only_the_odd_field(field, stored, odd, kept):
    for value in odd:
        async with _client(_volume(**{field: value})) as c:
            result = await googlebooks.lookup(ISBN, c)
        assert result.outcome == "found", value
        want = {k: v for k, v in VOLUME_FIELDS.items() if k not in stored}
        got = {k: v for k, v in result.payload.items() if k not in stored}
        assert got == want, value
        assert [result.payload.get(k) for k in stored] == kept, value


@pytest.mark.parametrize("items", [None, 5, {}, [], [None], [{}], [{"volumeInfo": None}],
                                   [{"volumeInfo": []}]])
async def test_google_books_without_a_usable_volume_is_no_match(items):
    async with _client({"items": items}) as c:
        assert (await googlebooks.lookup(ISBN, c)).outcome == "no_match"
        assert await googlebooks.search_by_title_author("x", None, c) == []


def _named(title, *identifiers):
    return {"volumeInfo": {"title": title, "industryIdentifiers": [
        {"type": kind, "identifier": number} for kind, number in identifiers]}}


OTHER = ("ISBN_13", "9780441172719")


@pytest.mark.parametrize("asked", ["9780306406157", "0306406152"])
@pytest.mark.parametrize("volumes, title", [
    ([_named("Another", OTHER), _named("Ours", ("ISBN_13", "9780306406157"))], "Ours"),
    ([_named("Another", OTHER), _named("Ours", ("ISBN_10", "0306406152"))], "Ours"),
    ([_named("Another", OTHER), _named("Ours", OTHER, ("ISBN_10", "0-306-40615-2"))], "Ours"),
    ([_named("No number"), _named("Ours", ("ISBN_13", "9780306406157"))], "Ours"),
    # A library's own number is no ISBN, and a volume without a title is no answer.
    ([_named("Another", OTHER), _named("Third", ("OTHER", "9780306406157"))], "Third"),
    ([_named("Another", OTHER), _named(" ", ("ISBN_13", "9780306406157"))], None),
    # Nobody names it: one without an ISBN, and never one of another ISBN.
    ([_named("Another", OTHER), _named(" "), _named("Bare"), _named("Barer")], "Bare"),
    ([_named("Another", OTHER), _named("Third", OTHER)], None),
    ([_named("Unreadable", ("ISBN_13", "978030640615"))], None),
], ids=["isbn13", "isbn10", "hyphens", "after-none", "other-number", "no-title", "none-named",
        "all-others", "unreadable"])
async def test_google_books_takes_the_volume_that_names_the_isbn(volumes, title, asked):
    async with _client({"items": volumes}) as c:
        result = await googlebooks.lookup(asked, c)
    assert result.outcome == ("found" if title else "no_match")
    assert (result.payload or {}).get("title") == title


async def test_one_odd_google_books_result_does_not_remove_the_others():
    items = [None, {"volumeInfo": 5}, {"volumeInfo": {"title": 5}},
             {"volumeInfo": {"title": "Odd", "authors": "A String", "description": []}},
             {"volumeInfo": VOLUME}]
    async with _client({"items": items}) as c:
        assert await googlebooks.search_by_title_author("x", None, c) == [
            {"title": "Odd", "authors": None, "description": None, "isbns": []},
            {"title": "Dune", "authors": "Frank Herbert", "description": "Sand.",
             "work_title_with_subtitle": "Dune: A Novel", "isbns": ["0306406152", "9780306406157"]},
        ]


@pytest.mark.parametrize("subtitle", [None, 5, " ", [], ["A Novel"], {}])
async def test_a_google_books_search_result_with_an_odd_subtitle_has_none(subtitle):
    async with _client(_volume(subtitle=subtitle)) as c:
        (found,) = await googlebooks.search_by_title_author("x", None, c)
    assert "work_title_with_subtitle" not in found
    assert (found["title"], found["description"]) == ("Dune", "Sand.")


@pytest.mark.parametrize("identifiers, isbns", [
    (None, []), (5, []), ("x", []), ({}, []), ([], []), ([None, 5, {}], []),
    # Only what Google calls an ISBN, though each number here is a valid one.
    ([{"identifier": "0306406152"}, {"type": "OTHER", "identifier": "9780306406157"},
      {"type": [], "identifier": "0306406152"}, {"type": "ISBN_13", "identifier": 5},
      {"type": "ISBN_10"}, {"type": "ISBN_10", "identifier": "0-8044-2957-X"}], ["0-8044-2957-X"]),
])
async def test_a_google_books_search_result_gives_only_isbns(identifiers, isbns):
    async with _client(_volume(industryIdentifiers=identifiers)) as c:
        (found,) = await googlebooks.search_by_title_author("x", None, c)
    assert found["isbns"] == isbns


# Taken over from the 2026-12-21 code review.
@pytest.mark.parametrize("body", [
    {"title": "X", "publishers": ["P"]}, {"title": "X", "publishers": []}, {"title": "X", "publish_date": None}])
async def test_open_library_match_survives_one_empty_field(body):
    async with _client(body) as client:
        assert (await openlibrary.lookup(ISBN, client)).outcome == "found"


@pytest.mark.parametrize("extra", [{}, {"imageLinks": None}, {"industryIdentifiers": None}])
async def test_google_books_match_survives_one_empty_field(extra):
    async with _client({"items": [{"volumeInfo": {"title": "X", **extra}}]}) as client:
        assert (await googlebooks.lookup(ISBN, client)).outcome == "found"


# --- cover searches, magazines and NeoDB ----------------------------------------


@pytest.mark.parametrize("odd", [None, 5, {}, {"volumeInfo": None}, {"volumeInfo": {"imageLinks": "x"}},
                                 {"volumeInfo": {"imageLinks": {"thumbnail": 5}}},
                                 {"volumeInfo": {"imageLinks": {"thumbnail": " "}}}])
async def test_one_odd_volume_does_not_remove_the_other_covers(odd):
    good = {"volumeInfo": {"imageLinks": {"large": ["x"], "medium": "http://x.test/m\ud800",
                                          "thumbnail": 5, "smallThumbnail": "http://x.test/s"}}}
    want = ("https://x.test/m", "https://x.test/s")
    async with _client({"items": [odd, good]}) as c:
        (cover,) = await googlebooks.search_covers("Dune", None, c)
        assert (cover["url"], cover["thumbnail"]) == want
        # What the cover picker calls.
        (cover,) = (await book_cover_search.google_candidates("Dune", None, None, c)).payload
        assert (cover["url"], cover["thumbnail"]) == want


async def test_an_odd_identifier_list_does_not_end_a_cover_search():
    volumes = [_volume(industryIdentifiers=odd)["items"][0] for odd in (5, [None, 5, {}])]
    async with _client({"items": [*volumes, _volume()["items"][0]]}) as c:
        found = await book_cover_search.google_candidates("Dune", None, ISBN, c)
    assert [cover["match"] for cover in found.payload] == ["isbn"]


@pytest.mark.parametrize("pages, kept", [
    (96, 96), (None, None), ("96", None), ([96], None), (True, None), (1.5, None), (BIG, None)])
def test_a_magazines_page_count_is_a_number_or_nothing(pages, kept):
    issue = periodical_google._issue_from_item({"id": "mag-1", "volumeInfo": {
        "printType": "MAGAZINE", "title": "Popular Science", "pageCount": pages}})
    assert (issue["title"], issue["page_count"]) == ("Popular Science", kept)


@pytest.mark.parametrize("cover, kept", [
    ("https://neodb.social/m/x.jpg", "https://neodb.social/m/x.jpg"),
    ("https://neodb.social/m/x\ud800.jpg", "https://neodb.social/m/x.jpg"),
    (None, None), (5, None), (["https://neodb.social/m/x.jpg"], None)])
def test_a_neodb_cover_is_a_text_that_can_be_sent(cover, kept):
    meta = neodb._parse_record({"title": "书", "cover_image_url": cover})
    assert (meta["title"], meta.get("cover_url")) == ("书", kept)
