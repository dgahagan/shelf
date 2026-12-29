"""Scan an unrecognised shop barcode, review a book and confirm it once (#299)."""

from html.parser import HTMLParser
from unittest.mock import ANY, AsyncMock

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


TITLE = BOOK["title"]
SUBTITLE = "The Winter Crossing"
FULL = f"{TITLE}: {SUBTITLE}"
PROVIDER_IDS = {"work_key", "cover_id", "hardcover_book_id", "hardcover_edition_id"}


class _Panel(HTMLParser):
    """A hidden input or the query value cannot stand in for a displayed name."""

    def __init__(self, response):
        super().__init__()
        self.parts = []
        self.inputs = {}
        self.feed(response.text)
        self.close()
        self.text = " ".join(" ".join(self.parts).split())

    def handle_data(self, data):
        self.parts.append(data.strip())

    def handle_starttag(self, tag, attrs):
        if tag == "input":
            field = dict(attrs)
            self.inputs[field.get("name")] = (field.get("type", "text"), field.get("value", ""))

    def assert_both_names(self):
        assert FULL in self.text
        assert TITLE in self.text.replace(FULL, "")  # Not just the prefix of the longer name.


def _search(post, receipt, work_subtitle, edition_subtitle):
    # Open Library returns the bare name first. A nameless edition borrows
    # the work's names for isbn_titles, but contributes no other_titles.
    work = [TITLE, f"{TITLE}: {work_subtitle}"] if work_subtitle else [TITLE]
    edition = [] if edition_subtitle is None else [TITLE]
    if edition_subtitle:
        edition.append(f"{TITLE}: {edition_subtitle}")
    book = {**BOOK, "titles": work + edition, "isbn_titles": edition or work,
            "other_titles": edition[-1:], "isbns": [ISBN], "work_key": "/works/OL1W"}
    if work_subtitle:
        book["work_title_with_subtitle"] = work[-1]
    openlibrary.search_books.return_value = result.found("openlibrary", [book])
    panel = post(receipt, "title", query=TITLE)
    choice, = panel.context["choices"]
    assert PROVIDER_IDS.isdisjoint(choice)
    openlibrary.lookup.assert_not_awaited()
    return panel, choice


def _fields(panel, stage, title, subtitle, number):
    assert panel.context["stage"] == stage
    edition = panel.context["details"]
    assert PROVIDER_IDS.isdisjoint(panel.context["edition"])
    html = _Panel(panel)
    assert PROVIDER_IDS.isdisjoint(edition) and PROVIDER_IDS.isdisjoint(html.inputs)
    kind = "text" if stage == "edit" else "hidden"
    for key, value in (("title", title), ("subtitle", subtitle), ("isbn", number)):
        assert edition[key] == value
        assert html.inputs[key] == (kind, value)
        if stage == "confirm" and value:
            assert value in html.parts
    return edition


def _save(client, db, summary, title, subtitle, number=ISBN):
    _fields(summary, "confirm", title, subtitle, number)
    saved = _confirm(client, summary.context["confirmation"])
    assert saved.context["status"] == "added"
    row = db.execute(
        "SELECT title, subtitle, isbn, isbn10, upc, source, hardcover_book_id, hardcover_edition_id "
        "FROM items WHERE id = ?", (saved.context["item_id"],)).fetchone()
    assert tuple(row) == (title, subtitle or None, number or None, "0306406152" if number else None,
                          EAN, "manual", None, None)


@pytest.mark.parametrize("work,edition", [(SUBTITLE, ""), ("", SUBTITLE)], ids=["work-only", "edition-only"])
def test_search_shows_both_names_and_keeps_the_isbn(ticket, review, editor_client, db, work, edition):
    panel, choice = _search(review, ticket, work, edition)
    html = _Panel(panel)
    html.assert_both_names()
    assert PROVIDER_IDS.isdisjoint(html.inputs)
    assert choice["isbn"] == ISBN and ISBN in html.text
    openlibrary.lookup.return_value = result.found("openlibrary", {**BOOK, "subtitle": SUBTITLE, "cover_id": 11})
    edit = review(ticket, "choose", **choice)
    openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)
    draft = _fields(edit, "edit", TITLE, SUBTITLE, ISBN)
    summary = review(ticket, "check", **draft)
    checked = _fields(summary, "confirm", TITLE, SUBTITLE, ISBN)
    back = review(ticket, "edit", **checked)
    corrected = _fields(back, "edit", TITLE, SUBTITLE, ISBN).copy()
    corrected.update(title="North Harbour", subtitle="The Spring Crossing")
    final = review(ticket, "check", **corrected)
    _save(editor_client, db, final, "North Harbour", "The Spring Crossing")
    openlibrary.lookup.assert_awaited_once()


