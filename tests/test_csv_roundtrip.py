"""Export → import must be a no-op, including for items without an ISBN.

Found in a live pass, not by the suite: re-importing Shelf's own export
reported "imported 18, skipped 54" on a 72-item library. The duplicate check
sat entirely inside `if isbn_val:`, so any row lacking an ISBN — every video
game and DVD, and any book catalogued without one, about 40% of a real
library — was inserted again with no check against the file or the database.

1,378 unit tests and 123 E2E tests were green at the time. None of them
round-tripped an export containing ISBN-less rows (G33).
"""

import csv
import io

import pytest

from tests.conftest import _insert_item, _insert_location
from tests.test_audible_import_route import ASIN_A, _cli_tsv


def _export(client):
    resp = client.get("/api/export/csv")
    assert resp.status_code == 200
    return resp.text


def _import(client, content, mode="skip"):
    resp = client.post(
        "/api/import/csv",
        files={"file": ("export.csv", io.BytesIO(content.encode()), "text/csv")},
        data={"mode": mode},
    )
    assert resp.status_code == 200
    return resp.json()


def _count(db):
    return db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"]


class TestWishlistedColumn:
    def test_header_ends_owned_wishlisted_deleted_tags(self, admin_client):
        header = _export(admin_client).splitlines()[0]
        assert header.split(",")[-4:] == ["owned", "wishlisted", "deleted", "tags"]

    def test_wishlist_item_exports_one_owned_item_exports_zero(self, admin_client, db):
        _insert_item(db, title="Owned Book", isbn="9780441013593", media_type="book", owned=1)
        _insert_item(db, title="Wishlist Book", isbn="9780553283686", media_type="book", owned=0, wishlisted=True)
        db.execute("COMMIT")

        rows = list(csv.DictReader(io.StringIO(_export(admin_client))))
        owned_row = next(r for r in rows if r["title"] == "Owned Book")
        wishlist_row = next(r for r in rows if r["title"] == "Wishlist Book")

        assert owned_row["wishlisted"] == "0"
        assert wishlist_row["wishlisted"] == "1"


class TestOwnershipStatesRoundTrip:
    """#125: owned, wishlisted and neither all survive export → import."""

    def test_header_carries_owned_before_wishlisted(self, admin_client):
        header = _export(admin_client).splitlines()[0]
        assert header.split(",")[-4:] == ["owned", "wishlisted", "deleted", "tags"]

    def test_all_three_states_survive_into_a_fresh_library(self, admin_client, db):
        from app.services import lists
        from tests.conftest import _assert_ownership_partition

        _insert_item(db, title="State Owned", isbn="9780441013593", media_type="book", owned=1)
        _insert_item(db, title="State Wished", isbn="9780553283686", media_type="book",
                     owned=0, wishlisted=True)
        _insert_item(db, title="State Neither", isbn=None, authors="N. Body",
                     media_type="book", owned=0)
        db.execute("COMMIT")

        exported = _export(admin_client)
        db.execute("DELETE FROM list_items")
        db.execute("DELETE FROM items")
        db.execute("COMMIT")

        result = _import(admin_client, exported)
        assert (result["imported"], result["errors"]) == (3, [])

        def state(title):
            row = db.execute("SELECT id, owned FROM items WHERE title = ?", (title,)).fetchone()
            return row["owned"], lists.is_member(db, lists.WISHLIST, row["id"])

        assert state("State Owned") == (1, False)
        assert state("State Wished") == (0, True)
        assert state("State Neither") == (0, False)
        _assert_ownership_partition(db)


class TestDeletedColumn:
    """T3: the `deleted` column carries Trash state for editor/admin exports.
    A viewer export omits the trashed row entirely and its `deleted` cells
    are all 0 — the Trash page is editor+, and the CSV must not be the one
    place a viewer sees a trashed row (design plan-soft-delete-export,
    Decision 1). The file shape (20 columns) is identical for every role."""

    def _seed_live_and_trashed(self, db):
        from app.services import item_write
        from app.services import tags as tags_svc

        live_id = _insert_item(db, title="Live Book", isbn="9780441013593", media_type="book")
        trashed_id = _insert_item(db, title="Trashed Book", isbn="9780553283686", media_type="book")
        db.commit()
        tags_svc.attach_tags(db, trashed_id, ["Signed"])
        item_write.trash_item(db, trashed_id)
        db.commit()
        return live_id, trashed_id

    def test_admin_export_includes_trashed_row_with_deleted_flag_and_tags(self, admin_client, db):
        self._seed_live_and_trashed(db)

        rows = list(csv.DictReader(io.StringIO(_export(admin_client))))
        live_row = next(r for r in rows if r["title"] == "Live Book")
        trashed_row = next(r for r in rows if r["title"] == "Trashed Book")

        assert live_row["deleted"] == "0"
        assert trashed_row["deleted"] == "1"
        assert trashed_row["tags"] == "Signed"

    def test_editor_export_includes_trashed_row_with_deleted_flag(self, editor_client, db):
        self._seed_live_and_trashed(db)

        rows = list(csv.DictReader(io.StringIO(_export(editor_client))))
        live_row = next(r for r in rows if r["title"] == "Live Book")
        trashed_row = next(r for r in rows if r["title"] == "Trashed Book")

        assert live_row["deleted"] == "0"
        assert trashed_row["deleted"] == "1"

    def test_viewer_export_omits_trashed_row_and_keeps_the_whole_header(self, viewer_client, db):
        self._seed_live_and_trashed(db)

        exported = _export(viewer_client)
        header = exported.splitlines()[0].split(",")
        assert len(header) == 23
        at = header.index("platform")
        assert header[at + 1:at + 4] == ["disc_format", "digitization", "digitization_note"]
        assert header[-4:] == ["owned", "wishlisted", "deleted", "tags"]

        rows = list(csv.DictReader(io.StringIO(exported)))
        titles = {r["title"] for r in rows}
        assert "Trashed Book" not in titles
        live_row = next(r for r in rows if r["title"] == "Live Book")
        assert live_row["deleted"] == "0"


class TestRoundTrip:
    def test_reimporting_an_export_adds_nothing(self, admin_client, db):
        """The reported bug, end to end."""
        _insert_item(db, title="With ISBN", isbn="9780441013593", media_type="book")
        _insert_item(db, title="No ISBN Book", isbn=None, authors="A. Writer", media_type="book")
        _insert_item(db, title="Some Game", isbn=None, media_type="video_game")
        _insert_item(db, title="Some Movie", isbn=None, media_type="dvd")
        db.execute("COMMIT")
        before = _count(db)

        result = _import(admin_client, _export(admin_client))

        assert _count(db) == before, (
            f"round trip created {_count(db) - before} duplicate row(s); "
            f"import reported {result}"
        )
        assert result["imported"] == 0
        assert result["skipped"] == before

    def test_isbnless_rows_are_deduped_against_the_database(self, admin_client, db):
        _insert_item(db, title="Katamari Damacy", isbn=None, media_type="video_game")
        db.execute("COMMIT")
        before = _count(db)

        csv = "title,authors,isbn,media_type\nKatamari Damacy,,,video_game\n"
        result = _import(admin_client, csv)

        assert _count(db) == before
        assert result["skipped"] == 1 and result["imported"] == 0

    def test_isbnless_rows_are_deduped_within_one_file(self, admin_client, db):
        before = _count(db)
        csv = (
            "title,authors,isbn,media_type\n"
            "Repeated Game,,,video_game\n"
            "Repeated Game,,,video_game\n"
        )
        result = _import(admin_client, csv)

        assert _count(db) == before + 1
        assert result["imported"] == 1 and result["skipped"] == 1

    def test_matching_ignores_case_and_surrounding_space(self, admin_client, db):
        _insert_item(db, title="The Hobbit", authors="J.R.R. Tolkien",
                     isbn=None, media_type="book")
        db.execute("COMMIT")
        before = _count(db)

        csv = "title,authors,isbn,media_type\n  the hobbit  ,  J.R.R. TOLKIEN ,,book\n"
        result = _import(admin_client, csv)

        assert _count(db) == before
        assert result["skipped"] == 1


class TestFallbackStaysNarrow:
    def test_same_title_different_media_type_is_not_a_duplicate(self, admin_client, db):
        """A book and its film adaptation are different items."""
        _insert_item(db, title="Dune", isbn=None, media_type="book")
        db.execute("COMMIT")
        before = _count(db)

        result = _import(admin_client, "title,authors,isbn,media_type\nDune,,,dvd\n")

        assert _count(db) == before + 1
        assert result["imported"] == 1

    def test_same_title_different_authors_is_not_a_duplicate(self, admin_client, db):
        _insert_item(db, title="Selected Poems", authors="W. B. Yeats",
                     isbn=None, media_type="book")
        db.execute("COMMIT")
        before = _count(db)

        csv = "title,authors,isbn,media_type\nSelected Poems,Emily Dickinson,,book\n"
        result = _import(admin_client, csv)

        assert _count(db) == before + 1
        assert result["imported"] == 1

    def test_isbnless_row_does_not_collapse_onto_an_edition_that_has_one(self, admin_client, db):
        """A CSV row with no ISBN must not be swallowed by a different edition
        of the same title that does have one — that would lose the copy."""
        _insert_item(db, title="Neuromancer", authors="William Gibson",
                     isbn="9780441569595", media_type="book")
        db.execute("COMMIT")
        before = _count(db)

        csv = "title,authors,isbn,media_type\nNeuromancer,William Gibson,,book\n"
        result = _import(admin_client, csv)

        assert _count(db) == before + 1
        assert result["imported"] == 1

    def test_isbn_rows_still_dedupe_on_isbn_not_title(self, admin_client, db):
        """The strong key is unchanged: a retitled row with a known ISBN is
        still the same item."""
        _insert_item(db, title="Dune", isbn="9780441013593", media_type="book")
        db.execute("COMMIT")
        before = _count(db)

        csv = "title,authors,isbn,media_type\nDune (Deluxe Edition),,9780441013593,book\n"
        result = _import(admin_client, csv)

        assert _count(db) == before
        assert result["skipped"] == 1


class TestUpdateMode:
    def test_update_mode_refreshes_an_isbnless_match(self, admin_client, db):
        """mode=update must reach rows found by the fallback key too."""
        _insert_item(db, title="Some Game", isbn=None, media_type="video_game",
                     publisher=None)
        db.execute("COMMIT")
        before = _count(db)

        csv = "title,authors,isbn,media_type,publisher\nSome Game,,,video_game,Namco\n"
        result = _import(admin_client, csv, mode="update")

        assert _count(db) == before
        assert result["imported"] == 1
        row = db.execute(
            "SELECT publisher FROM items WHERE title = 'Some Game'"
        ).fetchone()
        assert row["publisher"] == "Namco"


