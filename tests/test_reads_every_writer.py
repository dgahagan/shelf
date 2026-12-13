"""Every way of marking an item read yields exactly one read (reading life 3a, T3).

The hook in `item_write._write_personal` is the only thing that records a
read, so this file is the census of what reaches it: the toggle, Quick Rate,
the edit form, bulk update, each CSV importer that emits `reading_status`
(both the existing-row and the new-row arm), both Hardcover paths, and the
pending default status on add and restore. Each case starts from an item with
no reads, marks it `read` by that path, and asserts exactly one `finished`
read for the acting user, with the dates the path carried (undated where it
carried none). A second run of the same path adds no read.

The native Shelf CSV is the control: it carries no reading status, so it
records no read.

Reads are queried on the physical `user_reads`, never through a scoped view,
and the expected rows are spelled out as literals.
"""

import asyncio
import csv
import io
from datetime import date
from unittest.mock import AsyncMock

import pytest

from app import household
from app.database import get_db
from app.routers import hardcover as hc_router
from app.services import hardcover as hc
from app.services.item_write import default_reading_status, insert_item, trash_item
from tests.conftest import _create_user, _insert_item, hardcover_bound
from tests.test_audible_imports import AUDIBLE_CLI_COLUMNS, LIBATION_HEADER
from tests.test_items import _rendered_form

FINISHED_UNDATED = [(None, None, "finished")]


def _reads(user_id, item_id):
    """(started_at, ended_at, outcome) of every read of the item, oldest first."""
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT started_at, ended_at, outcome FROM user_reads "
            "WHERE user_id = ? AND item_id = ? ORDER BY id", (user_id, item_id))]


def _one_read_on(rows, first_day, last_day):
    """`rows` is one finished read that began and ended on a day in [first_day, last_day].

    The day is read at call time, before and after the requests, so a run that
    crosses midnight accepts either date.
    """
    assert len(rows) == 1, rows
    started, ended, outcome = rows[0]
    assert outcome == "finished", rows
    assert started == ended, rows
    assert started in {first_day, last_day}, rows


def _all_reads():
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT user_id, item_id, started_at, ended_at, outcome FROM user_reads ORDER BY id")]


def _item_id(title):
    with household.household_scope(None), get_db() as db:
        return db.execute("SELECT id FROM items WHERE title = ?", (title,)).fetchone()["id"]


@pytest.fixture
def other_user(admin_user):
    """A second reader, who must never gain a read from the admin's writes."""
    return _create_user("bystander", "password123", "Bystander", "editor")["id"]


# --- the web routes ----------------------------------------------------------

class TestRoutes:
    def test_the_toggle(self, admin_client, admin_user, other_user, db):
        item = _insert_item(db, title="Toggled", isbn=None)
        db.commit()
        first_day = date.today().isoformat()
        passes = []
        for _ in range(2):
            resp = admin_client.post(f"/api/items/{item}/reading-status", data={"status": "read"})
            assert resp.status_code == 200
            passes.append(_reads(admin_user["id"], item))
        last_day = date.today().isoformat()
        _one_read_on(passes[0], first_day, last_day)
        assert passes[1] == passes[0]
        assert _reads(other_user, item) == []

    def test_quick_rate(self, admin_client, admin_user, db):
        item = _insert_item(db, title="Rated", isbn="9780000000705")
        db.commit()
        first_day = date.today().isoformat()
        passes = []
        for _ in range(2):
            resp = admin_client.post("/api/scan", data={"isbn": "9780000000705", "mode": "quick_rate"})
            assert b"Marked as read" in resp.content
            passes.append(_reads(admin_user["id"], item))
        last_day = date.today().isoformat()
        # Marking read with no open read is a one-day read (R5).
        _one_read_on(passes[0], first_day, last_day)
        assert passes[1] == passes[0]

    def test_the_edit_form(self, admin_client, admin_user, db):
        item = _insert_item(db, title="Edited", isbn=None)
        db.commit()
        for _ in range(2):
            fields, _html = _rendered_form(admin_client, item)
            fields.update(reading_status="read", date_started="2024-01-02",
                          date_finished="2024-02-03")
            resp = admin_client.post(f"/api/items/{item}", data=fields, follow_redirects=False)
            assert resp.status_code == 303
            assert _reads(admin_user["id"], item) == [("2024-01-02", "2024-02-03", "finished")]

    def test_bulk_update(self, admin_client, admin_user, other_user, db):
        a = _insert_item(db, title="Bulk A", isbn=None)
        b = _insert_item(db, title="Bulk B", isbn=None)
        db.commit()
        for _ in range(2):
            resp = admin_client.post("/api/items/bulk-update", json={
                "item_ids": [a, b], "updates": {"reading_status": "read"}})
            assert resp.json()["ok"] is True
            assert _reads(admin_user["id"], a) == FINISHED_UNDATED
            assert _reads(admin_user["id"], b) == FINISHED_UNDATED
        assert _reads(other_user, a) == []


