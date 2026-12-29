"""A provider's text with half a surrogate pair in it: the pair's half is
dropped, the rest is stored. It is legal in JSON, but neither SQLite nor a
browser reply can hold it."""
import httpx
import pytest

import app.config
from app.database import get_db, set_setting
from app.services import googlebooks, hardcover

# The two characters "\ud800" as they stand in a JSON body, not a Python surrogate.
HALF = "\\ud800"
BOOK = {"title": "Dune", "authors": "Frank Herbert", "publisher": "Ace", "description": "Sand."}


@pytest.fixture(autouse=True)
def unpaced(monkeypatch):
    for host in app.config.HOST_RATE_LIMITS:
        monkeypatch.setitem(app.config.HOST_RATE_LIMITS, host, 0.0)


def _odd(text):
    """`text` with a lone surrogate before, inside and after it."""
    return HALF + text[:2] + HALF + text[2:] + HALF


def _scan(client, monkeypatch, isbn, answers):
    """Scan `isbn`; `answers` maps the start of an address to a JSON body.
    Every other address answers 404."""
    async def send(http, request, **kwargs):
        # At the transport, so the real clients run and none reaches the network.
        url = str(request.url)
        for start, body in answers.items():
            if url.startswith(start):
                return httpx.Response(200, content=body.encode("ascii"), request=request)
        return httpx.Response(404, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    resp = client.post("/api/scan", data={"isbn": isbn, "media_type": "book"})
    assert resp.status_code == 200
    return resp


def _open_library(t, a, p, d):
    base = "https://openlibrary.org"
    return {
        f"{base}/isbn/": f'{{"title": "{t}", "publishers": ["{p}"], "works": [{{"key": "/works/OL1W"}}]}}',
        f"{base}/works/": f'{{"authors": [{{"author": {{"key": "/authors/OL1A"}}}}], "description": "{d}"}}',
        f"{base}/authors/": f'{{"name": "{a}"}}',
    }


def _google(t, a, p, d):
    return {"https://www.googleapis.com/books/v1/volumes": (
        f'{{"items": [{{"volumeInfo": {{"title": "{t}", "authors": ["{a}"],'
        f' "publisher": "{p}", "description": "{d}"}}}}]}}')}


def _hardcover(t, a, p, d):
    return {"https://api.hardcover.app/": (
        f'{{"data": {{"editions": [{{"id": 1, "publisher": {{"name": "{p}"}}, "book": {{"id": 2,'
        f' "title": "{t}", "description": "{d}",'
        f' "contributions": [{{"author": {{"name": "{a}"}}}}]}}}}]}}}}')}


def _neodb(t, a, p, d, *, isbn="9787020002207", language="en"):
    return {"https://neodb.social/api/catalog/search": (
        f'{{"data": [{{"isbn": "{isbn}", "title": "{t}", "author": ["{a}"],'
        f' "pub_house": "{p}", "description": "{d}", "language": ["{language}"]}}]}}')}


@pytest.mark.parametrize("answers, isbn", [
    (_open_library, "9780306406157"),
    (_google, "9780306406157"),
    (_hardcover, "9780306406157"),
    (_neodb, "9787020002207"),
], ids=["openlibrary", "google", "hardcover", "neodb"])
def test_a_scan_stores_the_rest_of_each_text(admin_client, db, monkeypatch, answers, isbn):
    if answers is _hardcover:
        with get_db() as conn:
            set_setting(conn, "hardcover_token", "t")
    _scan(admin_client, monkeypatch, isbn, answers(*(_odd(v) for v in BOOK.values())))

    row = db.execute("SELECT title, authors, publisher, description FROM items").fetchone()
    assert row is not None
    assert dict(row) == BOOK


def test_a_google_title_that_is_only_a_surrogate_is_a_miss(admin_client, db, monkeypatch):
    _scan(admin_client, monkeypatch, "9780306406157", _google(HALF, "A", "P", "D"))
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


def test_a_language_code_with_a_surrogate_in_it(admin_client, db, monkeypatch):
    answers = _neodb(*BOOK.values(), language="e" + HALF + "ng")
    _scan(admin_client, monkeypatch, "9787020002207", answers)
    assert db.execute("SELECT language FROM items").fetchone()["language"] == "en"


def _answering(body):
    return httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=body.encode("ascii"))))


async def test_the_google_cover_address_loses_its_surrogate():
    body = (f'{{"items": [{{"volumeInfo": {{"title": "Dune",'
            f' "imageLinks": {{"thumbnail": "http://x.test/co{HALF}ver"}}}}}}]}}')
    async with _answering(body) as http:
        result = await googlebooks.lookup("9780306406157", http)
    assert result.payload["cover_url"] == "https://x.test/cover"


@pytest.mark.parametrize("names", [f'["Frank {HALF}Herbert", "{HALF}"]', f'"Frank {HALF}Herbert"'])
async def test_a_hardcover_search_author_loses_its_surrogate(names):
    body = (f'{{"data": {{"search": {{"results": {{"hits": [{{"document":'
            f' {{"title": "Dune", "author_names": {names}}}}}]}}}}}}}}')
    async with _answering(body) as http:
        [book] = await hardcover.search_books("dune", http, token="t")
    assert book["authors"] == "Frank Herbert"