@pytest.mark.parametrize("selected,found", [(SUBTITLE, None), ("", SUBTITLE)], ids=["search-only", "lookup-only"])
def test_a_subtitle_on_one_side_of_lookup_is_reviewable(ticket, review, selected, found):
    _, choice = _search(review, ticket, selected, selected)
    assert choice["isbn"] == ISBN
    openlibrary.lookup.return_value = result.found("openlibrary", {**BOOK, "subtitle": found})
    edit = review(ticket, "choose", **choice)
    openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)
    _Panel(edit).assert_both_names()
    draft = _fields(edit, "edit", TITLE, SUBTITLE, ISBN)
    _fields(review(ticket, "check", **draft), "confirm", TITLE, SUBTITLE, ISBN)


def test_a_nameless_edition_keeps_the_work_on_an_isbn_miss(ticket, review):
    panel, choice = _search(review, ticket, SUBTITLE, None)
    assert FULL in _Panel(panel).text and choice["isbn"] == ISBN
    edit = review(ticket, "choose", **choice)
    openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)
    _fields(edit, "edit", TITLE, SUBTITLE, ISBN)


def test_direct_isbn_keeps_separate_fields_without_provider_ids(ticket, review, editor_client, db):
    _upsert_setting(db, "hardcover_token", "test-token")
    db.commit()
    hardcover.lookup_by_isbn.return_value = result.found("hardcover", {
        **BOOK, "subtitle": SUBTITLE, "hardcover_book_id": 71, "hardcover_edition_id": 83})
    edit = review(ticket, "isbn", isbn=ISBN)
    draft = _fields(edit, "edit", TITLE, SUBTITLE, ISBN)
    _save(editor_client, db, review(ticket, "check", **draft), TITLE, SUBTITLE)
    hardcover.lookup_by_isbn.assert_awaited_once_with(ISBN, ANY, token="test-token")
    openlibrary.search_books.assert_not_awaited()


@pytest.mark.parametrize("subtitle", ["", SUBTITLE])
def test_a_colon_in_a_manual_title_is_literal(ticket, review, editor_client, db, subtitle):
    title = "Stone Harbour: Prelude"
    summary = review(ticket, "check", title=title, subtitle=subtitle, authors=BOOK["authors"], isbn="")
    _save(editor_client, db, summary, title, subtitle, number="")
    openlibrary.lookup.assert_not_awaited()


@pytest.mark.parametrize("work,edition", [("Volume 1", "Volume 2"), ("", "Volume 2"), ("Volume 1", "")])
def test_a_shared_bare_title_cannot_override_a_volume(ticket, review, work, edition):
    panel, choice = _search(review, ticket, work, edition)
    assert choice["isbn"] == "" and ISBN not in panel.text
    edit = review(ticket, "choose", **choice)
    _fields(edit, "edit", TITLE, work, "")
    openlibrary.lookup.assert_not_awaited()
    hardcover.lookup_by_isbn.assert_not_awaited()
    googlebooks.lookup.assert_not_awaited()


@pytest.mark.parametrize("selected,found,author", [
    ("Volume 1", "Volume 2", BOOK["authors"]),
    (SUBTITLE, None, "Ben Moss"),
    ("", SUBTITLE, "Ben Moss"),
])
def test_another_volume_or_author_loses_the_isbn(ticket, review, selected, found, author):
    _, choice = _search(review, ticket, selected, selected)
    assert choice["isbn"] == ISBN
    openlibrary.lookup.return_value = result.found("openlibrary", {
        **BOOK, "subtitle": found, "authors": author, "publisher": "Wrong imprint"})
    edit = review(ticket, "choose", **choice)
    openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)
    assert edit.context["problem"] == "different"
    draft = _fields(edit, "edit", TITLE, selected, "")
    assert (draft["authors"], draft["publisher"]) == (BOOK["authors"], BOOK["publisher"])
    assert "Wrong imprint" not in edit.text


