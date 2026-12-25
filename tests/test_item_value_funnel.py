"""Issue #54's `## Verification` in one file: at every user-facing boundary
that writes an item, a well-formed-but-bad-check-digit ISBN
(`9780441172710`) is refused and stores no row, and an ISBN-10
(`054792822X`) stores the canonical pair `("9780547928227", "054792822X")`.

These pins deliberately overlap the per-task pins added earlier in this plan
(`tests/test_scan_modes.py::TestAddModeChecksTheDigit`,
`tests/test_items.py::TestManualAddValueFunnel`/`TestBooksAddValueFunnel`/
`TestEditFormValueFunnel`, `tests/test_reading_imports.py::TestCsvValueFunnel`,
`tests/test_store.py::TestStoreQueue`) — this file exists so a reader sees
#54 closed at every boundary without hunting through five files. Each
assertion is short and reads the stored row (G31); seeded rows are committed
before the request (G48); `_lookup_metadata`/`_save_item` are patched on
`app.routers.items_common`, never on the router that imports them (G37).
"""

import io
from unittest.mock import AsyncMock, patch

import pytest

from app.services import item_write
from tests.conftest import _insert_item
from tests.test_items import _rendered_form

BAD_ISBN = "9780441172710"   # well-formed ISBN-13, bad check digit
ISBN10 = "054792822X"
CANONICAL13 = "9780547928227"


class TestBadIsbnRefusedAtEveryBoundary:
    """9780441172710 must reach no row, on any surface that writes one."""

    def test_scan_add_mode(self, admin_client, db):
        with patch("app.routers.items_common._lookup_metadata", new=AsyncMock()) as lookup:
            resp = admin_client.post("/api/scan", data={
                "isbn": BAD_ISBN, "media_type": "book", "mode": "add",
            })
        assert resp.status_code == 200
        assert "data-scan-error" in resp.text
        lookup.assert_not_awaited()
        assert db.execute(
            "SELECT COUNT(*) c FROM items WHERE isbn = ?", (BAD_ISBN,)
        ).fetchone()["c"] == 0

    def test_manual_add(self, editor_client, db):
        resp = editor_client.post("/api/items/manual", data={
            "title": "Bad Digit Manual", "isbn": BAD_ISBN,
        })
        assert resp.status_code == 200
        assert "data-scan-error" in resp.text
        assert db.execute(
            "SELECT COUNT(*) c FROM items WHERE title = 'Bad Digit Manual'"
        ).fetchone()["c"] == 0

    def test_books_add_never_reaches_the_lookup(self, editor_client, db):
        with patch("app.routers.items_common._lookup_metadata", new=AsyncMock()) as lookup:
            resp = editor_client.post("/api/books/add", data={
                "isbn": BAD_ISBN, "media_type": "book",
            })
        assert resp.status_code == 200
        assert "data-scan-error" in resp.text
        lookup.assert_not_awaited()
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 0

    def test_csv_import_names_the_row_and_the_next_row_still_imports(self, admin_client, db):
        csv_content = (
            "title,authors,isbn,media_type\n"
            f"Bad CSV Row,Author One,{BAD_ISBN},book\n"
            "Good CSV Row,Author Two,9780441013593,book\n"
        )
        resp = admin_client.post(
            "/api/import/csv",
            files={"file": ("export.csv", io.BytesIO(csv_content.encode()), "text/csv")},
            data={"mode": "skip"},
        )
        data = resp.json()
        assert (data["imported"], data["errors"]) == (2, [])
        assert data["isbn_dropped"] == [
            {"row": 2, "title": "Bad CSV Row", "isbn": BAD_ISBN}]
        assert [r["isbn"] for r in db.execute(
            "SELECT isbn FROM items WHERE title = 'Bad CSV Row'")] == [None]
        assert db.execute(
            "SELECT COUNT(*) c FROM items WHERE title = 'Good CSV Row'"
        ).fetchone()["c"] == 1

    def test_store_queue(self, editor_client, db):
        """The boundary this class asserts is `items.isbn`, not the response
        label: Store Mode keeps the scan as an ISBN-less row so the client
        does not drop it off the queue (test-drive Observation 1), but the bad
        value still never reaches the column."""
        resp = editor_client.post("/api/store/queue", json={"isbns": [BAD_ISBN]})
        assert resp.json()["results"][0]["status"] == "unreadable"
        assert db.execute(
            "SELECT COUNT(*) c FROM items WHERE isbn = ?", (BAD_ISBN,)
        ).fetchone()["c"] == 0

    def test_item_edit_form(self, editor_client, db):
        item_id = _insert_item(db, title="Edit Boundary", isbn="9780000000026")
        db.commit()
        fields, _ = _rendered_form(editor_client, item_id)
        fields["isbn"] = BAD_ISBN
        resp = editor_client.post(
            f"/api/items/{item_id}", data=fields, follow_redirects=False
        )
        assert resp.status_code == 303
        assert resp.headers["location"].endswith("error=invalid_isbn")
        row = db.execute("SELECT isbn FROM items WHERE id = ?", (item_id,)).fetchone()
        assert row["isbn"] == "9780000000026"


