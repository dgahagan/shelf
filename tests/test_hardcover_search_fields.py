"""One odd field in Hardcover's search answer or a series synopsis costs that
field: not the result, not the ones beside it, and not **Fetch synopsis**.

`_wire` answers at the HTTP layer, so `_graphql` runs too.
"""

import json

import httpx
import pytest
import respx

from app.services import hardcover as hc
from tests.conftest import _insert_item
from tests.test_hardcover_odd_answers import ISBN, _wire, unpaced  # noqa: F401 (autouse)
from tests.test_synopsis import GB_URL, OL_SEARCH_URL

LARGEST_EXACT = 2**53 - 1  # the browser rounds a whole number above it
OTHER = {"id": "2", "title": "Emma"}
DOC = {
    "id": "1", "title": "Dune", "author_names": ["Frank Herbert"], "description": "Sand.",
    "image": {"url": "https://assets.test/dune.jpg"}, "release_year": 1965,
    "featured_series": {"position": 1, "series": {"id": 5, "name": "Dune Saga"}}, "isbns": [ISBN, "0306406152"],
    "rating": 4.25, "pages": 604,
}
READ = {
    "hardcover_book_id": 1, "title": "Dune", "authors": "Frank Herbert",
    "cover_url": "https://assets.test/dune.jpg", "year": 1965, "description": "Sand.",
    "series_name": "Dune Saga", "series_position": 1, "isbn": ISBN, "rating": 4.25, "pages": 604,
}
TEXTS = [None, 5, True, "  ", [], ["x"], {}]
NUMBERS = [None, "4", True, [], [4], {}, 10**30]

# (the field, odd values, what is read instead)
FIELDS = [
    ("id", [None, "", "x1", "1.5", "-1", 0, -1, 1.5, True, [], [1], {}, "9" * 30, 10**30,
            LARGEST_EXACT + 1, LARGEST_EXACT + 2, str(LARGEST_EXACT + 2)], {"hardcover_book_id": None}),
    ("release_year", [None, "", "c. 1965", True, 1965.5, [], [1965], {}, 10**30, "9" * 30], {"year": None}),
    ("description", TEXTS, {"description": None}),
    ("image", [None, 5, [], ["x"], {}, {"url": None}, {"url": 5}, {"url": []}], {"cover_url": None}),
    ("rating", NUMBERS, {"rating": None}),
    ("pages", [*NUMBERS, 604.5], {"pages": None}),
    ("isbns", [None, 5, ISBN, [], [None], [5, " "], {}, {"a": 1}], {"isbn": None}),
    ("author_names", [None, 5, " ", [], [None, 5], {"name": "Frank Herbert"}], {"authors": None}),
    ("featured_series", [None, 5, "Dune Saga", [], ["x"], {}], {"series_name": None, "series_position": None}),
]


async def _search(results):
    async with _wire({"search": {"results": results}}) as c:
        return await hc.search_books("dune", c, token="t")


async def _one(**over):
    """The first of two results. The second one is always read in full."""
    got = await _search({"hits": [{"document": {**DOC, **over}}, {"document": OTHER}]})
    assert [(b["title"], b["hardcover_book_id"]) for b in got[1:]] == [("Emma", 2)], over
    return got[0]


async def test_a_whole_result_is_read_as_before():
    assert await _one() == READ


@pytest.mark.parametrize("field, odd, instead", FIELDS, ids=[f[0] for f in FIELDS])
async def test_an_odd_field_costs_only_itself(field, odd, instead):
    for value in odd:
        assert await _one(**{field: value}) == {**READ, **instead}, value


MATCH = {"other_titles": ["Der Wüstenplanet", "Дюна"], "isbns": [ISBN, "0306406152"],
         "work_title_with_subtitle": "Dune: A Novel"}


