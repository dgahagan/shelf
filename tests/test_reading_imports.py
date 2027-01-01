"""Tests for Goodreads / StoryGraph CSV import (services/reading_imports.py)."""
import io
from unittest.mock import AsyncMock, patch

import pytest

from app.services import reading_imports
from app.services.reading_imports import (
    CONSUMED_COLUMNS,
    GENERIC,
    GOODREADS,
    STORYGRAPH,
    _clean_date,
    _clean_isbn,
    detect_format,
    full_date_year,
    normalize_generic,
    normalize_goodreads,
    normalize_storygraph,
    split_series_title,
)
from tests.conftest import COVER_BYTES, _assert_ownership_partition, cover_download, personal_state

# Realistic export headers
GOODREADS_HEADER = (
    "Book Id,Title,Author,Author l-f,Additional Authors,ISBN,ISBN13,My Rating,"
    "Average Rating,Publisher,Binding,Number of Pages,Year Published,"
    "Original Publication Year,Date Read,Date Added,Bookshelves,"
    "Bookshelves with positions,Exclusive Shelf,My Review,Spoiler,"
    "Private Notes,Read Count,Owned Copies"
)

STORYGRAPH_HEADER = (
    "Title,Authors,Contributors,ISBN/UID,Format,Read Status,Date Added,"
    "Last Date Read,Dates Read,Read Count,Star Rating,Review,Tags,Owned?"
)


def _gr_row(title="Dune", author="Frank Herbert", additional="", isbn10="0441013597",
            isbn13="9780441013593", publisher="Ace", binding="Paperback", pages="412",
            year="2005", date_read="2023/08/15", shelf="read", owned_copies="0",
            my_rating="5"):
    return (
        f'123,{title},{author},"Herbert, Frank",{additional},'
        f'"=""{isbn10}""","=""{isbn13}""",{my_rating},4.25,{publisher},{binding},{pages},'
        f'{year},1965,{date_read},2023/01/02,favorites,favorites (#1),{shelf},,,,1,{owned_copies}'
    )


def _sg_row(title="The Hobbit", authors="J.R.R. Tolkien", isbn="9780547928227",
            fmt="digital", status="read", last_read="2023/02/20", owned="Yes",
            star="4.5"):
    return f'{title},{authors},,{isbn},{fmt},{status},2023-01-15,{last_read},,1,{star},,fantasy,{owned}'


def _post_csv(client, content, **fields):
    return client.post(
        "/api/import/csv",
        files={"file": ("export.csv", io.BytesIO(content.encode()), "text/csv")},
        data={"mode": "skip", **fields},
    )


def _normalized(header):
    return [f.strip().lower().replace(" ", "_") for f in header.split(",")]


# ---------------------------------------------------------------------------
# Format detection and field helpers
# ---------------------------------------------------------------------------


class TestDetection:
    def test_goodreads(self):
        assert detect_format(_normalized(GOODREADS_HEADER)) == GOODREADS

    def test_storygraph(self):
        assert detect_format(_normalized(STORYGRAPH_HEADER)) == STORYGRAPH

    def test_generic(self):
        assert detect_format(["title", "authors", "isbn"]) == GENERIC

    def test_empty(self):
        assert detect_format(None) == GENERIC


class TestCleanISBN:
    def test_strips_excel_wrapper(self):
        assert _clean_isbn('="9780441013593"') == "9780441013593"

    def test_isbn10_with_x_check_digit(self):
        assert _clean_isbn("080442957X") == "080442957X"
        assert _clean_isbn("080442957x") == "080442957X"

    def test_hyphens_stripped(self):
        assert _clean_isbn("978-0-441-01359-3") == "9780441013593"

    def test_empty_wrapper_is_none(self):
        assert _clean_isbn('=""') is None
        assert _clean_isbn("") is None
        assert _clean_isbn(None) is None

    def test_non_isbn_uid_dropped(self):
        assert _clean_isbn("B0DHKJ1234") is None  # ASIN-style UID
        assert _clean_isbn("12345") is None


class TestCleanDate:
    def test_slash_format(self):
        assert _clean_date("2023/08/15") == "2023-08-15"

    def test_iso_passthrough(self):
        assert _clean_date("2023-02-20") == "2023-02-20"

    def test_single_digit_padded(self):
        assert _clean_date("2023/8/5") == "2023-08-05"

    def test_garbage_is_none(self):
        assert _clean_date("not a date") is None
        assert _clean_date("") is None

    def test_impossible_calendar_date_is_none(self):
        assert _clean_date("2023/13/45") is None
        assert _clean_date("2023/02/30") is None
        assert _clean_date("2023/00/10") is None

    def test_leap_day_kept(self):
        assert _clean_date("2024/02/29") == "2024-02-29"


# ---------------------------------------------------------------------------
# Normalizers
# ---------------------------------------------------------------------------


class TestNormalizeGenericWishlisted:
    """normalize_generic's `wishlisted` column: accepted spellings and the
    absent/blank -> None cases. The importer does not read this value in
    plan 1 (items_csv.py) — this pins the parser alone."""

    @pytest.mark.parametrize("spelling", ["1", "true", "True", "TRUE", "yes", "Yes", "YES"])
    def test_truthy_spellings(self, spelling):
        n = normalize_generic({"title": "T", "wishlisted": spelling})
        assert n["wishlisted"] is True

    @pytest.mark.parametrize("spelling", ["0", "false", "False", "FALSE", "no", "No", "NO"])
    def test_falsy_spellings(self, spelling):
        n = normalize_generic({"title": "T", "wishlisted": spelling})
        assert n["wishlisted"] is False

    def test_blank_is_none(self):
        assert normalize_generic({"title": "T", "wishlisted": ""})["wishlisted"] is None

    def test_absent_column_is_none(self):
        assert normalize_generic({"title": "T"})["wishlisted"] is None


class TestNormalizeGenericTags:
    """normalize_generic's `tags` column, and the kids_book alias's Kids
    tag (T8) — the parser alone; the importer's own additive-only /
    length-check behavior is pinned in test_csv_roundtrip.py."""

    def test_semicolon_list_parsed(self):
        n = normalize_generic({"title": "T", "tags": "Signed; First Edition"})
        assert n["tags"] == ["Signed", "First Edition"]

    def test_absent_column_is_empty_list(self):
        assert normalize_generic({"title": "T"})["tags"] == []

    def test_blank_cell_is_empty_list(self):
        assert normalize_generic({"title": "T", "tags": ""})["tags"] == []

    def test_kids_book_media_type_earns_the_kids_tag(self):
        n = normalize_generic({"title": "T", "media_type": "kids_book"})
        assert n["media_type"] == "book"
        assert n["tags"] == ["Kids"]

    def test_plain_book_media_type_earns_no_tag(self):
        n = normalize_generic({"title": "T", "media_type": "book"})
        assert n["media_type"] == "book"
        assert n["tags"] == []

    def test_kids_book_does_not_duplicate_an_existing_kids_tag(self):
        n = normalize_generic({"title": "T", "media_type": "kids_book", "tags": "kids"})
        assert n["tags"] == ["kids"]  # NOCASE match on the row's own spelling wins