class TestIsbnFormMatching:
    """A CSV row is matched by its canonical ISBN-13, regardless of whether
    the row (or the library row) holds the ISBN-10 or ISBN-13 form, or a
    hyphenated one."""

    ISBN13 = "9780441172719"
    ISBN10 = "0441172717"

    def test_isbn10_row_matches_isbn13_twin_skip_mode(self, admin_client, db):
        _insert_item(db, title="Dune Messiah", isbn=self.ISBN13, media_type="book")
        db.execute("COMMIT")
        before = _count(db)

        csv = f"title,authors,isbn,media_type\nDune Messiah,,{self.ISBN10},book\n"
        result = _import(admin_client, csv, mode="skip")

        assert _count(db) == before
        assert result["skipped"] == 1 and result["imported"] == 0
        assert not any("UNIQUE constraint" in e for e in result["errors"])

    def test_isbn10_row_matches_isbn13_twin_update_mode(self, admin_client, db):
        _insert_item(db, title="Dune Messiah", isbn=self.ISBN13, media_type="book",
                     publisher=None)
        db.execute("COMMIT")
        before = _count(db)

        csv = (
            f"title,authors,isbn,media_type,publisher\n"
            f"Dune Messiah,,{self.ISBN10},book,Ace Books\n"
        )
        result = _import(admin_client, csv, mode="update")

        assert _count(db) == before
        assert result["imported"] == 1 and result["skipped"] == 0
        assert not any("UNIQUE constraint" in e for e in result["errors"])
        row = db.execute(
            "SELECT publisher FROM items WHERE title = 'Dune Messiah'"
        ).fetchone()
        assert row["publisher"] == "Ace Books"

    def test_hyphenated_isbn_matches_unhyphenated_twin(self, admin_client, db):
        _insert_item(db, title="Dune Messiah", isbn=self.ISBN13, media_type="book")
        db.execute("COMMIT")
        before = _count(db)

        hyphenated = "978-0-441-17271-9"
        csv = f"title,authors,isbn,media_type\nDune Messiah,,{hyphenated},book\n"
        result = _import(admin_client, csv, mode="skip")

        assert _count(db) == before
        assert result["skipped"] == 1 and result["imported"] == 0

    def test_legacy_isbn10_in_isbn_column_matched_by_isbn13_csv_row(self, admin_client, db):
        """A row seeded directly (bypassing the funnel) can hold an ISBN-10
        in `isbn` with `isbn10` NULL — a real state for pre-0.28.0 rows."""
        _insert_item(db, title="Dune Messiah", isbn=self.ISBN10, media_type="book")
        db.execute("COMMIT")
        before = _count(db)

        csv = f"title,authors,isbn,media_type\nDune Messiah,,{self.ISBN13},book\n"
        result = _import(admin_client, csv, mode="skip")

        assert _count(db) == before
        assert result["skipped"] == 1 and result["imported"] == 0

    def test_two_forms_of_one_isbn_in_one_file_dedupe_against_each_other(self, admin_client, db):
        before = _count(db)
        csv = (
            "title,authors,isbn,media_type\n"
            f"Dune Messiah,,{self.ISBN10},book\n"
            f"Dune Messiah,,{self.ISBN13},book\n"
        )
        result = _import(admin_client, csv, mode="skip")

        assert _count(db) == before + 1
        assert result["imported"] == 1 and result["skipped"] == 1

    def test_bad_checksum_isbn_is_dropped_and_listed_and_both_rows_import(self, admin_client, db):
        before = _count(db)
        csv = (
            "title,authors,isbn,media_type\n"
            "Bad Checksum Book,,9999999999999,book\n"
            "Good Row,,,book\n"
        )
        result = _import(admin_client, csv, mode="skip")

        assert _count(db) == before + 2
        assert (result["imported"], result["errors"]) == (2, [])
        assert result["isbn_dropped"] == [
            {"row": 2, "title": "Bad Checksum Book", "isbn": "9999999999999"}]
        assert result["isbn_dropped_count"] == 1
        assert [tuple(r) for r in db.execute(
            "SELECT title, isbn FROM items ORDER BY title")] == [
            ("Bad Checksum Book", None), ("Good Row", None)]


class TestUnknownMode:
    """An unrecognized mode must be rejected before the file is even read —
    no rows inserted, updated, or skipped-and-counted; the seeded row must
    come back byte-identical."""

    def test_wrong_case_mode_is_rejected(self, admin_client, db):
        _insert_item(db, title="Some Game", isbn=None, media_type="video_game",
                     publisher="Original Publisher")
        db.execute("COMMIT")
        before = _count(db)

        csv = "title,authors,isbn,media_type,publisher\nSome Game,,,video_game,Namco\n"
        result = _import(admin_client, csv, mode="Skip")

        assert result.get("error")
        assert result["imported"] == 0
        assert result["skipped"] == 0
        assert _count(db) == before
        row = db.execute(
            "SELECT publisher FROM items WHERE title = 'Some Game'"
        ).fetchone()
        assert row["publisher"] == "Original Publisher"

    def test_unrecognized_mode_name_is_rejected(self, admin_client, db):
        _insert_item(db, title="Some Game", isbn=None, media_type="video_game",
                     publisher="Original Publisher")
        db.execute("COMMIT")
        before = _count(db)

        csv = "title,authors,isbn,media_type,publisher\nSome Game,,,video_game,Namco\n"
        result = _import(admin_client, csv, mode="merge")

        assert result.get("error")
        assert result["imported"] == 0
        assert result["skipped"] == 0
        assert _count(db) == before
        row = db.execute(
            "SELECT publisher FROM items WHERE title = 'Some Game'"
        ).fetchone()
        assert row["publisher"] == "Original Publisher"

    def test_omitted_mode_defaults_to_skip(self, admin_client, db):
        _insert_item(db, title="Some Game", isbn=None, media_type="video_game",
                     publisher="Original Publisher")
        db.execute("COMMIT")
        before = _count(db)

        csv = "title,authors,isbn,media_type,publisher\nSome Game,,,video_game,Namco\n"
        resp = admin_client.post(
            "/api/import/csv",
            files={"file": ("export.csv", io.BytesIO(csv.encode()), "text/csv")},
        )
        assert resp.status_code == 200
        result = resp.json()

        assert not result.get("error")
        assert result["imported"] == 0
        assert result["skipped"] == 1
        assert _count(db) == before
        row = db.execute(
            "SELECT publisher FROM items WHERE title = 'Some Game'"
        ).fetchone()
        assert row["publisher"] == "Original Publisher"


class TestTagsRoundTrip:
    """T8: tags survive export -> import, additively — the import never
    removes a tag — and a `kids_book` row earns the `Kids` tag on the way
    in, the same statement _retire_kids_book makes at boot for a live row."""

    def test_tags_survive_export_into_a_fresh_library(self, admin_client, db):
        from app.services import tags as tags_svc

        item_id = _insert_item(db, title="Tagged Book", isbn="9780441013593", media_type="book")
        db.execute("COMMIT")
        tags_svc.attach_tags(db, item_id, ["Signed", "First Edition"])
        db.execute("COMMIT")

        exported = _export(admin_client)
        db.execute("DELETE FROM item_tags")
        db.execute("DELETE FROM list_items")
        db.execute("DELETE FROM items")
        db.execute("DELETE FROM tags")
        db.execute("COMMIT")

        result = _import(admin_client, exported)
        assert (result["imported"], result["errors"]) == (1, [])

        new_id = db.execute(
            "SELECT id FROM items WHERE title = 'Tagged Book'"
        ).fetchone()["id"]
        names = {row["name"] for row in tags_svc.get_item_tags(db, new_id)}
        assert names == {"Signed", "First Edition"}

    def test_reimporting_an_export_with_tags_is_idempotent(self, admin_client, db):
        """update mode on the same export must not duplicate the association
        or the tag row itself."""
        from app.services import tags as tags_svc

        item_id = _insert_item(db, title="Idempotent Book", isbn="9780553283686",
                               media_type="book")
        db.execute("COMMIT")
        tags_svc.attach_tags(db, item_id, ["Signed"])
        db.execute("COMMIT")

        exported = _export(admin_client)
        result = _import(admin_client, exported, mode="update")
        assert result["errors"] == []

        rows = tags_svc.get_item_tags(db, item_id)
        assert [r["name"] for r in rows] == ["Signed"]
        count = db.execute(
            "SELECT COUNT(*) c FROM tags WHERE name = 'Signed'"
        ).fetchone()["c"]
        assert count == 1

    def test_no_tags_column_imports_as_before_and_removes_nothing(self, admin_client, db):
        """A CSV with no `tags` column at all (pre-#T8 export, or a
        hand-edited file) must not strip an existing row's tags on an
        update-mode reimport — absent and empty are the same answer here."""
        from app.services import tags as tags_svc

        item_id = _insert_item(db, title="Untouched Book", isbn="9780441172719",
                               media_type="book")
        db.execute("COMMIT")
        tags_svc.attach_tags(db, item_id, ["Signed"])
        db.execute("COMMIT")

        csv_content = "title,authors,isbn,media_type\nUntouched Book,,9780441172719,book\n"
        result = _import(admin_client, csv_content, mode="update")
        assert (result["imported"], result["errors"]) == (1, [])

        rows = tags_svc.get_item_tags(db, item_id)
        assert [r["name"] for r in rows] == ["Signed"]

    def test_kids_book_row_lands_as_book_plus_kids_tag(self, admin_client, db):
        from app.services import tags as tags_svc

        csv_content = "title,authors,isbn,media_type\nAlice,,9780441172719,kids_book\n"
        result = _import(admin_client, csv_content)
        assert (result["imported"], result["errors"]) == (1, [])

        item = db.execute(
            "SELECT id, media_type FROM items WHERE isbn = '9780441172719'"
        ).fetchone()
        assert item["media_type"] == "book"
        names = {r["name"] for r in tags_svc.get_item_tags(db, item["id"])}
        assert "Kids" in names

    def test_kids_book_row_dedupes_against_an_existing_book_isbn(self, admin_client, db):
        """The alias must land in normalize_generic, above the dedupe guard
        (G100) — a kids_book row for an ISBN already stored as book is a
        twin, not a new row."""
        _insert_item(db, title="Existing", isbn="9780316769488", media_type="book")
        db.execute("COMMIT")
        before = _count(db)

        csv_content = "title,authors,isbn,media_type\nExisting,,9780316769488,kids_book\n"
        result = _import(admin_client, csv_content)

        assert _count(db) == before
        assert result["skipped"] == 1 and result["imported"] == 0

    def test_overlong_tags_cell_is_a_row_error_and_writes_nothing(self, admin_client, db):
        before = _count(db)
        long_tags = "A" * 1001
        csv_content = (
            f"title,authors,isbn,media_type,tags\nOverlong,,9780441013593,book,{long_tags}\n"
        )
        result = _import(admin_client, csv_content)

        assert _count(db) == before
        assert result["imported"] == 0
        assert any("tags too long" in e for e in result["errors"])

    def test_storygraph_tags_column_imports_fine_and_attaches_nothing(self, admin_client, db):
        """StoryGraph's own Tags column survives header lowercasing into
        row["tags"] — normalize_storygraph never reads it, so a populated
        Tags cell must not fail the length check or attach anything."""
        from app.services import tags as tags_svc
        from tests.test_reading_imports import STORYGRAPH_HEADER

        long_tags = "fantasy;" * 200  # well over 1000 chars, in the Tags column
        row = (
            "Piranesi,Susanna Clarke,,9781635575637,digital,read,2023-01-15,"
            f"2023-02-20,,1,4.5,,{long_tags},Yes"
        )
        csv_content = STORYGRAPH_HEADER + "\n" + row
        result = _import(admin_client, csv_content)

        assert result["imported"] == 1
        assert result["errors"] == []
        item = db.execute(
            "SELECT id FROM items WHERE isbn = '9781635575637'"
        ).fetchone()
        assert tags_svc.get_item_tags(db, item["id"]) == []


