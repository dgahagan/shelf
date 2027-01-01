"""What Shelf asks a Kavita server, and what it reads in the answers."""

import json

import httpx
import pytest

from app.services import kavita_client
from app.services.kavita_client import Kavita, KavitaError, KavitaRefused, KavitaUnreachable
from tests.kavita_server import FIXTURES, KEY, URL, KavitaServer, answer, body


def _ask(server: KavitaServer, key: str = KEY) -> Kavita:
    http = httpx.AsyncClient(transport=httpx.MockTransport(server.handle), follow_redirects=True)
    return Kavita(http, URL, key)


async def _books(state: str, library_id: int = 1) -> dict[int, kavita_client.Book]:
    found = await _ask(KavitaServer(state)).books(library_id)
    assert found.failed == 0
    return {book.chapter_id: book for book in found.books}


async def test_a_book_in_a_series_has_every_field():
    book = (await _books("first"))[8]
    assert (book.library_id, book.series_id) == (1, 7)
    assert book.fields == {
        "title": "First Light", "authors": "Mira Holloway", "isbn": "9780000001016",
        "series_name": "The Lantern Keepers", "series_position": 1.0, "publisher": "Tidewater Press",
        "publish_year": 2019, "language": "en", "description": book.fields["description"], "page_count": None}
    assert book.paths == ("/books/ebooks/The Lantern Keepers/The Lantern Keepers 1 - First Light.epub",)
    assert not book.several_files


async def test_a_book_outside_a_series_has_no_series():
    book = (await _books("first"))[3]
    assert book.title == "Paper Harbour: A Novel"
    assert book.fields["authors"] == "June Pike, Karim Vale, Lena Ostrow"
    assert (book.fields["series_name"], book.fields["series_position"]) == (None, None)


async def test_other_scripts_and_isbn_forms():
    books = await _books("first")
    assert books[7].title == "海辺の図書館"
    assert books[1].title == "Die Straße der Möwen"
    assert books[5].fields["isbn"] == "9780000001054"  # sent as an ISBN-10
    assert books[12].fields["isbn"] == "9780000002013"  # sent with hyphens
    assert (await _books("after"))[36].fields["isbn"] is None  # a wrong number


async def test_a_pdf_gives_its_pages_and_no_year():
    pdf = (await _books("first"))[6]
    assert pdf.fields["page_count"] == 4
    assert pdf.fields["publish_year"] is None  # the day the file was made
    assert (await _books("first"))[8].fields["page_count"] is None  # parts of an EPUB, not pages


async def test_a_book_without_a_title_of_its_own_takes_the_best_name():
    books = await _books("after")
    assert books[29].title == "Boat Repair Handbook 2"  # series and number
    assert books[40].title == "scan_0001"  # the file name
    assert books[31].fields["series_position"] == 0.0


async def test_no_field_ever_holds_the_number_for_nothing():
    for state, library in (("first", 1), ("first", 3), ("after", 1)):
        for book in (await _books(state, library)).values():
            assert "100000" not in json.dumps(book.fields)


async def test_two_files_in_one_book():
    book = (await _books("first"))[12]
    assert book.several_files and len(book.hashes) == 2


async def test_only_libraries_of_books_count():
    rows = await _ask(KavitaServer()).libraries()
    assert [(row["id"], row["books"]) for row in rows] == [(2, False), (1, True), (3, True)]


async def test_the_series_request_is_the_one_kavita_answered():
    server = KavitaServer()
    await _ask(server).series(1)
    kept = json.loads((FIXTURES / "request-series-page.json").read_text())
    request = server.requests[0]
    assert json.loads(request.content) == kept["body"]
    assert f"{request.url.path}?{request.url.query.decode()}" == kept["path"]


async def test_series_come_from_every_page():
    server = KavitaServer("after")
    server.page_size = 4
    assert len(await _ask(server).series(1)) == 21
    assert len(server.requests) == 6


async def test_a_page_that_repeats_is_an_error_and_not_a_short_list():
    server = KavitaServer("after")
    rows = list(server.series.values())[:3]
    server.fail["/api/Series/all-v2"] = httpx.Response(
        200, json=rows, headers={"Pagination": json.dumps({"totalItems": 21})})
    with pytest.raises(KavitaError, match="whole list"):
        await _ask(server).series(1)