class TestNormalizeGoodreads:
    def _row(self, **over):
        base = {
            "title": "Dune", "author": "Frank Herbert", "additional_authors": "",
            "isbn": '="0441013597"', "isbn13": '="9780441013593"',
            "publisher": "Ace", "binding": "Paperback", "number_of_pages": "412",
            "year_published": "2005", "date_read": "2023/08/15",
            "exclusive_shelf": "read", "owned_copies": "0",
        }
        base.update(over)
        return base

    def test_full_mapping(self):
        n = normalize_goodreads(self._row())
        assert n["title"] == "Dune"
        assert n["isbn"] == "9780441013593"  # ISBN13 preferred
        assert n["reading_status"] == "read"
        assert n["date_finished"] == "2023-08-15"
        assert n["publish_year"] == 2005
        assert n["page_count"] == 412
        assert n["media_type"] == "book"
        # Goodreads is a reading tracker, not a shelf inventory: only an
        # explicit Owned Copies count marks possession.
        assert n["owned"] is False

    def test_owned_copies_marks_owned(self):
        assert normalize_goodreads(self._row(owned_copies="2"))["owned"] is True
        assert normalize_goodreads(self._row(owned_copies=""))["owned"] is False

    def test_series_extracted_from_title(self):
        n = normalize_goodreads(self._row(title="The Gray Man (Gray Man, #1)"))
        assert n["title"] == "The Gray Man"
        assert n["series_name"] == "Gray Man"
        assert n["series_position"] == 1.0

    def test_plain_title_has_no_series(self):
        n = normalize_goodreads(self._row(title="A Moveable Feast"))
        assert n["title"] == "A Moveable Feast"
        assert n["series_name"] is None
        assert n["series_position"] is None

    def test_additional_authors_joined(self):
        n = normalize_goodreads(self._row(additional_authors="Brian Herbert"))
        assert n["authors"] == "Frank Herbert, Brian Herbert"

    def test_isbn10_fallback(self):
        n = normalize_goodreads(self._row(isbn13='=""'))
        assert n["isbn"] == "0441013597"

    def test_kindle_binding_is_ebook(self):
        assert normalize_goodreads(self._row(binding="Kindle Edition"))["media_type"] == "ebook"

    def test_audio_binding_is_audiobook(self):
        assert normalize_goodreads(self._row(binding="Audible Audio"))["media_type"] == "audiobook"

    def test_to_read_shelf(self):
        n = normalize_goodreads(self._row(exclusive_shelf="to-read", date_read=""))
        assert n["reading_status"] == "want_to_read"
        assert n["date_finished"] is None

    def test_currently_reading_shelf(self):
        assert normalize_goodreads(self._row(exclusive_shelf="currently-reading"))["reading_status"] == "reading"


class TestNormalizeStorygraph:
    def _row(self, **over):
        base = {
            "title": "The Hobbit", "authors": "J.R.R. Tolkien",
            "isbn/uid": "9780547928227", "format": "digital",
            "read_status": "read", "last_date_read": "2023/02/20", "owned?": "Yes",
        }
        base.update(over)
        return base

    def test_full_mapping(self):
        n = normalize_storygraph(self._row())
        assert n["title"] == "The Hobbit"
        assert n["isbn"] == "9780547928227"
        assert n["media_type"] == "ebook"  # digital
        assert n["reading_status"] == "read"
        assert n["date_finished"] == "2023-02-20"
        assert n["owned"] is True

    def test_not_owned_is_not_owned(self):
        """The normaliser speaks only to `owned`; whether the row is
        wishlisted is the importer's decision (#125)."""
        n = normalize_storygraph(self._row(**{"owned?": "No"}))
        assert n["owned"] is False
        assert n["wishlisted"] is None

    def test_missing_owned_defaults_owned(self):
        assert normalize_storygraph(self._row(**{"owned?": ""}))["owned"] is True

    def test_did_not_finish_imports_as_dnf(self):
        assert normalize_storygraph(self._row(read_status="did-not-finish"))["reading_status"] == "dnf"

    def test_did_not_finish_carries_no_finish_date(self):
        n = normalize_storygraph(self._row(read_status="did-not-finish", last_date_read="2023-02-20"))
        assert n["date_finished"] is None

    def test_read_keeps_its_finish_date(self):
        n = normalize_storygraph(self._row(read_status="read", last_date_read="2023-02-20"))
        assert n["date_finished"] == "2023-02-20"

    def test_audio_format(self):
        assert normalize_storygraph(self._row(format="audio"))["media_type"] == "audiobook"


# ---------------------------------------------------------------------------
# Endpoint round-trips
# ---------------------------------------------------------------------------


class TestGoodreadsImport:
    def test_import_maps_fields(self, admin_client, db):
        csv_content = GOODREADS_HEADER + "\n" + _gr_row()
        data = _post_csv(admin_client, csv_content).json()
        assert data["format"] == "goodreads"
        assert data["imported"] == 1
        assert data["errors"] == []

        item = db.execute("SELECT * FROM items WHERE isbn = '9780441013593'").fetchone()
        assert item["title"] == "Dune"
        assert personal_state(db, item["id"])["reading_status"] == "read"
        assert personal_state(db, item["id"])["date_finished"] == "2023-08-15"
        assert item["owned"] == 0  # Owned Copies is 0 in the export
        assert item["source"] == "goodreads_import"
        _assert_ownership_partition(db)

    def test_owned_copies_imports_as_owned(self, admin_client, db):
        csv_content = GOODREADS_HEADER + "\n" + _gr_row(
            title="Owned Dune", isbn13="9780441172719", isbn10="0441172717",
            owned_copies="1")
        data = _post_csv(admin_client, csv_content).json()
        assert data["imported"] == 1
        item = db.execute("SELECT owned FROM items WHERE isbn = '9780441172719'").fetchone()
        assert item["owned"] == 1
        _assert_ownership_partition(db)

    def test_series_title_imports_split(self, admin_client, db):
        csv_content = GOODREADS_HEADER + "\n" + _gr_row(
            title='"The Gray Man (Gray Man, #1)"', isbn13="9780515147018",
            isbn10="0515147015")
        data = _post_csv(admin_client, csv_content).json()
        assert data["imported"] == 1
        item = db.execute(
            "SELECT title, series_name, series_position FROM items "
            "WHERE isbn = '9780515147018'").fetchone()
        assert item["title"] == "The Gray Man"
        assert item["series_name"] == "Gray Man"
        assert item["series_position"] == 1.0

    def test_to_read_wishlist_option(self, admin_client, db):
        """A to-read, zero-owned row is wishlisted with the option on and
        neither with it off (#125)."""
        from app.services import lists

        on = GOODREADS_HEADER + "\n" + _gr_row(
            title="Hyperion", isbn13="9780553283686", isbn10="0553283685",
            shelf="to-read", date_read="", owned_copies="0")
        assert _post_csv(admin_client, on, to_read_wishlist="1").json()["imported"] == 1
        off = GOODREADS_HEADER + "\n" + _gr_row(
            title="Endymion", isbn13="9780553572988", isbn10="0553572989",
            shelf="to-read", date_read="", owned_copies="0")
        assert _post_csv(admin_client, off).json()["imported"] == 1

        wished = db.execute("SELECT * FROM items WHERE isbn = '9780553283686'").fetchone()
        assert personal_state(db, wished["id"])["reading_status"] == "want_to_read"
        assert wished["owned"] == 0
        assert lists.is_member(db, lists.WISHLIST, wished["id"])
        neither = db.execute("SELECT * FROM items WHERE isbn = '9780553572988'").fetchone()
        assert personal_state(db, neither["id"])["reading_status"] == "want_to_read"
        assert neither["owned"] == 0
        assert not lists.is_member(db, lists.WISHLIST, neither["id"])
        _assert_ownership_partition(db)

    def test_read_unowned_imports_as_neither(self, admin_client, db):
        """The #125 reporter's case: a `read` book with no owned copies is
        neither owned nor wishlisted, and keeps its reading history — with
        the to-read option on, too."""
        from app.services import lists

        csv_content = GOODREADS_HEADER + "\n" + _gr_row(
            shelf="read", date_read="2023/08/15", owned_copies="0")
        data = _post_csv(admin_client, csv_content, to_read_wishlist="1").json()
        assert data["imported"] == 1
        assert data["errors"] == []
        item = db.execute("SELECT * FROM items WHERE isbn = '9780441013593'").fetchone()
        assert item["owned"] == 0
        assert not lists.is_member(db, lists.WISHLIST, item["id"])
        assert personal_state(db, item["id"])["reading_status"] == "read"
        assert personal_state(db, item["id"])["date_finished"] == "2023-08-15"
        _assert_ownership_partition(db)

    def test_in_file_duplicate_skipped(self, admin_client):
        csv_content = GOODREADS_HEADER + "\n" + _gr_row() + "\n" + _gr_row()
        data = _post_csv(admin_client, csv_content).json()
        assert data["imported"] == 1
        assert data["skipped"] == 1
        assert data["errors"] == []

    @pytest.mark.parametrize("mode", ["skip", "update"])
    @pytest.mark.parametrize("content", [
        "Title,Author,Bookshelves,Exclusive Shelf,Publisher\n"
        "Emma,Jane Austen,,read,First\nEmma,Jane Austen,,read,Second\n",
        "Title,Authors,ISBN/UID,Read Status,Star Rating\n"
        "Emma,Jane Austen,a1b2c3,read,4\nEmma,Jane Austen,d4e5f6,read,2\n",
    ], ids=["goodreads", "storygraph"])
    def test_a_repeated_title_with_no_isbn_is_one_item(self, admin_client, db, content, mode):
        for expected in ((1, 1), (0, 2) if mode == "skip" else (1, 1)):
            data = _post_csv(admin_client, content, mode=mode).json()
            assert data["format"] in ("goodreads", "storygraph")
            assert (data["imported"], data["skipped"], data["errors"]) == (*expected, [])
            assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1

    def test_update_mode_refreshes_status(self, admin_client, db):
        first = GOODREADS_HEADER + "\n" + _gr_row(shelf="currently-reading", date_read="")
        assert _post_csv(admin_client, first).json()["imported"] == 1

        second = GOODREADS_HEADER + "\n" + _gr_row(shelf="read", date_read="2024/01/05")
        data = _post_csv(admin_client, second, mode="update").json()
        assert data["imported"] == 1

        item = db.execute("SELECT * FROM items WHERE isbn = '9780441013593'").fetchone()
        assert personal_state(db, item["id"])["reading_status"] == "read"
        assert personal_state(db, item["id"])["date_finished"] == "2024-01-05"

    def test_covers_not_queued_in_tests(self, admin_client):
        """SHELF_DISABLE_COVER_ENRICH is set by conftest — no background task."""
        csv_content = GOODREADS_HEADER + "\n" + _gr_row()
        data = _post_csv(admin_client, csv_content, enrich_covers="1").json()
        assert data["covers_queued"] == 0


