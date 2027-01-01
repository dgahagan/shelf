"""A held book is found under any form of its ISBN.

New items store the ISBN-13. An old row can hold the ISBN-10, or a text with
hyphens or spaces, and the unique key takes that for another book, so every
check before an add has to look for all of them (`services/isbn_holder.py`).
"""

import pytest

from app import household
from app.auth import resolve_memberships
from app.database import get_db
from app.routers import hardcover, items_common
from app.services import (audiobookshelf, barcode_resolve, cross_library, isbn_holder, item_write,
                          komga_records, lists, provider_result)
from app.services import isbn as isbn_svc
from tests.conftest import (_add_member, _create_user, _insert_borrower, _insert_item, _insert_location,
                            hardcover_bound)

I13, I10 = "9780306406157", "0306406152"
X13, X10 = "9780804429573", "080442957X"
#: What an old row can hold -> the ISBN-13 it is scanned by.
OLD_FORMS = {
    "isbn-10": (I10, I13),
    "isbn-10-X": (X10, X13),
    "isbn-10-x": (X10.lower(), X13),
    "hyphens-10": ("0-306-40615-2", I13),
    "hyphens-13": ("978-0-306-40615-7", I13),
    "spaces": ("978 0 306 40615 7", I13),
    "odd-text": (" ISBN 9-780306406157.", I13),
}
FORMS = {"isbn-13": (I13, I13), **OLD_FORMS}

each_form = pytest.mark.parametrize("stored,isbn13", FORMS.values(), ids=FORMS.keys())
each_old_form = pytest.mark.parametrize("stored,isbn13", OLD_FORMS.values(), ids=OLD_FORMS.keys())


def _rows(db):
    return [tuple(row) for row in db.execute(
        "SELECT id, isbn, owned FROM items ORDER BY id")]


def _stub_lookup(monkeypatch, meanwhile=None, found=True):
    """The metadata lookup finds a book by someone else, so only an ISBN can
    match. `meanwhile` runs during it."""
    async def lookup(isbn13, *args, **kwargs):
        if meanwhile:
            meanwhile()
        if not found:
            return None, None, {}, provider_result.no_match("openlibrary")
        meta = {"title": "Found", "authors": "P. Rovider"}
        return meta, "openlibrary", {}, provider_result.found("openlibrary", meta)

    async def no_cover(*args, **kwargs):
        return None

    monkeypatch.setattr(items_common, "_lookup_metadata", lookup)
    monkeypatch.setattr("app.routers.store.covers.download_cover", no_cover)


def _scan(client, isbn, mode="add"):
    return client.post("/api/scan", data={"isbn": isbn, "media_type": "book", "mode": mode})


def _manual(client, isbn, mode="add"):
    return client.post("/api/items/manual", data={
        "isbn": isbn, "title": "Found", "media_type": "book", "mode": mode})


def _add(client, isbn, mode="add"):
    return client.post("/api/books/add", data={"isbn": isbn, "media_type": "book", "mode": mode})


def _photo(client, isbn, mode="add"):
    return client.post("/api/intake/confirm", json={
        "books": [{"title": "Found", "authors": "P. Rovider", "isbn": isbn, "media_type": "book"}],
        "owned": mode == "add"})


def _store(client, isbn, mode="wishlist"):
    return client.post("/api/store/queue", json={"isbns": [isbn]})


ROUTES = {
    "scan": (_scan, 'data-scan-status="duplicate"'),
    "manual": (_manual, 'data-scan-status="duplicate"'),
    "add-by-isbn": (_add, 'data-scan-status="duplicate"'),
    "photo-intake": (_photo, "ISBN already in library"),
    "store-mode": (_store, '"status":"duplicate"'),
}


@each_form
@pytest.mark.parametrize("route", ROUTES)
def test_a_held_book_is_not_added_again(route, stored, isbn13, admin_client, db, monkeypatch):
    _stub_lookup(monkeypatch)
    item_id = _insert_item(db, title="Held", authors="A. Author", isbn=stored)
    db.commit()
    post, answer = ROUTES[route]

    response = post(admin_client, isbn13)

    assert answer in response.text
    assert _rows(db) == [(item_id, stored, 1)]


@each_form
@pytest.mark.parametrize("route", ["scan", "manual", "add-by-isbn", "photo-intake"])
def test_adding_a_wished_book_buys_it(route, stored, isbn13, admin_client, db, monkeypatch):
    """The title is the photo's: a printed ISBN buys no wish with another one."""
    _stub_lookup(monkeypatch)
    item_id = _insert_item(db, title="Found", authors="A. Author", isbn=stored, owned=0, wishlisted=True)
    db.commit()

    ROUTES[route][0](admin_client, isbn13)

    assert _rows(db) == [(item_id, stored, 1)]
    assert not db.execute(
        f"SELECT {lists.WISHLISTED_SQL} FROM items_live i WHERE i.id = ?", (item_id,)).fetchone()[0]


