"""Which item a Kavita book belongs to, and what a sync may change on it."""

import json

import pytest

from app import household
from app.database import get_db
from app.services import kavita_records
from app.services.item_write import insert_item, trash_item, update_item_fields
from app.services.kavita_client import Book

EMPTY = dict.fromkeys(("title", "authors", "isbn", "series_name", "series_position", "publisher",
                       "publish_year", "language", "description", "page_count"))
ISBN, ISBN10, OTHER_ISBN = "9780000001054", "0000001058", "9780000001016"


def _book(chapter_id=1, title="Salt Roads", *, paths=None, hashes=None, library_id=1, series_id=1, **fields):
    return Book(chapter_id=chapter_id, library_id=library_id, series_id=series_id,
                paths=(f"/books/{chapter_id}.epub",) if paths is None else tuple(paths),
                hashes=(f"hash-{chapter_id}",) if hashes is None else tuple(hashes),
                fields={**EMPTY, "title": title, "authors": "Ada Quill", **fields})


def _sync(*books, complete=(1,)):
    """What one run does with the database. Returns the results by chapter."""
    with get_db() as db:
        matcher = kavita_records.Matcher(db, books)
    results = {}
    for book in books:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            results[book.chapter_id] = matcher.store(db, book)
    with get_db() as db:
        kavita_records.mark_missing(db, complete, matcher.seen)
    return results


def _one(*books, **kwargs):
    return _sync(*books, **kwargs)[books[0].chapter_id]


def _item(item_id):
    with get_db() as db:
        return dict(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())


def _records():
    with get_db() as db:
        return [dict(row) for row in db.execute("SELECT * FROM kavita_records ORDER BY id")]


def _count():
    with get_db() as db:
        return db.execute("SELECT COUNT(*) FROM items").fetchone()[0]


def _ebook(**fields):
    with get_db() as db:
        return int(insert_item(db, {"title": "Salt Roads", "media_type": "ebook", **fields}))


# --- a new book --------------------------------------------------------------


def test_a_new_book_becomes_an_owned_ebook_without_a_location():
    result = _one(_book(isbn=ISBN, series_name="The Merchant Coast", series_position=1.0, publisher="Quay",
                        publish_year=2001, language="en", description="Text"))
    assert result["action"] == "created"
    item = _item(result["item_id"])
    assert {name: item[name] for name in ("title", "authors", "isbn", "series_name", "series_position", "publisher",
                                          "publish_year", "language", "description", "media_type", "source", "owned",
                                          "location_id")} == {
        "title": "Salt Roads", "authors": "Ada Quill", "isbn": ISBN, "series_name": "The Merchant Coast",
        "series_position": 1.0, "publisher": "Quay", "publish_year": 2001, "language": "en",
        "description": "Text", "media_type": "ebook", "source": "kavita", "owned": 1, "location_id": None}


def test_a_series_location_makes_no_paper_copy():
    from tests.conftest import _insert_location
    with get_db() as db:
        location = _insert_location(db, "Shelf A")
        db.execute("INSERT INTO series_meta (name, household_id, default_location_id) VALUES "
                   "('Coast', (SELECT household_id FROM temp._scope), ?)", (location,))
    item_id = _one(_book(series_name="Coast", series_position=1.0))["item_id"]
    assert _item(item_id)["location_id"] is None
    with get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM item_copies WHERE location_id IS NOT NULL").fetchone()[0] == 0


def test_the_same_book_again_changes_nothing():
    book = _book(isbn=ISBN)
    item_id = _one(book)["item_id"]
    with get_db() as db:
        db.execute("UPDATE items SET updated_at = '2001-01-01 00:00:00'")
        db.execute("UPDATE kavita_records SET updated_at = '2001-01-01 00:00:00'")
    before = _records()
    assert _one(book) == {"action": "unchanged", "item_id": item_id}
    assert _item(item_id)["updated_at"] == "2001-01-01 00:00:00"
    assert _records() == before


# --- the same book under another number --------------------------------------


