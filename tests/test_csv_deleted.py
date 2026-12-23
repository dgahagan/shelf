"""CSV import reads the `deleted` column (T6 of plan-soft-delete-export).

The export side (T3) writes `deleted` as the second-from-last column, between
`wishlisted` and `tags` — a Shelf export is 22 columns wide (17 before #145
added `language` and `series_position`, 19 before `disc_format`, 20 before the
two digitization columns).
This file covers the read side: the "One rule for both importers" table from
the design plan, applied by `normalize_generic`'s new `deleted` key
(`app/services/reading_imports.py`) and `import_row`'s `incoming_deleted`
branch (`app/services/csv_import.py`). Rows marked deleted are processed after
all the others (`rows_deleted_last`).

| incoming row | local twin | result                                    |
|---|---|---|
| live         | none       | created live                              |
| deleted      | none       | created as deleted (`trashed`, not import)|
| live         | trashed    | restored (unchanged behavior)             |
| deleted      | trashed    | left alone (`skipped`)                    |
| live         | live       | skipped, or updated in Update mode        |
| deleted      | live       | left alone (`skipped`), never trashed     |
"""

import csv
import io

import pytest

from app.services import isbn as isbn_svc
from app.services import item_write
from tests.conftest import _insert_item, _insert_location
from tests.test_reading_imports import GOODREADS_HEADER, _gr_row

ISBN_A, _ = isbn_svc.canonical_isbn_pair("9780441013593")
ISBN_B, _ = isbn_svc.canonical_isbn_pair("9780553283686")
ISBN_C, _ = isbn_svc.canonical_isbn_pair("9780316769488")
ISBN_D, _ = isbn_svc.canonical_isbn_pair("9780060850524")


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


@pytest.mark.parametrize("mode", ["skip", "update"])
class TestRuleTable:
    def test_incoming_deleted_with_trashed_hit_is_left_alone(self, admin_client, db, mode):
        item_id = _insert_item(db, title="Gone Twice", isbn=ISBN_A, media_type="book",
                               publisher="Original Pub")
        item_write.trash_item(db, item_id)
        db.execute("COMMIT")

        csv = (
            "title,authors,isbn,media_type,publisher,deleted\n"
            f"Gone Twice,,{ISBN_A},book,New Pub,1\n"
        )
        result = _import(admin_client, csv, mode=mode)

        assert result["skipped"] == 1
        assert result["restored"] == 0
        assert result["trashed"] == 0
        assert result["imported"] == 0
        row = db.execute(
            "SELECT deleted_at, publisher FROM items WHERE id = ?", (item_id,)
        ).fetchone()
        assert row["deleted_at"] is not None
        assert row["publisher"] == "Original Pub"

    def test_incoming_deleted_with_live_hit_never_trashes_it(self, admin_client, db, mode):
        item_id = _insert_item(db, title="Still Here", isbn=ISBN_A, media_type="book")
        db.execute("COMMIT")

        csv = (
            "title,authors,isbn,media_type,deleted\n"
            f"Still Here,,{ISBN_A},book,1\n"
        )
        result = _import(admin_client, csv, mode=mode)

        assert result["trashed"] == 0
        row = db.execute("SELECT deleted_at FROM items WHERE id = ?", (item_id,)).fetchone()
        assert row["deleted_at"] is None
        # A deleted row does not edit a live item either.
        assert (result["skipped"], result["imported"]) == (1, 0)

    def test_live_incoming_with_trashed_hit_still_restores(self, admin_client, db, mode):
        item_id = _insert_item(db, title="Come Back", isbn=ISBN_A, media_type="book")
        item_write.trash_item(db, item_id)
        db.execute("COMMIT")

        csv = (
            "title,authors,isbn,media_type,deleted\n"
            f"Come Back,,{ISBN_A},book,0\n"
        )
        result = _import(admin_client, csv, mode=mode)

        assert result["restored"] == 1
        assert result["trashed"] == 0
        row = db.execute("SELECT deleted_at FROM items WHERE id = ?", (item_id,)).fetchone()
        assert row["deleted_at"] is None

    def test_no_hit_and_deleted_lands_in_trash(self, admin_client, db, mode):
        csv = (
            "title,authors,isbn,media_type,tags,deleted\n"
            f"Born In Trash,New Author,{ISBN_A},book,Signed,1\n"
        )
        result = _import(admin_client, csv, mode=mode)

        assert result["trashed"] == 1
        assert result["imported"] == 0
        assert result["skipped"] == 0
        assert result["restored"] == 0
        row = db.execute(
            "SELECT id, deleted_at FROM items WHERE isbn = ?", (ISBN_A,)
        ).fetchone()
        assert row["deleted_at"] is not None
        tag_row = db.execute(
            "SELECT t.name FROM tags t JOIN item_tags it ON it.tag_id = t.id "
            "WHERE it.item_id = ?",
            (row["id"],),
        ).fetchone()
        assert tag_row["name"] == "Signed"