@pytest.mark.parametrize("subtitle", ["A Novel", "The Winter Crossing"])
@pytest.mark.parametrize("on_work", [False, True])
def test_the_reader_sees_the_edition_even_if_the_work_is_shorter(ticket, review, subtitle, on_work):
    full = f"Clytemnestra: {subtitle}"
    bare = "Clytemnestra"
    work, edition = (full, bare) if on_work else (bare, full)
    book = {**BOOK, "title": bare, "work_title_with_subtitle": work, "titles": [bare, full],
            "isbn_titles": [bare, edition]}
    openlibrary.search_books.return_value = result.found("openlibrary", [book])
    panel = review(ticket, "title", query=bare)
    choice, = panel.context["choices"]
    assert choice["isbn"] == ISBN and choice["isbn_title"] == edition
    assert full in _Panel(panel).parts and bare in _Panel(panel).parts
    assert 'name="isbn_title"' not in panel.text
    openlibrary.lookup.return_value = result.found("openlibrary", {**BOOK, "title": bare, "subtitle": subtitle})
    _fields(review(ticket, "choose", **choice), "edit", bare, subtitle, ISBN)
    openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)


@pytest.mark.parametrize("overrides,expected", [
    ({"titles": []}, None), ({"titles": ["Someone else's book"]}, None),
    ({"isbn_titles": []}, ""), ({"isbn_titles": [TITLE, None]}, ""),
    ({"isbn_titles": [TITLE, "Another book"]}, ""), ({}, ISBN),
])
def test_a_work_must_still_be_eligible_and_an_isbn_needs_a_name(ticket, review, overrides, expected):
    openlibrary.search_books.return_value = result.found("openlibrary", [{**BOOK, **overrides}])
    panel = review(ticket, "title", query=TITLE)
    assert [c["isbn"] for c in panel.context["choices"]] == ([] if expected is None else [expected])
    openlibrary.lookup.assert_not_awaited()


def test_a_reprint_displays_its_full_name_but_files_the_two_columns(ticket, review, editor_client, db):
    _, choice = _search(review, ticket, "Volume 1", "Volume 1")
    openlibrary.lookup.return_value = result.found("openlibrary", {**BOOK, "subtitle": "Volume 1"})
    panel = review(ticket, "choose", **choice)
    assert panel.context["edition"]["title"] == f"{TITLE}: Volume 1"
    assert f"{TITLE}: Volume 1" in _Panel(panel).parts
    draft = _fields(panel, "edit", TITLE, "Volume 1", ISBN)
    _save(editor_client, db, review(ticket, "check", **draft), TITLE, "Volume 1")


def test_an_uncertain_hardcover_answer_cannot_supply_a_description(ticket, review, db):
    _upsert_setting(db, "hardcover_token", "test-token")
    db.commit()
    openlibrary.lookup.return_value = result.found("openlibrary", {**BOOK, "subtitle": SUBTITLE})
    hardcover.lookup_by_isbn.return_value = result.found("hardcover", {**BOOK, "description": "A different book"})
    edit = review(ticket, "isbn", isbn=ISBN)
    assert not _fields(edit, "edit", TITLE, SUBTITLE, ISBN)["description"]
    assert "A different book" not in edit.text
    hardcover.lookup_by_isbn.assert_awaited_once_with(ISBN, ANY, token="test-token")


def test_clearing_the_subtitle_preserves_a_colon_inside_the_work_title(ticket, review, editor_client, db):
    title = "North: A Harbour"
    full = title + ": " + SUBTITLE
    openlibrary.search_books.return_value = result.found("openlibrary", [
        {**BOOK, "title": title, "titles": [title, full], "isbn_titles": [title, full],
         "work_title_with_subtitle": full}])
    choice, = review(ticket, "title", query=title).context["choices"]
    fields = _fields(review(ticket, "choose", **choice), "edit", title, SUBTITLE, ISBN)
    _save(editor_client, db, review(ticket, "check", **{**fields, "subtitle": ""}), title, "")


