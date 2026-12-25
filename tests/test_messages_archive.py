"""The archive import's report, in the reader's language."""
import io
import json

import pytest

from app.database import get_db
from app.routers import archive as archive_routes
from app.services import archive_messages, item_copies
from app.services.archive import plan_archive, read_archive
from tests.conftest import _insert_item, in_language
from tests.test_archive import _plan_and_apply, _write_zip, _zip_for

TITLE = 'Gödel & "Bach" 100% %(id)s <b>'


def _item(ref=1, **fields):
    return {"id": ref, "title": TITLE, "media_type": "book", **fields}


def _errors(db, tmp_path, library, locale="de"):
    """The errors the preview and the import report."""
    with in_language(locale):
        plan, report = _plan_and_apply(db, _zip_for(tmp_path, library))
    return plan["summary"]["errors"], report["errors"]


# ── English stays what it was ─────────────────────────────────────────────────

@pytest.mark.parametrize("built, english", [
    (lambda m: m.record(4, m.missing_title()), "Archive item 4: missing title"),
    (lambda m: m.record(4, "why", TITLE), f"Archive item 4 ({TITLE!r}): why"),
    (lambda m: m.record(4, m.cover_not_installed("why"), None), "Archive item 4: cover not installed — why"),
    (lambda m: m.platform_not_a_slug(5), "its game platform 5 is not a platform slug"),
    (lambda m: m.platform_unknown("x%"), "unknown game platform 'x%'"),
    (lambda m: m.platform_needs_admin("x"), "unknown game platform 'x' — a server admin must add this platform"),
    (lambda m: m.location_not_a_name("[1]"), "its location [1] is not a location name"),
    (lambda m: m.same_book(m.untitled(), "B"),
     "'(untitled)' becomes the same book as 'B' once its retired media type is canonicalised, "
     "and both cannot occupy one identity — importing 'B' only"),
    (lambda m: m.without_isbn("12"), "imported without its ISBN — '12' is not a valid ISBN"),
    (lambda m: m.without_asin("12"), "imported without its ASIN — '12' is not a valid ASIN"),
    (lambda m: m.copy_without_barcode(2, "B1", 7), "copy 2 imported without barcode 'B1' — already used by item 7"),
    (lambda m: m.copy_without_barcode(2, "B1", None),
     "copy 2 imported without barcode 'B1' — already used by another library on this server"),
    (lambda m: m.trashed_now("soon"), "moved to Trash as of now — its deletion date 'soon' is not a valid past date"),
    (lambda m: m.copy_trashed_now(2), "copy 2 moved to Trash as of now — its deletion date is not a valid past date"),
    (lambda m: m.checkout(4, m.missing_borrower()), "Checkout for archive item 4: missing borrower name"),
    (lambda m: m.checkout(4, m.not_in_this_library()), "Checkout for archive item 4: not in this library"),
    (lambda m: m.reads(4, "why"), "reads for archive item 4: why"),
    (lambda m: m.valuation_failed("why"), "valuation_history: not merged — why"),
    (lambda m: m.valuation_kept(3),
     "valuation_history: 3 row(s) not merged — local valuation history already exists"),
])
def test_the_english_sentence(built, english):
    assert built(archive_messages) == english
    with in_language("de"):
        assert built(archive_messages) != english


# ── German, from the preview and from the import ──────────────────────────────

def test_a_missing_title_reads_the_same_in_preview_and_import(db, tmp_path):
    assert _errors(db, tmp_path, {"items": [{"id": 1, "title": " "}]}) == (
        ["Archiveintrag 1: Titel fehlt"], ["Archiveintrag 1: Titel fehlt"])


def test_an_unknown_platform_and_a_bad_location(db, tmp_path):
    library = {"items": [
        _item(1, media_type="video_game", platform="nope%s"),
        _item(2, location=[1]),
    ]}
    expected = [f"Archiveintrag 1 ({TITLE!r}): unbekannte Spieleplattform 'nope%s'",
                f"Archiveintrag 2 ({TITLE!r}): der Ort [1] ist kein Name eines Ortes"]
    assert _errors(db, tmp_path, library) == (expected, expected)


def _with_barcode(barcode="B-1"):
    return {"items": [_item(1, owned=1, copies=[
        {"copy_number": 1, "is_primary": 1, "copy_barcode": barcode}])]}


@pytest.mark.parametrize("locale, sentence", [
    ("de", "Exemplar 1 ohne Barcode 'B-1' importiert – er gehört schon zu Eintrag {}"),
    ("en", "copy 1 imported without barcode 'B-1' — already used by item {}"),
])
def test_a_barcode_another_item_holds(db, tmp_path, locale, sentence):
    holder = _insert_item(db, title="Holder", isbn=None)
    item_copies.add_copy(db, holder, {"copy_barcode": "B-1"})
    db.commit()
    _, applied = _errors(db, tmp_path, _with_barcode(), locale)
    assert len(applied) == 1
    assert applied[0].endswith(f"({TITLE!r}): " + sentence.format(holder))


def test_a_barcode_another_library_holds_does_not_name_the_item(db, admin_user, tmp_path):
    from app import household
    from tests.test_library_switch import _second_library
    _second_library((admin_user, "owner"))
    with household.household_scope(2), get_db() as theirs:
        holder = _insert_item(theirs, title="Secret", isbn=None, household_id=2)
        item_copies.add_copy(theirs, holder, {"copy_barcode": "B-1"})
    _, applied = _errors(db, tmp_path, _with_barcode())
    assert applied == [f"Archiveintrag 1 ({TITLE!r}): Exemplar 1 ohne Barcode 'B-1' importiert – "
                       "er gehört schon zu einer anderen Bibliothek auf diesem Server"]


def test_a_loan_without_a_person_and_a_bad_isbn(db, tmp_path):
    library = {"items": [_item(1, isbn="12")], "checkouts": [{"item_id": 1, "borrower": ""}]}
    _, applied = _errors(db, tmp_path, library)
    assert applied == [f"Archiveintrag 1 ({TITLE!r}): ohne ISBN importiert – '12' ist keine gültige ISBN",
                       "Ausleihe zu Archiveintrag 1: der Name der Person fehlt"]


# ── The two refusals of the route ─────────────────────────────────────────────

def test_an_expired_preview(german):
    resp = german.post("/api/import/archive/apply", data={"upload_id": "0" * 32, "mode": "skip"})
    assert "Die Vorschau ist abgelaufen – lade das Archiv noch einmal hoch." in resp.text


@pytest.mark.parametrize("path", ["/api/import/archive", "/api/import/archive/plan"])
def test_an_archive_that_is_too_large(german, monkeypatch, path):
    monkeypatch.setattr(archive_routes, "MAX_IMPORT_UPLOAD_SIZE", 1024 * 1024)
    resp = german.post(path, files={"file": ("a.zip", io.BytesIO(b"x" * (1024 * 1024 + 1)), "application/zip")},
                       data={"mode": "skip"})
    assert "Das Archiv ist zu groß (höchstens 1 MB)." in resp.text


def test_the_preview_a_person_asked_for_is_in_their_language(german, tmp_path):
    path = _write_zip(tmp_path / "a.zip", [], library=json.dumps({"items": [{"id": 1}]}))
    resp = german.post("/api/import/archive/plan", data={"mode": "skip"},
                       files={"file": ("a.zip", io.BytesIO(path.read_bytes()), "application/zip")})
    assert "Archiveintrag 1: Titel fehlt" in resp.text
    with read_archive(path) as reader, get_db() as db:
        assert plan_archive(db, reader)["summary"]["errors"] == ["Archive item 1: missing title"]