class TestStoryGraphDidNotFinish:
    """A DNF row imports as `dnf` and carries no finish date."""

    def test_storygraph_did_not_finish_row_stores_dnf_for_the_importer(self, admin_client, db):
        from tests.test_reading_imports import STORYGRAPH_HEADER

        row = (
            "Piranesi,Susanna Clarke,,9781635575637,digital,did-not-finish,2023-01-15,"
            "2023-02-20,,0,,,,Yes"
        )
        result = _import(admin_client, STORYGRAPH_HEADER + "\n" + row)

        assert result["imported"] == 1
        assert result["errors"] == []
        item = db.execute("SELECT id FROM items WHERE isbn = '9781635575637'").fetchone()
        uid = db.execute("SELECT MIN(id) FROM users").fetchone()[0]
        state = db.execute(
            "SELECT user_id, reading_status FROM user_item_state WHERE item_id = ?",
            (item["id"],),
        ).fetchall()
        assert [(r["user_id"], r["reading_status"]) for r in state] == [(uid, "dnf")]
        assert db.execute(
            "SELECT date_finished FROM user_item_state WHERE item_id = ?", (item["id"],)
        ).fetchone()[0] is None


class TestUploadReadIsBounded:
    """G55: bound the read before validating. `items_csv.py` used to call
    `await csv_file.read()` with no argument, buffering the entire upload
    before the 50 MB ceiling was ever consulted."""

    def test_read_is_called_with_the_ceiling_plus_one(self, admin_client, monkeypatch):
        from starlette.datastructures import UploadFile

        from app.routers import items_csv

        calls = []
        original_read = UploadFile.read

        async def spy_read(self, size=-1):
            calls.append(size)
            return await original_read(self, size)

        monkeypatch.setattr(UploadFile, "read", spy_read)

        csv_content = "title,authors,isbn,media_type\nSome Book,Someone,9780441013593,book\n"
        result = _import(admin_client, csv_content)

        assert result["imported"] == 1
        assert calls == [items_csv.MAX_CSV_UPLOAD_SIZE + 1]


# The 22-column export header (#145), for hand-written generic files below.
HEADER = ("title,authors,isbn,media_type,platform,disc_format,digitization,"
          "digitization_note,publisher,publish_year,page_count,"
          "language,series_name,series_position,location,source,estimated_value,"
          "manual_value,owned,wishlisted,deleted,tags")
ROUND_TRIP = ("platform", "language", "series_position", "location",
              "estimated_value", "manual_value")


def _csv(*rows):
    """A generic file: each row is a dict of the cells it sets; others blank."""
    cols = HEADER.split(",")
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(cols)
    for row in rows:
        writer.writerow([row.get(c, "") for c in cols])
    return out.getvalue()


def _item(db, title):
    return db.execute(
        "SELECT i.*, l.name AS location_name FROM items i "
        "LEFT JOIN locations l ON i.location_id = l.id WHERE i.title = ?",
        (title,),
    ).fetchone()


def _location_count(db):
    return db.execute("SELECT COUNT(*) AS c FROM locations").fetchone()["c"]


def _wipe_library(db):
    for table in ("item_tags", "list_items", "item_copies", "items"):
        db.execute(f"DELETE FROM {table}")
    db.execute("DELETE FROM locations WHERE parent_id IS NOT NULL")  # children first (FK)
    db.execute("DELETE FROM locations")
    db.execute("COMMIT")


def _platform(db):
    from app.database import get_game_platforms
    return next(iter(get_game_platforms(db)))


class TestRoundTripFields:
    """#145: every column the export writes, the import reads (except source)."""

    def _seed(self, db, location):
        from app.services import locations
        loc_id = None
        for label in location.split(" / "):
            loc_id = locations.create_location(db, label, parent_id=loc_id)
        item_id = _insert_item(
            db, title="Round Trip Game", isbn=None, media_type="video_game",
            platform=_platform(db), language="ja", series_position=3.5,
            manual_value=40.0, estimated_value=25.5,
        )
        db.execute("COMMIT")
        from app.services.item_write import update_item_fields
        update_item_fields(db, item_id, {"location_id": loc_id})
        db.execute("COMMIT")
        return item_id

    @staticmethod
    def _cells(exported, title="Round Trip Game"):
        row = next(r for r in csv.DictReader(io.StringIO(exported)) if r["title"] == title)
        return {c: row[c] for c in ROUND_TRIP}

    def test_six_fields_survive_into_a_fresh_library(self, admin_client, db):
        self._seed(db, "Game Shelf")
        first = _export(admin_client)
        before = self._cells(first)
        assert before["language"] == "ja" and before["location"] == "Game Shelf"
        _wipe_library(db)

        result = _import(admin_client, first)
        assert (result["imported"], result["errors"]) == (1, [])
        assert result["locations_created"] == ["Game Shelf"]
        assert not [d for d in result["dropped"] if d["column"] != "source"]

        assert self._cells(_export(admin_client)) == before
        row = _item(db, "Round Trip Game")
        assert (row["series_position"], row["manual_value"], row["estimated_value"]) == (3.5, 40.0, 25.5)
        primary = db.execute(
            "SELECT location_id FROM item_copies WHERE item_id = ? AND is_primary = 1",
            (row["id"],),
        ).fetchone()
        assert primary["location_id"] == row["location_id"]

    def test_nested_location_resolves_when_the_target_has_the_hierarchy(self, admin_client, db):
        from app.services import locations
        self._seed(db, "Office / Shelf 2")
        exported = _export(admin_client)
        assert self._cells(exported)["location"] == "Office / Shelf 2"
        _wipe_library(db)
        office = locations.create_location(db, "Office")
        shelf = locations.create_location(db, "Shelf 2", parent_id=office)
        db.execute("COMMIT")

        result = _import(admin_client, exported)
        assert (result["imported"], result["errors"]) == (1, [])
        assert result["locations_created"] == []
        assert _item(db, "Round Trip Game")["location_id"] == shelf

    def test_reimporting_creates_nothing_in_either_mode(self, admin_client, db):
        self._seed(db, "Game Shelf")
        exported = _export(admin_client)
        locs = _location_count(db)
        for mode in ("skip", "update"):
            result = _import(admin_client, exported, mode=mode)
            assert result["errors"] == []
            assert result["locations_created"] == []
        assert _location_count(db) == locs
        assert _count(db) == 1

    def test_new_location_is_listed_once_across_many_rows(self, admin_client, db):
        result = _import(admin_client, _csv(
            {"title": "A", "location": "Attic"},
            {"title": "B", "location": "attic"},
            {"title": "C", "location": "Attic"},
        ))
        assert (result["imported"], result["errors"]) == (3, [])
        assert result["locations_created"] == ["Attic"]
        assert _location_count(db) == 1


def test_location_cache_respects_two_existing_paths(db):
    from app.services import csv_import, locations
    paths = ["Straße", "Strasse"]
    expected = [locations.create_location(db, name) for name in paths]
    cache = csv_import.RowLocations(db)
    actual = []
    for name in paths:
        cache.check(name)
        actual.append(cache.ensure(name))
    assert actual == expected


class TestLocationNameIdentity:
    """The cache keys on the exact name; SQLite NOCASE decides what is the same (G194)."""

    @staticmethod
    def _located(db, title):
        row = _item(db, title)
        primary = db.execute(
            "SELECT location_id FROM item_copies WHERE item_id = ? AND is_primary = 1",
            (row["id"],)).fetchone()
        return row["location_name"], row["location_id"], primary and primary["location_id"]

    @pytest.mark.parametrize("names", [("Straße", "Strasse"), ("Strasse", "Straße")])
    def test_non_ascii_fold_names_stay_two_locations_in_one_import(self, admin_client, db, names):
        result = _import(admin_client, _csv(
            {"title": "First", "location": names[0]},
            {"title": "Second", "location": names[1]},
        ))
        assert (result["imported"], result["errors"]) == (2, [])
        assert result["locations_created"] == list(names)
        assert _location_count(db) == 2
        assert self._located(db, "First")[0] == names[0]
        assert self._located(db, "Second")[0] == names[1]

    @pytest.mark.parametrize("names", [("Straße", "Strasse"), ("Strasse", "Straße")])
    def test_non_ascii_fold_names_stay_two_locations_across_imports(self, admin_client, db, names):
        _import(admin_client, _csv({"title": "First", "location": names[0]}))
        result = _import(admin_client, _csv({"title": "Second", "location": names[1]}))
        assert result["locations_created"] == [names[1]]
        assert _location_count(db) == 2
        assert self._located(db, "First")[0] == names[0]
        assert self._located(db, "Second")[0] == names[1]

    def test_ascii_case_variants_are_one_location_listed_once(self, admin_client, db):
        result = _import(admin_client, _csv(
            {"title": "A", "location": "Office"},
            {"title": "B", "location": "office"},
        ))
        assert (result["imported"], result["errors"]) == (2, [])
        assert result["locations_created"] == ["Office"]
        assert _location_count(db) == 1
        assert _item(db, "A")["location_id"] == _item(db, "B")["location_id"]

    def test_update_mode_moves_each_item_to_its_own_location(self, admin_client, db):
        from app.services import locations
        a = locations.create_location(db, "Straße")
        b = locations.create_location(db, "Strasse")
        for title in ("One", "Two"):
            _insert_item(db, title=title, isbn=None, authors="X")
        db.execute("COMMIT")
        result = _import(admin_client, _csv(
            {"title": "One", "authors": "X", "location": "Straße"},
            {"title": "Two", "authors": "X", "location": "Strasse"},
        ), mode="update")
        assert (result["imported"], result["errors"], result["locations_created"]) == (2, [], [])
        assert self._located(db, "One")[1:] == (a, a)
        assert self._located(db, "Two")[1:] == (b, b)