@pytest.mark.parametrize("tail", [" #2", "#2", " ＃ ２", ": #2"])
@pytest.mark.parametrize("on_work", [False, True], ids=["edition-only", "work-only"])
def test_a_numbered_print_needs_the_same_number_on_the_work(ticket, review, tail, on_work):
    numbered = TITLE + tail
    work, edition = (numbered, TITLE) if on_work else (TITLE, numbered)
    openlibrary.search_books.return_value = result.found("openlibrary", [
        {**BOOK, "title": work, "titles": [work, edition], "isbn_titles": [edition]}])
    search = review(ticket, "title", query=TITLE)
    choice, = search.context["choices"]
    assert choice["isbn"] == "" and ISBN not in search.text
    _fields(review(ticket, "choose", **choice), "edit", work, "", "")
    openlibrary.lookup.assert_not_awaited()
    hardcover.lookup_by_isbn.assert_not_awaited()
    googlebooks.lookup.assert_not_awaited()


@pytest.mark.parametrize("work,edition", [
    ("Stone Harbour", "Stone Harbour #2"), ("Stone Harbour #2", "Stone Harbour"),
    ("Stone Harbour #2", "Stone Harbour #3"), ("The 39 Clues #1", "The 39 Clues #2"),
])
def test_a_numbered_isbn_result_cannot_replace_the_selected_volume(ticket, review, work, edition):
    openlibrary.search_books.return_value = result.found("openlibrary", [{**BOOK, "title": work}])
    choice, = review(ticket, "title", query=TITLE).context["choices"]
    assert choice["isbn"] == ISBN
    openlibrary.lookup.return_value = result.found("openlibrary", {
        **BOOK, "title": edition, "publisher": "Other imprint"})
    edit = review(ticket, "choose", **choice)
    assert edit.context["problem"] == "different" and "Other imprint" not in edit.text
    _fields(edit, "edit", work, "", "")
    openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)


@pytest.mark.parametrize("on_work", [False, True], ids=["comma-on-edition", "comma-on-work"])
def test_volume_punctuation_does_not_cost_the_isbn(ticket, review, on_work):
    comma, colon = TITLE + ", Volume 1", TITLE + ": Volume 1"
    work, edition = (comma, colon) if on_work else (colon, comma)
    openlibrary.search_books.return_value = result.found("openlibrary", [
        {**BOOK, "title": work, "titles": [work, edition], "isbn_titles": [edition]}])
    panel = review(ticket, "title", query=TITLE)
    choice, = panel.context["choices"]
    assert choice["isbn"] == ISBN and choice["isbn_title"] == edition
    assert {work, edition} <= set(_Panel(panel).parts)
    openlibrary.lookup.return_value = result.found("openlibrary", {**BOOK, "title": edition})
    edit = review(ticket, "choose", **choice)
    assert {work, edition} <= set(_Panel(edit).parts)
    _fields(edit, "edit", work, "", ISBN)
    openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)


@pytest.mark.parametrize("work", ["Stone Harbour: Prelude", "Stone Harbour, Prelude"])
def test_an_explicit_isbn_subtitle_splits_the_same_flattened_work(ticket, review, editor_client, db, work):
    openlibrary.search_books.return_value = result.found("openlibrary", [{**BOOK, "title": work}])
    choice, = review(ticket, "title", query=TITLE).context["choices"]
    assert (choice["title"], choice["subtitle"]) == (work, "")
    openlibrary.lookup.return_value = result.found("openlibrary", {**BOOK, "subtitle": "Prelude"})
    edit = review(ticket, "choose", **choice)
    assert edit.context["edition"]["title"] == "Stone Harbour: Prelude"
    draft = _fields(edit, "edit", TITLE, "Prelude", ISBN)
    summary = review(ticket, "check", **draft)
    _save(editor_client, db, summary, TITLE, "Prelude")
    openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)


