"""Scan an unrecognised shop barcode, review a book and confirm it once (#299)."""

from unittest.mock import AsyncMock

import pytest
import respx

from app.routers.settings import _upsert_setting
from app.services import googlebooks, hardcover, item_copies, lists, openlibrary, upcitemdb
from app.services import provider_result as result
from tests.conftest import _insert_item, _insert_location, personal_state

CODE = "036000291452"
EAN = "0036000291452"
ISBN = "9780306406157"
BOOK = {"title": "Stone Harbour", "authors": "Alice Bell", "publisher": "Island Press", "isbn": ISBN}
REVIEW = "/api/books/retail/review"
CONFIRM = "/api/books/retail/confirm"


@pytest.fixture(autouse=True)
def _providers(monkeypatch):
    monkeypatch.setattr(upcitemdb, "lookup", AsyncMock(return_value=result.no_match("upcitemdb")))
    monkeypatch.setattr(openlibrary, "search_books", AsyncMock(return_value=result.found("openlibrary", [BOOK])))
    monkeypatch.setattr(openlibrary, "lookup", AsyncMock(return_value=result.no_match("openlibrary")))
    monkeypatch.setattr(hardcover, "lookup_by_isbn", AsyncMock(return_value=result.no_match("hardcover")))
    monkeypatch.setattr(googlebooks, "lookup", AsyncMock(return_value=result.no_match("google")))
    with respx.mock(assert_all_mocked=True):
        yield


def _scan(client, **fields):
    return client.post("/api/scan", data={"isbn": CODE, "media_type": "book", **fields})


@pytest.fixture
def ticket(editor_client):
    return _scan(editor_client).context["retail_ticket"]


def _version(db):
    # The route commits on a different connection. Even a stray scan entry counts.
    return db.execute("PRAGMA data_version").fetchone()[0]


@pytest.fixture
def review(editor_client, db):
    def post(ticket, step, **fields):
        before = _version(db)
        response = editor_client.post(REVIEW, data={"ticket": ticket, "step": step, **fields})
        assert response.status_code == 200
        assert _version(db) == before
        return response
    return post


def _confirm(client, confirmation):
    return client.post(CONFIRM, data={"ticket": confirmation, "confirm_book": "yes"})


@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_a_book_miss_keeps_manual_entry_and_offers_a_search(editor_client, review, mode):
    card = _scan(editor_client, isbn="2928377166533", mode=mode)
    assert card.context["status"] == "not_found"
    assert 'hx-post="/api/items/manual"' in card.text and "data-retail-open" in card.text
    panel = review(card.context["retail_ticket"], "start")
    assert panel.context["stage"] == "search"
    assert 'name="query"' in panel.text and 'name="isbn"' in panel.text
    openlibrary.search_books.assert_not_awaited()
    openlibrary.lookup.assert_not_awaited()


@pytest.mark.parametrize("pick,mode", [
    ("auto", "add"), ("dvd", "add"), ("ebook", "wishlist"), ("book", "lookup"),
    ("book", "lend"), ("book", "return"), ("book", "move"), ("book", "quick_rate"), ("book", "inventory"),
])
def test_other_picks_and_existing_item_modes_do_not_offer_review(editor_client, pick, mode):
    card = _scan(editor_client, media_type=pick, mode=mode)
    assert card.status_code == 200
    assert "retail_ticket" not in card.context and "data-retail-open" not in card.text


@pytest.mark.parametrize("status", [None, 429, 503])
def test_a_failed_product_lookup_is_not_a_miss(editor_client, status):
    upcitemdb.lookup.return_value = (result.rate_limited("upcitemdb") if status == 429 else
                                     result.transport_failed("upcitemdb", status=status))
    card = _scan(editor_client)
    assert card.context["status"] == ("error" if status is None else "not_found")
    assert "retail_ticket" not in card.context and "data-retail-open" not in card.text


def test_another_volumes_isbn_never_reaches_the_choice_or_lookup(ticket, review, editor_client, db):
    other = "Stone Harbour, Vol. 2"
    openlibrary.search_books.return_value = result.found("openlibrary", [
        {**BOOK, "titles": [BOOK["title"], other], "isbn_titles": [other]},
        {**BOOK, "publisher": "Harbour Books", "isbn": "9780441172719"},
    ])
    panel = review(ticket, "title", query="Stone Harbour")
    first, second = panel.context["choices"]
    assert (first["isbn"], second["isbn"]) == ("", "9780441172719")
    assert ISBN not in panel.text
    draft = review(ticket, "choose", **first).context["edition"]
    assert (draft["title"], draft["authors"], draft["isbn"]) == ("Stone Harbour", "Alice Bell", "")
    openlibrary.lookup.assert_not_awaited()
    summary = review(ticket, "check", **draft)
    assert _confirm(editor_client, summary.context["confirmation"]).context["status"] == "added"
    assert tuple(db.execute("SELECT upc, isbn, isbn10 FROM items").fetchone()) == (EAN, None, None)