@pytest.mark.parametrize("change", [
    {"title": "Salt Road", "hashes": ["new"]},  # corrected in the file: the path stays
    {"paths": ["/other/place.epub"], "library_id": 3},  # moved: the content stays
])
def test_a_new_number_is_the_same_item(change):
    first = _book(paths=["/books/a.epub"], hashes=["same"])
    item_id = _one(first)["item_id"]
    again = _one(_book(9, **{"paths": ["/books/a.epub"], "hashes": ["same"], **change}), complete=(1, 3))
    assert again["item_id"] == item_id
    assert _count() == 1
    (record,) = _records()
    assert (record["chapter_id"], record["missing_since"]) == (9, None)
    assert _item(item_id)["title"] == change.get("title", "Salt Roads")


def test_a_shared_hash_joins_no_two_books():
    # Small PDFs of one program share the hash Kavita makes.
    a = _one(_book(1, "One", hashes=["pdf"], authors=None))["item_id"]
    results = _sync(_book(1, "One", hashes=["pdf"], authors=None), _book(2, "Two", hashes=["pdf"], authors=None))
    assert results[2]["action"] == "created" and results[2]["item_id"] != a
    # Both have new numbers and new paths: nothing says which is which.
    results = _sync(_book(3, "Three", hashes=["pdf"], authors=None), _book(4, "Four", hashes=["pdf"], authors=None))
    assert {r["action"] for r in results.values()} == {"created"}


def test_a_kavita_that_was_set_up_again_mixes_up_no_books():
    old = [_book(1, "One"), _book(2, "Two"), _book(3, "Three")]
    items = {book.title: r["item_id"] for book, r in zip(old, _sync(*old).values())}
    new = [_book(1, "Three", paths=old[2].paths, hashes=old[2].hashes),
           _book(2, "One", paths=old[0].paths, hashes=old[0].hashes),
           _book(3, "New", paths=["/books/new.epub"], hashes=["new"])]
    results = _sync(*new)
    assert [results[n]["action"] for n in (1, 2, 3)] == ["unchanged", "unchanged", "created"]
    assert (results[1]["item_id"], results[2]["item_id"]) == (items["Three"], items["One"])
    assert _item(items["Two"])["title"] == "Two"
    assert [r["missing_since"] is None for r in _records()] == [True, False, True, True]


def test_a_changed_title_under_the_same_number_is_the_same_book():
    book = _book()
    item_id = _one(book)["item_id"]
    assert _one(_book(title="Salt Road", hashes=["new"])) == {"action": "updated", "item_id": item_id}


# --- a book Shelf already has ------------------------------------------------


@pytest.mark.parametrize("stored", [ISBN, ISBN10])
def test_an_ebook_with_the_same_isbn_is_adopted(stored):
    item_id = _ebook(title="My own title", authors=None)
    with get_db() as db:  # an old row can hold the ISBN-10
        db.execute("UPDATE items SET isbn = ? WHERE id = ?", (stored, item_id))
    assert _one(_book(isbn=ISBN, publisher="Quay")) == {"action": "adopted", "item_id": item_id}
    item = _item(item_id)
    assert (item["title"], item["publisher"], item["source"], item["isbn"]) == (
        "My own title", "Quay", "manual", stored)


def test_a_paper_book_is_never_adopted():
    with get_db() as db:
        paper = int(insert_item(db, title="Salt Roads", authors="Ada Quill", isbn=ISBN, media_type="book"))
    result = _one(_book(isbn=ISBN))
    assert result["action"] == "created" and result["item_id"] != paper


@pytest.mark.parametrize("stored", ["Ada Quill", "Quill, A., Someone Else", "A. Quill"])
def test_the_same_title_and_author_is_adopted(stored):
    item_id = _ebook(authors=stored.replace("Quill, A.", "A. Quill"))
    assert _one(_book())["item_id"] == item_id
    assert _count() == 1