class TestRoundTripUpdateMode:
    def test_update_relocates_the_primary_and_leaves_a_second_copy(self, admin_client, db):
        from app.services import item_copies, locations
        from app.services.item_write import update_item_fields
        old = locations.create_location(db, "Old Shelf")
        other = locations.create_location(db, "Other Shelf")
        item_id = _insert_item(db, title="Located", isbn=None, authors="X")
        db.execute("COMMIT")
        update_item_fields(db, item_id, {"location_id": old})
        second = item_copies.add_copy(db, item_id, {"location_id": other})
        db.execute("COMMIT")

        result = _import(admin_client, _csv(
            {"title": "Located", "authors": "X", "location": "New Shelf"}), mode="update")
        assert (result["imported"], result["errors"]) == (1, [])
        assert result["locations_created"] == ["New Shelf"]
        new = db.execute("SELECT id FROM locations WHERE name = 'New Shelf'").fetchone()["id"]
        assert _item(db, "Located")["location_id"] == new
        copies = {r["id"]: (r["is_primary"], r["location_id"]) for r in db.execute(
            "SELECT id, is_primary, location_id FROM item_copies WHERE item_id = ?", (item_id,))}
        assert copies[second] == (0, other)
        assert [loc for primary, loc in copies.values() if primary] == [new]

    @pytest.mark.parametrize("cells,location,copies", [
        ({"owned": "1", "location": "Second"}, "Second", [(0, "First"), (1, "Second")]),
        ({"owned": "1"}, "First", [(1, "First"), (0, "Second")]),
        ({"location": "Second"}, "Second", [(1, "Second"), (0, "Second")]),
        ({"owned": "0", "location": "Second"}, "Second", [(1, "Second"), (0, "Second")]),
        ({"owned": "1", "location": "Third"}, "Third", [(1, "Third"), (0, "Second")]),
    ], ids=["both", "only-owned", "only-a-location", "not-owned", "a-shelf-with-no-copy"])
    @pytest.mark.parametrize("trashed", [False, True], ids=["live", "trashed"])
    def test_a_wish_with_two_copies(self, trashed, cells, location, copies, admin_client, db):
        """Bought at the shelf of the second copy, the first stays. Every other row as before."""
        from app.services import item_write, locations
        shelves = [locations.create_location(db, name) for name in ("First", "Second", "Third")]
        item_id = _insert_item(db, title="Wish", isbn=None, authors="X", owned=0, wishlisted=True,
                               location_id=shelves[0])
        db.executemany("INSERT INTO item_copies (item_id, copy_number, is_primary, location_id) "
                       "VALUES (?, ?, ?, ?)", [(item_id, 1, 1, shelves[0]), (item_id, 2, 0, shelves[1])])
        if trashed:
            item_write.trash_item(db, item_id)
        db.commit()

        result = _import(admin_client, _csv({"title": "Wish", "authors": "X", **cells}), mode="update")

        assert (result["errors"], result["restored"]) == ([], int(trashed))
        row = _item(db, "Wish")
        assert (row["owned"], row["location_name"]) == (int(cells.get("owned", 0)), location)
        assert [tuple(r) for r in db.execute(
            "SELECT c.is_primary, l.name FROM item_copies c JOIN locations l ON l.id = c.location_id "
            "WHERE c.item_id = ? ORDER BY c.copy_number", (item_id,))] == copies

    def test_update_fills_an_unlocated_item(self, admin_client, db):
        from app.services import locations
        loc = locations.create_location(db, "Hall")
        item_id = _insert_item(db, title="Unlocated", isbn=None, authors="Y")
        db.execute("COMMIT")

        result = _import(admin_client, _csv(
            {"title": "Unlocated", "authors": "Y", "location": "hall"}), mode="update")
        assert (result["imported"], result["errors"], result["locations_created"]) == (1, [], [])
        assert _item(db, "Unlocated")["location_id"] == loc
        assert db.execute(
            "SELECT location_id FROM item_copies WHERE item_id = ? AND is_primary = 1",
            (item_id,),
        ).fetchone()["location_id"] == loc

    def _copies(self, db, item_id):
        return [r["location_id"] for r in db.execute(
            "SELECT location_id FROM item_copies WHERE item_id = ?", (item_id,))]

    def _given_away(self, client, db):
        """Import a row that says the item is no longer owned, with a shelf."""
        result = _import(client, _csv(
            {"title": "Given Away", "location": "New Shelf", "owned": "0"}), mode="update")
        assert (result["imported"], result["errors"]) == (1, [])
        row = _item(db, "Given Away")
        assert (row["owned"], row["location_name"]) == (0, "New Shelf")
        return row

    def test_a_row_that_ends_unowned_gains_no_copy(self, admin_client, db):
        item_id = _insert_item(db, title="Given Away", isbn=None, owned=1)
        db.execute("COMMIT")

        self._given_away(admin_client, db)

        assert self._copies(db, item_id) == []

    def test_a_row_that_ends_unowned_still_moves_a_copy(self, admin_client, db):
        from app.services import item_write
        item_id = item_write.insert_item(
            db, title="Given Away", owned=1, location_id=_insert_location(db, "Old Shelf"))
        db.execute("COMMIT")
        assert len(self._copies(db, item_id)) == 1

        row = self._given_away(admin_client, db)

        assert self._copies(db, item_id) == [row["location_id"]]

    def test_a_row_that_makes_an_item_owned_gives_it_one_copy(self, admin_client, db):
        item_id = _insert_item(db, title="Bought", isbn=None, owned=0,
                               location_id=_insert_location(db, "Old Shelf"))
        db.execute("COMMIT")

        result = _import(admin_client, _csv(
            {"title": "Bought", "location": "New Shelf", "owned": "1"}), mode="update")

        assert (result["imported"], result["errors"]) == (1, [])
        row = _item(db, "Bought")
        assert (row["owned"], row["location_name"]) == (1, "New Shelf")
        assert self._copies(db, item_id) == [row["location_id"]]

    @pytest.mark.parametrize("mode", ["skip", "update"])
    def test_an_export_of_unowned_located_items_adds_no_copy(self, admin_client, db, mode):
        shelf = _insert_location(db, "Someday Shelf")
        wished = _insert_item(db, title="Wished", isbn="9780441013593", owned=0,
                              wishlisted=True, location_id=shelf)
        neither = _insert_item(db, title="Neither", isbn=None, owned=0, location_id=shelf)
        db.execute("COMMIT")

        result = _import(admin_client, _export(admin_client), mode=mode)

        done = "imported" if mode == "update" else "skipped"
        assert (result[done], result["errors"]) == (2, [])
        assert _count(db) == 2
        assert (_item(db, "Wished")["location_id"], _item(db, "Neither")["location_id"]) == (
            shelf, shelf)
        assert self._copies(db, wished) == self._copies(db, neither) == []

    def test_chinese_script_survives_new_row_and_overwrite(self, admin_client, db):
        _insert_item(db, title="Script Book", isbn=None, authors="Q", language="zh-Hant")
        db.execute("COMMIT")
        first = _export(admin_client)
        row = next(r for r in csv.DictReader(io.StringIO(first)) if r["title"] == "Script Book")
        assert row["language"] == "zh-Hant"

        _wipe_library(db)
        result = _import(admin_client, first)
        assert (result["imported"], result["errors"]) == (1, [])
        assert _item(db, "Script Book")["language"] == "zh-Hant"

        db.execute("UPDATE items SET language = 'en' WHERE title = 'Script Book'")
        db.execute("COMMIT")
        result = _import(admin_client, first, mode="update")
        assert (result["imported"], result["errors"]) == (1, [])
        assert _item(db, "Script Book")["language"] == "zh-Hant"

    def test_update_applies_values_but_never_estimated_value(self, admin_client, db):
        plat = _platform(db)
        _insert_item(db, title="Valued", isbn=None, authors="Z", estimated_value=10.0,
                     media_type="video_game")
        db.execute("COMMIT")

        result = _import(admin_client, _csv({
            "title": "Valued", "authors": "Z", "media_type": "video_game", "platform": plat,
            "language": "Japanese", "series_position": "2", "manual_value": "$12.50",
            "estimated_value": "99",
        }), mode="update")
        assert (result["imported"], result["errors"]) == (1, [])
        row = _item(db, "Valued")
        assert (row["platform"], row["language"], row["series_position"], row["manual_value"]) == (
            plat, "ja", 2.0, 12.5)
        assert row["estimated_value"] == 10.0

    def test_estimated_value_is_applied_on_insert(self, admin_client, db):
        result = _import(admin_client, _csv({"title": "Fresh", "estimated_value": "7.25"}))
        assert result["errors"] == []
        assert _item(db, "Fresh")["estimated_value"] == 7.25

    def test_empty_cells_leave_every_field_alone(self, admin_client, db):
        from app.services import locations
        from app.services.item_write import update_item_fields
        plat = _platform(db)
        loc = locations.create_location(db, "Kept")
        item_id = _insert_item(
            db, title="Full", isbn=None, authors="W", media_type="video_game", platform=plat,
            language="fr", series_position=4.0, manual_value=5.0, estimated_value=6.0,
        )
        db.execute("COMMIT")
        update_item_fields(db, item_id, {"location_id": loc})
        db.execute("COMMIT")

        result = _import(admin_client, _csv(
            {"title": "Full", "authors": "W", "media_type": "video_game"}), mode="update")
        assert (result["imported"], result["errors"]) == (1, [])
        row = _item(db, "Full")
        assert (row["platform"], row["language"], row["series_position"], row["manual_value"],
                row["estimated_value"], row["location_id"]) == (plat, "fr", 4.0, 5.0, 6.0, loc)

    def test_skip_mode_hit_with_a_new_location_creates_none(self, admin_client, db):
        _insert_item(db, title="Skipped", isbn=None, authors="V")
        db.execute("COMMIT")
        result = _import(admin_client, _csv(
            {"title": "Skipped", "authors": "V", "location": "Nowhere Yet"}))
        assert (result["skipped"], result["locations_created"]) == (1, [])
        assert _location_count(db) == 0

    def test_librarything_update_leaves_series_position_alone(self, admin_client, db):
        _insert_item(db, title="Guards! Guards!", isbn="9780061020643", series_name="Discworld",
                     series_position=8.0)
        db.execute("COMMIT")
        cols = ["Book Id", "Title", "Primary Author", "ISBN", "Series", "Media"]
        tsv = "\t".join(cols) + "\n" + "\t".join(
            ["1", "Guards! Guards!", "Terry Pratchett", "9780061020643", "Discworld (99)",
             "Paperback"]) + "\n"
        result = _import(admin_client, tsv, mode="update")
        assert result["format"] == "librarything", result
        assert result["errors"] == []
        assert _item(db, "Guards! Guards!")["series_position"] == 8.0