async def test_series_of_another_library_are_left_out():
    server = KavitaServer()
    rows = list(server.series.values())
    assert {row["libraryId"] for row in rows} > {1}
    server.fail["/api/Series/all-v2"] = httpx.Response(200, json=rows)  # no Pagination header either
    found = await _ask(server).series(1)
    assert {i for i, _name in found} == {row["id"] for row in rows if row["libraryId"] == 1}


# --- when it goes wrong ------------------------------------------------------


async def test_a_wrong_key_says_where_to_find_the_right_one():
    with pytest.raises(KavitaRefused, match="Manage Auth Keys.*0.8.9"):
        await _ask(KavitaServer(), "wrong").libraries()


async def test_the_start_page_instead_of_an_answer():
    server = KavitaServer()
    server.fail["/api/Library/libraries"] = answer("wrong-path-html")
    with pytest.raises(KavitaError, match="did not come from Kavita"):
        await _ask(server).libraries()


@pytest.mark.parametrize("content", [b"{", b'{"a": 1}', b"null", b"[" * 100000])
async def test_an_answer_that_is_no_list(content):
    server = KavitaServer()
    server.fail["/api/Library/libraries"] = httpx.Response(200, content=content)
    with pytest.raises(KavitaError, match="did not come from Kavita"):
        await _ask(server).libraries()


async def test_an_error_of_the_server():
    server = KavitaServer()
    server.fail["/api/Library/libraries"] = httpx.Response(500)
    with pytest.raises(KavitaError, match="HTTP 500"):
        await _ask(server).libraries()


async def test_no_redirect_is_followed_with_the_key():
    server = KavitaServer()
    away = httpx.Response(302, headers={"Location": "http://other.example/api"})
    server.fail["/api/Library/libraries"] = away
    with pytest.raises(KavitaError, match="another address"):
        await _ask(server).libraries()
    assert [request.url.host for request in server.requests] == ["kavita.example"]


async def test_the_key_is_in_no_address_and_in_no_error():
    server = KavitaServer()
    server.fail["/api/Library/libraries"] = httpx.LocalProtocolError(f"Illegal header value {KEY}")
    with pytest.raises(KavitaUnreachable) as caught:
        await _ask(server).libraries()
    assert KEY not in str(caught.value)
    assert caught.value.__suppress_context__
    assert KEY not in str(server.requests[0].url)


@pytest.mark.parametrize("key", ["ключ", "a\nb"])
async def test_a_key_that_cannot_be_sent_is_a_wrong_key(key):
    server = KavitaServer()
    with pytest.raises(KavitaRefused):
        _ask(server, key)
    assert server.requests == []


async def test_a_series_that_is_gone_or_closed_has_no_books():
    server = KavitaServer()
    server.fail["/api/Series/volumes?seriesId=1"] = answer("error-series-gone")
    server.fail["/api/Series/volumes?seriesId=2"] = answer("error-no-access")
    found = await _ask(server).books(1)
    assert found.failed == 0
    assert {1, 2}.isdisjoint(book.series_id for book in found.books)


async def test_one_series_that_fails_is_counted_and_the_rest_is_read():
    server = KavitaServer()
    server.fail["/api/Series/volumes?seriesId=2"] = httpx.Response(500)
    found = await _ask(server).books(1)
    assert found.failed == 1
    assert len(found.books) == 14


async def test_a_server_that_goes_away_is_not_asked_for_every_series():
    server = KavitaServer("after")
    server.fail["/api/Series/volumes"] = httpx.ConnectError("gone")
    with pytest.raises(KavitaUnreachable):
        await _ask(server).books(1)
    assert server.paths().count("/api/Series/volumes") == 3


def test_the_page_of_a_book():
    assert kavita_client.page_url("https://k.example/base", 1, 7, 8) == (
        "https://k.example/base/library/1/series/7/chapter/8")


def test_answers_with_odd_fields_do_not_stop_a_library():
    volumes = body("first/volumes-1")
    chapter = volumes[0]["chapters"][0]
    chapter.update(isbn=5, writers=None, publishers=[{"name": None}], language=7, releaseDate=None,
                   summary=["x"], files=None, pages="9")
    volumes += [{"chapters": None}, {"chapters": [{"id": "1"}, 4]}]
    books = kavita_client.books_of(volumes, library_id=1, series_id=1, series_name=None)
    assert [book.title for book in books] == ["Die Straße der Möwen"]
    assert {name for name, value in books[0].fields.items() if value is not None} == {"title"}