class TestStorygraphImport:
    def test_import_maps_fields(self, admin_client, db):
        csv_content = STORYGRAPH_HEADER + "\n" + _sg_row()
        data = _post_csv(admin_client, csv_content).json()
        assert data["format"] == "storygraph"
        assert data["imported"] == 1

        item = db.execute("SELECT * FROM items WHERE isbn = '9780547928227'").fetchone()
        assert item["title"] == "The Hobbit"
        assert item["media_type"] == "ebook"
        assert personal_state(db, item["id"])["reading_status"] == "read"
        assert item["source"] == "storygraph_import"
        _assert_ownership_partition(db)

    def test_read_unowned_imports_as_neither(self, admin_client, db):
        """A StoryGraph `read` row marked not owned is neither (#125)."""
        from app.services import lists

        csv_content = STORYGRAPH_HEADER + "\n" + _sg_row(
            title="Piranesi", isbn="9781635575637", owned="No", status="read",
            last_read="2023/03/04")
        data = _post_csv(admin_client, csv_content, to_read_wishlist="1").json()
        assert data["imported"] == 1
        item = db.execute("SELECT * FROM items WHERE isbn = '9781635575637'").fetchone()
        assert item["owned"] == 0
        assert not lists.is_member(db, lists.WISHLIST, item["id"])
        assert personal_state(db, item["id"])["reading_status"] == "read"
        assert personal_state(db, item["id"])["date_finished"] == "2023-03-04"
        _assert_ownership_partition(db)


class TestGenericStateColumns:
    """Shelf's own CSV carries `owned` and `wishlisted` (#125). The import
    resolves them in order: owned wins, then the file's `wishlisted` column,
    then the to-read option."""

    HEADER = "title,authors,isbn,media_type,owned,wishlisted"

    def _state(self, db, isbn):
        from app.services import lists

        row = db.execute("SELECT id, owned FROM items WHERE isbn = ?", (isbn,)).fetchone()
        return row["owned"], lists.is_member(db, lists.WISHLIST, row["id"])

    def test_wishlisted_column_is_honoured_with_the_option_off(self, admin_client, db):
        content = self.HEADER + "\nWish Book,A,9780441013593,book,0,1\n"
        data = _post_csv(admin_client, content).json()
        assert (data["imported"], data["errors"]) == (1, [])
        assert self._state(db, "9780441013593") == (0, True)
        _assert_ownership_partition(db)

    def test_owned_and_wishlisted_imports_owned_without_an_error(self, admin_client, db):
        content = self.HEADER + "\nBoth Book,A,9780441013593,book,1,1\n"
        data = _post_csv(admin_client, content).json()
        assert (data["imported"], data["errors"]) == (1, [])
        assert self._state(db, "9780441013593") == (1, False)
        _assert_ownership_partition(db)

    def test_present_wishlisted_zero_beats_the_to_read_option(self, admin_client, db):
        """Rule 2 before rule 3. A generic file carries no reading status, so
        the option is driven here through a patched normaliser row."""
        from app.services import reading_imports

        real = reading_imports.normalize_generic

        def with_status(row):
            norm = real(row)
            norm["reading_status"] = "want_to_read"
            return norm

        content = self.HEADER + "\nNeither Book,A,9780441013593,book,0,0\n"
        with patch.dict(reading_imports.NORMALIZERS,
                        {reading_imports.GENERIC: with_status}):
            data = _post_csv(admin_client, content, to_read_wishlist="1").json()
        assert (data["imported"], data["errors"]) == (1, [])
        assert self._state(db, "9780441013593") == (0, False)
        _assert_ownership_partition(db)

    def test_absent_wishlisted_column_falls_back_to_the_option(self, admin_client, db):
        """The same patched row with no `wishlisted` value reaches rule 3."""
        from app.services import reading_imports

        real = reading_imports.normalize_generic

        def with_status(row):
            norm = real(row)
            norm["reading_status"] = "want_to_read"
            return norm

        content = self.HEADER + "\nOption Book,A,9780441013593,book,0,\n"
        with patch.dict(reading_imports.NORMALIZERS,
                        {reading_imports.GENERIC: with_status}):
            data = _post_csv(admin_client, content, to_read_wishlist="1").json()
        assert (data["imported"], data["errors"]) == (1, [])
        assert self._state(db, "9780441013593") == (0, True)
        _assert_ownership_partition(db)

    def test_legacy_export_without_an_owned_column(self, admin_client, db):
        """A 0.41.1 export has `wishlisted` but no `owned`: membership meant
        not owned, and every other row was owned."""
        content = (
            "title,authors,isbn,media_type,wishlisted\n"
            "Old Wish,A,9780441013593,book,1\n"
            "Old Owned,A,9780553283686,book,0\n"
        )
        data = _post_csv(admin_client, content).json()
        assert (data["imported"], data["errors"]) == (2, [])
        assert self._state(db, "9780441013593") == (0, True)
        assert self._state(db, "9780553283686") == (1, False)
        _assert_ownership_partition(db)

    def test_update_mode_moves_a_row_through_all_three_states(self, admin_client, db):
        from tests.conftest import _insert_item

        _insert_item(db, title="Mover", isbn="9780441013593", media_type="book", owned=1)
        db.execute("COMMIT")

        for owned, wished, expected in (("0", "1", (0, True)),
                                        ("0", "0", (0, False)),
                                        ("1", "0", (1, False))):
            content = self.HEADER + f"\nMover,A,9780441013593,book,{owned},{wished}\n"
            data = _post_csv(admin_client, content, mode="update").json()
            assert (data["imported"], data["errors"]) == (1, [])
            assert self._state(db, "9780441013593") == expected, (owned, wished)
        _assert_ownership_partition(db)

    def test_update_mode_without_state_columns_leaves_state_alone(self, admin_client, db):
        """G87: a metadata-only CSV must not flip a wishlisted or neither row
        to owned — nor un-wish an item because its `owned` alone was given."""
        from tests.conftest import _insert_item

        _insert_item(db, title="Stay Neither", isbn="9780441013593", media_type="book",
                     owned=0)
        _insert_item(db, title="Stay Wished", isbn="9780553283686", media_type="book",
                     owned=0, wishlisted=True)
        db.execute("COMMIT")

        content = (
            "title,authors,isbn,media_type,publisher\n"
            "Stay Neither,A,9780441013593,book,New Pub\n"
            "Stay Wished,A,9780553283686,book,New Pub\n"
        )
        data = _post_csv(admin_client, content, mode="update").json()
        assert (data["imported"], data["errors"]) == (2, [])
        assert self._state(db, "9780441013593") == (0, False)
        assert self._state(db, "9780553283686") == (0, True)
        publisher = db.execute(
            "SELECT publisher FROM items WHERE isbn = '9780441013593'"
        ).fetchone()["publisher"]
        assert publisher == "New Pub"

        owned_only = self.HEADER.replace(",wishlisted", "") + (
            "\nStay Wished,A,9780553283686,book,0\n"
        )
        data = _post_csv(admin_client, owned_only, mode="update").json()
        assert (data["imported"], data["errors"]) == (1, [])
        assert self._state(db, "9780553283686") == (0, True)
        _assert_ownership_partition(db)


