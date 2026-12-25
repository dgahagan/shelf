"""Why an import refused a row, and why a value was refused, in the reader's language."""
import io

import pytest

from app.services import digitization, item_write, rating, reading_imports, write_targets
from tests.conftest import _insert_item, in_language


def _import(client, text, **data):
    resp = client.post("/api/import/csv", files={"file": ("a.csv", io.BytesIO(text.encode()), "text/csv")}, data=data)
    assert resp.status_code == 200, resp.text
    return resp.json()["errors"]


def test_a_refused_row_is_german_and_keeps_its_number(german):
    assert _import(german, "title,authors\nA,x\nB,x\n,x\n") == ["Zeile 4: Titel fehlt"]


def test_the_same_row_in_english(admin_client):
    assert _import(admin_client, "title,authors\nA,x\nB,x\n,x\n") == ["Row 4: missing title"]


@pytest.mark.parametrize("header, column", [("Tags", "tags"), ("Series_Name", "series_name"), ("Title", "title")])
def test_a_long_cell_names_the_column_untranslated(german, header, column):
    row = {"Title": "A", header: "x" * 1001}
    text = ",".join(row) + "\n" + ",".join(row.values()) + "\n"
    assert _import(german, text) == [f"Zeile 2: {column} ist zu lang (höchstens 1000 Zeichen)"]


@pytest.mark.parametrize("cells, message", [
    ("location\nA,Haus / 100% <b>", "Zeile 2: Ort „Haus / 100% <b>“ nicht gefunden"),
    ("manual_value\nA,50% off", "Zeile 2: manual_value „50% off“ ist kein Preis"),
    ("series_position\nA,%(value)s", "Zeile 2: series_position „%(value)s“ ist keine Zahl"),
    ("media_type\nA,video_game,%(x)s", None),
])
def test_a_refused_value_is_shown_as_it_was_typed(german, cells, message):
    if message is None:
        cells, message = "media_type,platform\nA,video_game,%(x)s", "Zeile 2: Unbekannte Spieleplattform: '%(x)s'"
    assert _import(german, "title," + cells + "\n") == [message]


@pytest.mark.parametrize("call, german_text, english", [
    (lambda: reading_imports.normalize_libation({"content_type": "Episode"}),
     "Kein Buch: 'Episode'", "Not a book: 'Episode'"),
    (lambda: reading_imports._libib_media_type("50%d"),
     "Unbekannter Medientyp: '50%d'", "Unknown media type: '50%d'"),
    (lambda: rating.validate("9%"), "Ungültige Bewertung: '9%'", "Invalid rating: '9%'"),
    (lambda: digitization.parse_note("x" * (digitization.NOTE_MAX + 1)),
     f"die Notiz zur Digitalisierung ist länger als {digitization.NOTE_MAX} Zeichen",
     f"digitization note is longer than {digitization.NOTE_MAX} characters"),
])
def test_a_value_a_service_refuses(call, german_text, english):
    for locale, text in (("de", german_text), ("en", english)):
        with in_language(locale), pytest.raises(ValueError) as refused:
            call()
        assert str(refused.value) == text


@pytest.mark.parametrize("fields, german_text, english", [
    ({"location_id": "attic"}, "Ort 'attic' nicht gefunden", "Location 'attic' not found"),
    ({"location_id": 999}, "Ort 999 nicht gefunden", "Location 999 not found"),
    ({"disc_format": "beta"}, "Unbekanntes Disc-Format: 'beta'", "Unknown disc format: 'beta'"),
    ({"digitization": "half"}, "Unbekannter Stand der Digitalisierung: 'half'", "Unknown digitization state: 'half'"),
    ({"reading_status": "%s"}, "Ungültiger Lesestatus: '%s'", "Invalid reading status: '%s'"),
])
def test_a_value_the_item_funnel_refuses(client, db, fields, german_text, english):
    for locale, text in (("de", german_text), ("en", english)):
        with in_language(locale), pytest.raises(write_targets.ItemValueError) as refused:
            item_write.validate_item_fields(db, fields)
        assert str(refused.value) == text


def test_an_edit_with_an_unknown_location_is_refused_in_german(german, db):
    item = _insert_item(db, title="Dune")
    db.commit()
    resp = german.post("/api/items/bulk-update", json={"item_ids": [item], "updates": {"location_id": "999"}})
    assert "Ort 999 nicht gefunden" in resp.text