# --- the CSV importers --------------------------------------------------------

def _csv(header, *rows, delimiter=","):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=header, delimiter=delimiter)
    writer.writeheader()
    for over in rows:
        row = dict.fromkeys(header, "")
        row.update(over)
        writer.writerow(row)
    return out.getvalue()


def _import(client, content, mode="skip"):
    resp = client.post(
        "/api/import/csv",
        files={"file": ("export.csv", io.BytesIO(content.encode()), "text/csv")},
        data={"mode": mode},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert not body.get("error"), body
    return body


ASIN = "B0ABCDEFGH"
ISBN = "9780441013593"

_GR = ["Title", "Author", "ISBN13", "Exclusive Shelf", "Date Read"]
_SG = ["Title", "Authors", "ISBN/UID", "Format", "Read Status", "Last Date Read"]
_LT = ["Book Id", "Title", "Primary Author", "ISBN", "Collections", "Date Read"]
_LIBIB = ["item_type", "title", "creators", "ean_isbn13", "status", "completed"]

# name -> (file content, expected read, the seed for the existing-row arm)
_BOOK = {"title": "Dune", "isbn": ISBN, "media_type": "book"}
_AUDIOBOOK = {"title": "Dune", "authors": "Frank Herbert", "isbn": None,
              "media_type": "audiobook", "asin": ASIN}
IMPORTERS = {
    "goodreads": (
        _csv(_GR, {"Title": "Dune", "Author": "Frank Herbert", "ISBN13": f'="{ISBN}"',
                   "Exclusive Shelf": "read", "Date Read": "2023/08/15"}),
        [(None, "2023-08-15", "finished")], _BOOK),
    "storygraph": (
        _csv(_SG, {"Title": "Dune", "Authors": "Frank Herbert", "ISBN/UID": ISBN,
                   "Format": "paperback", "Read Status": "read", "Last Date Read": "2023/08/15"}),
        [(None, "2023-08-15", "finished")], _BOOK),
    "librarything": (
        _csv(_LT, {"Book Id": "1", "Title": "Dune", "Primary Author": "Herbert, Frank",
                   "ISBN": f"[{ISBN}]", "Date Read": "2023-08-15"}),
        [(None, "2023-08-15", "finished")], _BOOK),
    "libib": (
        _csv(_LIBIB, {"item_type": "book", "title": "Dune", "creators": "Frank Herbert",
                      "ean_isbn13": ISBN, "status": "Completed", "completed": "2023-08-15"}),
        [(None, "2023-08-15", "finished")], _BOOK),
    "audible_cli": (
        _csv(AUDIBLE_CLI_COLUMNS, {"asin": ASIN, "title": "Dune", "authors": "Frank Herbert",
                                   "runtime_length_min": "1262", "is_finished": "True",
                                   "percent_complete": "100"}, delimiter="\t"),
        FINISHED_UNDATED, _AUDIOBOOK),
    "libation": (
        _csv(LIBATION_HEADER, {"Audible Product Id": ASIN, "Title": "Dune",
                               "Authors": "Frank Herbert", "Length In Minutes": "1262",
                               "Content Type": "Product", "Is Audible Plus?": "False",
                               "Absent from last scan?": "False", "Is Finished?": "True"}),
        FINISHED_UNDATED, _AUDIOBOOK),
}


class TestCsvImporters:
    @pytest.mark.parametrize("name", IMPORTERS)
    def test_a_new_row(self, admin_client, admin_user, name):
        content, expected, _seed = IMPORTERS[name]
        for mode in ("skip", "update"):  # the second run adds no read
            _import(admin_client, content, mode=mode)
            assert _reads(admin_user["id"], _item_id("Dune")) == expected

    @pytest.mark.parametrize("name", IMPORTERS)
    def test_an_existing_row(self, admin_client, admin_user, db, name):
        content, expected, seed = IMPORTERS[name]
        item = _insert_item(db, **seed)
        db.commit()
        for _ in range(2):
            body = _import(admin_client, content, mode="update")
            assert body["imported"] == 1, body  # the row matched; nothing was created
            assert _reads(admin_user["id"], item) == expected
        with get_db() as check:
            assert check.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1

    def test_a_bad_row_beside_a_good_one_yields_one_read(self, admin_client, admin_user):
        """G85: the importer carries on past a row it refuses."""
        content = _csv(
            LIBATION_HEADER,
            {"Audible Product Id": "B0ZZZZZZZZ", "Title": "Episode", "Authors": "Someone",
             "Content Type": "Episode", "Is Finished?": "True"},
            {"Audible Product Id": ASIN, "Title": "Dune", "Authors": "Frank Herbert",
             "Length In Minutes": "1262", "Content Type": "Product", "Is Finished?": "True"},
        )
        body = _import(admin_client, content)
        assert body["imported"] == 1 and len(body["errors"]) == 1, body
        assert [r[1:] for r in _all_reads()] == [(_item_id("Dune"), None, None, "finished")]

    def test_native_shelf_csv_is_the_control(self, admin_client, admin_user, db):
        """Metadata only: no `reading_status` column, so no read, in either arm."""
        _insert_item(db, title="Known", isbn="9780000000026")
        db.commit()
        content = _csv(["title", "authors", "isbn"],
                       {"title": "Known", "authors": "A. Writer", "isbn": "9780000000026"},
                       {"title": "Fresh", "authors": "B. Writer", "isbn": "9780000000033"})
        for mode in ("skip", "update"):
            _import(admin_client, content, mode=mode)
        assert _all_reads() == []
        assert _item_id("Fresh")


# --- Hardcover ----------------------------------------------------------------

def _pull(monkeypatch, status, user_id):
    async def fake_books(token, uid, status_ids=None, client=None):
        return [{"hardcover_book_id": 7, "reading_status": status, "rating": None}]

    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=1))
    monkeypatch.setattr(hc, "get_user_books", fake_books)
    with household.household_scope(1), household.user_scope(user_id):
        return asyncio.run(hc.sync_reading_statuses("token"))


