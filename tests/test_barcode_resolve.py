"""barcode_resolve.resolve — copy barcode first, then the ISBN and UPC reads."""

import pytest

from app.services import barcode_resolve, item_copies
from app.services import upc as upc_svc
from app.services.item_write import trash_item
from tests.conftest import _insert_item, _insert_location


def _copy(db, item_id, number, barcode, location_id=None, is_primary=0):
    return item_copies.insert_copy(db, {
        "item_id": item_id, "copy_number": number, "copy_barcode": barcode,
        "location_id": location_id, "is_primary": is_primary,
    })


def test_copy_barcode_resolves_to_its_item_and_copy(db):
    loft = _insert_location(db, "Loft")
    item_id = _insert_item(db, title="Dune")
    _copy(db, item_id, 1, "SHF-000001", is_primary=1)
    copy_id = _copy(db, item_id, 2, "SHF-000002", location_id=loft)
    db.commit()

    match = barcode_resolve.resolve("SHF-000002")

    assert match["id"] == item_id and match["title"] == "Dune"
    assert match["copy_id"] == copy_id
    assert match["copy_number"] == 2
    assert match["copy_location_id"] == loft
    assert match["copy_location_name"] == "Loft"
    assert match["copy_in_trash"] is False
    assert match["deleted_at"] is None


def test_isbn_shaped_copy_barcode_names_the_copy_not_the_isbn(db):
    book = _insert_item(db, title="Owner of the ISBN", isbn="9780000000026")
    other = _insert_item(db, title="Labelled copy", isbn="9780306406157")
    copy_id = _copy(db, other, 1, "9780000000026")
    db.commit()

    match = barcode_resolve.resolve("9780000000026")

    assert match["id"] == other != book
    assert match["copy_id"] == copy_id


def test_trashed_items_copy_barcode_returns_the_item_in_trash(db):
    item_id = _insert_item(db, title="Gone")
    _copy(db, item_id, 1, "SHF-000003", is_primary=1)
    assert trash_item(db, item_id)
    db.commit()

    match = barcode_resolve.resolve("SHF-000003")

    assert match["id"] == item_id
    assert match["deleted_at"] is not None
    assert match["copy_in_trash"] is False


def test_trashed_copy_of_a_live_item_is_flagged(db):
    item_id = _insert_item(db, title="Two copies")
    _copy(db, item_id, 1, "SHF-000004", is_primary=1)
    second = _copy(db, item_id, 2, "SHF-000005")
    assert item_copies.trash_copy(db, second)
    db.commit()

    match = barcode_resolve.resolve("SHF-000005")

    assert match["copy_id"] == second
    assert match["copy_in_trash"] is True
    assert match["deleted_at"] is not None
    # The live copy's label still resolves live.
    assert barcode_resolve.resolve("SHF-000004")["deleted_at"] is None


def test_unknown_string_is_none(db):
    assert barcode_resolve.resolve("SHF-999999") is None


def test_isbn_and_upc_still_resolve_without_copy_keys(db):
    book = _insert_item(db, title="By ISBN", isbn="9780306406157")
    upc = upc_svc.normalize_upc("012345678905")
    disc = _insert_item(db, title="By UPC", isbn=None, upc=upc, media_type="dvd")
    db.commit()

    by_isbn = barcode_resolve.resolve("0306406152")
    by_upc = barcode_resolve.resolve("012345678905")

    assert by_isbn["id"] == book
    assert by_upc["id"] == disc
    for match in (by_isbn, by_upc):
        assert match["copy_id"] is None and match["copy_number"] is None
        assert match["copy_location_id"] is None and match["copy_location_name"] is None
        assert match["copy_in_trash"] is False


ISBN = "9780306406157"


@pytest.mark.parametrize("ebook_first", [True, False])
def test_isbn_prefers_a_book_over_an_ebook(db, ebook_first):
    kinds = ["ebook", "book"] if ebook_first else ["book", "ebook"]
    ids = {k: _insert_item(db, title=k, isbn=ISBN, media_type=k) for k in kinds}
    db.commit()

    assert barcode_resolve.resolve(ISBN)["id"] == ids["book"]


def test_isbn_prefers_a_book_over_an_abs_linked_audiobook(db):
    _insert_item(db, title="Linked", isbn=ISBN, media_type="audiobook", abs_id="li_1")
    book = _insert_item(db, title="Paper", isbn=ISBN, media_type="book")
    db.commit()

    assert barcode_resolve.resolve(ISBN)["id"] == book