def test_a_shared_bare_title_cannot_supply_another_volumes_isbn(ticket, review):
    title = BOOK["title"]
    other = title + ": Volume 2"
    openlibrary.search_books.return_value = result.found("openlibrary", [
        {**BOOK, "titles": [title, title, other], "isbn_titles": [title, other], "other_titles": [other]}])
    panel = review(ticket, "title", query=title)
    choice, = panel.context["choices"]
    assert choice["isbn"] == "" and ISBN not in panel.text
    assert review(ticket, "choose", **choice).context["edition"] == choice
    openlibrary.lookup.assert_not_awaited()
    googlebooks.lookup.assert_not_awaited()


def test_a_google_preview_does_not_repeat_a_hardcover_miss(ticket, review, db):
    _upsert_setting(db, "hardcover_token", "test-token")
    db.commit()
    googlebooks.lookup.return_value = result.found("google", BOOK.copy())
    draft = review(ticket, "isbn", isbn=ISBN).context["edition"]
    assert (draft["title"], draft["isbn"]) == (BOOK["title"], ISBN)
    hardcover.lookup_by_isbn.assert_awaited_once()
    googlebooks.lookup.assert_awaited_once()


@pytest.mark.parametrize("title,authors", [("Stone Harbour, Vol. 2", "Alice Bell"), ("Stone Harbour", "Ben Moss")])
def test_a_conflicting_isbn_answer_keeps_the_selection_without_its_number(ticket, review, title, authors):
    googlebooks.lookup.return_value = result.found("google", {
        "title": title, "authors": authors, "publisher": "Wrong imprint", "publish_year": 1981})
    choice, = review(ticket, "title", query="Stone Harbour").context["choices"]
    assert choice["isbn"] == ISBN
    edit = review(ticket, "choose", **choice)
    assert googlebooks.lookup.await_args.args[0] == ISBN
    assert edit.context["edition"] == {**choice, "isbn": ""}
    assert "Wrong imprint" not in edit.text


@pytest.mark.parametrize("volume", [1, 2])
def test_a_reprint_uses_the_edition_year_and_only_its_own_volume(ticket, review, db, volume):
    _upsert_setting(db, "hardcover_token", "test-token")
    db.commit()
    title = "Stone Harbour: Volume 1"
    openlibrary.search_books.return_value = result.found("openlibrary", [
        {**BOOK, "work_title_with_subtitle": title, "titles": [title], "isbn_titles": [title],
         "publish_year": 1977}])
    openlibrary.lookup.return_value = result.found("openlibrary", {
        **BOOK, "subtitle": "Volume 1", "publish_year": 2010, "publisher": "Reprint"})
    hardcover.lookup_by_isbn.return_value = result.found("hardcover", {
        **BOOK, "subtitle": f"Volume {volume}", "description": "A synopsis", "series_name": "The Coast"})
    choice, = review(ticket, "title", query="Stone Harbour").context["choices"]
    edition = review(ticket, "choose", **choice).context["edition"]
    assert (edition["title"], edition["isbn"], edition["publish_year"], edition["publisher"]) == (
        title, ISBN, "2010", "Reprint")
    assert edition["description"] == ("A synopsis" if volume == 1 else "")
    assert edition["series_name"] == ("The Coast" if volume == 1 else "")


@pytest.mark.parametrize("number", ["036000291452", "9780306406158", "0-306-40615-3", ""])
def test_an_invalid_isbn_costs_no_lookup(ticket, review, number):
    assert review(ticket, "isbn", isbn=number).context["problem"] == "isbn"
    openlibrary.lookup.assert_not_awaited()
    googlebooks.lookup.assert_not_awaited()


@pytest.mark.parametrize("status,notice", [(404, None), (429, "quota"), (503, "unavailable"), (None, "offline")])
def test_isbn_misses_and_failures_leave_the_number_for_another_try(ticket, review, status, notice):
    if status == 429:
        googlebooks.lookup.return_value = result.rate_limited("google")
    elif status == 404:
        googlebooks.lookup.return_value = result.no_match("google", status=404)
    else:
        googlebooks.lookup.return_value = result.transport_failed("google", status=status)
    panel = review(ticket, "isbn", isbn="0-306-40615-2")
    assert openlibrary.lookup.await_args.args[0] == googlebooks.lookup.await_args.args[0] == ISBN
    assert panel.context["stage"] == "search" and "confirmation" not in panel.context
    assert 'value="0-306-40615-2"' in panel.text
    if notice:
        assert f'data-search-status="{notice}"' in panel.text and "Google Books" in panel.text
    else:
        assert "Could not fetch metadata for this ISBN" in panel.text