def test_a_subtitle_kept_apart_is_the_same_title():
    item_id = _ebook(title="Paper Harbour", subtitle="A Novel", authors="June Pike")
    assert _one(_book(title="Paper Harbour: A Novel", authors="June Pike, Karim Vale"))["item_id"] == item_id


@pytest.mark.parametrize("item,book", [
    ({"authors": None}, {}),  # no author on one side
    ({"authors": "Ada Quill"}, {"authors": None}),
    ({"authors": "Someone Else"}, {}),
    ({"authors": "Ada Quill", "isbn": OTHER_ISBN}, {"isbn": ISBN}),
    ({"authors": "Ada Quill", "series_name": "Coast", "series_position": 2}, {"series_name": "Coast",
                                                                             "series_position": 1.0}),
    ({"authors": "Ada Quill", "title": "Salt Roads: More"}, {}),
    ({"authors": "Ada Quill", "subtitle": "Volume 1"}, {"title": "Salt Roads Volume 2"}),
])
def test_what_speaks_against_the_same_title(item, book):
    item_id = _ebook(**item)
    result = _one(_book(**book))
    assert result["action"] == "created" and result["item_id"] != item_id


def test_two_items_that_fit_are_none():
    _ebook(authors="Ada Quill")
    _ebook(authors="Ada Quill", isbn=OTHER_ISBN)
    assert _one(_book())["action"] == "created"


def test_the_pdf_beside_the_epub_is_the_same_item():
    results = _sync(_book(1, isbn=ISBN), _book(2, paths=["/books/2.pdf"]))
    assert results[2] == {"action": "adopted", "item_id": results[1]["item_id"]}
    assert _count() == 1


def test_a_second_book_with_the_same_isbn_does_not_vanish_into_the_first():
    # One ISBN printed in every volume of a set.
    results = _sync(_book(1, "First", isbn=ISBN), _book(2, "Second", isbn=ISBN))
    assert results[2]["action"] == "created"
    assert _item(results[2]["item_id"])["isbn"] is None
    assert {r["action"] for r in _sync(_book(1, "First", isbn=ISBN), _book(2, "Second", isbn=ISBN)).values()} == {
        "unchanged"}


# --- Trash -------------------------------------------------------------------


def _trash(item_id):
    with get_db() as db:
        trash_item(db, item_id)


@pytest.mark.parametrize("again", [_book(), _book(9, "Salt Road", paths=["/books/1.epub"], hashes=["new"])])
def test_an_item_in_trash_stays_there(again):
    item_id = _one(_book())["item_id"]
    _trash(item_id)
    assert _one(again) == {"action": "in_trash", "item_id": item_id}
    assert _one(again)["action"] == "in_trash"
    assert _count() == 1 and _item(item_id)["deleted_at"] and _item(item_id)["title"] == "Salt Roads"


def test_a_book_whose_isbn_is_in_trash_is_not_added():
    item_id = _ebook(isbn=ISBN)
    _trash(item_id)
    assert _one(_book(isbn=ISBN)) == {"action": "in_trash", "item_id": item_id}
    assert _count() == 1 and _records() == []


def test_an_isbn_that_trash_holds_does_not_stop_the_other_changes():
    item_id = _one(_book())["item_id"]
    _trash(_ebook(title="Else", isbn=ISBN))
    assert _one(_book(isbn=ISBN, publisher="Quay"))["action"] == "updated"
    assert (_item(item_id)["isbn"], _item(item_id)["publisher"]) == (None, "Quay")


def test_an_isbn_arrives_once_the_other_item_is_gone():
    item_id = _one(_book())["item_id"]
    other = _ebook(title="Else", isbn=ISBN)
    assert _one(_book(isbn=ISBN))["action"] == "unchanged"
    with get_db() as db:
        update_item_fields(db, other, {"isbn": None})
    assert _one(_book(isbn=ISBN))["action"] == "updated"
    assert _item(item_id)["isbn"] == ISBN


# --- later changes -----------------------------------------------------------