class TestGenericStillWorks:
    def test_generic_format_reported(self, admin_client):
        csv_content = "title,authors,isbn\nSome Book,Someone,9780000001115"
        data = _post_csv(admin_client, csv_content).json()
        assert data["format"] == "generic"
        assert data["imported"] == 1
        assert data["covers_queued"] == 0


# ---------------------------------------------------------------------------
# Value-funnel boundary on /api/import/csv (#54, T5)
# ---------------------------------------------------------------------------


class TestCsvValueFunnel:
    """import_csv routes every insert/update through item_write's funnel —
    a bad value reports on the row it came from and the next row still
    imports, rather than 500ing the whole upload."""

    def test_invalid_isbn_row_imports_without_it_and_is_listed(self, admin_client, db):
        csv_content = (
            "title,authors,isbn,media_type\n"
            "Bad ISBN Book,Author One,9780441172710,book\n"
            "Good Book,Author Two,9780441013593,book\n"
        )
        data = _post_csv(admin_client, csv_content).json()
        assert (data["imported"], data["errors"]) == (2, [])
        assert data["isbn_dropped"] == [
            {"row": 2, "title": "Bad ISBN Book", "isbn": "9780441172710"}]
        assert data["isbn_dropped_count"] == 1
        assert [r["isbn"] for r in db.execute(
            "SELECT isbn FROM items WHERE title = 'Bad ISBN Book'")] == [None]
        assert db.execute(
            "SELECT COUNT(*) c FROM items WHERE title = 'Good Book'"
        ).fetchone()["c"] == 1

    def test_error_count_is_the_true_total_not_the_capped_list(self, admin_client):
        """`errors` is capped at 20 for the wire; the UI lists those but shows
        `error_count`, so a 30-bad-row import cannot report "20"
        (test-drive Observation 2)."""
        rows = "".join(f"Bad Row {i},{'A' * 1001},,book\n" for i in range(30))
        data = _post_csv(admin_client, "title,authors,isbn,media_type\n" + rows).json()
        assert data["imported"] == 0
        assert len(data["errors"]) == 20
        assert data["error_count"] == 30

    def test_unknown_media_type_row_reports(self, admin_client, db):
        csv_content = "title,authors,isbn,media_type\nWidget Book,Author,9780441013593,widget\n"
        data = _post_csv(admin_client, csv_content).json()
        assert data["imported"] == 0
        assert any("widget" in e for e in data["errors"])
        assert db.execute(
            "SELECT COUNT(*) c FROM items WHERE title = 'Widget Book'"
        ).fetchone()["c"] == 0

    def test_isbn10_row_stores_canonical_pair(self, admin_client, db):
        csv_content = "title,authors,isbn,media_type\nTen Digit,Author,054792822X,book\n"
        data = _post_csv(admin_client, csv_content).json()
        assert data["imported"] == 1
        item = db.execute(
            "SELECT isbn, isbn10 FROM items WHERE title = 'Ten Digit'"
        ).fetchone()
        assert item["isbn"] == "9780547928227"
        assert item["isbn10"] == "054792822X"

    def test_reading_tracker_update_applies_to_read_wishlist(self, admin_client, db):
        """The COALESCE-shaped update path — mode=update on an existing
        row — applies the to_read_wishlist option through the funnel's
        update_item_fields, not raw SQL (#54). With the option on, a
        zero-owned `to-read` row becomes wishlisted and a zero-owned `read`
        row becomes neither (#125)."""
        from app.services import lists
        from tests.conftest import _insert_item

        to_read_id = _insert_item(db, title="Hyperion", isbn="9780553283686",
                                  media_type="book", owned=1)
        read_id = _insert_item(db, title="Dune", isbn="9780441013593",
                               media_type="book", owned=1)
        db.execute("COMMIT")

        csv_content = GOODREADS_HEADER + "\n" + _gr_row(
            title="Hyperion", isbn13="9780553283686", isbn10="0553283685",
            shelf="to-read", date_read="", owned_copies="0") + "\n" + _gr_row(
            shelf="read", owned_copies="0")
        data = _post_csv(admin_client, csv_content, mode="update",
                         to_read_wishlist="1").json()
        assert data["imported"] == 2
        assert data["errors"] == []

        item = db.execute(
            "SELECT owned FROM items WHERE id = ?", (to_read_id,)
        ).fetchone()
        assert personal_state(db, to_read_id)["reading_status"] == "want_to_read"
        assert item["owned"] == 0
        assert lists.is_member(db, lists.WISHLIST, to_read_id)
        item = db.execute(
            "SELECT owned FROM items WHERE id = ?", (read_id,)
        ).fetchone()
        assert personal_state(db, read_id)["reading_status"] == "read"
        assert item["owned"] == 0
        assert not lists.is_member(db, lists.WISHLIST, read_id)
        _assert_ownership_partition(db)


# ---------------------------------------------------------------------------
# Background cover enrichment
# ---------------------------------------------------------------------------


