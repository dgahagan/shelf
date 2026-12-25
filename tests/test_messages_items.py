"""The messages after adding, scanning and changing an item, in the reader's language."""
import json
from unittest.mock import patch

import pytest

from app.routers import items_common, items_scan_modes
from app.services import detect, provider_result, upcitemdb
from tests.conftest import _insert_item, in_language

ODD_TITLES = ["100% %(title)s", '"Quoted" title', "<b>Bold</b>"]


def _toast(resp):
    assert resp.status_code == 200, resp.text
    return json.loads(resp.headers["HX-Trigger"])["showToast"]


def _add(client, title, **data):
    return client.post("/api/items/manual", data={"title": title, "media_type": "dvd", **data})


def test_a_manual_add_is_german(german):
    resp = _add(german, "Dune")
    assert _toast(resp) == {"message": "Hinzugefügt: Dune", "type": "success"}
    assert "DVD / Blu-ray, von Hand eingetragen" in resp.text


@pytest.mark.parametrize("language, line", [
    ("it", "DVD / Blu-ray · inserimento manuale"), ("fr", "DVD / Blu-ray · ajout manuel"),
    ("zh_Hans", "DVD / 蓝光 · 手动添加")])
@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_a_manual_add_is_whole_in_every_language(admin_client, language, line, mode):
    """The sentence of its own must not leave a language with the English word (codex-B2)."""
    admin_client.post("/api/account/language", data={"language": language})
    assert line in _add(admin_client, "Dune", mode=mode).text


def test_a_manual_wish_is_german(german):
    assert _toast(_add(german, "Dune", mode="wishlist"))["message"] == "Zur Wunschliste hinzugefügt: Dune"


@pytest.mark.parametrize("language, mode, expected", [
    ("de", "add", "Hinzugefügt: Dune – das Cover konnte nicht gespeichert werden"),
    ("de", "wishlist", "Zur Wunschliste hinzugefügt: Dune – das Cover konnte nicht gespeichert werden"),
    ("", "add", "Added: Dune — cover could not be saved"),
    ("", "wishlist", "Added to wishlist: Dune — cover could not be saved"),
])
def test_a_manual_add_says_that_its_cover_failed(admin_client, language, mode, expected):
    admin_client.post("/api/account/language", data={"language": language})
    with patch("app.routers.items.covers.save_uploaded_cover", side_effect=OSError("disk full")):
        resp = admin_client.post(
            "/api/items/manual", data={"title": "Dune", "media_type": "dvd", "mode": mode},
            files={"cover": ("c.jpg", b"x" * 200, "image/jpeg")})
    assert _toast(resp) == {"message": expected, "type": "warning"}


def test_a_status_change_names_the_status_in_german(german, db):
    item = _insert_item(db, title="Dune")
    db.commit()
    url = f"/api/items/{item}/reading-status"
    assert _toast(german.post(url, data={"status": "read"}))["message"] == "Status: Gelesen"
    assert _toast(german.post(url, data={"status": ""}))["message"] == "Status: Entfernt"


@pytest.mark.parametrize("language, added, trashed", [
    ("de", "Hinzugefügt: ", "In den Papierkorb gelegt: "), ("", "Added: ", "Moved to Trash: ")])
@pytest.mark.parametrize("title", ODD_TITLES)
def test_a_title_arrives_as_it_was_typed(admin_client, db, language, added, trashed, title):
    admin_client.post("/api/account/language", data={"language": language})
    assert _toast(_add(admin_client, title))["message"] == added + title
    item = db.execute("SELECT id FROM items WHERE title = ?", (title,)).fetchone()["id"]
    assert _toast(admin_client.delete(f"/api/items/{item}"))["message"] == trashed + title