def test_a_hand_edit_stays_until_kavita_says_something_new():
    book = _book(publisher="Quay", description="Old")
    item_id = _one(book)["item_id"]
    with get_db() as db:
        update_item_fields(db, item_id, {"title": "Mine", "description": None, "publisher": "Mine too"})
    assert _one(book)["action"] == "unchanged"
    assert (_item(item_id)["title"], _item(item_id)["description"]) == ("Mine", None)
    assert _one(_book(publisher="Quay", description="New"))["action"] == "updated"
    item = _item(item_id)
    assert (item["title"], item["description"], item["publisher"]) == ("Mine", "New", "Mine too")


def test_a_value_kavita_no_longer_sends_stays():
    item_id = _one(_book(isbn=ISBN, description="Text", series_name="Coast", series_position=1.0))["item_id"]
    assert _one(_book())["action"] == "unchanged"
    item = _item(item_id)
    assert (item["isbn"], item["description"], item["series_name"], item["series_position"]) == (
        ISBN, "Text", "Coast", 1.0)


def test_a_new_series_name_brings_its_number():
    item_id = _one(_book(series_name="Coast", series_position=1.0))["item_id"]
    with get_db() as db:
        update_item_fields(db, item_id, {"series_position": 7})
    _one(_book(series_name="Merchant Coast", series_position=1.0))
    assert (_item(item_id)["series_name"], _item(item_id)["series_position"]) == ("Merchant Coast", 1.0)


def test_the_same_authors_in_another_order_stay_as_they_are():
    item_id = _one(_book(authors="B Two, A One"))["item_id"]
    assert _one(_book(authors="A One, B Two"))["action"] == "unchanged"
    assert _item(item_id)["authors"] == "B Two, A One"
    assert _one(_book(authors="A One, C Three"))["action"] == "updated"


def test_a_changed_type_stays():
    item_id = _one(_book())["item_id"]
    with get_db() as db:
        update_item_fields(db, item_id, {"media_type": "book"})
    _one(_book(publisher="Quay"))
    assert _item(item_id)["media_type"] == "book"


def test_an_adopted_item_only_gets_what_it_lacks():
    item_id = _ebook(authors="Ada Quill", series_name="Mine", series_position=4)
    _one(_book(isbn=ISBN, series_name="Coast", series_position=4.0, publisher="Quay"))
    item = _item(item_id)
    assert (item["isbn"], item["series_name"], item["publisher"]) == (ISBN, "Mine", "Quay")
    _one(_book(title="Salt Road", publisher="Other", publish_year=2001, isbn=ISBN, hashes=["new"]))
    item = _item(item_id)
    assert (item["title"], item["publisher"], item["publish_year"]) == ("Salt Roads", "Quay", 2001)
    with get_db() as db:  # taken off by hand: the same value does not come back
        update_item_fields(db, item_id, {"publish_year": None})
    _one(_book(title="Salt Road", publisher="Other", publish_year=2001, isbn=ISBN, hashes=["new"]))
    assert _item(item_id)["publish_year"] is None


def test_a_book_of_two_files_keeps_its_title():
    # Kavita takes the title from either file, and can change its mind.
    two = {"paths": ["/a.epub", "/b.epub"], "hashes": ["a", "b"]}
    item_id = _one(_book(title="One", isbn=ISBN, **two))["item_id"]
    turned = {"paths": ["/b.epub", "/a.epub"], "hashes": ["b", "a"]}
    assert _one(_book(title="Two", isbn=OTHER_ISBN, publisher="Quay", **turned))["action"] == "updated"
    item = _item(item_id)
    assert (item["title"], item["isbn"], item["publisher"]) == ("One", ISBN, "Quay")
    # The files are parted: each path finds the item only once.
    results = _sync(_book(5, "One", paths=["/a.epub"], hashes=["a"]), _book(6, "Two", paths=["/b.epub"], hashes=["b"]))
    assert results[5]["item_id"] == item_id and results[6]["action"] == "created"


