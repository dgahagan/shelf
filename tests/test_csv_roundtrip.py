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

from tests.conftest import _insert_item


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
        assert len(header) == 22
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

    def test_bad_checksum_isbn_reports_invalid_isbn_and_next_row_still_imports(self, admin_client, db):
        before = _count(db)
        csv = (
            "title,authors,isbn,media_type\n"
            "Bad Checksum Book,,9999999999999,book\n"
            "Good Row,,,book\n"
        )
        result = _import(admin_client, csv, mode="skip")

        assert _count(db) == before + 1
        assert result["imported"] == 1
        assert len(result["errors"]) == 1
        assert "Invalid ISBN" in result["errors"][0]
        row = db.execute(
            "SELECT id FROM items WHERE title = 'Good Row'"
        ).fetchone()
        assert row is not None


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

    def test_invalid_isbn_with_a_new_location(self, admin_client, db):
        self._assert_nothing_written(admin_client, db,
                                     {"isbn": "9780000000000", "location": "Brand New"},
                                     "Invalid ISBN")

    def test_unknown_platform_with_a_new_location(self, admin_client, db):
        self._assert_nothing_written(
            admin_client, db,
            {"media_type": "video_game", "platform": "no-such-console", "location": "Brand New"},
            "Unknown game platform")


class TestDateValuedYear:
    """A stored `publish_year` can be a full date; Shelf's own CSV carries it
    out and must bring it back without losing it (G101, design 5)."""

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

    def test_export_reimports_in_update_mode_with_both_dates_unchanged(self, admin_client, db):
        self._seed(db, self.DATE)
        self._seed(db, self.STAMP, title="Stamped", isbn="9780553283686")
        exported = _export(admin_client)
        result = _import(admin_client, exported, mode="update")
        assert result["errors"] == []
        assert {d["column"] for d in result["dropped"]} == {"source"}
        assert self._year(db) == self.DATE
        assert self._year(db, "Stamped") == self.STAMP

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
    def test_the_same_year_leaves_the_stored_date(self, admin_client, db, header):
        self._seed(db, self.DATE)
        assert self._update(admin_client, "2013", header)["errors"] == []
        assert self._year(db) == self.DATE
        self._update(admin_client, self.STAMP, header)
        assert self._year(db) == self.DATE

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

    def test_a_restored_row_keeps_its_date(self, admin_client, db):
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
        assert row["publish_year"] == self.DATE

    @pytest.mark.parametrize("cell", ["2013-02-31", "2013-07", "c. 2023",
                                      "2013-07-08 approx", "0000-01-01"])
    @pytest.mark.parametrize("header", ["publish_year", "year"])
    def test_a_cell_that_is_not_a_full_date_is_reported_and_keeps_the_value(
            self, admin_client, db, cell, header):
        self._seed(db, self.DATE)
        result = self._update(admin_client, cell, header)
        assert result["dropped"] == [{"column": header, "reason": "invalid_number"}]
        assert self._year(db) == self.DATE

    @pytest.mark.parametrize("trash_first", [False, True])
    @pytest.mark.parametrize("titles", [("same", "Same"), ("Same", "Same")])
    def test_twins_with_no_isbn_keep_their_own_dates(self, admin_client, db, titles, trash_first):
        """Two audiobooks with one title and author share one match, so a row
        of the export can land on the other's item."""
        from app.services import item_write
        dates = ("2001-03-04", "2019-05-01")
        ids = [_insert_item(db, title=title, isbn=None, authors="A",
                            media_type="audiobook", publish_year=date)
               for title, date in zip(titles, dates)]
        if trash_first:
            item_write.trash_item(db, ids[0])
        db.execute("COMMIT")
        result = _import(admin_client, _export(admin_client), mode="update")
        assert result["errors"] == []
        assert [db.execute("SELECT publish_year FROM items WHERE id = ?", (i,)
                           ).fetchone()[0] for i in ids] == list(dates)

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