@pytest.mark.parametrize("order", [(I10, I13), (I13, I10), ("0-306-40615-2", I13)])
@pytest.mark.parametrize("route", ["scan", "store-mode"])
def test_the_isbn_13_row_answers_when_both_forms_are_held(route, order, admin_client, db, monkeypatch):
    _stub_lookup(monkeypatch)
    ids = {isbn: _insert_item(db, title=f"Holds {isbn}", isbn=isbn) for isbn in order}
    db.commit()

    response = ROUTES[route][0](admin_client, I13)

    assert f"Holds {I13}" in response.text
    assert len(_rows(db)) == 2
    assert isbn_holder.live_item(db, I13, "book")["id"] == ids[I13]


def test_the_oldest_of_two_old_forms_answers(db):
    first = _insert_item(db, isbn="978-0-306-40615-7")
    _insert_item(db, isbn=I10)
    assert isbn_holder.live_item(db, I13, "book")["id"] == first


def test_other_books_do_not_match(db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _insert_item(db, isbn="B030640615")                             # an ASIN filed as an ISBN
    _insert_item(db, isbn="978-0-306-40616-4")                      # the next book
    _insert_item(db, isbn="0-306-40615-3")                          # a wrong check digit
    _insert_item(db, isbn=I10, media_type="ebook")                  # another media type
    _insert_item(db, isbn="979-10-306-4061-4")                      # not a 978 number
    _insert_item(db, isbn=I10, household_id=2)                      # another library
    _insert_item(db, isbn="0-306-40615-2", household_id=2)
    item_write.trash_item(db, _insert_item(db, isbn=I13))
    assert isbn_holder.live_item(db, I13, "book") is None
    assert isbn_holder.stored_forms(db, I13) == [I13, I10]


def test_a_979_number_has_no_isbn_10_and_is_found_with_hyphens(db):
    isbn13 = "9791090636071"
    assert isbn_svc.canonical_isbn_pair(isbn13) == (isbn13, None)
    item_id = _insert_item(db, isbn="979-10-90636-07-1")
    _insert_item(db, isbn="1090636071")
    assert isbn_holder.live_item(db, isbn13, "book")["id"] == item_id


@pytest.mark.parametrize("code", ["9780306406150", "5051892002172", ""])
def test_a_code_that_is_no_valid_isbn_is_only_itself(code, db):
    """`isbn13_to_isbn10` does not look at the check digit."""
    _insert_item(db, isbn=I10)
    _insert_item(db, isbn="0-306-40615-2")
    assert isbn_holder.stored_forms(db, code) == [code]


# ── A rival during the lookup ───────────────────────────────────────────────


def test_photo_intake_looks_for_every_form_again_before_it_inserts(admin_client, db, monkeypatch):
    def rival():
        with get_db() as conn:
            _insert_item(conn, title="Rival", authors="S. Omeone", isbn=I10)

    _stub_lookup(monkeypatch, meanwhile=rival)

    response = _photo(admin_client, I13)

    assert response.json()["skipped"] == [{"title": "Found", "reason": "ISBN already in library"}]
    assert [row[1] for row in _rows(db)] == [I10]


@pytest.mark.parametrize("route,found", [
    ("scan", True), ("add-by-isbn", True), ("store-mode", True), ("store-mode", False)])
def test_a_rival_add_of_the_isbn_10_answers_the_failed_insert(
        route, found, admin_client, db, monkeypatch):
    """The funnel stores a rival's ISBN-10 as the ISBN-13, so the key refuses
    the second insert and the route answers with the rival's row."""
    def rival():
        with get_db() as conn:
            item_write.insert_item(conn, {"title": "Rival", "isbn": I10, "media_type": "book"})

    _stub_lookup(monkeypatch, meanwhile=rival, found=found)
    post, answer = ROUTES[route]

    response = post(admin_client, I13)

    assert answer in response.text and "Rival" in response.text
    assert [row[1] for row in _rows(db)] == [I13]


def test_the_look_for_old_forms_reads_the_index_only(db):
    """It runs on every scan and under the write lock, so it must not read the
    rows of a large library."""
    seen = []
    db.set_trace_callback(seen.append)
    isbn_holder.stored_forms(db, I13)
    db.set_trace_callback(None)
    [read] = [sql for sql in seen if "GLOB" in sql]
    plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + read)]
    assert any("COVERING INDEX" in step and "household_id=?" in step for step in plan), plan


# ── Items you have: Lookup, Lend, Move, Shelf Fill and Hardcover ────────────