class TestCoverEnrichment:
    """`resolve_missing_cover`'s own logic — enrichment no longer runs it

    inline via `_enrich_import_covers`; that function just hands item ids to
    the cover queue now (see TestEnrichImportCoversQueues below). These
    tests drive the resolver directly, same as tests/test_cover_retry.py.
    """

    @pytest.mark.asyncio
    async def test_enrich_sets_cover_path(self, db):
        from tests.conftest import _insert_item
        from app.routers import items_common

        item_id = _insert_item(db, title="Enrich Me", isbn="9780441013593")
        db.execute("COMMIT")  # make visible to the task's own connections

        with patch("app.routers.items.covers.download_cover",
                   new=cover_download(f"covers/{item_id}.jpg")) as dl:
            await items_common.resolve_missing_cover(item_id, None)
            dl.assert_awaited_once()

        from app.database import get_db
        with get_db() as conn:
            row = conn.execute("SELECT cover_path FROM items WHERE id = ?", (item_id,)).fetchone()
        assert row["cover_path"] == f"covers/{item_id}.jpg"

    @pytest.mark.asyncio
    async def test_enrich_skips_items_with_cover(self, db):
        from tests.conftest import _insert_item
        from app.routers import items_common

        item_id = _insert_item(db, title="Has Cover", isbn="9780553283686",
                               cover_path="covers/existing.jpg")
        db.execute("COMMIT")

        with patch("app.routers.items.covers.download_cover", new=AsyncMock()) as dl:
            await items_common.resolve_missing_cover(item_id, None)
            dl.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_enrich_recovers_isbn_by_title_search(self, db):
        """Items imported without an ISBN (Goodreads omits them for many
        editions) get one from an Open Library title/author search."""
        from tests.conftest import _insert_item
        from app.routers import items_common

        item_id = _insert_item(db, title="The Gray Man", authors="Mark Greaney",
                               isbn=None)
        db.execute("COMMIT")

        search_result = [{"title": "The Gray Man", "authors": "Mark Greaney",
                          "isbn": "9780515147018", "cover_url": "https://covers.example/1.jpg",
                          "publish_year": 2009, "publisher": None, "page_count": None}]
        with patch("app.services.openlibrary.search_by_title_author",
                   new=AsyncMock(return_value=search_result)), \
             patch("app.routers.items.covers.download_cover",
                   new=cover_download(f"covers/{item_id}.jpg")) as dl:
            await items_common.resolve_missing_cover(item_id, None)
            dl.assert_awaited_once()
            assert dl.await_args.args[2] == "https://covers.example/1.jpg"

        from app.database import get_db
        with get_db() as conn:
            row = conn.execute("SELECT isbn, isbn10, cover_path FROM items WHERE id = ?",
                               (item_id,)).fetchone()
        assert row["isbn"] == "9780515147018"
        assert row["isbn10"] == "051514701X"  # derived from the ISBN-13
        assert row["cover_path"] == f"covers/{item_id}.jpg"

    @pytest.mark.asyncio
    async def test_enrich_recovered_isbn_with_a_bad_digit_is_not_stored(self, db):
        """A provider's ISBN is pre-cleaned: dropped on failure, never
        refused — the cover still downloads from the search's cover_url (#54)."""
        from tests.conftest import _insert_item
        from app.routers import items_common

        item_id = _insert_item(db, title="The Gray Man", authors="Mark Greaney",
                               isbn=None)
        db.execute("COMMIT")

        search_result = [{"title": "The Gray Man", "authors": "Mark Greaney",
                          "isbn": "9780441172710", "cover_url": "https://covers.example/1.jpg",
                          "publish_year": 2009, "publisher": None, "page_count": None}]
        with patch("app.services.openlibrary.search_by_title_author",
                   new=AsyncMock(return_value=search_result)), \
             patch("app.routers.items.covers.download_cover",
                   new=cover_download(f"covers/{item_id}.jpg")) as dl:
            await items_common.resolve_missing_cover(item_id, None)
            dl.assert_awaited_once()
            assert dl.await_args.args[2] == "https://covers.example/1.jpg"

        from app.database import get_db
        with get_db() as conn:
            row = conn.execute("SELECT isbn, isbn10, cover_path FROM items WHERE id = ?",
                               (item_id,)).fetchone()
        assert row["isbn"] is None
        assert row["isbn10"] is None
        assert row["cover_path"] == f"covers/{item_id}.jpg"

    @pytest.mark.asyncio
    async def test_enrich_title_search_rejects_wrong_author(self, db):
        """Adaptations and study guides of famous titles rank high in title
        searches — a hit by a different author must not be applied."""
        from tests.conftest import _insert_item
        from app.routers import items_common

        item_id = _insert_item(db, title="1984", authors="George Orwell", isbn=None)
        db.execute("COMMIT")

        search_result = [{"title": "1984 (adaptation)", "authors": "Michael Dean",
                          "isbn": "9780000000002", "cover_url": "https://covers.example/x.jpg",
                          "publish_year": None, "publisher": None, "page_count": None}]
        with patch("app.services.openlibrary.search_by_title_author",
                   new=AsyncMock(return_value=search_result)), \
             patch("app.routers.items.covers.download_cover", new=AsyncMock()) as dl:
            await items_common.resolve_missing_cover(item_id, None)
            dl.assert_not_awaited()

        from app.database import get_db
        with get_db() as conn:
            row = conn.execute("SELECT isbn FROM items WHERE id = ?", (item_id,)).fetchone()
        assert row["isbn"] is None

    @pytest.mark.asyncio
    async def test_enrich_falls_back_to_search_when_isbn_cover_fails(self, db):
        """An item whose own edition ISBN has no cover anywhere still gets
        one from the work's best-known edition via title search — but its
        existing ISBN is never overwritten."""
        from tests.conftest import _insert_item
        from app.routers import items_common

        item_id = _insert_item(db, title="Pride and Prejudice", authors="Jane Austen",
                               isbn="9781102008545")
        db.execute("COMMIT")

        search_result = [{"title": "Pride and Prejudice", "authors": "Jane Austen",
                          "isbn": "9780141439518", "cover_url": "https://covers.example/pp.jpg",
                          "publish_year": None, "publisher": None, "page_count": None}]

        async def dl_side_effect(item_id_, isbn, cover_url, cover_id, client, *, into, **kw):
            if not cover_url:
                return None  # ISBN chain fails
            into.content = COVER_BYTES
            return f"covers/{item_id_}.jpg"

        with patch("app.services.openlibrary.search_by_title_author",
                   new=AsyncMock(return_value=search_result)), \
             patch("app.routers.items.covers.download_cover",
                   new=AsyncMock(side_effect=dl_side_effect)) as dl:
            await items_common.resolve_missing_cover(item_id, None)
            assert dl.await_count == 2  # own-ISBN attempt, then search cover

        from app.database import get_db
        with get_db() as conn:
            row = conn.execute("SELECT isbn, cover_path FROM items WHERE id = ?",
                               (item_id,)).fetchone()
        assert row["isbn"] == "9781102008545"  # untouched
        assert row["cover_path"] == f"covers/{item_id}.jpg"

    @pytest.mark.asyncio
    async def test_enrich_recovered_isbn_collision_not_stored(self, db):
        """If another item already holds the recovered ISBN, keep the cover
        but leave this item's ISBN empty (no UNIQUE surprises, no mislinks)."""
        from tests.conftest import _insert_item
        from app.routers import items_common

        _insert_item(db, title="Already Here", isbn="9780515147018")
        item_id = _insert_item(db, title="The Gray Man", authors="Mark Greaney",
                               isbn=None)
        db.execute("COMMIT")

        search_result = [{"title": "The Gray Man", "authors": "Mark Greaney",
                          "isbn": "9780515147018", "cover_url": "https://covers.example/1.jpg",
                          "publish_year": None, "publisher": None, "page_count": None}]
        with patch("app.services.openlibrary.search_by_title_author",
                   new=AsyncMock(return_value=search_result)), \
             patch("app.routers.items.covers.download_cover",
                   new=cover_download(f"covers/{item_id}.jpg")):
            await items_common.resolve_missing_cover(item_id, None)

        from app.database import get_db
        with get_db() as conn:
            row = conn.execute("SELECT isbn, cover_path FROM items WHERE id = ?",
                               (item_id,)).fetchone()
        assert row["isbn"] is None
        assert row["cover_path"] == f"covers/{item_id}.jpg"


GRAY_MAN = {"title": "The Gray Man", "authors": "Mark Greaney", "isbn": "9780515147018",
            "cover_url": "https://covers.example/1.jpg"}
ANOTHER_BOOK = {"title": "The Gray Man Returns", "authors": "Mark Greaney",
                "isbn": "9780441013593", "cover_url": "https://covers.example/2.jpg"}