@pytest.mark.parametrize("mode", ["skip", "update"])
class TestMissingNestedLocation:
    """A deleted row that matches an item never uses its shelf, so a shelf that
    does not exist is no error. One that matches nothing would be created there."""

    CSV = (
        "title,isbn,location,deleted\n"
        f"Thrown Away,{ISBN_A},Missing Room / Shelf,1\n"
    )

    @pytest.mark.parametrize("trashed", [False, True], ids=["live", "trashed"])
    def test_a_match_is_skipped(self, admin_client, db, mode, trashed):
        item_id = _insert_item(db, title="Thrown Away", isbn=ISBN_A)
        if trashed:
            item_write.trash_item(db, item_id)
        db.execute("COMMIT")

        result = _import(admin_client, self.CSV, mode=mode)

        assert (result["skipped"], result["errors"]) == (1, [])
        rows = db.execute("SELECT id, deleted_at FROM items").fetchall()
        assert [(r["id"], r["deleted_at"] is not None) for r in rows] == [(item_id, trashed)]
        assert db.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 0

    def test_a_repeat_in_the_file_is_skipped(self, admin_client, db, mode):
        result = _import(admin_client, (
            f"title,isbn,location\nTwice,{ISBN_A},\nTwice,{ISBN_A},Missing Room / Shelf\n"
        ), mode=mode)

        assert (result["imported"], result["skipped"], result["errors"]) == (1, 1, [])
        assert db.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 0

    def test_no_match_is_still_an_error(self, admin_client, db, mode):
        result = _import(admin_client, self.CSV, mode=mode)

        assert result["errors"] == ['Row 2: location "Missing Room / Shelf" not found']
        assert result["trashed"] == 0
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 0