def test_a_signed_confirmation_from_before_the_subtitle_field_still_files_once(editor_client, db):
    from app.services import retail_review

    card = _scan(editor_client).context
    request = card["request"]
    scan, _, expires = retail_review.read(request, card["retail_ticket"], confirming=False)
    old = retail_review.draft({**BOOK, "title": "Stone Harbour: Prelude"}, number=ISBN)
    assert old.pop("subtitle") == ""
    confirmation = retail_review.sign(request, scan, edition=old, expires=expires)
    before = _version(db)
    response = _confirm(editor_client, confirmation)
    assert response.context["status"] == "added" and _version(db) != before
    assert tuple(db.execute("SELECT title, subtitle, isbn, upc FROM items").fetchone()) == (
        "Stone Harbour: Prelude", None, ISBN, EAN)
    filed = _version(db)
    replay = _confirm(editor_client, confirmation)
    assert 'data-scan-status="duplicate"' in replay.text
    assert (replay.context["stage"], replay.context["problem"]) == ("conflict", "held")
    assert _version(db) == filed and db.execute("SELECT count(*) FROM items").fetchone()[0] == 1
    openlibrary.lookup.assert_not_awaited()


@pytest.mark.parametrize("work,edition", [
    ("Stone Harbour", "Stone Harbour #1000"), ("Stone Harbour #1000", "Stone Harbour"),
    ("Stone Harbour #1000", "Stone Harbour #1001"), ("Stone Harbour", "Stone Harbour ＃ １０００"),
])
def test_an_explicit_four_digit_issue_is_not_an_edition_year(ticket, review, work, edition):
    openlibrary.search_books.return_value = result.found("openlibrary", [
        {**BOOK, "title": work, "titles": [work, edition], "isbn_titles": [edition]}])
    panel = review(ticket, "title", query=TITLE)
    choice, = panel.context["choices"]
    assert choice["isbn"] == "" and ISBN not in panel.text
    _fields(review(ticket, "choose", **choice), "edit", work, "", "")
    openlibrary.lookup.assert_not_awaited()


@pytest.mark.parametrize("at_lookup", [False, True], ids=["search", "choose"])
@pytest.mark.parametrize("reverse", [False, True], ids=["forward", "reverse"])
@pytest.mark.parametrize("left,right,same", [
    ("", " #1,000", False),
    (" #1,000", " #1,001", False),
    (" #1,000", " #1000", True),
    ("", " Volume 1000", False),
    (" Volume 1000", " Volume 1001", False),
    (" Volume 1,000", " Volume 1000", True),
])
def test_explicit_large_issue_or_volume_on_search_and_lookup(ticket, review, at_lookup, reverse, left, right, same):
    # Only explicit markers: an unmarked four-digit number could be a year.
    work, edition = (TITLE + right, TITLE + left) if reverse else (TITLE + left, TITLE + right)
    # For the lookup cases, let the search agree exactly so the second guard runs.
    record = work if at_lookup else edition
    openlibrary.search_books.return_value = result.found("openlibrary", [
        {**BOOK, "title": work, "titles": [work, record], "isbn_titles": [record]}])
    panel = review(ticket, "title", query=TITLE)
    choice, = panel.context["choices"]
    openlibrary.lookup.assert_not_awaited()
    if not at_lookup and not same:
        assert choice["isbn"] == "" and ISBN not in panel.text
        _fields(review(ticket, "choose", **choice), "edit", work, "", "")
        openlibrary.lookup.assert_not_awaited()
        hardcover.lookup_by_isbn.assert_not_awaited()
        googlebooks.lookup.assert_not_awaited()
        return

    assert choice["isbn"] == ISBN
    openlibrary.lookup.return_value = result.found("openlibrary", {
        **BOOK, "title": edition if at_lookup else work, "publisher": "Lookup imprint"})
    edit = review(ticket, "choose", **choice)
    openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)
    draft = _fields(edit, "edit", work, "", ISBN if same else "")
    if same:
        assert not edit.context.get("problem") and draft["publisher"] == "Lookup imprint"
    else:
        assert edit.context["problem"] == "different"
        assert draft["publisher"] == BOOK["publisher"] and "Lookup imprint" not in edit.text