def test_lowest_id_still_decides_between_physical_rows(db):
    audio = _insert_item(db, title="Audio", isbn=ISBN, media_type="audiobook")
    _insert_item(db, title="Paper", isbn=ISBN, media_type="book")
    db.commit()

    assert barcode_resolve.resolve(ISBN)["id"] == audio


def test_live_ebook_beats_a_trashed_book(db):
    ebook = _insert_item(db, title="Ebook", isbn=ISBN, media_type="ebook")
    book = _insert_item(db, title="Paper", isbn=ISBN, media_type="book")
    assert trash_item(db, book)
    db.commit()

    assert barcode_resolve.resolve(ISBN)["id"] == ebook


def test_trashed_book_beats_a_trashed_ebook(db):
    ebook = _insert_item(db, title="Ebook", isbn=ISBN, media_type="ebook")
    book = _insert_item(db, title="Paper", isbn=ISBN, media_type="book")
    assert trash_item(db, ebook)
    assert trash_item(db, book)
    db.commit()

    assert barcode_resolve.resolve(ISBN)["id"] == book


def test_a_lone_ebook_still_resolves(db):
    ebook = _insert_item(db, title="Ebook", isbn=ISBN, media_type="ebook")
    db.commit()

    assert barcode_resolve.resolve(ISBN)["id"] == ebook


@pytest.mark.parametrize("hint,same_as,expected", [
    ("", "auto", "audiobook"),
    ("dvd", "auto", "audiobook"),  # an ISBN overrides it, so it is no choice
    ("kids_book", "book", None),   # the retired name for Book
])
def test_shelf_hint_spellings_choose_alike(db, hint, same_as, expected):
    # An unlinked audiobook is what tells Auto and Book apart.
    audio = _insert_item(db, title="Discs", isbn=ISBN, media_type="audiobook")
    db.commit()

    for value in (hint, same_as):
        match = barcode_resolve.resolve(ISBN, shelf_hint=value)
        assert (match and match["media_type"]) == expected
        assert match is None or match["id"] == audio


def test_shelf_hint_answers_none_for_a_lone_ebook(db):
    ebook = _insert_item(db, title="Ebook", isbn=ISBN, media_type="ebook")
    db.commit()

    for hint in ("auto", ""):
        assert barcode_resolve.resolve(ISBN, shelf_hint=hint) is None
    for hint in ("ebook", None):
        assert barcode_resolve.resolve(ISBN, shelf_hint=hint)["id"] == ebook


def test_a_upc_match_ignores_shelf_hint(db):
    upc = upc_svc.normalize_upc("012345678905")
    disc = _insert_item(db, title="Disc", isbn=None, upc=upc, media_type="dvd")
    db.commit()

    assert barcode_resolve.resolve("012345678905", shelf_hint="book")["id"] == disc


def test_a_departed_copys_label_resolves_with_when_and_why(db):
    item_id = _insert_item(db, title="Dune")
    _copy(db, item_id, 1, "SHF-000001", is_primary=1)
    gone = _copy(db, item_id, 2, "SHF-000002")
    item_copies.depart_copy(db, gone, on="2026-12-20", reason="gifted", note="to Sam")
    db.commit()

    match = barcode_resolve.resolve("SHF-000002")

    assert match["copy_id"] == gone and match["copy_number"] == 2
    assert (match["copy_left_on"], match["copy_left_reason"]) == ("2026-12-20", "gifted")
    assert match["deleted_at"] is None and match["copy_in_trash"] is False
    live = barcode_resolve.resolve("SHF-000001")
    assert (live["copy_left_on"], live["copy_left_reason"]) == (None, None)


def test_an_isbn_match_carries_no_departure(db):
    item_id = _insert_item(db, title="Dune", isbn=ISBN)
    gone = _copy(db, item_id, 1, "SHF-000001", is_primary=1)
    item_copies.depart_copy(db, gone, on="2026-12-20", reason="sold", note=None)
    db.commit()

    match = barcode_resolve.resolve(ISBN)

    assert match["id"] == item_id
    assert (match["copy_left_on"], match["copy_left_reason"]) == (None, None)


def test_a_departed_copy_of_another_library_is_not_found(two_households):
    from app.database import get_db
    from app import household
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE item_copies SET left_on = '2026-12-20', left_reason = 'lost' "
                   "WHERE copy_barcode IN ('MARKH1BC', 'MARKH2BC')")
    with household.household_scope(1):
        assert barcode_resolve.resolve("MARKH2BC") is None
        assert barcode_resolve.resolve("MARKH1BC")["copy_left_reason"] == "lost"
