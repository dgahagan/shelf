"""The native copy-note field: exact-copy edits, omission, safety and round trips."""

from html import unescape
import re

import pytest

from app.services import item_copies, item_write
from tests.conftest import _insert_item, _insert_location


@pytest.fixture
def noted_copy(db):
    location = _insert_location(db, "Notes shelf")
    item = _insert_item(db, title="Noted copies", isbn=None, location_id=location)
    first = item_copies.insert_copy(db, {
        "item_id": item, "copy_number": 1, "is_primary": 1,
        "location_id": location, "notes": "Primary inscription",
    })
    second = item_copies.insert_copy(db, {
        "item_id": item, "copy_number": 2, "location_id": location,
        "condition": "Collector's own grade", "acquired_date": "2020-05-06",
        "acquisition_source": "Gift", "acquisition_price": 0,
        "provenance": "Original owner", "position_order": 7,
        "missing_since": "2026-01-02", "notes": "Old note",
    })
    db.commit()
    return {"item": item, "first": first, "copy": second, "location": location}


def _row(db, copy_id):
    return dict(db.execute("SELECT * FROM item_copies WHERE id = ?", (copy_id,)).fetchone())


def _form(seed):
    return {
        "location_id": str(seed["location"]), "condition": "Collector's own grade",
        "acquired_date": "2020-05-06", "acquisition_source": "Gift",
        "acquisition_price": "0", "provenance": "Original owner", "copy_barcode": "",
    }


def _url(seed):
    return f"/api/items/{seed['item']}/copies/{seed['copy']}"


def _textarea(text):
    match = re.search(r'<textarea\b[^>]*name="notes"[^>]*>(.*?)</textarea>', text, re.S)
    assert match, "the edit panel must carry the notes textarea"
    # HTML ignores exactly one LF after a textarea opening tag. The fixed
    # markup LF must not consume the first LF of a stored note instead.
    return unescape(match[1].removeprefix("\n")).replace("\r\n", "\n").replace("\r", "\n")


@pytest.mark.parametrize("client_name", ["admin_client", "editor_client"])
def test_notes_save_only_to_the_selected_copy(request, client_name, db, noted_copy):
    client = request.getfixturevalue(client_name)
    seed = noted_copy
    before = _row(db, seed["copy"])
    other = _row(db, seed["first"])
    note = "Signed by the author\nLoose endpaper — keep this copy"
    response = client.post(_url(seed), data={**_form(seed), "notes": note})
    assert response.status_code == 200
    after = _row(db, seed["copy"])
    assert after["notes"] == note
    for field in ("location_id", "condition", "acquired_date", "acquisition_source",
                  "acquisition_price", "provenance", "position_order", "missing_since", "is_primary"):
        assert after[field] == before[field]
    assert _row(db, seed["first"]) == other
    assert 'class="whitespace-pre-wrap wrap-anywhere"' in response.text
    assert note in response.text


def test_panel_round_trips_escaped_multiline_notes(editor_client, db, noted_copy):
    note = '</textarea><script>alert("not markup")</script>\nSecond line & more'
    item_copies.update_copy(db, noted_copy["copy"], {"notes": note})
    db.commit()
    html = editor_client.get(_url(noted_copy) + "/edit").text
    assert _textarea(html) == note
    assert 'for="copy-notes-' in html and 'maxlength="10000"' in html
    assert '<script>alert("not markup")</script>' not in html
    collapsed = editor_client.get(f"/api/items/{noted_copy['item']}/copies").text
    assert "&lt;/textarea&gt;" in collapsed
    assert '<script>alert("not markup")</script>' not in collapsed


@pytest.mark.parametrize("note", ["", "  \n\t "])
def test_explicit_empty_notes_clear(editor_client, db, noted_copy, note):
    response = editor_client.post(_url(noted_copy), data={**_form(noted_copy), "notes": note})
    assert response.status_code == 200
    assert _row(db, noted_copy["copy"])["notes"] is None
    assert _row(db, noted_copy["first"])["notes"] == "Primary inscription"