@pytest.mark.parametrize("work,edition,same", [
    ("", "Tome 1000", False), ("Tome 1,000", "", False),
    ("Tome 1000", "Tome 1001", False), ("Tome 1,000", "Tome 1000", True),
    ("", "Band 1.000", False), ("Parte １０００", "", False),
    ("", "Deel 1000", False), ("Część 1000", "", False),
    ("", "Том 1000", False), ("Том １０００", "Том 1000", True),
])
def test_explicit_large_volume_in_another_language(ticket, review, work, edition, same):
    # The same edition must pass both gates. Isolate the second by letting
    # the search engine agree exactly and changing only the ISBN answer.
    panel, choice = _search(review, ticket, work, edition)
    assert choice["isbn"] == (ISBN if same else "")
    assert (ISBN in panel.text) == same
    openlibrary.lookup.assert_not_awaited()
    _, selected = _search(review, ticket, work, work)
    assert selected["isbn"] == ISBN
    openlibrary.lookup.return_value = result.found("openlibrary", {
        **BOOK, "subtitle": edition, "publisher": "ISBN imprint"})
    edit = review(ticket, "choose", **selected)
    openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)
    details = _fields(edit, "edit", TITLE, work, ISBN if same else "")
    if same:
        assert not edit.context.get("problem") and details["publisher"] == "ISBN imprint"
    else:
        assert edit.context["problem"] == "different" and "ISBN imprint" not in edit.text
        assert details["publisher"] == BOOK["publisher"]


@pytest.mark.parametrize("step", ["title", "isbn", "choose"])
@pytest.mark.parametrize("expire", [False, True], ids=["live", "deadline"])
def test_recheck_the_deadline_between_the_census_and_lookup(editor_client, db, review, monkeypatch, step, expire):
    from types import SimpleNamespace

    from app.routers import items_common
    from app.services import retail_review

    card = _scan(editor_client).context
    ticket = card["retail_ticket"]
    scan, edition, deadline = retail_review.read(card["request"], ticket, confirming=False)
    assert scan.raw == CODE and edition is None
    if step == "choose":
        # Select a real choice before measuring calls made by the choose request.
        [fields] = review(ticket, "title", query=BOOK["title"]).context["choices"]
        assert fields["isbn"] == ISBN
    elif step == "isbn":
        fields = {"isbn": ISBN}
    else:
        fields = {"query": BOOK["title"]}

    clock = SimpleNamespace(time=lambda: deadline - 1)
    conflict = retail_review.conflict
    checked = []

    def census(db, review, number):
        assert db.in_transaction and not retail_review.expired(deadline)
        verdict = conflict(db, review, number)
        assert verdict is None and not review.matches and review.scanned == CODE
        assert review.isbn == (None if step == "title" else ISBN)
        checked.append(number)
        if expire:
            clock.time = lambda: deadline
        return verdict

    openlibrary.lookup.return_value = result.found("openlibrary", BOOK.copy())
    search = AsyncMock(wraps=openlibrary.search_books)
    lookup = AsyncMock(wraps=items_common._lookup_metadata)
    monkeypatch.setattr(openlibrary, "search_books", search)
    monkeypatch.setattr(items_common, "_lookup_metadata", lookup)
    monkeypatch.setattr(retail_review, "time", clock)
    monkeypatch.setattr(retail_review, "conflict", census)
    before = tuple(db.iterdump())
    panel = review(ticket, step, **fields)
    assert checked and tuple(db.iterdump()) == before
    upcitemdb.lookup.assert_awaited_once()  # the original product miss only
    hardcover.lookup_by_isbn.assert_not_called()
    googlebooks.lookup.assert_not_called()
    assert "X-Shelf-Retail-Expired" not in panel.headers
    if expire:
        assert clock.time() == deadline and len(checked) == 1
        assert panel.context["stage"] == "stale" and "Scan the book again." in panel.text
        assert not any(value in panel.text for value in (
            ticket, CODE, ISBN, BOOK["title"], "data-retail-editor", "data-retail-copy", "data-retail-confirm"))
        search.assert_not_called()
        lookup.assert_not_called()
        openlibrary.lookup.assert_not_called()
    elif step == "title":
        search.assert_awaited_once()
        lookup.assert_not_called()
        assert panel.context["stage"] == "search" and panel.context["choices"][0]["isbn"] == ISBN
    else:
        search.assert_not_called()
        lookup.assert_awaited_once()
        openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)
        assert panel.context["stage"] == "edit" and panel.context["edition"]["isbn"] == ISBN


