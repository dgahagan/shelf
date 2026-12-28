"""Previewing a retailer edition cannot file, promote, link or move an item."""

import pytest

from app import household
from app.database import get_db
from app.services.retail_book import Match, Review, review
from tests.conftest import _insert_item

RETAIL = "2928377166533"
ISBN = "9780306406157"


def _preview(db, scanned=RETAIL, isbn=ISBN):
    before = tuple(db.iterdump())
    changes = db.total_changes
    with_transaction = db.in_transaction
    statements = []
    db.set_trace_callback(statements.append)
    try:
        result = review(db, scanned=scanned, isbn=isbn)
    finally:
        db.set_trace_callback(None)
        assert all(sql.lstrip().upper().startswith("SELECT ") for sql in statements)
        assert db.total_changes == changes and tuple(db.iterdump()) == before
        assert db.in_transaction == with_transaction
    assert statements
    return result


@pytest.mark.parametrize("scanned,canonical", [(RETAIL, RETAIL), ("036000291452", "0036000291452")])
def test_keep_scanned_spelling_and_separate_isbn(db, scanned, canonical):
    assert _preview(db, scanned, "0-306-40615-2") == Review(scanned, canonical, ISBN, ())
    assert _preview(db, scanned, "") == Review(scanned, canonical, None, ())
    assert _preview(db, scanned, "9791234567896") == Review(scanned, canonical, "9791234567896", ())


@pytest.mark.parametrize("wrong", ["", ISBN, "9791234567896", "2928377166534", "078073003501",
                                   "0078073003501", "07807300350112345", "X" + RETAIL])
def test_price_point_codes_isbns_and_malformed_scans_are_not_retailer_editions(db, wrong):
    with pytest.raises(ValueError, match="^retailer$"):
        _preview(db, scanned=wrong, isbn=ISBN)


@pytest.mark.parametrize("wrong", [RETAIL, "036000291452", "0-306-40615-3", "9780306406158", "book" + ISBN])
def test_reject_retail_or_invalid_numbers_in_the_isbn_field(db, wrong):
    with pytest.raises(ValueError, match="^isbn$"):
        _preview(db, scanned=RETAIL, isbn=wrong)


@pytest.mark.parametrize("stored", [ISBN, "0306406152", "0-306-40615-2", "978 0 306 40615 7",
                                    " ISBN 9-780306406157.", "03064BAD06152"])
def test_existing_isbn_shows_the_book_without_promoting_or_attaching_a_barcode(db, stored):
    item = _insert_item(db, title="Held wish", isbn=stored, owned=0, wishlisted=True)
    db.commit()
    assert _preview(db).matches == (Match(item, "Held wish", "book", True, False),)


def test_legacy_x_and_979_forms_and_identifiers_in_the_wrong_fields(db):
    _insert_item(db, title="Misfiled", isbn=RETAIL, upc=ISBN)
    x = _insert_item(db, title="Ends in X", isbn="080442957x")
    other = _insert_item(db, title="Separate", isbn="1090636075")
    correct = _insert_item(db, title="No ISBN-10", isbn="979-10-90636-07-1")
    db.commit()
    assert not _preview(db).matches
    assert _preview(db, isbn="9780804429573").matches == (Match(x, "Ends in X", "book", True, False),)
    assert _preview(db, isbn="9791090636071").matches == (Match(correct, "No ISBN-10", "book", True, False),)
    assert _preview(db, isbn="1090636075").matches == (Match(other, "Separate", "book", True, False),)


def test_a_split_match_keeps_both_holders_and_their_formats(db):
    audio = _insert_item(db, title="Audio", media_type="audiobook", isbn=ISBN)
    printed = _insert_item(db, title="Print", isbn="0306406152")
    other = _insert_item(db, title="Retail", isbn=None, upc=RETAIL)
    db.commit()
    assert _preview(db).matches == (
        Match(audio, "Audio", "audiobook", True, False), Match(printed, "Print", "book", True, False),
        Match(other, "Retail", "book", False, True),
    )
    assert _preview(db, isbn="").matches == (Match(other, "Retail", "book", False, True),)


@pytest.mark.parametrize("stored,scanned", [("036000291452", "0036000291452"), ("0036000291452", "036000291452")])
def test_a_match_on_both_codes_is_one_item(db, stored, scanned):
    item = _insert_item(db, title="Held", isbn=ISBN, upc=stored)
    db.commit()
    assert _preview(db, scanned).matches == (Match(item, "Held", "book", True, True),)


def test_review_is_scoped_to_the_reader_and_household_and_excludes_trash(editor_user, viewer_user, db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _insert_item(db, title="Other library", isbn=ISBN, upc=RETAIL, household_id=2)
    _insert_item(db, title="In Trash", isbn="0306406152", deleted_at="2026-08-10")
    secret = _insert_item(db, title="Private", isbn=ISBN, visibility="private")
    shared = _insert_item(db, title="Shared", isbn=None, upc=RETAIL)
    db.commit()
    visible = Match(shared, "Shared", "book", False, True)
    with household.user_scope(viewer_user["id"]), get_db() as conn:
        conn.execute("BEGIN")
        assert _preview(conn).matches == (visible,)
    with household.user_scope(editor_user["id"]), get_db() as conn:
        conn.execute("BEGIN")
        assert _preview(conn).matches == (Match(secret, "Private", "book", True, False), visible)


def test_same_connection_recheck_observes_a_new_holder_even_before_commit(db):
    assert not _preview(db).matches
    db.execute("BEGIN IMMEDIATE")
    item = _insert_item(db, title="Now held", isbn=ISBN)
    assert _preview(db).matches == (Match(item, "Now held", "book", True, False),)
    db.rollback()
    assert not _preview(db).matches
