"""The cover messages and the captions in the cover picker, in the reader's language."""
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services import audnexus, book_cover_search, covers, igdb, librarything, manual_cover, provider_result
from tests.conftest import COVER_BYTES, _insert_item, in_language

ISBN = "9780441172719"


@pytest.fixture
def item(db):
    item_id = _insert_item(db, title="Dune", isbn=ISBN)
    db.commit()
    return item_id


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]["message"]


ROUTES = pytest.mark.parametrize("prefix", ["/api/items/{}", "/api/covers/review/{}"])


@ROUTES
def test_an_upload_is_german(german, item, prefix):
    url = prefix.format(item) + "/cover-upload"
    refused = german.post(url, files={"cover": ("c.txt", b"no image", "text/plain")})
    assert _toast(refused) == ("Hochladen fehlgeschlagen – das Cover muss ein JPEG, PNG, GIF oder WebP "
                               "unter 10 MB sein")
    assert _toast(german.post(url, files={"cover": ("c.jpg", COVER_BYTES, "image/jpeg")})) == "Cover geändert"


@ROUTES
def test_a_refused_address_is_german(german, item, prefix, monkeypatch):
    monkeypatch.setattr(manual_cover, "download", AsyncMock(return_value=None))
    resp = german.post(prefix.format(item) + "/cover-url", data={"url": "https://example.com/x"})
    assert _toast(resp).startswith("Diese Cover-Adresse geht nicht – ")


@ROUTES
def test_a_failed_pick_is_german(german, item, prefix, monkeypatch):
    monkeypatch.setattr(covers, "_download_to_item", AsyncMock(return_value=None))
    monkeypatch.setattr(covers, "search_covers", AsyncMock(return_value=provider_result.no_match("google")))
    resp = german.post(prefix.format(item) + "/cover-select",
                       data={"url": "https://covers.openlibrary.org/b/id/1-L.jpg"})
    assert _toast(resp) == "Das Cover konnte nicht heruntergeladen werden"


def test_removing_and_dismissing_are_german(german, item):
    assert _toast(german.post(f"/api/items/{item}/cover-remove")) == "Cover entfernt"
    assert _toast(german.post(f"/api/covers/review/{item}/dismiss")) == "Als nicht verfügbar markiert"


@pytest.mark.parametrize("media_type, words", [
    ("dvd", "Die Cover-Suche für DVDs braucht einen TMDb-API-Schlüssel"),
    ("video_game", "Die Cover-Suche für Videospiele braucht eine Client-ID"),
])
def test_a_picker_without_a_key_says_so_in_german(german, db, media_type, words):
    item_id = _insert_item(db, title="Dune", isbn=None, media_type=media_type)
    db.commit()
    assert words in german.get(f"/api/items/{item_id}/cover-search").text


def _answer(url, **kwargs):
    return httpx.Response(kwargs.pop("status", 200), request=httpx.Request("GET", url), **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize("locale, captions", [
    ("de", {"Google Books · gleiche ISBN", "Open Library · gleiche ISBN"}),
    ("en", {"Google Books · ISBN match", "Open Library · ISBN match"}),
])
async def test_the_captions_of_a_book(monkeypatch, locale, captions):
    async def fetch(client, method, url, **kwargs):
        if "googleapis" in url:
            return _answer(url, json={"items": [{"volumeInfo": {
                "industryIdentifiers": [{"type": "ISBN_13", "identifier": ISBN}],
                "imageLinks": {"thumbnail": "https://books.google.com/cover.jpg"}}}]})
        if url.endswith(f"/isbn/{ISBN}.json"):
            return _answer(url, json={"isbn_13": [ISBN], "covers": [7]})
        return _answer(url, status=404, json={})
    monkeypatch.setattr(book_cover_search.outbound, "fetch", fetch)
    with in_language(locale):
        result = await book_cover_search.search("Dune", None, ISBN, object())
    assert {c["source"] for c in result.payload} == captions


@pytest.mark.asyncio
async def test_the_captions_of_a_title_guess(monkeypatch):
    async def fetch(client, method, url, **kwargs):
        if "googleapis" in url:
            return _answer(url, json={"items": [{"volumeInfo": {
                "imageLinks": {"thumbnail": "https://books.google.com/cover.jpg"}}}]})
        return _answer(url, json={"docs": [{"cover_i": 7}]})
    monkeypatch.setattr(book_cover_search.outbound, "fetch", fetch)
    with in_language("de"):
        result = await book_cover_search.search("Dune", None, None, object())
    assert {c["source"] for c in result.payload} == {
        "Google Books · Ausgabe prüfen", "Open Library · Ausgabe prüfen"}


@pytest.mark.asyncio
async def test_the_captions_of_a_game_and_an_audiobook(monkeypatch):
    monkeypatch.setattr(igdb, "search_game_art", AsyncMock(return_value=provider_result.found("igdb", [
        {"title": "100% %(name)s", "cover_image_id": "a", "artwork_image_ids": ["b"]}])))
    monkeypatch.setattr(audnexus, "lookup", AsyncMock(return_value=provider_result.found(
        "audnexus", {"cover_url": "https://m.media-amazon.com/images/I/a.jpg"})))
    monkeypatch.setattr(covers, "search_book_covers", AsyncMock(return_value=provider_result.no_match("google")))
    game = {"media_type": "video_game", "title": "x", "platform": None}
    audiobook = {"media_type": "audiobook", "title": "x", "authors": None, "isbn": None, "asin": "B08G9PRS1K"}
    with in_language("de"):
        art = await covers.search_covers(game, "x", None, creds={"igdb_client_id": "a", "igdb_client_secret": "b"})
        audible = await covers.search_covers(audiobook, "x", None, creds={})
    assert [c["source"] for c in art.payload] == ["IGDB · 100% %(name)s · Cover", "IGDB · 100% %(name)s · Bild"]
    assert audible.payload[0]["source"] == "Audible · gleiche ASIN"


@pytest.mark.asyncio
async def test_a_caption_is_in_the_language_of_each_reader():
    """The LibraryThing cache outlives a request, so it must hold no caption."""
    def handler(request):
        if request.url.host == "openlibrary.org":
            return httpx.Response(200, json={
                "isbn_13": [ISBN], "languages": [{"key": "/languages/eng"}], "covers": [123]})
        if "librarything" in request.url.host:
            return httpx.Response(200, text=f"<idlist><isbn>{ISBN}</isbn></idlist>")
        return httpx.Response(404)

    librarything.reset_cache()
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            labels = []
            for locale in ("de", "en", "fr"):
                with in_language(locale):
                    found = await librarything.search_covers("9786155420818", "token", client)
                labels.append(found.payload[0]["label"])
    finally:
        librarything.reset_cache()
    assert labels == ["Englisches Cover einer anderen Ausgabe", "English cover from another edition",
                      "Couverture anglaise d’une autre édition"]