@pytest.mark.parametrize("reverse", [False, True], ids=["forward", "reverse"])
@pytest.mark.parametrize("left,right,same", [
    ("Tome 1\u202f000", "Tome 1000", True),
    ("Tome 1\u202f000", "Tome 1001", False),
    ("Tome 1\u202f000", "Tome 1\u202f001", False),
    ("Tome 1\u202f000", "Tome 1", False),
    ("Tome 1\u202f000", "", False),
    ("Tome 1\u202f000\u202f000", "Tome 1000000", True),
    ("Tome 1\u202f20", "Tome 120", False),
    ("Vol. 1\u202f200", "Vol. 1200", True),
    ("#1\u202f200", "#1200", True),
])
def test_french_volume_grouping_only_affects_comparison(ticket, review, left, right, same, reverse):
    work, edition = (right, left) if reverse else (left, right)
    panel, choice = _search(review, ticket, work, edition)
    assert choice["subtitle"] == work and choice["isbn"] == (ISBN if same else "")
    assert (ISBN in panel.text) == same
    if same:
        assert choice["isbn_title"] == f"{TITLE}: {edition}"
        assert {f"{TITLE}: {name}" for name in (work, edition)} <= set(_Panel(panel).parts)

    # Isolate the second check: the selection alone agreed, but the ISBN
    # service may still return another volume. Keep the input spelling.
    _, selected = _search(review, ticket, work, work)
    assert selected["isbn"] == ISBN
    openlibrary.lookup.return_value = result.found("openlibrary", {
        **BOOK, "subtitle": edition, "publisher": "Grouped imprint"})
    edit = review(ticket, "choose", **selected)
    openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)
    draft = _fields(edit, "edit", TITLE, work, ISBN if same else "")
    if same:
        assert not edit.context.get("problem") and draft["publisher"] == "Grouped imprint"
        assert {f"{TITLE}: {name}" for name in (work, edition)} <= set(_Panel(edit).parts)
    else:
        assert edit.context["problem"] == "different" and "Grouped imprint" not in edit.text
        assert draft["publisher"] == BOOK["publisher"]


@pytest.mark.parametrize("separator", [": ", ", "])
@pytest.mark.parametrize("work_number,edition_number", [
    ("1\u202f000", "1000"), ("1000", "1\u202f000"),
    ("1\u00a0000", "1000"), ("1000", "1\u00a0000"),
    ("1\u202f000", "1\u00a0000"), ("1\u00a0000", "1\u202f000"),
])
def test_a_flattened_work_keeps_the_grouped_isbn_subtitle(
        ticket, review, editor_client, db, separator, work_number, edition_number):
    work = f"{TITLE}{separator}Tome {work_number}"
    subtitle = f"Tome {edition_number}"
    name = f"{TITLE}: {subtitle}"
    openlibrary.search_books.return_value = result.found("openlibrary", [
        {**BOOK, "title": work, "titles": [work, TITLE, name], "isbn_titles": [TITLE, name]}])
    panel = review(ticket, "title", query=TITLE)
    choice, = panel.context["choices"]
    assert (choice["title"], choice["subtitle"], choice["isbn"], choice["isbn_title"]) == (work, "", ISBN, name)
    assert {work, name} <= set(_Panel(panel).parts)
    openlibrary.lookup.assert_not_awaited()
    openlibrary.lookup.return_value = result.found("openlibrary", {**BOOK, "subtitle": subtitle})
    edit = review(ticket, "choose", **choice)
    assert {work, name} <= set(_Panel(edit).parts)
    draft = _fields(edit, "edit", TITLE, subtitle, ISBN)
    summary = review(ticket, "check", **draft)
    _save(editor_client, db, summary, TITLE, subtitle)
    openlibrary.lookup.assert_awaited_once_with(ISBN, ANY)