def _hc_import(reader, book, overwrite):
    return hc_router._import_single_book_metadata(
        book, overwrite=overwrite, title_index={}, **hardcover_bound(reader["id"]))


class TestHardcover:
    def test_the_sync_status_flip_is_an_undated_read(self, reader, db, monkeypatch):
        item = _insert_item(db, title="Linked", isbn="9780000000118", hardcover_book_id=7,
                            reading_status="reading")
        db.commit()
        for _ in range(2):
            assert _pull(monkeypatch, "read", reader["id"])["total"] == 1
            assert _reads(reader["id"], item) == FINISHED_UNDATED

    def test_a_new_item_import(self, reader, db):
        book = {"title": "From Hardcover", "isbn": "9780000000132", "hardcover_book_id": 4,
                "reading_status": "read"}
        for overwrite in (False, True):  # the second run is the existing-row arm
            _hc_import(reader, book, overwrite)
            assert _reads(reader["id"], _item_id("From Hardcover")) == FINISHED_UNDATED

    def test_a_new_wishlist_item_records_no_read(self, reader, db):
        book = {"title": "Wanted", "isbn": "9780000000149", "hardcover_book_id": 5,
                "reading_status": "want_to_read"}
        assert _hc_import(reader, book, False)[0] == "added"
        assert _reads(reader["id"], _item_id("Wanted")) == []

    def test_fill_only_fills_an_item_with_no_status(self, reader, db):
        item = _insert_item(db, title="Bare", isbn="9780000000156", hardcover_book_id=6)
        db.commit()
        book = {"title": "Bare", "isbn": "9780000000156", "hardcover_book_id": 6,
                "reading_status": "read"}
        for _ in range(2):
            _hc_import(reader, book, False)
            assert _reads(reader["id"], item) == FINISHED_UNDATED

    def test_overwrite_replaces_a_status(self, reader, db):
        item = _insert_item(db, title="Wishful", isbn="9780000000163", hardcover_book_id=8,
                            reading_status="want_to_read")
        db.commit()
        book = {"title": "Wishful", "isbn": "9780000000163", "hardcover_book_id": 8,
                "reading_status": "read"}
        for _ in range(2):
            _hc_import(reader, book, True)
            assert _reads(reader["id"], item) == FINISHED_UNDATED


# --- the pending default status ----------------------------------------------

class TestPendingDefaultStatus:
    def test_an_add(self, reader, db):
        with default_reading_status("read"):
            item = insert_item(db, title="Added", media_type="book")
        db.commit()
        assert _reads(reader["id"], item) == FINISHED_UNDATED

    def test_a_restore(self, reader, db):
        isbn = "9780441013593"
        trashed = _insert_item(db, isbn=isbn, media_type="book")
        trash_item(db, trashed)
        with default_reading_status("read"):
            item = insert_item(db, title="Back", isbn=isbn, media_type="book")
        db.commit()
        assert item == trashed
        assert _reads(reader["id"], item) == FINISHED_UNDATED