def test_volume_zero_survives_lookup_edit_and_explicit_confirmation(editor_client, db, ticket, review):
    _upsert_setting(db, "hardcover_token", "test-token")
    db.commit()
    hardcover.lookup_by_isbn.return_value = result.found("hardcover", {
        **BOOK, "series_name": "The Coast", "series_position": 0, "hardcover_book_id": 71})
    draft = review(ticket, "isbn", isbn=ISBN).context["edition"]
    assert draft["series_position"] == "0"
    summary = review(ticket, "check", **draft)
    assert "data-retail-confirm" in summary.text
    before = _version(db)
    refused = editor_client.post(CONFIRM, data={"ticket": summary.context["confirmation"]})
    assert refused.context["status"] == "error" and _version(db) == before
    edited = review(ticket, "edit", **summary.context["edition"]).context["edition"]
    edited.update(title="Stone Harbour: Prelude", publish_year="1997")
    final = review(ticket, "check", **edited)
    assert _confirm(editor_client, final.context["confirmation"]).context["status"] == "added"
    hardcover.lookup_by_isbn.assert_awaited_once()
    row = db.execute("SELECT title, publish_year, series_name, series_position, hardcover_book_id FROM items").fetchone()
    assert tuple(row) == ("Stone Harbour: Prelude", 1997, "The Coast", 0, None)


@pytest.mark.parametrize("mode,status,owned", [("add", "added", 1), ("wishlist", "wishlisted", 0)])
def test_confirm_keeps_scan_defaults_and_resubmission_and_rescans_are_safe(editor_client, db, review, mode, status, owned):
    shelf = _insert_location(db, "Landing")
    db.commit()
    card = _scan(editor_client, mode=mode, location_id=shelf, tags="Gift; Local", reading_status="want_to_read")
    summary = review(card.context["retail_ticket"], "check", **{**BOOK, "isbn": "0-306-40615-2"})
    confirmation = summary.context["confirmation"]
    saved = _confirm(editor_client, confirmation)
    assert saved.context["status"] == status
    item = saved.context["item_id"]
    row = db.execute("SELECT id, media_type, source, upc, isbn, isbn10, owned, location_id FROM items").fetchone()
    assert tuple(row) == (item, "book", "manual", EAN, ISBN, "0306406152", owned, shelf)
    assert lists.is_member(db, lists.WISHLIST, item) == (mode == "wishlist")
    assert personal_state(db, item)["reading_status"] == "want_to_read"
    assert {r[0] for r in db.execute("SELECT t.name FROM tags t JOIN item_tags it ON it.tag_id = t.id "
                                     "WHERE it.item_id = ?", (item,))} == {"Gift", "Local"}
    before = _version(db)
    duplicate = _confirm(editor_client, confirmation)
    assert 'data-scan-status="duplicate"' in duplicate.text
    assert (duplicate.context["stage"], duplicate.context["problem"]) == ("conflict", "held")
    assert _version(db) == before
    for code in (CODE, EAN, ISBN):
        again = _scan(editor_client, isbn=code, mode=mode)
        assert (again.context["status"], again.context["item_id"]) == ("duplicate", item)
    upcitemdb.lookup.assert_awaited_once()
    openlibrary.lookup.assert_not_awaited()
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1


def test_a_wish_in_another_format_is_shown_without_a_lookup_or_promotion(ticket, review, db):
    item = _insert_item(db, title="Spoken edition", media_type="audiobook", isbn="0-306-40615-2",
                        owned=0, wishlisted=True)
    db.commit()
    panel = review(ticket, "isbn", isbn=ISBN)
    assert f'href="/item/{item}"' in panel.text and "Spoken edition" in panel.text
    checked = review(ticket, "check", **BOOK)
    assert checked.context["problem"] == "held" and "confirmation" not in checked.context
    openlibrary.lookup.assert_not_awaited()
    assert lists.is_member(db, lists.WISHLIST, item)


@pytest.mark.parametrize("kind,number", [
    ("trash", "0306406152"), ("copy", "0306406152"), ("copy", "0036000291452"),
])
def test_trash_and_copy_labels_block_preview_and_an_earlier_confirmation(editor_client, ticket, review, db, kind, number):
    confirmation = review(ticket, "check", **BOOK).context["confirmation"]
    if kind == "trash":
        _insert_item(db, title="Hidden holder", isbn=number, deleted_at="2026-08-10")
    else:
        item = _insert_item(db, title="Hidden holder", isbn=None)
        item_copies.insert_copy(db, {"item_id": item, "copy_number": 1, "copy_barcode": number})
    db.commit()
    before = _version(db)
    for card in (review(ticket, "isbn", isbn=ISBN), _confirm(editor_client, confirmation)):
        assert card.context["problem"] == "reserved" and "Hidden holder" not in card.text
    openlibrary.lookup.assert_not_awaited()
    assert _version(db) == before


def test_confirmation_rechecks_both_numbers_and_links_both_new_holders(editor_client, ticket, review, db):
    confirmation = review(ticket, "check", **BOOK).context["confirmation"]
    audio = _insert_item(db, title="Audio", media_type="audiobook", isbn="0306406152")
    print_book = _insert_item(db, title="Print", upc=EAN, isbn=None, owned=0, wishlisted=True)
    db.commit()
    before = _version(db)
    card = _confirm(editor_client, confirmation)
    assert card.context["problem"] == "held"
    assert f'href="/item/{audio}"' in card.text and f'href="/item/{print_book}"' in card.text
    assert _version(db) == before