class TestBulkUpdateCannotCarryIsbn:
    """Control: `bulk_update`'s allowed-field set never included `isbn` —
    this boundary was never open. `isbn` not in that set is what makes a
    posted isbn update a no-op rather than a silent write."""

    def test_isbn_is_not_in_the_allowed_set(self, admin_client, db):
        item_id = _insert_item(db, title="Bulk Control", isbn="9780000000026")
        db.commit()
        resp = admin_client.post("/api/items/bulk-update", json={
            "item_ids": [item_id], "updates": {"isbn": BAD_ISBN},
        })
        assert resp.json() == {"ok": False, "message": "No valid fields to update"}
        row = db.execute("SELECT isbn FROM items WHERE id = ?", (item_id,)).fetchone()
        assert row["isbn"] == "9780000000026"


class TestIsbn10CanonicalPairStored:
    """054792822X stores the pair (9780547928227, 054792822X) at both write
    boundaries the design names."""

    def test_manual_add(self, editor_client, db):
        with patch("app.routers.items.covers.download_cover",
                   new=AsyncMock(return_value=None)):
            resp = editor_client.post("/api/items/manual", data={
                "title": "Pair Manual", "isbn": ISBN10,
            })
        assert resp.status_code == 200
        row = db.execute(
            "SELECT isbn, isbn10 FROM items WHERE title = 'Pair Manual'"
        ).fetchone()
        assert (row["isbn"], row["isbn10"]) == (CANONICAL13, ISBN10)

    def test_edit(self, editor_client, db):
        item_id = _insert_item(db, title="Pair Edit", isbn="9780000000026")
        db.commit()
        fields, _ = _rendered_form(editor_client, item_id)
        fields["isbn"] = ISBN10
        resp = editor_client.post(
            f"/api/items/{item_id}", data=fields, follow_redirects=False
        )
        assert resp.status_code == 303
        row = db.execute(
            "SELECT isbn, isbn10 FROM items WHERE id = ?", (item_id,)
        ).fetchone()
        assert (row["isbn"], row["isbn10"]) == (CANONICAL13, ISBN10)


class TestDiscFormatIsStoredInOneForm:
    """Every writer goes through the funnel, so `items.disc_format` holds the
    canonical set or NULL, whatever spelling arrived."""

    @pytest.fixture
    def film(self, db):
        item_id = item_write.insert_item(
            db, title="Film", media_type="dvd", disc_format="dvd")
        db.commit()
        return item_id

    def _stored(self, db, item_id):
        return tuple(db.execute(
            "SELECT title, disc_format FROM items WHERE id = ?", (item_id,)).fetchone())

    @pytest.mark.parametrize("sent, stored", [
        ("4K UHD + Blu-ray", "bluray,uhd"), ("Blu Ray/dvd", "dvd,bluray"),
        ("", None), ("  ", None), (None, None),
    ])
    def test_insert_and_both_updates(self, db, film, sent, stored):
        new = item_write.insert_item(
            db, title="New Film", media_type="dvd", disc_format=sent)
        assert self._stored(db, new) == ("New Film", stored)
        item_write.update_item_fields(db, film, {"disc_format": sent})
        assert self._stored(db, film) == ("Film", stored)
        item_write.update_item_fields(db, film, {"disc_format": "dvd"})
        item_write.update_items_fields(db, [film], {"disc_format": sent})
        assert self._stored(db, film) == ("Film", stored)

    @pytest.mark.parametrize("bad", ["VHS", "dvd,vhs", ",", 3, ["dvd"]])
    def test_a_bad_value_writes_nothing(self, db, film, bad):
        writes = (
            lambda: item_write.insert_item(
                db, title="New Film", media_type="dvd", disc_format=bad),
            lambda: item_write.update_item_fields(
                db, film, {"title": "Changed", "disc_format": bad}),
            lambda: item_write.update_items_fields(
                db, [film], {"title": "Changed", "disc_format": bad}),
        )
        for write in writes:
            with pytest.raises(item_write.InvalidDiscFormat) as exc:
                write()
            assert isinstance(exc.value, item_write.ItemValueError)
            assert (exc.value.code, exc.value.field) == ("invalid_disc_format", "disc_format")
            assert exc.value.value == bad
        assert self._stored(db, film) == ("Film", "dvd")
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1

    def test_an_absent_field_is_left_alone(self, db, film):
        item_write.update_item_fields(db, film, {"notes": "x"})
        assert self._stored(db, film) == ("Film", "dvd")