@pytest.mark.parametrize("line_ending", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
def test_leading_blank_line_survives_an_unrelated_form_edit(editor_client, db, noted_copy, line_ending):
    note = line_ending + "Imported inscription" + line_ending
    item_copies.update_copy(db, noted_copy["copy"], {"notes": note})
    db.commit()
    value = _textarea(editor_client.get(_url(noted_copy) + "/edit").text)
    assert value == "\nImported inscription\n"
    response = editor_client.post(_url(noted_copy), data={
        **_form(noted_copy), "condition": "Changed condition only", "notes": value,
    })
    assert response.status_code == 200
    assert _row(db, noted_copy["copy"])["notes"] == note


def test_old_panel_omission_preserves_notes(editor_client, db, noted_copy):
    note = "  Imported text with trailing space \n"
    item_copies.update_copy(db, noted_copy["copy"], {"notes": note})
    db.commit()
    response = editor_client.post(_url(noted_copy), data=_form(noted_copy))
    assert response.status_code == 200
    assert _row(db, noted_copy["copy"])["notes"] == note


def test_unchanged_long_legacy_note_survives_an_unrelated_edit(editor_client, db, noted_copy):
    note = "  " + "x" * 10001 + "\n"
    item_copies.update_copy(db, noted_copy["copy"], {"notes": note})
    db.commit()
    form = {**_form(noted_copy), "condition": "A different grade", "notes": note}
    response = editor_client.post(_url(noted_copy), data=form)
    assert response.status_code == 200
    row = _row(db, noted_copy["copy"])
    assert row["notes"] == note
    assert row["condition"] == "A different grade"


def test_notes_at_the_input_limit_save(editor_client, db, noted_copy):
    note = "x" * 10000
    assert editor_client.post(_url(noted_copy), data={**_form(noted_copy), "notes": note}).status_code == 200
    assert _row(db, noted_copy["copy"])["notes"] == note


def test_over_limit_refusal_is_visible_and_atomic(editor_client, db, noted_copy):
    before = _row(db, noted_copy["copy"])
    response = editor_client.post(_url(noted_copy), data={
        **_form(noted_copy), "condition": "Must not save", "notes": "x" * 10001,
    })
    assert response.status_code == 400
    assert "10,000" in response.text
    assert "HX-Trigger" in response.headers
    assert _row(db, noted_copy["copy"]) == before


def test_cancel_does_not_write_notes(editor_client, db, noted_copy):
    before = _row(db, noted_copy["copy"])
    assert editor_client.get(_url(noted_copy) + "/edit").status_code == 200
    assert editor_client.get(f"/api/items/{noted_copy['item']}/copies").status_code == 200
    assert _row(db, noted_copy["copy"]) == before


@pytest.mark.parametrize("typed", ["Typed but not saved\nSecond line <&>", ""])
def test_assign_code_preserves_unsaved_notes_but_does_not_save_them(editor_client, db, noted_copy, typed):
    response = editor_client.post(_url(noted_copy) + "/assign-code", data={
        **_form(noted_copy), "notes": typed,
    })
    assert response.status_code == 200
    assert _textarea(response.text) == typed
    row = _row(db, noted_copy["copy"])
    assert row["notes"] == "Old note"
    assert row["copy_barcode"].startswith("SHF-")
    editor_client.get(f"/api/items/{noted_copy['item']}/copies")
    assert _row(db, noted_copy["copy"])["notes"] == "Old note"


def test_wrong_item_copy_pair_cannot_change_notes(editor_client, db, noted_copy):
    other = _insert_item(db, title="Other item", isbn=None)
    db.commit()
    response = editor_client.post(f"/api/items/{other}/copies/{noted_copy['copy']}",
                                  data={**_form(noted_copy), "notes": "Must not save"})
    assert response.status_code == 404
    assert _row(db, noted_copy["copy"])["notes"] == "Old note"


@pytest.mark.parametrize("trashed", ["copy", "item"])
def test_trashed_targets_cannot_change_notes(editor_client, db, noted_copy, trashed):
    db.execute("BEGIN IMMEDIATE")
    if trashed == "copy":
        item_copies.trash_copy(db, noted_copy["copy"])
    else:
        item_write.trash_item(db, noted_copy["item"])
    db.commit()
    response = editor_client.post(_url(noted_copy), data={**_form(noted_copy), "notes": "Must not save"})
    assert response.status_code == 404
    assert _row(db, noted_copy["copy"])["notes"] == "Old note"


def test_viewer_cannot_open_or_save_copy_notes(viewer_client, db, noted_copy):
    assert viewer_client.get(_url(noted_copy) + "/edit").status_code == 403
    assert viewer_client.post(_url(noted_copy), data={**_form(noted_copy), "notes": "No"}).status_code == 403
    assert _row(db, noted_copy["copy"])["notes"] == "Old note"


def test_bad_csrf_cannot_change_notes(editor_client, db, noted_copy):
    response = editor_client.post(_url(noted_copy), data={**_form(noted_copy), "notes": "No"},
                                  headers={"X-CSRF-Token": "incorrect"})
    assert response.status_code == 403
    assert _row(db, noted_copy["copy"])["notes"] == "Old note"


def test_primary_seam_failure_rolls_back_the_note(editor_client, db, noted_copy, monkeypatch):
    before = _row(db, noted_copy["first"])

    def refuse(*args, **kwargs):
        raise ValueError("Seam write refused")

    monkeypatch.setattr(item_write, "update_item_fields", refuse)
    response = editor_client.post(f"/api/items/{noted_copy['item']}/copies/{noted_copy['first']}",
                                  data={**_form(noted_copy), "notes": "Uncommitted note"})
    assert response.status_code == 400
    assert "HX-Trigger" in response.headers
    assert _row(db, noted_copy["first"]) == before