class TestUpdateChangesTheTitle:
    """#364: titles corrected in an exported file and imported again."""

    ISBN = "9780441172719"

    def _title(self, db, item):
        return db.execute("SELECT title FROM items WHERE id = ?", (item,)).fetchone()["title"]

    def test_a_row_with_an_isbn_renames_its_item(self, admin_client, db):
        item = _insert_item(db, title="Dune (Deluxe Edition)", isbn=self.ISBN, authors="Frank Herbert")
        db.execute("COMMIT")
        exported = _export(admin_client)
        assert "Dune (Deluxe Edition)" in exported
        result = _import(admin_client, exported.replace("Dune (Deluxe Edition)", "Dune"), mode="update")
        assert (result["imported"], result["errors"]) == (1, [])
        assert self._title(db, item) == "Dune"
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1

    def test_without_an_isbn_only_the_case_changes(self, admin_client, db):
        item = _insert_item(db, title="the left hand of darkness", isbn=None, authors="U. K. Le Guin")
        db.execute("COMMIT")
        _import(admin_client, _csv({"title": "The Left Hand of Darkness", "authors": "U. K. Le Guin"}), mode="update")
        assert self._title(db, item) == "The Left Hand of Darkness"

    def test_skip_mode_changes_nothing(self, admin_client, db):
        item = _insert_item(db, title="Old", isbn=self.ISBN)
        db.execute("COMMIT")
        assert _import(admin_client, _csv({"title": "New", "isbn": self.ISBN}))["skipped"] == 1
        assert self._title(db, item) == "Old"

    def test_a_tracker_file_never_renames(self, admin_client, db):
        item = _insert_item(db, title="Dune", isbn=self.ISBN, authors="Frank Herbert")
        db.execute("COMMIT")
        result = _import(
            admin_client,
            "Book Id,Title,Author,ISBN,ISBN13,My Rating,Exclusive Shelf\n"
            f'1,"Dune (Dune, #1)",Frank Herbert,,{self.ISBN},0,read\n', mode="update")
        assert (result["imported"], result["errors"]) == (1, [])
        assert self._title(db, item) == "Dune"


class TestSeriesLabelRoundTrip:
    """#206: the number as typed survives export -> import, and update mode."""

    @staticmethod
    def _pair(db, title):
        row = _item(db, title)
        return row["series_position"], row["series_label"]

    def test_export_then_import_keeps_the_typed_number(self, admin_client, db):
        for title, pos, label in (("A", 3.1, "3.10"), ("B", 44.0, "44a"), ("C", 3.0, None)):
            _insert_item(db, title=title, isbn=None, authors="Z", series_name="S",
                         series_position=pos)
            db.execute("UPDATE items SET series_label = ? WHERE title = ?", (label, title))
        db.execute("COMMIT")
        exported = _export(admin_client)
        cells = {r["title"]: r["series_position"] for r in csv.DictReader(io.StringIO(exported))}
        assert cells == {"A": "3.10", "B": "44a", "C": "3"}
        _wipe_library(db)
        result = _import(admin_client, exported)
        assert (result["imported"], result["errors"]) == (3, [])
        assert self._pair(db, "A") == (3.1, "3.10")
        assert self._pair(db, "B") == (44.0, "44a")
        assert self._pair(db, "C") == (3.0, None)

    def test_update_with_plain_number_clears_the_label(self, admin_client, db):
        _insert_item(db, title="Upd", isbn=None, authors="Z", series_position=3.1)
        db.execute("UPDATE items SET series_label = '3.10' WHERE title = 'Upd'")
        db.execute("COMMIT")
        result = _import(admin_client, _csv(
            {"title": "Upd", "authors": "Z", "series_position": "3"}), mode="update")
        assert (result["imported"], result["errors"]) == (1, [])
        assert self._pair(db, "Upd") == (3.0, None)

    def test_update_with_the_cell_blank_leaves_both_alone(self, admin_client, db):
        _insert_item(db, title="Keep", isbn=None, authors="Z", series_position=3.1)
        db.execute("UPDATE items SET series_label = '3.10' WHERE title = 'Keep'")
        db.execute("COMMIT")
        result = _import(admin_client, _csv({"title": "Keep", "authors": "Z"}), mode="update")
        assert result["errors"] == []
        assert self._pair(db, "Keep") == (3.1, "3.10")

    def test_update_with_the_column_absent_leaves_both_alone(self, admin_client, db):
        _insert_item(db, title="Keep2", isbn=None, authors="Z", series_position=44.0)
        db.execute("UPDATE items SET series_label = '44a' WHERE title = 'Keep2'")
        db.execute("COMMIT")
        result = _import(admin_client, "title,authors\nKeep2,Z\n", mode="update")
        assert result["errors"] == []
        assert self._pair(db, "Keep2") == (44.0, "44a")

    def test_alias_header_imports_and_bare_hash_is_dropped(self, admin_client, db):
        result = _import(admin_client, "title,authors,Series Number,#\nAl,Z,44a,9\n")
        assert (result["imported"], result["errors"]) == (1, [])
        assert self._pair(db, "Al") == (44.0, "44a")
        assert {"column": "#", "reason": "unmapped"} in result["dropped"]


class TestRoundTripRowErrors:
    """A bad cell is a row error, and the row writes nothing — no item, no
    location (G85). Asserted on the database, not the response alone."""

    def _assert_nothing_written(self, admin_client, db, row, expect):
        items, locs = _count(db), _location_count(db)
        result = _import(admin_client, _csv({"title": "Bad Row", **row}))
        assert result["error_count"] == 1, result
        assert result["errors"][0].startswith("Row 2: ") and expect in result["errors"][0]
        assert result["locations_created"] == []
        assert (_count(db), _location_count(db)) == (items, locs)

    def test_non_numeric_series_position(self, admin_client, db):
        self._assert_nothing_written(admin_client, db, {"series_position": "vol. 3"},
                                     'series_position "vol. 3" is not a number')

    def test_manual_value_that_is_not_a_price(self, admin_client, db):
        self._assert_nothing_written(admin_client, db, {"manual_value": "£5 (2 for 1)"},
                                     "is not a price")

    def test_negative_value(self, admin_client, db):
        self._assert_nothing_written(admin_client, db, {"estimated_value": "-4"},
                                     'estimated_value "-4" is not a price')

    def test_unmatched_nested_location(self, admin_client, db):
        self._assert_nothing_written(admin_client, db, {"location": "A / B"},
                                     'location "A / B" not found')

    @pytest.mark.parametrize("held_asin", [ASIN_A, None], ids=["asin", "title"])
    def test_unmatched_nested_location_on_an_audible_match(
        self, admin_client, db, monkeypatch, held_asin
    ):
        """Refused before the ASIN stamp a title match writes. The savepoint
        would undo the stamp, so the calls are recorded. No Audible export has
        a location, so the normalizer is patched to add one."""
        from app.services import item_write, reading_imports

        _insert_item(db, title="Heard It", isbn=None, authors="A. Reader",
                     media_type="audiobook", asin=held_asin)
        db.execute("COMMIT")
        real = reading_imports.NORMALIZERS[reading_imports.AUDIBLE_CLI]
        monkeypatch.setitem(reading_imports.NORMALIZERS, reading_imports.AUDIBLE_CLI,
                            lambda row: {**real(row), "location": "Missing / Shelf"})
        writes = []
        real_update = item_write.update_item_fields

        def recording(conn, item_id, fields):
            writes.append(fields)
            return real_update(conn, item_id, fields)

        monkeypatch.setattr(item_write, "update_item_fields", recording)

        result = _import(admin_client, _cli_tsv(
            {"asin": ASIN_A, "title": "Heard It", "authors": "A. Reader"}))

        assert result["format"] == "audible_cli"
        assert result["errors"] == ['Row 2: location "Missing / Shelf" not found']
        assert writes == []
        assert (_count(db), _location_count(db)) == (1, 0)

    def test_unknown_platform_with_a_new_location(self, admin_client, db):
        self._assert_nothing_written(
            admin_client, db,
            {"media_type": "video_game", "platform": "no-such-console", "location": "Brand New"},
            "Unknown game platform")


class TestDateValuedYear:
    """A stored `publish_year` can still be a full date. Shelf's own CSV carries
    it out, and an import stores its year (G101). A row that matched by title
    and has a twin never replaces a stored year (G232)."""

    DATE, STAMP = "2013-07-08", "2013-07-08T00:00:00.000Z"

    def _seed(self, db, year, title="Dated", isbn="9780441013593"):
        _insert_item(db, title=title, isbn=isbn, media_type="book", publish_year=year)
        db.execute("COMMIT")

    @staticmethod
    def _year(db, title="Dated"):
        return db.execute(
            "SELECT publish_year FROM items WHERE title = ?", (title,)
        ).fetchone()["publish_year"]

    def _update(self, client, cell, header="publish_year"):
        return _import(client, f"title,isbn,{header}\nDated,9780441013593,{cell}\n",
                       mode="update")

    def test_export_reimports_in_update_mode_and_stores_both_years(self, admin_client, db):
        self._seed(db, self.DATE)
        self._seed(db, self.STAMP, title="Stamped", isbn="9780553283686")
        exported = _export(admin_client)
        result = _import(admin_client, exported, mode="update")
        assert result["errors"] == []
        assert {d["column"] for d in result["dropped"]} == {"source"}
        assert self._year(db) == 2013
        assert self._year(db, "Stamped") == 2013

    def test_export_into_an_empty_library_stores_the_year(self, admin_client, db):
        self._seed(db, self.DATE)
        self._seed(db, self.STAMP, title="Stamped", isbn="9780553283686")
        exported = _export(admin_client)
        _wipe_library(db)
        result = _import(admin_client, exported)
        assert (result["imported"], result["errors"]) == (2, [])
        assert {d["column"] for d in result["dropped"]} == {"source"}
        assert self._year(db) == 2013
        assert self._year(db, "Stamped") == 2013

    @pytest.mark.parametrize("header", ["publish_year", "year"])
    @pytest.mark.parametrize("cell", ["2013", STAMP])
    def test_the_same_year_replaces_the_stored_date(self, admin_client, db, header, cell):
        self._seed(db, self.DATE)
        assert self._update(admin_client, cell, header)["errors"] == []
        assert self._year(db) == 2013

    @pytest.mark.parametrize("cell", ["2014", "2014-01-01"])
    def test_another_year_replaces_the_stored_date(self, admin_client, db, cell):
        self._seed(db, self.DATE)
        self._update(admin_client, cell)
        assert self._year(db) == 2014

    def test_a_date_over_another_year_or_over_none_stores_its_year(self, admin_client, db):
        self._seed(db, 2012)
        self._update(admin_client, self.DATE)
        assert self._year(db) == 2013
        db.execute("UPDATE items SET publish_year = NULL WHERE title = 'Dated'")
        db.execute("COMMIT")
        self._update(admin_client, self.DATE)
        assert self._year(db) == 2013

    def test_a_restored_row_takes_the_year(self, admin_client, db):
        from app.services import item_write
        item_id = _insert_item(db, title="Dated", isbn="9780441013593",
                               media_type="book", publish_year=self.DATE)
        item_write.trash_item(db, item_id)
        db.execute("COMMIT")
        result = self._update(admin_client, "2013")
        assert result["errors"] == []
        row = db.execute(
            "SELECT publish_year, deleted_at FROM items WHERE id = ?", (item_id,)
        ).fetchone()
        assert row["deleted_at"] is None
        assert row["publish_year"] == 2013

    @pytest.mark.parametrize("cell", ["2013-02-31", "2013-07", "c. 2023",
                                      "2013-07-08 approx", "0000-01-01"])
    @pytest.mark.parametrize("header", ["publish_year", "year"])
    def test_a_cell_that_is_not_a_full_date_is_reported_and_keeps_the_value(
            self, admin_client, db, cell, header):
        self._seed(db, self.DATE)
        result = self._update(admin_client, cell, header)
        assert result["dropped"] == [{"column": header, "reason": "invalid_number"}]
        assert self._year(db) == self.DATE

    @staticmethod
    def _seed_twins(db, years, titles=("Same", "Same"), media="audiobook"):
        ids = [_insert_item(db, title=title, isbn=None, authors="A",
                            media_type=media, publish_year=year)
               for title, year in zip(titles, years)]
        db.execute("COMMIT")
        return ids

    @staticmethod
    def _years(db, ids):
        return [db.execute("SELECT publish_year FROM items WHERE id = ?", (i,)
                           ).fetchone()[0] for i in ids]

    @pytest.mark.parametrize("trashed", [None, 0, 1])
    @pytest.mark.parametrize("titles", [("same", "Same"), ("Same", "Same")])
    @pytest.mark.parametrize("years", [(2001, 2019), (2019, 2001),
                                       ("2001-03-04", "2019-05-01")])
    def test_twins_with_no_isbn_keep_their_own_years(
            self, admin_client, db, years, titles, trashed):
        """Two audiobooks with one title and author: each row of the export
        lands on its own item, and a full date it agrees with becomes a year."""
        from app.services import item_write
        ids = self._seed_twins(db, years, titles)
        if trashed is not None:
            item_write.trash_item(db, ids[trashed])
            db.execute("COMMIT")
        result = _import(admin_client, _export(admin_client), mode="update")
        assert result["errors"] == []
        expected = [2001, 2019] if trashed is None and years[0] == "2001-03-04" else list(years)
        assert self._years(db, ids) == expected

    @pytest.mark.parametrize("empty", [None, "", "  "], ids=repr)
    def test_a_twin_with_no_year_is_filled(self, admin_client, db, empty):
        """An archive can hold a missing year as blank text."""
        ids = self._seed_twins(db, (empty, 2019))
        _import(admin_client, "title,authors,media_type,publish_year\nSame,A,audiobook,2014\n",
                mode="update")
        assert self._years(db, ids) == [2014, 2019]

    GOODREADS = "Title,Author,Exclusive Shelf,Year Published\nSame,A,read,2019\n"

    def test_a_goodreads_row_leaves_a_twins_stored_year(self, admin_client, db):
        ids = self._seed_twins(db, (2001, 2005), media="book")
        result = _import(admin_client, self.GOODREADS, mode="update")
        assert (result["imported"], result["errors"]) == (0, [])
        assert result["set_aside"] == [{"row": 2, "title": "Same", "reason": "unsure"}]
        assert self._years(db, ids) == [2001, 2005]

    def test_a_goodreads_row_with_no_twin_replaces_the_stored_year(self, admin_client, db):
        ids = self._seed_twins(db, (2001,), media="book")
        result = _import(admin_client, self.GOODREADS, mode="update")
        assert (result["imported"], result["errors"]) == (1, [])
        assert self._years(db, ids) == [2019]

    def test_a_title_match_with_no_twin_still_takes_another_year(self, admin_client, db):
        _insert_item(db, title="Alone", isbn=None, authors="A",
                     media_type="audiobook", publish_year=self.DATE)
        db.execute("COMMIT")
        _import(admin_client, "title,authors,media_type,publish_year\nAlone,A,audiobook,2014\n",
                mode="update")
        assert self._year(db, "Alone") == 2014