def _existing_item_scan(client, db, mode, isbn13):
    data = {"isbn": isbn13, "media_type": "book", "mode": mode}
    if mode == "lend":
        data["borrower_id"] = _insert_borrower(db, "Alice")
    if mode == "move":
        data["location_id"] = _insert_location(db, "Loft")
    db.commit()
    return client.post("/api/scan", data=data)


@each_form
@pytest.mark.parametrize("mode,answer", [
    ("lookup", "found"), ("lend", "checked_out"), ("move", "moved")])
def test_the_modes_for_an_item_you_have_find_it(mode, answer, stored, isbn13, admin_client, db):
    item_id = _insert_item(db, title="Held", isbn=stored)

    response = _existing_item_scan(admin_client, db, mode, isbn13)

    assert f'data-scan-status="{answer}"' in response.text and "Held" in response.text
    assert _rows(db) == [(item_id, stored, 1)]


@each_form
@pytest.mark.parametrize("mode", ["lookup", "lend", "move"])
def test_the_modes_for_an_item_you_have_name_it_in_trash(mode, stored, isbn13, admin_client, db):
    item_write.trash_item(db, _insert_item(db, title="Held", isbn=stored))

    response = _existing_item_scan(admin_client, db, mode, isbn13)

    assert 'data-scan-status="in_trash"' in response.text and "Held" in response.text


def test_a_live_old_form_answers_before_the_isbn_13_in_trash(db):
    live = _insert_item(db, title="Live", isbn=I10)
    item_write.trash_item(db, _insert_item(db, title="Gone", isbn=I13))
    db.commit()
    for hint in (None, "book"):
        assert barcode_resolve.resolve(I13, shelf_hint=hint)["id"] == live


@pytest.mark.parametrize("hint", [None, "auto", "book"])
@pytest.mark.parametrize("order", [(I10, I13), (I13, I10)])
def test_the_isbn_13_row_is_resolved_when_both_forms_are_held(order, hint, db):
    ids = {isbn: _insert_item(db, isbn=isbn) for isbn in order}
    db.commit()
    for scanned in (I13, I10, "978-0-306-40615-7"):
        assert barcode_resolve.resolve(scanned, shelf_hint=hint)["id"] == ids[I13]


def test_a_book_under_the_isbn_10_beats_an_ebook_under_the_isbn_13(db):
    _insert_item(db, isbn=I13, media_type="ebook")
    book = _insert_item(db, isbn=I10)
    db.commit()
    for hint in (None, "auto"):
        assert barcode_resolve.resolve(I13, shelf_hint=hint)["id"] == book


@pytest.mark.parametrize("held", [(I10,), (I13,), ("0-306-40615-2",)])
@pytest.mark.parametrize("scanned", ["9780306406150", "0306406153", "0-306-40615-3"])
def test_a_misread_code_names_no_book(scanned, held, db):
    """A computed check digit would make the right one of the wrong one (G240)."""
    for isbn in held:
        _insert_item(db, isbn=isbn)
    db.commit()
    for hint in (None, "auto"):
        assert barcode_resolve.resolve(scanned, shelf_hint=hint) is None


@pytest.mark.parametrize("bad", ["9780306406150", "0306406153"])
def test_a_misread_code_still_names_the_row_stored_under_it(bad, db):
    item_id = _insert_item(db, isbn=bad)
    _insert_item(db, isbn=I10)
    db.commit()
    assert barcode_resolve.resolve(bad)["id"] == item_id


def _import_from_hardcover(isbn):
    return hardcover._import_single_book_metadata(
        {"title": "Found", "authors": "P. Rovider", "isbn": isbn, "hardcover_book_id": 5},
        False, {}, **hardcover_bound())[0]


def _add_to_shelf(client, isbn):
    return client.post("/api/hardcover/add-to-shelf", json={
        "title": "Found", "authors": "P. Rovider", "isbn": isbn, "hardcover_book_id": 5}).json()


@each_form
def test_the_hardcover_import_updates_the_held_book(stored, isbn13, reader, db):
    item_id = _insert_item(db, title="Held", authors="A. Author", isbn=stored)
    db.commit()

    assert _import_from_hardcover(isbn13) == "updated"

    assert _rows(db) == [(item_id, stored, 1)]
    assert db.execute("SELECT title, hardcover_book_id FROM items").fetchone()[:] == ("Held", 5)


@each_form
def test_add_to_shelf_answers_with_the_held_book(stored, isbn13, editor_client, db):
    item_id = _insert_item(db, title="Held", authors="A. Author", isbn=stored)
    db.commit()

    assert _add_to_shelf(editor_client, isbn13) == {
        "ok": False, "message": "Already in your library", "item_id": item_id}
    assert _rows(db) == [(item_id, stored, 1)]