class TestTheTitleSearchMustNameTheBook:
    """The author alone does not say which of their books an answer is."""

    async def _resolve(self, db, monkeypatch, *answers, **item):
        """Run the resolver; the item afterwards, and every download's (isbn, url)."""
        from tests.conftest import _insert_item
        from app.routers import items_common

        item_id = _insert_item(db, **{"title": "The Gray Man", "authors": "Mark Greaney",
                                      "isbn": None, "source": "csv", **item})
        db.commit()
        downloads = []

        async def _download(item_id, isbn, cover_url, cover_id, client, *, into, **kwargs):
            downloads.append((isbn, cover_url))
            if not cover_url:
                return None
            into.content = COVER_BYTES
            return f"covers/{item_id}.jpg"

        monkeypatch.setattr(items_common.covers, "download_cover", _download)
        monkeypatch.setattr(items_common.openlibrary, "search_by_title_author",
                            AsyncMock(return_value=list(answers)))
        await items_common.resolve_missing_cover(item_id, None)
        row = db.execute("SELECT isbn, cover_path FROM items WHERE id = ?", (item_id,)).fetchone()
        return tuple(row), downloads

    async def test_another_title_gives_neither_isbn_nor_cover(self, db, monkeypatch):
        assert await self._resolve(db, monkeypatch, ANOTHER_BOOK) == ((None, None), [])

    async def test_the_second_answer_is_used_when_the_first_is_refused(self, db, monkeypatch):
        (isbn, cover), downloads = await self._resolve(db, monkeypatch, ANOTHER_BOOK, GRAY_MAN)
        assert (isbn, bool(cover)) == (GRAY_MAN["isbn"], True)
        assert downloads == [(None, GRAY_MAN["cover_url"])]

    @pytest.mark.parametrize("authors", [None, "", " "])
    async def test_without_an_author_a_refused_answer_ends_the_search(
            self, authors, db, monkeypatch):
        """A later answer could be a book about the book, and nothing would show it."""
        assert await self._resolve(
            db, monkeypatch, ANOTHER_BOOK, GRAY_MAN, authors=authors) == ((None, None), [])

    async def test_without_an_author_the_first_answer_is_used(self, db, monkeypatch):
        (isbn, cover), _ = await self._resolve(
            db, monkeypatch, GRAY_MAN, ANOTHER_BOOK, authors=None)
        assert (isbn, bool(cover)) == (GRAY_MAN["isbn"], True)

    async def test_an_item_with_an_isbn_takes_no_cover_from_another_title(self, db, monkeypatch):
        own = "9781102008545"
        row, downloads = await self._resolve(db, monkeypatch, ANOTHER_BOOK, isbn=own)
        assert (row, downloads) == ((own, None), [(own, None)])

    async def test_another_edition_gives_the_works_cover_and_no_isbn(self, db, monkeypatch):
        (isbn, cover), downloads = await self._resolve(
            db, monkeypatch, {**GRAY_MAN, "titles": ["The Gray Man", "The Gray Man 2"],
                              "isbn_titles": ["The Gray Man 2"],
                              "work_cover_url": "https://covers.example/work.jpg"})
        assert (isbn, bool(cover)) == (None, True)
        assert downloads == [(None, "https://covers.example/work.jpg")]


class TestEnrichImportCoversQueues:
    """`_enrich_import_covers` now just hands item ids to the cover queue —
    no download happens on this path anymore, that's the worker's job."""

    @pytest.mark.asyncio
    async def test_enrich_import_covers_queues_items(self, db):
        from tests.conftest import _insert_item
        from app.routers.items_common import _enrich_import_covers
        from app.services import cover_queue

        item_id_a = _insert_item(db, title="Queue Me A", isbn="9780441013593")
        item_id_b = _insert_item(db, title="Queue Me B", isbn="9780553283686")
        db.execute("COMMIT")

        with patch("app.routers.items.covers.download_cover", new=AsyncMock()) as dl:
            await _enrich_import_covers([item_id_a, item_id_b])
            dl.assert_not_awaited()

        assert cover_queue.stats()["queued"] == 2

    @pytest.mark.asyncio
    async def test_enrich_import_covers_empty_list_queues_nothing(self, db):
        from app.routers.items_common import _enrich_import_covers
        from app.services import cover_queue

        await _enrich_import_covers([])
        assert cover_queue.stats()["queued"] == 0

    @pytest.mark.asyncio
    async def test_non_book_items_are_not_queued(self, db):
        """A non-book row is dropped at the shared hand-off before it ever
        reaches the queue (G29) — resolve_missing_cover's title-search
        fallback would otherwise write a book's ISBN and cover onto it."""
        from tests.conftest import _insert_item
        from app.routers.items_common import _enrich_import_covers
        from app.services import cover_queue

        book_id = _insert_item(db, title="A Book", isbn="9780441013593", media_type="book")
        dvd_id = _insert_item(db, title="A DVD", isbn=None, media_type="dvd")
        db.execute("COMMIT")

        await _enrich_import_covers([book_id, dvd_id])

        assert cover_queue.stats()["queued"] == 1
        queued_job = cover_queue._get_queue().get_nowait()
        assert queued_job.item_id == book_id

    def test_filter_preserves_order_and_chunks(self, db, monkeypatch):
        """Chunking must not reorder results — pin input order against a
        chunk size small enough to force multiple round-trips."""
        from tests.conftest import _insert_item
        from app.services import cover_queue

        monkeypatch.setattr(cover_queue, "FILTER_CHUNK_SIZE", 3)
        ids = [_insert_item(db, title=f"Book {i}", isbn=f"978000000{i:04d}")
               for i in range(7)]
        db.execute("COMMIT")
        # Query in an order deliberately different from insertion (= id/db)
        # order, so a filter that quietly returns database order fails this.
        query_order = list(reversed(ids))

        result = cover_queue.filter_cover_eligible(query_order)

        assert result == query_order

    def test_csv_covers_queued_counts_only_book_rows(self, admin_client, monkeypatch, db):
        """import_csv's covers_queued count — and what it hands to the
        fire-and-forget enrichment task — must reflect only book-ish rows
        (G29), not every row that happened to get an ISBN."""
        monkeypatch.delenv("SHELF_DISABLE_COVER_ENRICH", raising=False)
        csv_content = (
            "title,authors,isbn,media_type\n"
            "Some Book,Someone,9780000001115,book\n"
            "Some DVD,,9780000002228,dvd"
        )
        with patch("app.routers.items_common._enrich_import_covers", new=AsyncMock()) as enrich:
            data = _post_csv(admin_client, csv_content, enrich_covers="1").json()

        assert data["covers_queued"] == 1
        book_id = db.execute(
            "SELECT id FROM items WHERE isbn = '9780000001115'"
        ).fetchone()["id"]
        enrich.assert_called_once_with([book_id])


class TestSplitSeriesTitle:
    def test_standard_form(self):
        assert split_series_title("The Gray Man (Gray Man, #1)") == \
            ("The Gray Man", "Gray Man", 1.0)

    def test_fractional_position(self):
        assert split_series_title("Novella (Saga, #2.5)") == ("Novella", "Saga", 2.5)

    def test_no_comma_before_hash(self):
        assert split_series_title("Hyperion (Hyperion Cantos #1)") == \
            ("Hyperion", "Hyperion Cantos", 1.0)

    def test_multi_series_takes_first(self):
        title, series, pos = split_series_title(
            "Ender's Game (Ender's Saga, #1; Ender Universe, #12)")
        assert title == "Ender's Game"
        assert series == "Ender's Saga"
        assert pos == 1.0

    def test_plain_parenthetical_untouched(self):
        # Not a series marker — no #N, so leave the title alone
        assert split_series_title("Sanctuary (a novel)") == \
            ("Sanctuary (a novel)", None, None)

    def test_no_parens(self):
        assert split_series_title("Dune") == ("Dune", None, None)

    def test_empty(self):
        assert split_series_title(None) == ("", None, None)
        assert split_series_title("") == ("", None, None)


SIX_COLUMNS = ("series_position", "manual_value", "estimated_value",
               "language", "platform", "location")


