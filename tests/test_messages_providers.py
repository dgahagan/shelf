"""The key tests, the syncs and the Hardcover push, in the reader's language."""
import asyncio
import json
import logging

import httpx
import pytest

from app.services import (bgg, googlebooks, hardcover, igdb, integration_url, komga_libraries, komga_sync,
                          outbound, provider_result, romm_client, romm_sync, tmdb, vision)
from tests.conftest import _insert_item, in_language
from tests.test_abs_sync_keeps_values import _record, _run, _seed
from tests.test_hardcover_push_state import _Fake, _linked, _user_with_token

ISBN = "9780306406157"


def _in(locale, coroutine):
    with in_language(locale):
        return asyncio.run(coroutine)


# ── The key tests ─────────────────────────────────────────────────────────────

@pytest.fixture
def answers(monkeypatch):
    """Every provider answers with this status and JSON body."""
    answer = {"status": 200, "body": {}}

    async def fetch(client, method, url, **kwargs):
        return httpx.Response(answer["status"], json=answer["body"], request=httpx.Request(method, url))

    async def token(*args, **kwargs):
        return provider_result.found("igdb", "token") if answer["status"] != 401 else (
            provider_result.rejected("igdb", status=401))

    async def graphql(query, variables=None, token=None, client=None):
        return provider_result.found("hardcover", {"me": answer["body"].get("me")})

    async def game(bgg_id, token, client, **kwargs):
        return (provider_result.found("bgg", {}) if answer["status"] == 200
                else provider_result.rejected("bgg", status=401))

    monkeypatch.setattr(outbound, "fetch", fetch)
    monkeypatch.setattr(igdb, "_get_token", token)
    monkeypatch.setattr(hardcover, "_graphql_outcome", graphql)
    monkeypatch.setattr(bgg, "lookup_game", game)
    return answer


TESTS = {
    "google": lambda: googlebooks.test_connection("key"),
    "igdb": lambda: igdb.test_credentials("a", "b", None),
    "tmdb": lambda: tmdb.test_key("key", None),
    "bgg": lambda: bgg.test_token("key", None),
    "hardcover": lambda: hardcover.test_connection("key"),
}


@pytest.mark.parametrize("provider, status, body, german_text, english", [
    ("google", 200, {}, "Mit Google Books verbunden", "Connected to Google Books"),
    ("google", 400, {}, "Google Books hat den API-Schlüssel abgelehnt", "Google Books rejected the API key"),
    ("google", 503, {}, "Google Books antwortete mit HTTP 503", "Google Books returned HTTP 503"),
    ("igdb", 200, {}, "Mit IGDB verbunden", "Connected to IGDB successfully"),
    ("igdb", 401, {}, "Anmeldung fehlgeschlagen – prüfe Client-ID und Client-Secret",
     "Authentication failed — check Client ID and Secret"),
    ("igdb", 500, {}, "Abfrage bei IGDB fehlgeschlagen: HTTP 500", "IGDB query failed: HTTP 500"),
    ("tmdb", 200, {"total_results": 1}, "Schlüssel ist gültig (1 Treffer)", "Key is valid (1 result)"),
    ("tmdb", 200, {"total_results": 2}, "Schlüssel ist gültig (2 Treffer)", "Key is valid (2 results)"),
    ("tmdb", 401, {}, "Ungültiger API-Schlüssel", "Invalid API key"),
    ("bgg", 200, {}, "Das BGG-Token funktioniert", "BGG token works"),
    ("bgg", 401, {}, "BGG hat das Token abgelehnt", "BGG rejected the token"),
    ("hardcover", 200, {"me": []}, "Ungültiges Token oder keine Verbindung", "Invalid token or connection failed"),
])
def test_a_key_test(answers, provider, status, body, german_text, english):
    answers.update(status=status, body=body)
    assert _in("de", TESTS[provider]())["message"] == german_text
    assert _in("en", TESTS[provider]())["message"] == english


def test_a_connected_hardcover_account_names_the_user(answers):
    answers["body"] = {"me": {"id": 1, "username": "ann"}}
    assert _in("de", TESTS["hardcover"]()) == {"ok": True, "username": "ann", "user_id": 1}


# ── The Hardcover push ────────────────────────────────────────────────────────

@pytest.fixture
def books(admin_user, db, monkeypatch):
    """One book Hardcover takes, one it does not know, one it refuses."""
    uid = _user_with_token(admin_user)
    ids = {"9780441013593": 3, "9780441013609": None, "9780441013616": 4}
    items = [_insert_item(db, title=f"Book {i}", isbn=isbn, reading_status="read", state_user=uid)
             for i, isbn in enumerate(ids)]
    db.commit()

    async def find(isbn, token, client):
        return ids[isbn]

    async def graphql(query, variables=None, token=None, client=None):
        if "insert_user_book" in query:
            taken = 3 in (variables or {}).values() or "book_id: 3" in query
            return provider_result.found("hardcover", {"insert_user_book": {"id": 88} if taken else None})
        data = {"me": [{"id": 1}]} if "me {" in query else {"user_books": []}
        return provider_result.found("hardcover", data)

    monkeypatch.setattr(hardcover, "find_book_id_by_isbn", find)
    monkeypatch.setattr(hardcover, "_graphql_outcome", graphql)
    return items


def _events(resp):
    return [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]