@pytest.mark.parametrize("stored", [I13, I10])
def test_hardcover_and_a_book_in_trash(stored, reader, editor_client, db):
    """The import leaves it there; Add to shelf brings it back."""
    item_id = _insert_item(db, title="Held", isbn=stored)
    item_write.trash_item(db, item_id)
    db.commit()

    assert _import_from_hardcover(I13) == "in_trash"
    assert db.execute("SELECT deleted_at FROM items").fetchone()[0]

    answer = _add_to_shelf(editor_client, I13)
    assert (answer["item_id"], answer["restored"]) == (item_id, True)
    assert db.execute("SELECT COUNT(*), MAX(deleted_at) FROM items").fetchone()[:] == (1, None)


# --- the readers that match an item without adding one by hand ----------------

@each_form
def test_a_komga_book_joins_the_item_that_holds_its_isbn(db, stored, isbn13):
    held = _insert_item(db, title="Held", isbn=stored, media_type="comic")

    result = komga_records.persist_candidate(db, {
        "komga_id": "book-1", "komga_library_id": "library-1", "library_kind": "comic",
        "title": "Another title", "isbn": isbn13})

    assert result == {"item_id": held, "action": "adopted", "adopted": True}
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1


@each_form
@pytest.mark.parametrize("origin", ["book", "audiobook"])
def test_a_book_and_its_audiobook_are_linked_by_the_isbn(db, stored, isbn13, origin):
    held = {"book": _insert_item(db, title="Held", isbn=stored, authors="A. Author"),
            "audiobook": _insert_item(db, title="Another title", isbn=isbn13,
                                      media_type="audiobook", authors="N. Body")}
    db.commit()

    assert audiobookshelf.auto_link([held[origin]]) == 1


@each_form
@pytest.mark.parametrize("key", ["isbn", "barcode"])
def test_also_in_names_a_library_whatever_form_it_stores(stored, isbn13, key):
    user = _create_user("dana", "password123", "Dana", "admin")["id"]
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Lib2')")
        _add_member(conn, user, household_id=2, role="member")
        _insert_item(conn, household_id=2, title="Held", isbn=stored)
    with household.household_scope(None), get_db() as conn:
        reader = {"id": user, **resolve_memberships(conn, user, 1)}

    assert cross_library.owners(reader, **{key: isbn13}) == ["Lib2"]
    if key == "isbn":
        assert cross_library.owners(reader, isbn=isbn13, media_type="book") == ["Lib2"]
        assert cross_library.owners(reader, isbn=isbn13, media_type="ebook") == []


@each_form
@pytest.mark.parametrize("mode, count", [("skip", "skipped"), ("update", "imported")])
def test_a_csv_row_finds_the_item_that_holds_its_isbn(admin_client, db, stored, isbn13, mode, count):
    held = _insert_item(db, title="Held", isbn=stored, publisher=None)
    db.commit()

    result = _import_csv(admin_client, isbn13, mode)

    assert {name: result[name] for name in COUNTS} == {**dict.fromkeys(COUNTS, 0), count: 1}
    row = db.execute("SELECT id, isbn, publisher FROM items").fetchall()
    assert [tuple(r) for r in row] == [(held, stored, "Ace" if mode == "update" else None)]


@each_form
@pytest.mark.parametrize("live_first", [True, False])
def test_a_csv_row_takes_the_live_item_before_one_in_trash(admin_client, db, stored, isbn13, live_first):
    other = "978-0-30640615-7" if isbn13 == I13 else "978-0-80442957-3"
    ids = [_insert_item(db, title="Held", isbn=text)
           for text in ((stored, other) if live_first else (other, stored))]
    gone = ids[1 if live_first else 0]
    item_write.trash_item(db, gone)
    db.commit()

    assert _import_csv(admin_client, isbn13, "skip")["skipped"] == 1

    assert [r[0] for r in db.execute("SELECT id FROM items WHERE deleted_at IS NOT NULL")] == [gone]


@each_form
def test_a_csv_row_brings_the_item_back_from_trash(admin_client, db, stored, isbn13):
    held = _insert_item(db, title="Held", isbn=stored)
    item_write.trash_item(db, held)
    db.commit()

    assert _import_csv(admin_client, isbn13, "skip")["restored"] == 1

    assert [tuple(r) for r in db.execute("SELECT id, deleted_at FROM items")] == [(held, None)]


COUNTS = ("imported", "skipped", "restored", "trashed", "error_count")


def _import_csv(client, isbn, mode):
    text = f"title,isbn,media_type,publisher\nAnother title,{isbn},book,Ace\n"
    return client.post("/api/import/csv", data={"mode": mode},
                       files={"file": ("books.csv", text, "text/csv")}).json()