class TestNoHitDeletedQueuesNoCover:
    def test_covers_queued_excludes_a_row_created_straight_into_trash(
        self, admin_client, db, monkeypatch
    ):
        from unittest.mock import AsyncMock, patch

        monkeypatch.delenv("SHELF_DISABLE_COVER_ENRICH", raising=False)
        csv = f"title,authors,isbn,media_type,deleted\nBorn In Trash,,{ISBN_A},book,1\n"

        with patch("app.routers.items_common._enrich_import_covers", new=AsyncMock()):
            resp = admin_client.post(
                "/api/import/csv",
                files={"file": ("export.csv", io.BytesIO(csv.encode()), "text/csv")},
                data={"mode": "skip", "enrich_covers": "1"},
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["trashed"] == 1
        assert data["covers_queued"] == 0


class TestOldFileImportsLive:
    def test_sixteen_column_header_with_no_deleted_column_imports_live(self, admin_client, db):
        """The Shelf 0.48 export header — 16 columns, no `deleted` — predates
        this column entirely. G101's old-file rule: absent means live."""
        header = (
            "title,authors,isbn,media_type,platform,publisher,publish_year,"
            "page_count,series_name,location,source,estimated_value,"
            "manual_value,owned,wishlisted,tags"
        )
        assert len(header.split(",")) == 16
        csv = header + f"\nOld Format Book,A. Author,{ISBN_A},book,,,,,,,,,,1,0,\n"

        result = _import(admin_client, csv)

        assert (result["imported"], result["trashed"], result["errors"]) == (1, 0, [])
        row = db.execute("SELECT deleted_at FROM items WHERE isbn = ?", (ISBN_A,)).fetchone()
        assert row["deleted_at"] is None


class TestRoundTrip:
    def test_twenty_two_column_export_preserves_deleted_state(self, admin_client, db):
        _insert_item(db, title="Round Trip Live", isbn=ISBN_A, media_type="book")
        trashed_id = _insert_item(db, title="Round Trip Trashed", isbn=ISBN_B,
                                  media_type="book")
        db.execute("COMMIT")
        item_write.trash_item(db, trashed_id)
        db.execute("COMMIT")

        exported = _export(admin_client)
        header = exported.splitlines()[0].split(",")
        assert len(header) == 22

        db.execute("DELETE FROM list_items")
        db.execute("DELETE FROM items")
        db.execute("COMMIT")

        result = _import(admin_client, exported)

        assert result["errors"] == []
        assert result["imported"] == 1
        assert result["trashed"] == 1

        live_row = db.execute(
            "SELECT deleted_at FROM items WHERE title = 'Round Trip Live'"
        ).fetchone()
        trashed_row = db.execute(
            "SELECT deleted_at FROM items WHERE title = 'Round Trip Trashed'"
        ).fetchone()
        assert live_row["deleted_at"] is None
        assert trashed_row["deleted_at"] is not None


class TestTheCountsPartitionTheRows:
    """Mirrors `tests/test_trash_importers.py::TestTheCountsPartitionTheRows`,
    extended with a `deleted`-incoming row so all four counts appear."""

    def _four_rows(self, db):
        restored = _insert_item(db, title="Was Trashed", isbn=ISBN_A, media_type="book")
        item_write.trash_item(db, restored)
        _insert_item(db, title="Already Live", isbn=None, media_type="book",
                     authors="Someone")
        db.execute("COMMIT")
        return (
            "title,authors,isbn,media_type,deleted\n"
            f"Was Trashed,,{ISBN_A},book,0\n"
            "Already Live,Someone,,book,0\n"
            "Brand New,Nobody,,book,0\n"
            f"Gone Forever,Nobody Else,{ISBN_B},book,1\n"
        )

    def test_skip_mode_counts_sum_to_the_rows(self, admin_client, db):
        result = _import(admin_client, self._four_rows(db), mode="skip")
        assert (result["restored"], result["skipped"], result["imported"],
                result["trashed"]) == (1, 1, 1, 1)
        assert (result["restored"] + result["skipped"] + result["imported"]
                + result["trashed"]) == 4

    def test_update_mode_counts_sum_to_the_rows(self, admin_client, db):
        result = _import(admin_client, self._four_rows(db), mode="update")
        # The live hit and the brand-new row are both `imported` in update
        # mode — the existing meaning of the word there.
        assert (result["restored"], result["skipped"], result["imported"],
                result["trashed"]) == (1, 0, 2, 1)
        assert (result["restored"] + result["skipped"] + result["imported"]
                + result["trashed"]) == 4


class TestGoodreadsUnaffected:
    def test_a_goodreads_file_has_no_deleted_concept_and_imports_normally(
        self, admin_client, db
    ):
        csv_content = GOODREADS_HEADER + "\n" + _gr_row(
            title="Dune", isbn13="9780441013593", shelf="read", owned_copies="1"
        )
        result = _import(admin_client, csv_content)

        assert result["errors"] == []
        assert result["trashed"] == 0
        assert result["imported"] == 1
        row = db.execute("SELECT deleted_at FROM items WHERE isbn = ?", (ISBN_A,)).fetchone()
        assert row["deleted_at"] is None


class TestLiveRowsFirst:
    """Rows marked deleted are read after all the others."""

    def test_a_deleted_row_does_not_move_a_live_item(self, admin_client, db):
        _insert_location(db, "Shelf A")
        shelf_b = _insert_location(db, "Shelf B")
        live = _insert_item(db, title="Dune", media_type="dvd", location_id=shelf_b)
        db.execute("COMMIT")

        result = _import(admin_client, (
            "title,media_type,location,deleted\n"
            "Dune,dvd,Shelf A,1\n"
            "Dune,dvd,Shelf B,0\n"
        ), mode="update")

        assert (result["imported"], result["skipped"], result["errors"]) == (1, 1, [])
        row = db.execute("SELECT location_id FROM items WHERE id = ?", (live,)).fetchone()
        assert row["location_id"] == shelf_b

    def test_a_deleted_row_writes_nothing_on_a_live_hit(self, admin_client, db):
        item_id = _insert_item(db, title="Still Here", isbn=ISBN_A, publisher="Kept Pub")
        db.execute("COMMIT")

        result = _import(admin_client, (
            "title,isbn,publisher,tags,location,deleted\n"
            f"Still Here,{ISBN_A},Old Pub,Old Tag,Old Shelf,1\n"
        ), mode="update")

        assert (result["skipped"], result["locations_created"]) == (1, [])
        row = db.execute("SELECT publisher FROM items WHERE id = ?", (item_id,)).fetchone()
        assert row["publisher"] == "Kept Pub"
        assert db.execute("SELECT COUNT(*) FROM item_tags").fetchone()[0] == 0

    @pytest.mark.parametrize("header,value", [
        (" Deleted ", " YES "),
        # A cell the export's formula escape would have prefixed.
        ("DELETED", "'\t1"),
    ])
    def test_an_oddly_written_flag_is_held_back_too(self, admin_client, db, header, value):
        result = _import(admin_client, (
            f"title,publisher,{header}\n"
            f"Dune,Old Pub,{value}\n"
            "Dune,Live Pub,0\n"
        ))

        assert (result["imported"], result["skipped"], result["trashed"]) == (1, 1, 0)
        rows = db.execute("SELECT publisher, deleted_at FROM items").fetchall()
        assert [(r["publisher"], r["deleted_at"]) for r in rows] == [("Live Pub", None)]

    def test_an_error_keeps_its_own_row_number(self, admin_client):
        result = _import(admin_client, (
            "title,deleted\n"
            "Thrown Away,1\n"
            ",0\n"
            ",1\n"
        ))

        # The live row is read first; each still says where it is in the file.
        assert result["errors"] == ["Row 3: missing title", "Row 4: missing title"]
        assert result["trashed"] == 1

    def test_a_goodreads_file_keeps_its_order(self, admin_client, db):
        rows = [
            _gr_row(title=title, isbn13=isbn, owned_copies="1") + f",{flag}"
            for title, isbn, flag in (("First", ISBN_A, "1"), ("Second", ISBN_B, "0"))
        ]
        result = _import(admin_client, "\n".join([GOODREADS_HEADER + ",deleted", *rows]))

        assert (result["imported"], result["errors"]) == (2, [])
        titles = db.execute("SELECT title FROM items ORDER BY id").fetchall()
        assert [r["title"] for r in titles] == ["First", "Second"]

    def test_a_file_that_breaks_after_a_held_back_row_imports_nothing(
        self, admin_client, db
    ):
        result = _import(admin_client, (
            "title,deleted\n"
            "Read Before,0\n"
            "Held Back,1\n"
            '"never closed,0\n' + "x" * (csv.field_size_limit() + 1)
        ))

        assert "could not be read as CSV" in result["error"]
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
