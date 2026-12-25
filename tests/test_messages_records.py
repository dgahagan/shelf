"""The messages of audits, labels and duplicates, in the reader's language."""
import json
import re

import pytest

from app.routers import labels
from app.services import copy_labels, duplicates, item_copies, item_merge
from tests.conftest import _insert_item, in_language
from tests.test_audits_actions import _elsewhere


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]["message"]


# ── Audits ────────────────────────────────────────────────────────────────────

def test_a_deleted_audit_says_so_in_german(german, db):
    s = _elsewhere(db)
    url = f"/api/audits/{s['audit']}"
    assert _toast(german.post(f"{url}/resolve", data={"entry_id": "999", "copy_id": "1"})) == (
        "Dieser Scan gehört nicht mehr zu dieser Inventur")
    assert _toast(german.post(f"{url}/resolve", data={"entry_id": s["entry"], "copy_id": "999"})) == (
        "Dieses Exemplar existiert nicht mehr")
    assert german.delete(url).status_code == 200
    assert _toast(german.delete(url)) == "Diese Inventur wurde schon gelöscht"
    assert _toast(german.post(f"{url}/finish")) == "Diese Inventur wurde gelöscht"


def test_a_scan_that_cannot_be_resolved_says_why_in_german(german, db):
    s = _elsewhere(db)
    other = _insert_item(db, title="Other", isbn="9780000400018")
    foreign = item_copies.insert_copy(db, {"item_id": other, "copy_number": 1, "is_primary": 1})
    db.commit()
    url = f"/api/audits/{s['audit']}/resolve"
    entry = {"entry_id": s["entry"]}
    assert "Dieses Exemplar gehört zu einem anderen Eintrag" in german.post(url, data={**entry, "copy_id": foreign}).text
    assert german.post(url, data={**entry, "copy_id": s["second"]}).status_code == 200
    assert "Dieser Scan ist schon geklärt" in german.post(url, data={**entry, "copy_id": s["primary"]}).text


def test_overlong_notes_name_both_numbers(german, db):
    s = _elsewhere(db)
    resp = german.post(f"/api/audits/{s['audit']}/notes", data={"notes": "x" * 2001})
    assert "Notizen dürfen höchstens 2,000 Zeichen lang sein; deine hat 2,001." in resp.text


# ── Labels ────────────────────────────────────────────────────────────────────

def test_a_copy_that_has_a_code_refuses_another_in_german(german, db):
    item = _insert_item(db, title="Dune")
    copy = item_copies.insert_copy(db, {
        "item_id": item, "copy_number": 1, "is_primary": 1, "copy_barcode": "SHF-000001"})
    db.commit()
    resp = german.post(f"/api/items/{item}/copies/{copy}/assign-code")
    assert resp.status_code == 409 and _toast(resp) == "Dieses Exemplar hat schon einen Code"
    resp = german.post(f"/api/items/{item}/copies/999/assign-code")
    assert resp.status_code == 404 and _toast(resp) == "Exemplar nicht gefunden"


@pytest.mark.parametrize("code, note", [
    ("Ä1", "Kein Barcode für diesen Code"), ("X" * 60, "Der Code ist zu lang für einen Barcode")])
def test_a_code_without_a_barcode_says_why_in_german(code, note):
    with in_language("de"):
        cell = labels._label_cell(code, "Dune", 1, copy_labels.PRESETS["avery5160"])
    assert cell["note"] == note


def test_the_label_sheets_have_german_names(german, db):
    assert "Avery L7160 – A4, 21 pro Bogen" in german.get("/labels").text
    item = _insert_item(db, title="Dune")
    item_copies.insert_copy(db, {"item_id": item, "copy_number": 1, "is_primary": 1, "copy_barcode": "SHF-000001"})
    db.commit()
    for page in ("/labels/sheet?scope=all", "/labels/sheet?scope=all&offset=30"):
        text = german.get(page).text
        assert text.count("Avery 5160 – US Letter, 30 pro Bogen") == 2, page
        assert "per sheet" not in text


# ── Duplicates ────────────────────────────────────────────────────────────────

def test_every_field_a_card_can_name_has_a_label():
    groups = set(item_merge.MERGE_GROUPS) - {"cover"}  # the picture has its own line
    assert set(duplicates.FIELD_LABELS) == (item_merge.MERGE_FILLABLE - {"isbn", "upc"}) | {"notes"} | groups
    for name, label in duplicates.FIELD_LABELS.items():
        assert label == name.replace("_", " ").capitalize()


def test_a_card_names_its_fields_in_german(german, db):
    for pages in (412, 420):
        _insert_item(db, title="Dune", isbn=None, page_count=pages, bgg_id=7)
    db.commit()
    shown = re.findall(r'<dt class="inline text-shelf-muted">([^<]+)</dt>', german.get("/duplicates").text)
    assert {"Seitenzahl:", "BGG-ID:"} <= set(shown)


@pytest.mark.parametrize("ids, message", [
    ([1], "Wähle mindestens zwei Datensätze"),
    (list(range(1, duplicates.MAX_IDS + 2)), "Zu viele Datensätze in einer Gruppe"),
    ([998, 999], "Einer dieser Datensätze existiert nicht mehr – lade die Seite neu"),
    ("x", "Ungültige Anfrage"),
])
def test_a_refused_dismissal_is_german(german, ids, message):
    resp = german.post("/api/duplicates/dismiss", json={"item_ids": ids})
    assert resp.json() == {"ok": False, "message": message}