class TestDiscFormat:
    """`disc_format` leaves in the export and comes back, and a row that could
    be a film's other edition never writes one (G101, G232)."""

    FILM = {"title": "Film", "authors": "Dir", "media_type": "dvd"}

    def _film(self, db, title="Film", **fields):
        item_id = _insert_item(db, title=title, isbn=None, authors="Dir",
                               media_type="dvd", **fields)
        db.execute("COMMIT")
        return item_id

    @staticmethod
    def _format(db, item_id):
        return db.execute(
            "SELECT disc_format FROM items WHERE id = ?", (item_id,)).fetchone()[0]

    def test_a_combo_pack_survives_into_an_empty_library(self, admin_client, db):
        self._film(db, disc_format="bluray,uhd")
        exported = _export(admin_client)
        assert next(csv.DictReader(io.StringIO(exported)))["disc_format"] == "bluray,uhd"
        _wipe_library(db)
        result = _import(admin_client, exported)
        assert (result["imported"], result["errors"]) == (1, [])
        # A real export always reports its `source` column.
        assert result["dropped"] == [{"column": "source", "reason": "unmapped"}]
        assert _item(db, "Film")["disc_format"] == "bluray,uhd"

    @pytest.mark.parametrize("cell", ["Blu-ray + 4K", "4K Ultra HD; blu-ray", "BLURAY/UHD"])
    @pytest.mark.parametrize("mode", ["skip", "update"])
    def test_a_typed_spelling_is_stored_in_the_one_form(self, admin_client, db, cell, mode):
        if mode == "update":
            self._film(db, disc_format="dvd")
        result = _import(admin_client, _csv({**self.FILM, "disc_format": cell}), mode=mode)
        assert (result["imported"], result["errors"], result["dropped"]) == (1, [], [])
        assert _item(db, "Film")["disc_format"] == "bluray,uhd"

    @pytest.mark.parametrize("content", [
        _csv({**FILM, "disc_format": " "}),
        "title,authors,media_type\nFilm,Dir,dvd\n",
    ], ids=["blank", "no-column"])
    def test_no_opinion_leaves_the_stored_value(self, admin_client, db, content):
        item_id = self._film(db, disc_format="bluray")
        result = _import(admin_client, content, mode="update")
        assert (result["imported"], result["errors"], result["dropped"]) == (1, [], [])
        assert self._format(db, item_id) == "bluray"

    @pytest.mark.parametrize("cell", ["VHS", "dvd, vhs"])
    @pytest.mark.parametrize("stored", [None, "bluray"])
    def test_an_unreadable_cell_is_reported_and_writes_nothing(
            self, admin_client, db, cell, stored):
        """With a stored value the row updates that film; without, it creates one."""
        if stored:
            self._film(db, disc_format=stored)
        result = _import(admin_client, _csv(
            {**self.FILM, "disc_format": cell, "publisher": "Studio"}), mode="update")
        assert (result["imported"], result["errors"]) == (1, [])
        assert result["dropped"] == [
            {"column": "disc_format", "reason": "invalid_disc_format"}]
        row = _item(db, "Film")
        assert (row["disc_format"], row["publisher"]) == (stored, "Studio")

    @pytest.mark.parametrize("trashed", [None, 0, 1])
    @pytest.mark.parametrize("titles", [("film", "Film"), ("Film", "Film")])
    @pytest.mark.parametrize("formats", [("dvd", "bluray"), ("bluray", "dvd"), (None, "bluray")])
    def test_twins_keep_their_own_formats(self, admin_client, db, titles, formats, trashed):
        """A DVD and a Blu-ray of one film share one match, so a row of an
        unedited export can land on the other edition."""
        from app.services import item_write
        ids = [self._film(db, title, disc_format=f) for title, f in zip(titles, formats)]
        if trashed is not None:
            item_write.trash_item(db, ids[trashed])
            db.execute("COMMIT")
        result = _import(admin_client, _export(admin_client), mode="update")
        assert result["errors"] == []
        assert tuple(self._format(db, i) for i in ids) == formats


# An export header from before the digitization columns.
OLD_HEADER = ("title,authors,isbn,media_type,platform,disc_format,publisher,publish_year,"
              "page_count,language,series_name,series_position,location,source,"
              "estimated_value,manual_value,owned,wishlisted,deleted,tags")


class TestDigitization:
    """The digitization state and note leave in the export and come back, and a
    row that could be another item's never writes either (G101, G232)."""

    CD = {"title": "Album", "authors": "Band", "media_type": "cd"}
    NOTE = '=disc 2, the "live" one,\nis missing'

    def _cd(self, db, title="Album", **fields):
        item_id = _insert_item(db, title=title, isbn=None, authors="Band",
                               media_type="cd", **fields)
        db.execute("COMMIT")
        return item_id

    @staticmethod
    def _pair(db, item_id):
        return tuple(db.execute(
            "SELECT digitization, digitization_note FROM items WHERE id = ?",
            (item_id,)).fetchone())

    @pytest.mark.parametrize("state", ["done", "verified", "skipped", None])
    @pytest.mark.parametrize("note", [NOTE, None], ids=["note", "no-note"])
    def test_a_pair_survives_into_an_empty_library(self, admin_client, db, state, note):
        self._cd(db, digitization=state, digitization_note=note)
        exported = _export(admin_client)
        _wipe_library(db)
        result = _import(admin_client, exported)
        assert (result["imported"], result["errors"]) == (1, [])
        assert result["dropped"] == [{"column": "source", "reason": "unmapped"}]
        row = _item(db, "Album")
        assert (row["digitization"], row["digitization_note"]) == (state, note)

    @pytest.mark.parametrize("mode", ["skip", "update"])
    def test_a_state_is_read_in_any_case(self, admin_client, db, mode):
        if mode == "update":
            self._cd(db, digitization="done")
        result = _import(admin_client, _csv({**self.CD, "digitization": "VERIFIED"}), mode=mode)
        assert (result["imported"], result["errors"], result["dropped"]) == (1, [], [])
        assert _item(db, "Album")["digitization"] == "verified"

    @pytest.mark.parametrize("column,cell,reason", [
        ("digitization", "ripped", "invalid_digitization"),
        ("digitization", "todo", "invalid_digitization"),
        ("digitization_note", "x" * 501, "digitization_note_too_long"),
    ], ids=["unknown", "todo", "long-note"])
    @pytest.mark.parametrize("stored", [(None, None), ("done", "mine")], ids=["create", "update"])
    def test_a_refused_cell_is_reported_once_and_writes_nothing(
            self, admin_client, db, column, cell, reason, stored):
        if stored[0]:
            self._cd(db, digitization=stored[0], digitization_note=stored[1])
        result = _import(admin_client, _csv(
            {**self.CD, column: cell, "publisher": "Label"}), mode="update")
        assert (result["imported"], result["errors"]) == (1, [])
        assert result["dropped"] == [{"column": column, "reason": reason}]
        row = _item(db, "Album")
        assert (row["digitization"], row["digitization_note"], row["publisher"]) == (
            *stored, "Label")

    @pytest.mark.parametrize("content", [
        _csv({**CD, "digitization": " ", "digitization_note": " "}),
        OLD_HEADER + "\nAlbum,Band,,cd" + "," * 16 + "\n",
    ], ids=["blank", "old-file"])
    def test_no_opinion_leaves_the_stored_pair(self, admin_client, db, content):
        item_id = self._cd(db, digitization="skipped", digitization_note="scratched")
        result = _import(admin_client, content, mode="update")
        assert (result["imported"], result["errors"], result["dropped"]) == (1, [], [])
        assert self._pair(db, item_id) == ("skipped", "scratched")

    @pytest.mark.parametrize("cells,after", [
        ({"digitization": "done"}, ("done", "scratched")),
        ({"digitization_note": "new"}, ("skipped", "new")),
    ], ids=["state", "note"])
    def test_each_half_applies_on_its_own(self, admin_client, db, cells, after):
        item_id = self._cd(db, digitization="skipped", digitization_note="scratched")
        result = _import(admin_client, _csv({**self.CD, **cells}), mode="update")
        assert (result["imported"], result["errors"], result["dropped"]) == (1, [], [])
        assert self._pair(db, item_id) == after

    @pytest.mark.parametrize("trashed", [None, 0, 1])
    @pytest.mark.parametrize("titles", [("album", "Album"), ("Album", "Album")])
    @pytest.mark.parametrize("pairs", [
        (("done", "a"), ("skipped", "b")), (("skipped", None), ("verified", None)),
        ((None, None), ("done", "b")), ((None, "a"), ("done", None)),
    ], ids=["both", "states", "first-empty", "halves"])
    def test_twins_keep_their_own_pairs(self, admin_client, db, titles, pairs, trashed):
        """Two CDs with one title and artist share one match, so a row of an
        unedited export can land on the other disc."""
        from app.services import item_write
        ids = [self._cd(db, title, digitization=s, digitization_note=n)
               for title, (s, n) in zip(titles, pairs)]
        if trashed is not None:
            item_write.trash_item(db, ids[trashed])
            db.execute("COMMIT")
        result = _import(admin_client, _export(admin_client), mode="update")
        assert result["errors"] == []
        assert tuple(self._pair(db, i) for i in ids) == pairs

    @pytest.mark.parametrize("column,reason,words", [
        ("digitization", "invalid_digitization", "(not a digitization state Shelf knows)"),
        ("digitization_note", "digitization_note_too_long", "(longer than 500 characters)")])
    def test_the_import_card_names_the_column_and_explains_the_reason(
            self, admin_client, column, reason, words):
        html = admin_client.get("/settings").text
        assert f"{column})" in html or f"{column}," in html
        assert f"""<span x-show="d.reason === '{reason}'"> {words}</span>""" in html