def test_a_series_gives_its_tags_to_a_new_book():
    from app.services import series_defaults
    with get_db() as db:
        series_defaults.add_tag(db, "Coast", "sea")
    item_id = _one(_book(series_name="Coast", series_position=1.0))["item_id"]
    with get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM item_tags WHERE item_id = ?", (item_id,)).fetchone()[0] == 1


# --- gone from Kavita --------------------------------------------------------


def _places(*item_ids):
    with get_db() as db:
        return {i: row["chapter_id"] for i, row in kavita_records.places(db, item_ids).items()}


def test_a_book_that_is_gone_keeps_its_item_and_loses_the_link():
    results = _sync(_book(1), _book(2, "Iron Bridges"))
    gone = results[1]["item_id"]
    before = _item(gone)
    _sync(_book(2, "Iron Bridges"))
    assert _item(gone) == before
    assert _places(gone) == {}
    with get_db() as db:
        assert kavita_records.count_missing(db) == 1
    _sync(_book(1), _book(2, "Iron Bridges"))
    assert _places(gone) == {gone: 1}
    with get_db() as db:
        assert kavita_records.count_missing(db) == 0


def test_a_library_that_was_not_read_to_its_end_marks_nothing():
    item_id = _one(_book())["item_id"]
    _sync(_book(2, "Iron Bridges", library_id=3), complete=(3,))
    assert _places(item_id) == {item_id: 1}


def test_an_item_with_a_second_file_is_not_missing():
    item_id = _sync(_book(1), _book(2, paths=["/books/2.pdf"]))[1]["item_id"]
    _sync(_book(2, paths=["/books/2.pdf"]))
    assert _places(item_id) == {item_id: 2}
    with get_db() as db:
        assert kavita_records.count_missing(db) == 0


# --- the link ----------------------------------------------------------------


def test_the_epub_opens_before_the_pdf():
    item_id = _sync(_book(1, paths=["/books/a.PDF"]), _book(2))[1]["item_id"]
    assert _places(item_id) == {item_id: 2}


def test_a_private_item_shows_its_link_only_to_who_may_see_it(viewer_user):
    item_id = _one(_book())["item_id"]
    with get_db() as db:
        update_item_fields(db, item_id, {"visibility": "private"})
    with household.user_scope(viewer_user["id"]):
        assert _places(item_id) == {}
    with household.user_scope(None):
        assert _places(item_id) == {item_id: 1}


def test_another_library_of_shelf_has_its_own_items(two_households):
    one, two = 1, 2
    with household.household_scope(one):
        first = _one(_book())["item_id"]
    with household.household_scope(two):
        assert _places(first) == {}
        second = _one(_book())
        assert second["action"] == "created"  # Kavita now fills this one
        assert _places(second["item_id"]) == {second["item_id"]: 1}
    with household.household_scope(one):
        assert _places(first) == {}
        assert _one(_book()) == {"action": "unchanged", "item_id": first}


# --- a merge -----------------------------------------------------------------


def test_a_merged_ebook_is_found_again(admin_client):
    keep = _ebook(title="By hand")
    book = _book(isbn=ISBN)
    gone = _one(book)["item_id"]
    answer = admin_client.post("/api/items/merge", json={"keep_id": keep, "merge_ids": [gone]}).json()
    assert answer == {"ok": True, "merged": 1}
    assert _places(keep) == {keep: 1}
    assert _one(_book(isbn=ISBN, title="New title"))["item_id"] == keep
    assert _item(keep)["title"] == "By hand"
    assert _count() == 1


def test_a_broken_note_of_the_last_values_is_no_error():
    item_id = _one(_book())["item_id"]
    with get_db() as db:
        db.execute("UPDATE kavita_records SET sent = '[broken'")
    assert _one(_book())["item_id"] == item_id
    assert json.loads(_records()[0]["sent"])["title"] == "Salt Roads"


def test_a_book_that_cannot_be_stored_leaves_nothing_behind(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("full")

    monkeypatch.setattr(kavita_records.Matcher, "_add", staticmethod(fail))
    with pytest.raises(RuntimeError):
        _sync(_book())
    assert _count() == 0