@pytest.mark.parametrize("field, stored, odd, instead", [
    ("alternative_titles", "other_titles", [None, 5, "Дюна", [], [None, 5, " "], {}], []),
    ("alternative_titles", "other_titles", [[None, "Дюна", {}]], ["Дюна"]),
    ("isbns", "isbns", [None, 5, ISBN, [], [None, 5], {}], []),
    ("isbns", "isbns", [[None, "0306406152"]], ["0306406152"]),
    ("subtitle", "work_title_with_subtitle", [None, 5, " ", [], ["A Novel"], {}], None),
], ids=["names", "one-name", "isbns", "one-isbn", "subtitle"])
async def test_what_a_match_reads_and_an_odd_field_costs_only_itself(field, stored, odd, instead):
    doc = {**DOC, "subtitle": "A Novel", "alternative_titles": ["Der Wüstenplanet", "Дюна"]}
    missing = {k: v for k, v in doc.items() if k != field}
    expected = [({**READ, **MATCH}, doc)]
    for value, answer in [(value, {**doc, field: value}) for value in odd] + (
            [] if instead and stored != "work_title_with_subtitle" else [("missing", missing)]):
        want = {**READ, **MATCH, stored: instead}
        want["isbn"] = next(iter(want["isbns"]), None)
        if want["work_title_with_subtitle"] is None:
            del want["work_title_with_subtitle"]
        expected.append((want, answer))
    for want, answer in expected:
        async with _wire({"search": {"results": {"hits": [{"document": answer}, {"document": OTHER}]}}}) as c:
            first, second = await hc.search_books("dune", c, token="t", for_match=True)
        assert first == want, answer
        assert (second["title"], second["other_titles"], second["isbns"]) == ("Emma", [], [])


@respx.mock
def test_the_results_page_gets_nothing_of_a_match(admin_client, db, token):
    """A pin: the page writes each result into a button."""
    _answers({"hits": [{"document": {**DOC, "subtitle": "A Novel", "alternative_titles": ["Дюна"]}}]})
    page = admin_client.get("/api/hardcover/search?q=dune").text
    assert "data-book" in page
    for word in ("isbns", "other_titles", "alternative_titles", "work_title_with_subtitle", "0306406152"):
        assert word not in page


@pytest.mark.parametrize("over, read", [
    ({"id": 7}, {"hardcover_book_id": 7}),
    ({"id": LARGEST_EXACT}, {"hardcover_book_id": LARGEST_EXACT}),
    ({"id": str(LARGEST_EXACT)}, {"hardcover_book_id": LARGEST_EXACT}),
    ({"release_year": "1965"}, {"year": 1965}),
    ({"image": "https://assets.test/x.jpg"}, {"cover_url": "https://assets.test/x.jpg"}),
    ({"isbns": [None, 5, ISBN]}, {"isbn": ISBN}),
    ({"author_names": "Frank Herbert"}, {"authors": "Frank Herbert"}),
    ({"author_names": [None, 5, "Frank Herbert"]}, {"authors": "Frank Herbert"}),
    ({"featured_series": {"position": 2, "series": {"name": ["x"]}}}, {"series_name": None, "series_position": 2}),
    ({"featured_series": {"position": 2, "series": "Dune Saga"}}, {"series_name": None, "series_position": 2}),
    ({"featured_series": {"position": "1", "series": {"name": "Dune Saga"}}}, {"series_position": None}),
    ({"featured_series": None, "series_names": ["Dune Saga", "Other"]}, {"series_position": None}),
    ({"featured_series": None, "series_names": [None, "Dune Saga"]}, {"series_position": None}),
    ({"featured_series": None, "series_names": "Dune Saga"},
     {"series_name": None, "series_position": None}),
])
async def test_what_is_still_read(over, read):
    assert await _one(**over) == {**READ, **read}


@pytest.mark.parametrize("title", [None, 5, " ", [], {}])
async def test_a_result_without_a_title_is_skipped(title):
    got = await _search({"hits": [{"document": {**DOC, "title": title}}, {"document": OTHER}]})
    assert [b["title"] for b in got] == ["Emma"]