class TestLiveAndTrashedTwinRoundTrip:
    """A live item and a trashed one with the same title and no ISBN come back
    as the same live item, whichever of the two the file lists first."""

    @pytest.mark.parametrize("library", ["empty", "full"])
    @pytest.mark.parametrize("mode", ["skip", "update"])
    @pytest.mark.parametrize("trashed_first", [True, False])
    def test_the_live_twin_survives(self, admin_client, db, trashed_first, mode, library):
        from app.services import item_write

        def add(upc, publisher):
            return _insert_item(db, title="Dune", isbn=None, media_type="dvd",
                                upc=upc, publisher=publisher)

        if trashed_first:
            trashed = add("0000000000017", "Old Pub")
            live = add("0000000000024", "Live Pub")
        else:
            live = add("0000000000024", "Live Pub")
            trashed = add("0000000000017", "Old Pub")
        item_write.trash_item(db, trashed)
        db.execute("COMMIT")

        exported = _export(admin_client)
        order = [r["publisher"] for r in csv.DictReader(io.StringIO(exported))]
        assert (order[0] == "Old Pub") is trashed_first  # both file orders are run
        if library == "empty":
            db.execute("DELETE FROM items")
            db.execute("COMMIT")

        result = _import(admin_client, exported, mode=mode)

        assert result["errors"] == []
        rows = db.execute(
            "SELECT id, publisher FROM items WHERE deleted_at IS NULL"
        ).fetchall()
        assert [r["publisher"] for r in rows] == ["Live Pub"]
        if library == "full":
            assert rows[0]["id"] == live
            assert _count(db) == 2


class TestRefusedIsbn:
    """A row whose ISBN the validator refuses keeps its item: it is matched by
    barcode, else by title, written without the ISBN, and listed when the text
    was lost."""

    BAD = "9999999999999"
    OTHER_BAD = "9780441172710"

    def _book(self, db, title="Dune", **fields):
        return _insert_item(db, **{"title": title, "authors": "F. Herbert",
                                   "isbn": None, "media_type": "book", **fields})

    @staticmethod
    def _publishers(db, ids):
        return [db.execute("SELECT publisher FROM items WHERE id = ?", (i,)).fetchone()[0]
                for i in ids]

    def test_a_new_location_is_created_and_the_row_is_listed(self, admin_client, db):
        result = _import(admin_client, _csv(
            {"title": "Shelved", "isbn": self.BAD, "location": "Brand New"}))
        assert (result["imported"], result["errors"]) == (1, [])
        assert result["locations_created"] == ["Brand New"]
        assert result["isbn_dropped"] == [{"row": 2, "title": "Shelved", "isbn": self.BAD}]
        row = _item(db, "Shelved")
        assert (row["isbn"], row["isbn10"], row["location_name"]) == (None, None, "Brand New")

    def test_the_list_is_capped_and_the_count_is_not(self, admin_client, db):
        result = _import(admin_client, _csv(
            *({"title": f"Book {i}", "isbn": self.BAD} for i in range(30))))
        assert (result["imported"], result["error_count"]) == (30, 0)
        assert [d["row"] for d in result["isbn_dropped"]] == list(range(2, 22))
        assert result["isbn_dropped_count"] == 30

    def test_the_list_is_in_row_order_though_deleted_rows_run_last(self, admin_client, db):
        result = _import(admin_client, _csv(
            {"title": "Thrown Away", "isbn": self.BAD, "deleted": "1"},
            {"title": "Kept", "isbn": self.OTHER_BAD}))
        assert (result["trashed"], result["imported"]) == (1, 1)
        assert result["isbn_dropped"] == [
            {"row": 2, "title": "Thrown Away", "isbn": self.BAD},
            {"row": 3, "title": "Kept", "isbn": self.OTHER_BAD}]

    def test_a_long_text_is_cut_in_the_report(self, admin_client, db):
        result = _import(admin_client, _csv({"title": "Long", "isbn": "9" * 150}))
        assert result["isbn_dropped"] == [{"row": 2, "title": "Long", "isbn": "9" * 100}]

    @pytest.mark.parametrize("mode", ["skip", "update"])
    def test_an_export_into_its_own_library_changes_nothing(self, admin_client, db, mode):
        item_id = self._book(db, isbn=self.BAD)
        self._book(db, "Valid", isbn="9780441013593")
        db.commit()
        result = _import(admin_client, _export(admin_client), mode=mode)
        assert result["errors"] == []
        assert result["imported" if mode == "update" else "skipped"] == 2
        assert (result["isbn_dropped"], result["isbn_dropped_count"]) == ([], 0)
        assert _count(db) == 2
        assert db.execute("SELECT isbn FROM items WHERE id = ?",
                          (item_id,)).fetchone()["isbn"] == self.BAD

    @pytest.mark.parametrize("mode", ["skip", "update"])
    def test_an_export_into_an_empty_library_keeps_every_item(self, admin_client, db, mode):
        self._book(db, "A Valid One", isbn="9780441013593")
        self._book(db, "Refused", isbn=self.BAD)
        db.commit()
        exported = _export(admin_client)
        _wipe_library(db)

        result = _import(admin_client, exported, mode=mode)
        assert (result["imported"], result["errors"]) == (2, [])
        assert result["isbn_dropped"] == [{"row": 3, "title": "Refused", "isbn": self.BAD}]
        assert _item(db, "Refused")["isbn"] is None

        again = _import(admin_client, exported, mode=mode)
        assert again["errors"] == []
        assert _count(db) == 2

    def test_an_update_of_an_item_with_no_isbn_is_listed_and_a_skip_is_not(
            self, admin_client, db):
        self._book(db)
        db.commit()
        content = _csv({"title": "Dune", "authors": "F. Herbert", "isbn": self.BAD})
        skipped = _import(admin_client, content)
        assert (skipped["skipped"], skipped["isbn_dropped_count"]) == (1, 0)
        updated = _import(admin_client, content, mode="update")
        assert (updated["imported"], updated["isbn_dropped_count"]) == (1, 1)
        assert (_count(db), _item(db, "Dune")["isbn"]) == (1, None)

    @pytest.mark.parametrize("mode", ["skip", "update"])
    @pytest.mark.parametrize("held, listed", [(BAD, 0), (None, 1)])
    def test_a_restored_item_is_listed_only_when_it_lacks_the_text(
            self, admin_client, db, held, listed, mode):
        from app.services import item_write
        item_write.trash_item(db, self._book(db, isbn=held))
        db.commit()
        result = _import(admin_client, _csv(
            {"title": "Dune", "authors": "F. Herbert", "isbn": self.BAD}), mode=mode)
        assert (result["restored"], result["isbn_dropped_count"]) == (1, listed)
        assert (_count(db), _item(db, "Dune")["isbn"]) == (1, held)

    @pytest.mark.parametrize("trashed", [None, 0, 1])
    @pytest.mark.parametrize("titles", [("dune", "Dune"), ("Dune", "Dune"), ("Dune", "dune")])
    @pytest.mark.parametrize("isbns", [(BAD, None), (None, BAD)])
    def test_twins_keep_their_own_publishers(self, admin_client, db, isbns, titles, trashed):
        """One title and author, one refused ISBN and one none, in either id
        order and either file order: each row lands on its own item."""
        from app.services import item_write
        ids = [self._book(db, title, isbn=isbn, publisher=publisher)
               for title, isbn, publisher in zip(titles, isbns, ("First", "Second"))]
        if trashed is not None:
            item_write.trash_item(db, ids[trashed])
        db.commit()
        rows = list(csv.DictReader(io.StringIO(_export(admin_client))))
        # Edited, so a row that is skipped or lands elsewhere is seen.
        result = _import(admin_client, _csv(
            *({**r, "publisher": r["publisher"] + " Press"} for r in rows)), mode="update")
        assert (result["errors"], result["isbn_dropped"]) == ([], [])
        expected = ["First Press", "Second Press"]
        if trashed is not None:  # its row is skipped
            expected[trashed] = expected[trashed].removesuffix(" Press")
        assert self._publishers(db, ids) == expected
        assert _count(db) == 2

    def test_a_live_item_with_no_isbn_beats_a_trashed_exact_match(self, admin_client, db):
        from app.services import item_write
        trashed = self._book(db, isbn=self.BAD, publisher="Old")
        live = self._book(db, publisher="Live")
        item_write.trash_item(db, trashed)
        db.commit()
        result = _import(admin_client, _csv(
            {"title": "Dune", "authors": "F. Herbert", "isbn": self.BAD,
             "publisher": "New"}), mode="update")
        assert (result["imported"], result["restored"]) == (1, 0)
        assert self._publishers(db, [trashed, live]) == ["Old", "New"]

    def test_one_text_on_two_titles_is_two_items(self, admin_client, db):
        content = _csv({"title": "One", "isbn": self.BAD}, {"title": "Two", "isbn": self.BAD})
        assert _import(admin_client, content)["imported"] == 2
        self._book(db, "Three", authors=None, isbn=self.BAD)
        db.commit()
        result = _import(admin_client, content, mode="update")
        assert (result["imported"], _count(db)) == (2, 3)
        result = _import(admin_client, _csv({"title": "Four", "isbn": self.BAD}), mode="update")
        assert (result["imported"], _count(db)) == (1, 4)

    def test_a_different_stored_isbn_is_no_match(self, admin_client, db):
        self._book(db, isbn=self.OTHER_BAD)
        self._book(db, isbn="9780441013593")
        db.commit()
        result = _import(admin_client, _csv(
            {"title": "Dune", "authors": "F. Herbert", "isbn": self.BAD}), mode="update")
        assert (result["imported"], _count(db)) == (1, 3)

    @pytest.mark.parametrize("stored_upc, count", [("5012345678900", 2), (None, 3)])
    def test_a_barcode_decides_before_the_title(
            self, admin_client, db, monkeypatch, stored_upc, count):
        """No production normalizer emits a barcode beside a refused ISBN, so
        one is patched in. A barcode nothing holds does not go on to the title."""
        from app.services import reading_imports
        by_title = self._book(db, isbn=self.BAD, publisher="Title")
        by_barcode = self._book(db, "Other Name", upc=stored_upc, publisher="Barcode")
        db.commit()
        real = reading_imports.NORMALIZERS[reading_imports.GENERIC]
        monkeypatch.setitem(reading_imports.NORMALIZERS, reading_imports.GENERIC,
                            lambda row: {**real(row), "upc": "5012345678900"})
        result = _import(admin_client, _csv(
            {"title": "Dune", "authors": "F. Herbert", "isbn": self.BAD,
             "publisher": "New"}), mode="update")
        assert (result["imported"], result["errors"]) == (1, [])
        assert result["isbn_dropped_count"] == 1
        assert _count(db) == count
        assert self._publishers(db, [by_title, by_barcode]) == [
            "Title", "New" if stored_upc else "Barcode"]

    def test_a_failed_row_is_an_error_and_not_listed(self, admin_client, db):
        result = _import(admin_client, _csv(
            {"title": "Fails", "isbn": self.BAD, "location": "Missing / Shelf"}))
        assert result["errors"] == ['Row 2: location "Missing / Shelf" not found']
        assert (result["isbn_dropped"], result["isbn_dropped_count"]) == ([], 0)
        assert _count(db) == 0