class TestDigitizationIsStoredInOneForm:
    """Every writer goes through the funnel, so `items.digitization` holds a
    known state or NULL, and no stored note is over the limit."""

    @pytest.fixture
    def disc(self, db):
        item_id = item_write.insert_item(
            db, title="Album", media_type="cd", digitization="done",
            digitization_note="disc 2 missing")
        db.commit()
        return item_id

    def _stored(self, db, item_id):
        return tuple(db.execute(
            "SELECT title, digitization, digitization_note FROM items WHERE id = ?",
            (item_id,)).fetchone())

    @pytest.mark.parametrize("sent, stored", [
        ({"digitization": " Verified "}, ("verified", "disc 2 missing")),
        ({"digitization": ""}, (None, "disc 2 missing")),
        ({"digitization": None}, (None, "disc 2 missing")),
        ({"digitization_note": " a\r\nb "}, ("done", "a\nb")),
        ({"digitization_note": "x" * 500}, ("done", "x" * 500)),
        ({"digitization_note": "  "}, ("done", None)),
        ({"digitization_note": None}, ("done", None)),
        ({"digitization": "skipped", "digitization_note": "scratched"},
         ("skipped", "scratched")),
        ({"digitization": None, "digitization_note": None}, (None, None)),
    ], ids=["state", "blank-state", "no-state", "note", "500-note", "blank-note",
            "no-note", "both", "neither"])
    def test_insert_and_both_updates(self, db, disc, sent, stored):
        before = {"digitization": "done", "digitization_note": "disc 2 missing"}
        new = item_write.insert_item(
            db, title="New Album", media_type="cd", **{**before, **sent})
        assert self._stored(db, new) == ("New Album", *stored)
        item_write.update_item_fields(db, disc, sent)
        assert self._stored(db, disc) == ("Album", *stored)
        item_write.update_item_fields(db, disc, before)
        item_write.update_items_fields(db, [disc], sent)
        assert self._stored(db, disc) == ("Album", *stored)

    @pytest.mark.parametrize("field, bad, error, code", [
        *[("digitization", bad, "InvalidDigitization", "invalid_digitization")
          for bad in ("todo", "ripped", 1, False, ["done"])],
        *[("digitization_note", bad, "DigitizationNoteTooLong", "digitization_note_too_long")
          for bad in ("x" * 501, 3, ["x"])],
    ], ids=["todo", "unknown", "1", "False", "list", "501-note", "3-note", "list-note"])
    def test_a_bad_value_writes_nothing(self, db, disc, field, bad, error, code):
        writes = (
            lambda: item_write.insert_item(
                db, title="New Album", media_type="cd", **{field: bad}),
            lambda: item_write.update_item_fields(
                db, disc, {"title": "Changed", field: bad}),
            lambda: item_write.update_items_fields(
                db, [disc], {"title": "Changed", field: bad}),
        )
        for write in writes:
            with pytest.raises(getattr(item_write, error)) as exc:
                write()
            assert isinstance(exc.value, item_write.ItemValueError)
            assert (exc.value.code, exc.value.field) == (code, field)
            assert exc.value.value == bad
        assert self._stored(db, disc) == ("Album", "done", "disc 2 missing")
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1

    def test_an_absent_field_is_left_alone(self, db, disc):
        item_write.update_item_fields(db, disc, {"notes": "x"})
        assert self._stored(db, disc) == ("Album", "done", "disc 2 missing")