@pytest.mark.parametrize("language, refused", [
    ("", "Failed to add book to Hardcover"),
    ("de", "Das Buch konnte nicht zu Hardcover hinzugefügt werden"),
])
def test_the_export_counts_the_same_in_every_language(admin_client, books, language, refused):
    admin_client.post("/api/account/language", data={"language": language})
    events = _events(admin_client.get("/api/hardcover/export/stream"))
    done = events[-1]
    assert (done["type"], done["pushed"], done["not_found"], done["errors"]) == ("done", 1, 1, 1)
    assert [e["status"] for e in events if e["type"] == "progress"] == ["added", "not found", refused]


def test_a_refused_push_is_german_on_the_page_and_english_in_the_log(german, books, caplog):
    with caplog.at_level(logging.WARNING):
        answer = german.post(f"/api/hardcover/push/{books[2]}").json()
    assert (answer["ok"], answer["message"]) == (False, "Das Buch konnte nicht zu Hardcover hinzugefügt werden")
    assert "Failed to add book to Hardcover" in caplog.text
    assert german.post(f"/api/hardcover/push/{books[1]}").json()["message"] == "Buch auf Hardcover nicht gefunden"


def test_the_refusal_of_a_film_is_german(german, admin_user, monkeypatch):
    item = _linked(_user_with_token(admin_user), media_type="dvd")
    _Fake(monkeypatch)
    assert german.post(f"/api/hardcover/push/{item}").json()["message"] == (
        "Nur Bücher können an Hardcover gesendet werden")


# ── The syncs ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("clean, error, name", [
    (komga_sync.clean_url, komga_libraries.KomgaError, "Komga"), (romm_sync.clean_url, romm_client.RomMError, "RomM")])
def test_an_address_without_http(clean, error, name):
    for locale, text in (("de", f"Die {name}-URL muss mit http:// oder https:// beginnen"),
                         ("en", f"{name} URL must use http:// or https://")):
        with in_language(locale), pytest.raises(error) as refused:
            clean("nas.local")
        assert str(refused.value) == text


def test_the_shared_address_check():
    with in_language("de"):
        assert integration_url.validate_http_url("ftp://x") == "Die URL muss mit http:// oder https:// beginnen"
        assert integration_url.validate_http_url("http://a b") == "Ungültige URL"


def test_a_stream_that_cannot_start_answers_a_german_frame(german):
    for path, text in (("/api/sync/audiobookshelf/stream", "URL und Token erforderlich"),
                       ("/api/valuate/stream", "ISBNdb-API-Schlüssel nicht eingerichtet")):
        resp = german.get(path)
        assert resp.status_code == 200, path
        assert _events(resp) == [{"type": "error", "message": text}]


@pytest.mark.parametrize("locale, conflict, untitled", [
    ("de", "ISBN-Konflikt mit Shelf-Eintrag {} – 100% %(id)s ({})", "Titel fehlt – Audiobookshelf-Eintrag li_2"),
    ("en", "ISBN conflict with Shelf item {} — 100% %(id)s ({})", "Missing title — Audiobookshelf item li_2"),
])
def test_an_item_the_audiobookshelf_sync_skips(db, caplog, locale, conflict, untitled):
    _seed(db, isbn=ISBN)
    twin = _seed(db, abs_id=None, title="Twin", isbn=ISBN, media_type="ebook")
    shown = []

    async def on_progress(current, total, title, status):
        shown.append((title, status))

    with in_language(locale), caplog.at_level(logging.WARNING):
        _run(_record("li_1", "100% %(id)s", ebook=True), _record("li_2", ""), on_progress=on_progress)
    assert shown == [(conflict.format(twin, ISBN), "skipped"), (untitled, "skipped")]
    assert f"ISBN {ISBN} already belongs to Shelf item" in caplog.text  # the log stays English


def test_a_failed_rom_page_is_logged_in_english_and_counted(monkeypatch, caplog):
    async def platforms(client, server, token):
        return [{"id": "1", "rom_count": 1}]

    def handler(request):
        return httpx.Response(404)

    real = httpx.AsyncClient
    monkeypatch.setattr(romm_sync.romm_client, "fetch_platforms", platforms)
    monkeypatch.setattr(romm_sync, "configuration", lambda: {
        "url": "http://romm", "token": "t", "excluded": set()})
    monkeypatch.setattr(romm_sync.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler)))
    with caplog.at_level(logging.ERROR):
        stats = _in("de", romm_sync.sync())
    assert stats["errors"] == 1
    assert "RomM returned HTTP 404 while listing ROMs" in caplog.text


@pytest.mark.parametrize("status, text", [
    (400, "Die OpenAI-API hat die Anfrage abgelehnt (HTTP 400): 100% %(code)s"),
    (500, "Fehler der OpenAI-API (HTTP 500) – versuche es noch einmal"),
])
def test_a_refused_photo_analysis_is_german(monkeypatch, status, text):
    real = httpx.AsyncClient
    answer = httpx.Response(status, json={"error": {"message": "100% %(code)s"}})
    monkeypatch.setattr(vision.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(lambda request: answer)))
    with pytest.raises(vision.VisionError) as refused:
        _in("de", vision._detect_openai([(b"x", "image/jpeg")], {"openai_api_key": "k"}))
    assert str(refused.value) == text