def _dune(isbn, publisher, title="Dune", **cells):
    return {"title": title, "authors": "F. Herbert", "isbn": isbn,
            "media_type": "book", "publisher": publisher, **cells}


class TestSameTitleRowsInOneFile:
    """Two rows with one title, author and type and different ISBN cells are two
    books. A row never lands on the item an earlier row of its file took."""

    BAD = TestRefusedIsbn.BAD
    OTHER_BAD = TestRefusedIsbn.OTHER_BAD

    @staticmethod
    def _rows(db):
        return [(r["title"], r["publisher"], r["deleted_at"] is not None) for r in db.execute(
            "SELECT title, publisher, deleted_at FROM items ORDER BY id")]

    @pytest.mark.parametrize("mode", ["skip", "update"])
    @pytest.mark.parametrize("isbns", [
        (BAD, ""), ("", BAD), (BAD, OTHER_BAD), (OTHER_BAD, BAD), (BAD, "", OTHER_BAD)])
    def test_each_row_keeps_its_own_item(self, admin_client, db, isbns, mode):
        names = [f"Pub {i}" for i in range(len(isbns))]
        # The page count stays, so an edited row still agrees with its own item.
        content = _csv(*(_dune(i, n, page_count=100 + k)
                         for k, (i, n) in enumerate(zip(isbns, names))))
        expected = [("Dune", n, False) for n in names]

        first = _import(admin_client, content, mode=mode)
        assert (first["imported"], first["skipped"], first["errors"]) == (len(isbns), 0, [])
        assert first["isbn_dropped_count"] == sum(map(bool, isbns))
        assert self._rows(db) == expected

        # Edited, so an Update that lands on the other item is seen.
        edited = _csv(*(_dune(i, n + " Press", page_count=100 + k)
                        for k, (i, n) in enumerate(zip(isbns, names))))
        again = _import(admin_client, edited, mode=mode)
        assert again["imported" if mode == "update" else "skipped"] == len(isbns)
        if mode == "update":
            expected = [("Dune", n + " Press", False) for n in names]
        assert self._rows(db) == expected

    @pytest.mark.parametrize("mode", ["skip", "update"])
    @pytest.mark.parametrize("isbn", [BAD, ""])
    @pytest.mark.parametrize("field", ["title", "authors"])
    def test_only_ascii_letters_fold(self, admin_client, db, field, isbn, mode):
        content = _csv(_dune(isbn, "Upper", **{field: "\u00c9t\u00e9"}),
                       _dune(isbn, "Lower", **{field: "\u00e9t\u00e9"}))
        for _ in range(2):
            assert _import(admin_client, content, mode=mode)["errors"] == []
            assert [r[1] for r in self._rows(db)] == ["Upper", "Lower"]

    @pytest.mark.parametrize("mode", ["skip", "update"])
    @pytest.mark.parametrize("live_isbn, deleted_isbn", [("", ""), (BAD, ""), ("", BAD)])
    def test_a_deleted_row_is_skipped_on_the_item_its_twin_took(
            self, admin_client, db, live_isbn, deleted_isbn, mode):
        # With no `source` column the file is not Shelf's own, where the twin
        # would go to Trash.
        content = _csv(_dune(deleted_isbn, "Old", deleted="1"), _dune(live_isbn, "Live"))
        header, rows = content.split("\n", 1)
        content = header.replace("source", "notes") + "\n" + rows
        for _ in range(2):
            result = _import(admin_client, content, mode=mode)
            assert (result["trashed"], result["errors"]) == (0, [])
            assert self._rows(db) == [("Dune", "Live", False)]

    def test_a_failed_row_takes_no_item(self, admin_client, db, monkeypatch):
        """The first row matches the held item and then fails, so the item is
        still free for the second row."""
        from app.services import tags
        real = tags.attach_tags

        def failing(conn, item_id, names):
            if names == ["boom"]:
                raise ValueError("no tags today")
            return real(conn, item_id, names)

        monkeypatch.setattr(tags, "attach_tags", failing)
        _insert_item(db, title="Dune", authors="F. Herbert", isbn=None,
                     media_type="book")
        db.commit()
        result = _import(admin_client, _csv(
            _dune(self.BAD, "First", tags="boom"), _dune("", "Second")), mode="update")
        assert result["errors"] == ["Row 2: no tags today"]
        assert self._rows(db) == [("Dune", "Second", False)]

    def test_a_taken_item_still_counts_as_a_twin(self, admin_client, db):
        """The second row has one free item left, and is still not trusted with
        a disc format."""
        content = _csv(_dune(self.BAD, "A", media_type="dvd"), _dune("", "B", media_type="dvd"))
        _import(admin_client, content)
        _import(admin_client, _csv(
            _dune(self.BAD, "A", media_type="dvd", disc_format="dvd"),
            _dune("", "B", media_type="dvd", disc_format="uhd")), mode="update")
        assert [r[0] for r in db.execute("SELECT disc_format FROM items ORDER BY id")] == [None, None]

    @pytest.mark.parametrize("mode", ["skip", "update"])
    @pytest.mark.parametrize("isbns", [(BAD, ""), ("", BAD)])
    def test_an_old_export_adds_no_second_copy_of_a_deleted_book(
            self, admin_client, db, isbns, mode):
        """Both books were live when the file was written. The one that holds the
        refused text is in Trash now."""
        from app.services import item_write
        _insert_item(db, title="Dune", authors="F. Herbert", isbn=None,
                     media_type="book", publisher="Kept")
        gone = _insert_item(db, title="Dune", authors="F. Herbert", isbn=self.BAD,
                            media_type="book", publisher="Gone")
        item_write.trash_item(db, gone)
        db.commit()
        result = _import(admin_client, _csv(
            *(_dune(i, "Gone" if i else "Kept") for i in isbns)), mode=mode)
        assert result["errors"] == []
        assert [r[:2] for r in self._rows(db)] == [("Dune", "Kept"), ("Dune", "Gone")]


@pytest.mark.parametrize("mode", ["skip", "update"])
def test_a_repeated_barcode_still_makes_an_item_when_its_first_row_fails(
        admin_client, db, monkeypatch, mode):
    """Libib is the one format that carries a barcode (G282). Rows one and two
    share a new one. The first fails, so the second makes the item, and the
    third, with the title alone, cannot be told from it."""
    from app.services import item_write
    held = _insert_item(db, title="Album", authors="Band", isbn=None, media_type="cd",
                        publisher="Kept", publish_year=1999)
    db.commit()
    real, reached = item_write.insert_item, []

    def failing(conn, *args, **fields):
        if fields.get("upc"):
            reached.append(fields["publisher"])
            if len(reached) == 1:
                raise ValueError("no room")
        return real(conn, *args, **fields)

    monkeypatch.setattr(item_write, "insert_item", failing)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["item_type", "title", "creators", "ean_isbn13", "upc_isbn10",
                     "publisher", "publish_date", "status"])
    for code, publisher, year in (("0098707418228", "One", 2001), ("0098707418228", "Two", 2002),
                                  ("", "Three", 2003)):
        writer.writerow(["music", "Album", "Band", code, "", publisher, year, ""])

    result = _import(admin_client, out.getvalue(), mode=mode)

    assert reached == ["One", "Two"]
    assert result["errors"] == ["Row 2: no room"]
    assert result["set_aside"] == [{"row": 4, "title": "Album", "reason": "unsure"}]
    assert [tuple(r) for r in db.execute("SELECT id, publisher, publish_year FROM items ORDER BY id")] == [
        (held, "Kept", 1999), (held + 1, "Two", 2002)]


@pytest.mark.parametrize("mode", ["skip", "update"])
def test_a_repeated_asin_is_one_item_when_a_middle_row_fails(admin_client, db, monkeypatch, mode):
    """The first row made the item, so the third finds it, and a last row with
    the title alone is the title's other book. Skip mode was always right."""
    from app.services import csv_import
    real, reached = csv_import.match_audiobook, []

    def failing(conn, asin):
        reached.append(asin)
        if len(reached) == 2:
            raise ValueError("no answer")
        return real(conn, asin)

    monkeypatch.setattr(csv_import, "match_audiobook", failing)
    result = _import(admin_client, _cli_tsv({}, {}, {}, {"asin": ""}), mode=mode)

    assert result["format"] == "audible_cli"
    assert reached == [ASIN_A] * 3
    assert result["errors"] == ["Row 3: no answer"]
    assert [(r["row"], r["reason"]) for r in result["set_aside"]] == [(4, "repeat")]
    assert [r[0] for r in db.execute("SELECT asin FROM items ORDER BY id")] == [ASIN_A, None]