@pytest.mark.parametrize("url, provider", [
    ("/api/board-games/search?q=catan", "BoardGameGeek"),
    ("/api/games/search?q=zelda", "IGDB"),
    ("/api/dvds/search?q=dune", "TMDb"),
])
def test_a_missing_key_links_to_settings_by_its_german_name(german, monkeypatch, url, provider):
    monkeypatch.setattr("app.config.BASE_PATH", "/shelf")
    text = german.get(url).text
    assert provider in text and "nicht eingerichtet. Trage" in text
    assert ('<a href="/shelf/settings" class="text-shelf-accent2 underline">Einstellungen</a> ein.</p>') in text


def test_a_missing_key_reads_as_before_in_english(admin_client):
    assert admin_client.get("/api/games/search?q=zelda").text == (
        '<p class="text-sm text-shelf-error">IGDB credentials not configured. Add them in '
        '<a href="/settings" class="text-shelf-accent2 underline">Settings</a>.</p>')


@pytest.mark.parametrize("locale, two, four, five", [
    ("de", "A und B", "A, B, C und 1 weiterer Ort", "A, B, C und 2 weitere Orte"),
    ("en", "A and B", "A, B, C and 1 more", "A, B, C and 2 more"),
])
def test_the_places_of_the_copies(locale, two, four, five):
    def places(names):
        return items_scan_modes._format_copy_places([{"location_name": n} for n in names])
    with in_language(locale):
        assert (places("AB"), places("ABCD"), places("ABCDE")) == (two, four, five)
        assert places(["50% %(count)s", "B"]).startswith("50% %(count)s ")


def test_a_restored_wish_says_so_in_german():
    with in_language("de"):
        header = items_common._added_toast("Dune", "restored", "wishlist")
    assert json.loads(header)["showToast"]["message"] == "Aus dem Papierkorb wiederhergestellt: Dune"


# ── Why Shelf chose another type than the reader ──────────────────────────────

@pytest.mark.parametrize("kind, hint, title, category, german_text, english", [
    ("isbn", "book", None, None, "Der ISBN-Barcode bestätigt deine Auswahl „Buch“.",
     "Hint 'Book' confirmed by ISBN barcode."),
    ("isbn", "video_game", None, None, "Ein ISBN-Barcode steht für ein Buch – statt „Videospiel“ als Buch eingeordnet.",
     "ISBN barcodes are books — overriding the 'Video Game' hint to Book."),
    ("isbn", None, None, None, "ISBN-Barcode – als Buch eingeordnet.", "ISBN barcode — filed as Book."),
    ("upc", None, "Kind of Blue Audio CD", None, "Der Titel enthält die Audio-Angabe „Audio CD“ – als CD eingeordnet.",
     "Title carries a 'Audio CD' audio tag — filed as CD."),
    ("upc", None, None, "Music CDs 100% <b>", "Die Kategorie „Music CDs 100% <b>“ steht für Musik-CDs – als CD eingeordnet.",
     "Category 'Music CDs 100% <b>' names music CDs — filed as CD."),
    ("upc", "video_game", None, None,
     "Weder Barcode noch Produktdaten sprechen dagegen – deine Auswahl „Videospiel“ bleibt.",
     "Nothing in the barcode or the product record said otherwise — kept your 'Video Game' choice."),
])
def test_the_reason_for_a_detected_type(kind, hint, title, category, german_text, english):
    for locale, text in (("de", german_text), ("en", english)):
        with in_language(locale):
            assert detect.detect_media_type(kind, hint, title, category).reason == text


def test_a_scan_that_overrides_the_type_says_so_in_german(german, monkeypatch):
    async def product(upc, client):
        return provider_result.found("upcitemdb", {"title": "Tom [DVD]", "category": None, "brand": None, "images": []})

    monkeypatch.setattr(upcitemdb, "lookup", product)
    text = german.post("/api/scan", data={"isbn": "085391163121", "media_type": "video_game"}).text
    assert "Der Titel enthält die Formatangabe „[DVD]“ – als DVD / Blu-ray eingeordnet." in text