class TestGenericRoundTripColumns:
    """normalize_generic parses the six round-trip columns (#145)."""

    @pytest.mark.parametrize("cell,expected", [("3", 3.0), ("3.5", 3.5), (" 2 ", 2.0)])
    def test_series_position_numbers(self, cell, expected):
        assert normalize_generic({"title": "X", "series_position": cell})["series_position"] == expected

    @pytest.mark.parametrize("cell", ["vol. 3", "nan", "inf"])
    def test_series_position_rejects(self, cell):
        with pytest.raises(ValueError) as exc:
            normalize_generic({"title": "X", "series_position": cell})
        assert "series_position" in str(exc.value) and cell in str(exc.value)

    def test_series_position_keeps_leading_number_text(self):
        # "1e3" is a leading number plus text now (#206), not a float literal.
        row = normalize_generic({"title": "X", "series_position": "1e3"})
        assert (row["series_position"], row["series_label"]) == (1.0, "1e3")

    @pytest.mark.parametrize("header", ["series_position", "series_number", "series_#", "series_index"])
    def test_series_number_header_aliases(self, header):
        row = normalize_generic({"title": "X", header: "44a"})
        assert (row["series_position"], row["series_label"]) == (44.0, "44a")

    def test_bare_hash_column_is_dropped(self):
        assert "#" not in CONSUMED_COLUMNS[GENERIC]
        assert {"series_number", "series_#", "series_index"} <= CONSUMED_COLUMNS[GENERIC]

    @pytest.mark.parametrize("column", ["manual_value", "estimated_value"])
    @pytest.mark.parametrize("cell", ["$12.50", "12.50 USD"])
    def test_price_parses(self, column, cell):
        assert normalize_generic({"title": "X", column: cell})[column] == 12.5

    @pytest.mark.parametrize("column", ["manual_value", "estimated_value"])
    @pytest.mark.parametrize("cell", ["£5 (2 for 1)", "-4"])
    def test_price_rejects(self, column, cell):
        with pytest.raises(ValueError) as exc:
            normalize_generic({"title": "X", column: cell})
        assert column in str(exc.value) and cell in str(exc.value)

    @pytest.mark.parametrize("cell,expected", [
        ("Japanese", "ja"), ("japanese", "ja"), ("ja-JP", "ja"),
        ("jpn", "ja"), ("JA", "ja"), ("Klingon", "klingon"),
        ("zh-Hant", "zh-Hant"), ("zh-hant", "zh-Hant"),
        ("Chinese (Traditional)", "zh-Hant"), ("chinese (simplified)", "zh-Hans"),
        ("Catalan", "ca"), ("gle", "ga"), ("zh-TW", "zh"),
    ])
    def test_language(self, cell, expected):
        assert normalize_generic({"title": "X", "language": cell})["language"] == expected

    @pytest.mark.parametrize("column", SIX_COLUMNS)
    def test_empty_and_absent_are_none(self, column):
        assert normalize_generic({"title": "X"})[column] is None
        assert normalize_generic({"title": "X", column: ""})[column] is None
        assert normalize_generic({"title": "X", column: "  "})[column] is None

    def test_platform_and_location_strip(self):
        norm = normalize_generic({"title": "X", "platform": " Switch ", "location": "  Den > A "})
        assert norm["platform"] == "Switch"
        assert norm["location"] == "Den > A"


# ---------------------------------------------------------------------------
# Ratings (reading-life T8): half-stars from each tracker's own column
# ---------------------------------------------------------------------------

GR_ISBN = "9780441013593"
SG_ISBN = "9780547928227"


def _gr(rating):
    return GOODREADS_HEADER + "\n" + _gr_row(my_rating=rating)


def _rating_of(db, isbn, user_id=None):
    item = db.execute("SELECT id FROM items WHERE isbn = ?", (isbn,)).fetchone()
    return personal_state(db, item["id"], user_id)["rating"]


class TestRatingNormalizers:
    @pytest.mark.parametrize("cell,expected", [
        ("5", 10), ("3", 6), ("0", None), ("", None), ("great", None), ("6", None),
    ])
    def test_goodreads_my_rating(self, cell, expected):
        row = dict(zip(_normalized(GOODREADS_HEADER), [""] * 30))
        row.update(title="Dune", my_rating=cell)
        assert normalize_goodreads(row)["rating"] == expected

    @pytest.mark.parametrize("cell,expected", [
        ("3.5", 7), ("4.25", 9), ("", None), ("4 stars", None), ("1e0", None),
    ])
    def test_storygraph_star_rating(self, cell, expected):
        assert normalize_storygraph({"title": "Hobbit", "star_rating": cell})["rating"] == expected

    @pytest.mark.parametrize("cell,expected", [("4.5", 9), ("5", 10), ("", None), ("7", None)])
    def test_librarything_rating(self, cell, expected):
        from app.services.reading_imports import normalize_librarything
        assert normalize_librarything({"title": "Dune", "rating": cell})["rating"] == expected

    def test_every_other_normalizer_returns_the_key_as_none(self):
        from app.services import reading_imports as ri
        for fn in (ri.normalize_generic, ri.normalize_libib,
                   ri.normalize_audible_cli, ri.normalize_libation):
            assert fn({"title": "X", "item_type": "book", "content_type": "Product", "rating": "5"})["rating"] is None, fn.__name__

    def test_only_the_three_formats_consume_a_rating_column(self):
        from app.services.reading_imports import LIBRARYTHING
        assert "my_rating" in CONSUMED_COLUMNS[GOODREADS]
        assert "star_rating" in CONSUMED_COLUMNS[STORYGRAPH]
        assert "rating" in CONSUMED_COLUMNS[LIBRARYTHING]
        for fmt in ("libib", "audible_cli"):
            assert not {"rating", "my_rating", "star_rating"} & CONSUMED_COLUMNS[fmt]


class TestRatingImport:
    def test_goodreads_new_row_is_rated_for_the_importer_only(self, admin_client, db):
        data = _post_csv(admin_client, _gr("3")).json()
        assert (data["imported"], data["errors"]) == (1, [])
        assert _rating_of(db, GR_ISBN) == 6
        item = db.execute("SELECT id FROM items WHERE isbn = ?", (GR_ISBN,)).fetchone()
        raters = db.execute(
            "SELECT user_id FROM user_item_state WHERE item_id = ? AND rating IS NOT NULL",
            (item["id"],)).fetchall()
        assert [r["user_id"] for r in raters] == [db.execute("SELECT MIN(id) FROM users").fetchone()[0]]
        cur = db.execute(
            "INSERT INTO users (username, password, display_name, role) "
            "VALUES ('other', 'x', 'Other', 'viewer')")
        assert personal_state(db, item["id"], cur.lastrowid)["rating"] is None

    def test_goodreads_zero_means_unrated(self, admin_client, db):
        _post_csv(admin_client, _gr("0"))
        assert _rating_of(db, GR_ISBN) is None

    def test_storygraph_quarter_rounds_to_a_half_star(self, admin_client, db):
        _post_csv(admin_client, STORYGRAPH_HEADER + "\n" + _sg_row(star="4.25"))
        assert _rating_of(db, SG_ISBN) == 9

    @pytest.mark.parametrize("cell", ["great", "6"])
    def test_a_malformed_cell_imports_the_row_without_a_rating(self, admin_client, db, cell):
        data = _post_csv(admin_client, _gr(cell)).json()
        assert (data["imported"], data["errors"]) == (1, [])
        assert _rating_of(db, GR_ISBN) is None

    def test_update_mode_never_overwrites_a_rating(self, admin_client, db):
        _post_csv(admin_client, _gr("2"))
        data = _post_csv(admin_client, _gr("5"), mode="update").json()
        assert data["imported"] == 1
        assert _rating_of(db, GR_ISBN) == 4

    def test_update_mode_fills_an_unrated_item(self, admin_client, db):
        _post_csv(admin_client, _gr("0"))
        assert _rating_of(db, GR_ISBN) is None
        _post_csv(admin_client, _gr("5"), mode="update")
        assert _rating_of(db, GR_ISBN) == 10

    def test_update_mode_with_no_rating_in_the_file_keeps_the_rating(self, admin_client, db):
        _post_csv(admin_client, _gr("4"))
        _post_csv(admin_client, _gr("0"), mode="update")
        assert _rating_of(db, GR_ISBN) == 8