@pytest.mark.parametrize("results", [
    None, 7, True, "", "{not json", "7", "[1]", [], [1], {}, {"hits": None}, {"hits": 5}, {"hits": {"a": 1}},
    {"hits": [None, 5, "x", {}]}, {"hits": [{"document": None}, {"document": 5}, {"document": ["x"]}]},
], ids=repr)
async def test_an_answer_of_another_shape_has_no_results(results):
    assert await _search(results) == []


@pytest.mark.parametrize("search", [None, 5, "x", [1]])
async def test_a_search_that_is_no_object_has_no_results(search):
    async with _wire({"search": search}) as c:
        assert await hc.search_books("dune", c, token="t") == []


@pytest.mark.parametrize("results", [
    [{"document": None}, {"document": DOC}],
    [None, DOC],  # a hit without a document is the document
    json.dumps({"hits": [5, {"document": DOC}]}),
], ids=["list", "bare", "json"])
async def test_the_good_result_is_read_in_every_shape(results):
    assert await _search(results) == [READ]


@pytest.mark.parametrize("series, found", [
    (["x", 5, [], {"description": " yes "}], "yes"), ([None, {"description": "yes"}], "yes"),
    ([{"description": 5}, {"description": ["x"]}, {}, {"description": "yes"}], "yes"),
    (5, None), ("x", None), ({"description": "x"}, None), (["x"], None), (None, None),
])
async def test_a_series_synopsis_is_the_first_text(series, found):
    async with _wire({"series": series}) as c:
        assert await hc.get_series_description("Dune", "t", client=c) == found


def _answers(results):
    respx.post("https://api.hardcover.app/v1/graphql").mock(
        return_value=httpx.Response(200, content=json.dumps({"data": {"search": {"results": results}}})))


@pytest.fixture
def token(db):
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('hardcover_token', 't')")
    db.commit()


@respx.mock
def test_the_results_page_shows_an_odd_result_and_it_can_be_added(admin_client, db, token):
    from html import unescape
    from html.parser import HTMLParser

    odd = {**DOC, "id": "x1", "image": None, "rating": "4", "release_year": ["x"], "pages": "604",
           "featured_series": {"position": "one", "series": {"name": "Dune Saga"}}, "isbns": {"a": 1},
           "description": ["x"]}
    _answers({"hits": [{"document": odd}, {"document": OTHER}]})

    page = admin_client.get("/api/hardcover/search?q=dune")

    books = []

    class Buttons(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if "data-book" in dict(attrs):
                books.append(json.loads(unescape(dict(attrs)["data-book"])))

    Buttons().feed(page.text)
    assert page.status_code == 200
    assert [b["title"] for b in books] == ["Dune", "Emma"]
    added = admin_client.post("/api/hardcover/add-to-shelf", json=books[0]).json()
    assert added["ok"] is True, added
    row = db.execute("SELECT title, authors, series_name, hardcover_book_id FROM items").fetchone()
    assert tuple(row) == ("Dune", "Frank Herbert", "Dune Saga", None)


@respx.mock
def test_fetch_synopsis_goes_on_to_the_next_source(admin_client, db, token):
    item_id = _insert_item(db, title="Dune", isbn=None, authors="Frank Herbert")
    db.commit()
    _answers({"hits": [None, {"document": {**DOC, "id": "x1", "description": ["x"]}}]})
    respx.get(OL_SEARCH_URL).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(GB_URL).mock(return_value=httpx.Response(200, json={"items": [{"volumeInfo": {
        "title": "Dune", "authors": ["Frank Herbert"], "description": "From the next source."}}]}))

    assert admin_client.post(f"/api/items/{item_id}/fetch-synopsis").json()["ok"] is True

    assert db.execute("SELECT description FROM items").fetchone()[0] == "From the next source."