class TestFillPersonalIfUnset:
    """The funnel's fill-only write (R6, codex-R10): the NULL test is in the
    statement itself, so it holds even when the caller's read was stale."""

    def test_a_stale_read_cannot_overwrite_a_rating_set_in_between(self, reader, db):
        from app.services import item_write
        from tests.conftest import _insert_item
        item_id = _insert_item(db, title="Dune", isbn=GR_ISBN)
        assert personal_state(db, item_id, reader["id"])["rating"] is None  # the stale read
        db.execute(  # a rival writer lands first
            "INSERT INTO user_item_state (user_id, item_id, rating) VALUES (?, ?, 3)",
            (reader["id"], item_id))
        assert item_write.fill_personal_if_unset(db, item_id, "rating", 9) is False
        assert personal_state(db, item_id, reader["id"])["rating"] == 3
        db.execute("UPDATE user_item_state SET rating = NULL WHERE item_id = ?", (item_id,))
        assert item_write.fill_personal_if_unset(db, item_id, "rating", 9) is True
        assert personal_state(db, item_id, reader["id"])["rating"] == 9

    @pytest.mark.parametrize("blank", [None, "", "   "])
    def test_a_blank_value_writes_nothing_and_returns_false(self, reader, db, blank):
        """A value that validates to None (gemini-F3) stores no all-NULL row."""
        from app.services import item_write
        from tests.conftest import _insert_item
        item_id = _insert_item(db, title="Dune", isbn=GR_ISBN)
        assert item_write.fill_personal_if_unset(db, item_id, "rating", blank) is False
        assert db.execute(
            "SELECT COUNT(*) FROM user_item_state WHERE item_id = ? AND user_id = ?",
            (item_id, reader["id"])).fetchone()[0] == 0


class TestFullDateYear:
    """full_date_year: a real YYYY-MM-DD, alone or before a time (G131)."""

    @pytest.mark.parametrize("text,year", [
        ("2013-07-08", 2013), (" 2013-07-08 ", 2013),
        ("2013-07-08T00:00:00.000Z", 2013), ("2013-07-08 10:30", 2013),
        ("2013-07-08T10:30", 2013), ("2024-02-29", 2024), ("0001-01-01", 1),
    ])
    def test_accepts(self, text, year):
        assert full_date_year(text) == year

    @pytest.mark.parametrize("text", [
        None, "", "2013", "2013-07", "2013-02-31", "2023-02-29", "0000-01-01",
        "c. 2023", "2013-07-08 approx", "2013-07-08T", "2013-07-08Z",
        "2013-7-8", "\u0662\u0660\u0661\u0663-07-08", "x2013-07-08",
    ])
    def test_refuses(self, text):
        assert full_date_year(text) is None

    def test_generic_normalizer_uses_it_for_either_header(self):
        for header in ("publish_year", "year"):
            n = normalize_generic({"title": "T", header: "2013-07-08"})
            assert (n["publish_year"], n["dropped"]) == (2013, [])
        n = normalize_generic({"title": "T", "publish_year": "2013-07"})
        assert n["publish_year"] is None
        assert n["dropped"] == [("publish_year", "invalid_number")]


class TestDiscFormatCell:
    @pytest.mark.parametrize("cell,stored,dropped", [
        ("4K Ultra HD; blu-ray", "bluray,uhd", []),
        (" ", None, []), (None, None, []),
        ("dvd, vhs", None, [("disc_format", "invalid_disc_format")]),
        (",", None, [("disc_format", "invalid_disc_format")]),
    ])
    def test_generic_normalizer_reads_it_whole_or_not_at_all(self, cell, stored, dropped):
        n = normalize_generic({"title": "T", "disc_format": cell})
        assert (n["disc_format"], n["dropped"]) == (stored, dropped)

    def test_an_absent_column_is_no_opinion(self):
        n = normalize_generic({"title": "T"})
        assert (n["disc_format"], n["dropped"]) == (None, [])


class TestDigitizationCells:
    @pytest.mark.parametrize("cell,stored,dropped", [
        (" VERIFIED ", "verified", []), ("done", "done", []), ("skipped", "skipped", []),
        (" ", None, []), (None, None, []),
        ("ripped", None, [("digitization", "invalid_digitization")]),
        # The word a form sends for "not done". A file leaves the cell blank.
        ("todo", None, [("digitization", "invalid_digitization")]),
    ])
    def test_a_state_is_read_or_reported(self, cell, stored, dropped):
        n = normalize_generic({"title": "T", "digitization": cell})
        assert (n["digitization"], n["dropped"]) == (stored, dropped)

    @pytest.mark.parametrize("cell,stored,dropped", [
        (" a\r\nb ", "a\nb", []), (" ", None, []), (None, None, []),
        ("x" * 500, "x" * 500, []),
        ("x" * 501, None, [("digitization_note", "digitization_note_too_long")]),
        ("x" * 100_000, None, [("digitization_note", "digitization_note_too_long")]),
    ], ids=["break", "blank", "none", "500", "501", "100000"])
    def test_a_note_is_read_whole_or_reported(self, cell, stored, dropped):
        n = normalize_generic({"title": "T", "digitization_note": cell})
        assert (n["digitization_note"], n["dropped"]) == (stored, dropped)

    def test_absent_columns_are_no_opinion(self):
        n = normalize_generic({"title": "T"})
        assert (n["digitization"], n["digitization_note"], n["dropped"]) == (None, None, [])


def test_a_finish_in_the_future_is_left_out_and_the_row_still_imports(admin_client, db):
    page = _post_csv(admin_client, "\n".join([
        GOODREADS_HEADER, _gr_row(date_read="2099/01/01"),
        _gr_row(title="Emma", isbn10="", isbn13="9780141439587", date_read="2023/08/15")]))
    assert page.status_code == 200
    assert (page.json()["date_dropped"], page.json()["date_dropped_count"]) == (
        [{"row": 2, "title": "Dune", "reason": "future_date"}], 1)
    assert "date_read" not in [d["column"] for d in page.json()["dropped"]]
    rows = db.execute("SELECT i.title, s.reading_status, s.date_finished FROM items i "
                      "JOIN user_item_state s ON s.item_id = i.id ORDER BY i.title").fetchall()
    assert [tuple(r) for r in rows] == [("Dune", "read", None), ("Emma", "read", "2023-08-15")]


def test_the_rows_without_their_finish_date_are_named_and_counted(admin_client, db):
    """Twenty at most, with the true number. A row that was skipped lost nothing."""
    rows = [_gr_row(title=f"Late {n}", isbn10="", isbn13="", date_read="2099/01/01" if n % 2 else "2023/02/30")
            for n in range(25)]
    first = _post_csv(admin_client, "\n".join([GOODREADS_HEADER, *rows])).json()
    assert (first["imported"], first["date_dropped_count"], len(first["date_dropped"])) == (25, 25, 20)
    assert first["date_dropped"][:2] == [{"row": 2, "title": "Late 0", "reason": "invalid_date"},
                                         {"row": 3, "title": "Late 1", "reason": "future_date"}]
    again = _post_csv(admin_client, "\n".join([GOODREADS_HEADER, *rows])).json()
    assert (again["skipped"], again["date_dropped"], again["date_dropped_count"]) == (25, [], 0)


@pytest.mark.parametrize("cell, stored, dropped", [
    ("2023/08/15", "2023-08-15", []),
    ("", None, []),
    ("2099/01/01", None, ["future_date"]),
    ("2023/02/30", None, ["invalid_date"]),
])
def test_a_finish_date_that_is_left_out_is_reported(cell, stored, dropped):
    for normalize, column, more in (
        (normalize_goodreads, "date_read", {}),
        (normalize_storygraph, "last_date_read", {}),
        (reading_imports.normalize_librarything, "date_ended", {}),
        (reading_imports.normalize_libib, "completed", {"item_type": "book"}),
    ):
        n = normalize({"title": "T", column: cell, **more})
        assert (n["date_finished"], n["dropped"]) == (stored, [(column, reason) for reason in dropped])


def test_a_stopped_book_reports_no_finish_date():
    n = normalize_storygraph({"title": "T", "read_status": "did-not-finish", "last_date_read": "2099/01/01"})
    assert (n["reading_status"], n["date_finished"], n["dropped"]) == ("dnf", None, [])
