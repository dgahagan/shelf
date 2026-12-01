"""Manually adding a UPC-scanned item — issue #20.

Scanning a barcode nothing resolves, adding it manually, then scanning the
same barcode again used to offer the manual form a second time and return a
500 on submit. Two defects lined up: manual_add stored the scanned code in
items.isbn (via to_isbn13(), which zero-pads a 12-digit UPC-A into something
ISBN-shaped) while the UPC scan path deduped on items.upc, so the duplicate
check could never see the row — and the resulting UNIQUE(isbn, media_type)
violation escaped uncaught.
"""

import json
import sqlite3
import time
from unittest.mock import AsyncMock, patch

import pytest

from app.database import MIGRATIONS, MIGRATION_TABLES, SCHEMA, _run_migrations
from app.services import upc as upc_svc
from tests.conftest import replay_entry, _assert_ownership_partition, _insert_item

# 888888888866 is a well-formed UPC-A that no provider resolves.
UPC_A = "888888888866"
UPC_EAN = "0" + UPC_A


class TestNormalizeUpc:
    """UPC-A is EAN-13 with a leading zero; storage canonicalizes to EAN-13."""

    def test_upc_a_is_padded_to_ean13(self):
        assert upc_svc.normalize_upc(UPC_A) == UPC_EAN

    def test_ean13_passes_through(self):
        assert upc_svc.normalize_upc(UPC_EAN) == UPC_EAN

    def test_is_idempotent(self):
        once = upc_svc.normalize_upc(UPC_A)
        assert upc_svc.normalize_upc(once) == once

    def test_strips_separators(self):
        assert upc_svc.normalize_upc(" 888-888 888866 ") == UPC_EAN

    def test_same_disc_scanned_either_way_collapses_to_one_key(self):
        assert upc_svc.normalize_upc(UPC_A) == upc_svc.normalize_upc(UPC_EAN)


class TestManualAddFilesUpcCorrectly:
    """The root cause: a UPC belongs in items.upc, not items.isbn."""

    def test_upc_lands_in_upc_column_not_isbn(self, editor_client, db):
        resp = editor_client.post(
            "/api/items/manual",
            data={"title": "Some Disc", "isbn": UPC_A, "media_type": "dvd"},
        )
        assert resp.status_code == 200

        row = db.execute(
            "SELECT isbn, isbn10, upc FROM items WHERE title = ?", ("Some Disc",)
        ).fetchone()
        assert row["upc"] == UPC_EAN
        assert row["isbn"] is None
        assert row["isbn10"] is None

    def test_ean13_upc_lands_in_upc_column(self, editor_client, db):
        # `media_type` is incidental to this test — it is about which *column*
        # an EAN-13 lands in. It said "bluray" until 2026-08-26, which is not a
        # MEDIA_TYPES key at all ("dvd" is, labelled "DVD / Blu-ray"): the row
        # was being filed with a junk type and nothing objected, because
        # nothing validated the value. The boundary guard now does, so this
        # uses the real key.
        resp = editor_client.post(
            "/api/items/manual",
            data={"title": "EAN Disc", "isbn": UPC_EAN, "media_type": "dvd"},
        )
        assert resp.status_code == 200
        row = db.execute("SELECT isbn, upc FROM items WHERE title = ?", ("EAN Disc",)).fetchone()
        assert row["upc"] == UPC_EAN
        assert row["isbn"] is None

    def test_isbn_still_lands_in_isbn_column(self, editor_client, db):
        """Regression guard — the book path must be untouched."""
        with patch("app.routers.items.covers.download_cover", new=AsyncMock(return_value=None)):
            resp = editor_client.post(
                "/api/items/manual",
                data={"title": "A Book", "isbn": "9780306406157", "media_type": "book"},
            )
        assert resp.status_code == 200
        row = db.execute("SELECT isbn, isbn10, upc FROM items WHERE title = ?", ("A Book",)).fetchone()
        assert row["isbn"] == "9780306406157"
        assert row["isbn10"] == "0306406152"
        assert row["upc"] is None

    def test_manual_add_without_a_barcode_still_works(self, editor_client, db):
        resp = editor_client.post("/api/items/manual", data={"title": "No Barcode"})
        assert resp.status_code == 200
        row = db.execute("SELECT isbn, upc FROM items WHERE title = ?", ("No Barcode",)).fetchone()
        assert row["isbn"] is None
        assert row["upc"] is None


class TestManualAddDuplicateNoLonger500s:
    """The reported symptom: the second submit returned HTTP 500."""

    def test_same_upc_twice_reports_duplicate(self, editor_client, db):
        first = editor_client.post(
            "/api/items/manual",
            data={"title": "Twice Disc", "isbn": UPC_A, "media_type": "dvd"},
        )
        assert first.status_code == 200

        second = editor_client.post(
            "/api/items/manual",
            data={"title": "Twice Disc Again", "isbn": UPC_A, "media_type": "dvd"},
        )
        assert second.status_code == 200
        assert "duplicate" in second.text.lower()

        count = db.execute("SELECT COUNT(*) c FROM items WHERE upc = ?", (UPC_EAN,)).fetchone()["c"]
        assert count == 1

    def test_upc_a_then_ean13_is_still_one_item(self, editor_client, db):
        """Scanning the same disc in either encoding must not double it."""
        editor_client.post(
            "/api/items/manual", data={"title": "Disc", "isbn": UPC_A, "media_type": "dvd"}
        )
        second = editor_client.post(
            "/api/items/manual", data={"title": "Disc", "isbn": UPC_EAN, "media_type": "dvd"}
        )
        assert second.status_code == 200
        count = db.execute("SELECT COUNT(*) c FROM items WHERE upc = ?", (UPC_EAN,)).fetchone()["c"]
        assert count == 1

    def test_same_isbn_twice_reports_duplicate(self, editor_client):
        with patch("app.routers.items.covers.download_cover", new=AsyncMock(return_value=None)):
            editor_client.post(
                "/api/items/manual",
                data={"title": "Dup Book", "isbn": "9780306406157", "media_type": "book"},
            )
            second = editor_client.post(
                "/api/items/manual",
                data={"title": "Dup Book", "isbn": "9780306406157", "media_type": "book"},
            )
        assert second.status_code == 200
        assert "duplicate" in second.text.lower()

    def test_same_upc_different_media_type_is_not_a_duplicate(self, editor_client, db):
        editor_client.post(
            "/api/items/manual", data={"title": "Disc", "isbn": UPC_A, "media_type": "dvd"}
        )
        second = editor_client.post(
            "/api/items/manual", data={"title": "Game", "isbn": UPC_A, "media_type": "video_game"}
        )
        assert second.status_code == 200
        assert "duplicate" not in second.text.lower()
        count = db.execute("SELECT COUNT(*) c FROM items WHERE upc = ?", (UPC_EAN,)).fetchone()["c"]
        assert count == 2

    def test_legacy_misfiled_row_is_reported_not_500(self, editor_client, db):
        """A row filed in items.isbn that migration 21 could not re-file.

        Its upc is still NULL, so nothing collides and the insert would
        happily create a second row — the duplicate check has to look for
        the legacy column too.
        """
        _insert_item(db, title="Legacy Disc", isbn=UPC_EAN, media_type="dvd", upc=None)
        db.commit()

        resp = editor_client.post(
            "/api/items/manual", data={"title": "Legacy Disc", "isbn": UPC_A, "media_type": "dvd"}
        )
        assert resp.status_code == 200
        assert "duplicate" in resp.text.lower()


class TestIntegrityErrorGuard:
    """Backstop for a duplicate inserted between the pre-check and the insert."""

    def test_race_lost_to_a_concurrent_insert_reports_duplicate(
        self, editor_client, db, monkeypatch
    ):
        import app.routers.items as items_common

        real = items_common._find_duplicate_item
        calls = {"n": 0}

        def _blind_first_call(conn, isbn13, upc_code, media_type):
            # First call is the pre-check: pretend the row is not there yet,
            # exactly as a request that raced another one would see it.
            calls["n"] += 1
            if calls["n"] == 1:
                return None
            return real(conn, isbn13, upc_code, media_type)

        _insert_item(db, title="Raced Disc", isbn=None, media_type="dvd", upc=UPC_EAN)
        db.commit()
        monkeypatch.setattr(items_common, "_find_duplicate_item", _blind_first_call)

        resp = editor_client.post(
            "/api/items/manual", data={"title": "Raced Disc", "isbn": UPC_A, "media_type": "dvd"}
        )
        assert resp.status_code == 200
        assert "duplicate" in resp.text.lower()
        assert calls["n"] == 2  # pre-check missed, guard re-looked
        count = db.execute("SELECT COUNT(*) c FROM items WHERE upc = ?", (UPC_EAN,)).fetchone()["c"]
        assert count == 1

    def test_unrelated_integrity_error_still_raises(self, editor_client, db, monkeypatch):
        """The guard must not swallow a constraint failure it cannot explain."""
        import app.routers.items as items_common

        monkeypatch.setattr(
            items_common, "_find_duplicate_item", lambda *a, **k: None
        )
        _insert_item(db, title="Blocker", isbn=None, media_type="dvd", upc=UPC_EAN)
        db.commit()

        with pytest.raises(sqlite3.IntegrityError):
            editor_client.post(
                "/api/items/manual",
                data={"title": "Blocked", "isbn": UPC_A, "media_type": "dvd"},
            )


class TestScanFindsManuallyAddedUpc:
    """Step 4 of the repro: rescanning must say duplicate, not 'not found'."""

    def test_rescanning_a_manually_added_upc_reports_duplicate(self, editor_client):
        editor_client.post(
            "/api/items/manual",
            data={"title": "Rescan Disc", "isbn": UPC_A, "media_type": "dvd"},
        )
        # _scan_upc dedupes before any network call, so no provider is hit.
        resp = editor_client.post("/api/scan", data={"isbn": UPC_A, "media_type": "dvd"})
        assert resp.status_code == 200
        assert "duplicate" in resp.text.lower()
        assert "Rescan Disc" in resp.text

    def test_find_item_by_barcode_matches_a_manually_added_upc(self, editor_client):
        """Scan modes (lend/return/move/lookup) route through this helper."""
        from app.routers.items_scan_modes import _find_item_by_barcode

        editor_client.post(
            "/api/items/manual",
            data={"title": "Lookup Disc", "isbn": UPC_A, "media_type": "dvd"},
        )
        assert _find_item_by_barcode(UPC_A)["title"] == "Lookup Disc"
        assert _find_item_by_barcode(UPC_EAN)["title"] == "Lookup Disc"


class TestManualAddWishlistMode:
    """Issue #120: manual add must honour mode=wishlist, like /api/scan does."""

    def test_wishlist_mode_stores_owned_zero_and_renders_wishlisted_card(self, admin_client, db):
        with patch("app.routers.items.covers.download_cover", new=AsyncMock(return_value=None)):
            resp = admin_client.post(
                "/api/items/manual",
                data={"title": "Wishlist Book", "isbn": "9780306406157", "media_type": "book",
                      "mode": "wishlist"},
            )
        assert resp.status_code == 200
        row = db.execute(
            "SELECT owned FROM items WHERE title = ?", ("Wishlist Book",)
        ).fetchone()
        assert row["owned"] == 0
        _assert_ownership_partition(db)
        # G62: the card's declared attribute, not loose page text.
        assert 'data-scan-status="wishlisted"' in resp.text

    def test_no_mode_field_stores_owned_one(self, admin_client, db):
        with patch("app.routers.items.covers.download_cover", new=AsyncMock(return_value=None)):
            resp = admin_client.post(
                "/api/items/manual",
                data={"title": "No Mode Book", "isbn": "9780132350884", "media_type": "book"},
            )
        assert resp.status_code == 200
        row = db.execute(
            "SELECT owned FROM items WHERE title = ?", ("No Mode Book",)
        ).fetchone()
        assert row["owned"] == 1

    def test_unrecognized_mode_behaves_as_add(self, admin_client, db):
        with patch("app.routers.items.covers.download_cover", new=AsyncMock(return_value=None)):
            resp = admin_client.post(
                "/api/items/manual",
                data={"title": "Nonsense Mode Book", "isbn": "9781491950357",
                      "media_type": "book", "mode": "nonsense"},
            )
        assert resp.status_code == 200
        row = db.execute(
            "SELECT owned FROM items WHERE title = ?", ("Nonsense Mode Book",)
        ).fetchone()
        assert row["owned"] == 1
        assert 'data-scan-status="added"' in resp.text
        assert "wishlisted" not in resp.text.lower()

    def test_activity_log_records_the_mode_it_was_given(self, admin_client, db):
        """`scan_log.mode` must say what the submission said, as /api/scan does.
        Logging `add` beside a `wishlisted` result is an incoherent row."""
        with patch("app.routers.items.covers.download_cover", new=AsyncMock(return_value=None)):
            admin_client.post(
                "/api/items/manual",
                data={"title": "Logged Book", "isbn": "9780451524935", "media_type": "book",
                      "mode": "wishlist"},
            )
        row = db.execute(
            "SELECT result, mode FROM scan_log ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert row["result"] == "wishlisted"
        assert row["mode"] == "wishlist"

    def test_wishlist_toast_says_wishlisted_not_added(self, admin_client):
        with patch("app.routers.items.covers.download_cover", new=AsyncMock(return_value=None)):
            resp = admin_client.post(
                "/api/items/manual",
                data={"title": "Toast Book", "isbn": "9780743273565", "media_type": "book",
                      "mode": "wishlist"},
            )
        assert resp.status_code == 200
        toast = resp.headers.get("HX-Trigger", "")
        assert "wishlist" in toast.lower()
        assert "Added:" not in toast


class TestManualAddPromotesWishlisted:
    """#125: a manual add (Add mode) of a wishlisted ISBN is the purchase — the item
    becomes owned and leaves the wishlist. Owned and neither rows, and any
    Wishlist-mode scan, still answer `duplicate`."""

    ISBN = "9780441013593"

    def _scan(self, client, mode="add"):
        with patch("app.routers.items.covers.download_cover",
                   new=AsyncMock(side_effect=AssertionError("no cover work for a known ISBN"))):
            return client.post("/api/items/manual", data={
                "title": "Typed Title", "isbn": self.ISBN, "media_type": "book", "mode": mode,
            })

    def _state(self, db, item_id):
        from app.services import lists

        owned = db.execute("SELECT owned FROM items WHERE id = ?", (item_id,)).fetchone()["owned"]
        return owned, lists.is_member(db, lists.WISHLIST, item_id)

    def _last_scan(self, db):
        return db.execute(
            "SELECT result, mode, item_id FROM scan_log ORDER BY id DESC LIMIT 1"
        ).fetchone()

    def test_wishlisted_isbn_is_promoted(self, admin_client, db):
        item_id = _insert_item(db, title="Wished Dune", isbn=self.ISBN, owned=0, wishlisted=True)
        db.commit()

        resp = self._scan(admin_client)

        assert resp.status_code == 200
        assert 'data-scan-status="promoted"' in resp.text
        assert "Now owned" in resp.text
        assert self._state(db, item_id) == (1, False)
        log = self._last_scan(db)
        assert (log["result"], log["mode"], log["item_id"]) == ("promoted", "add", item_id)
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
        _assert_ownership_partition(db)

    @pytest.mark.parametrize("seed", [dict(owned=1), dict(owned=0)], ids=["owned", "neither"])
    def test_owned_and_neither_isbns_stay_duplicates(self, admin_client, db, seed):
        item_id = _insert_item(db, title="Known Dune", isbn=self.ISBN, **seed)
        db.commit()

        resp = self._scan(admin_client)

        assert 'data-scan-status="duplicate"' in resp.text
        assert self._state(db, item_id) == (seed["owned"], False)
        assert self._last_scan(db)["result"] == "duplicate"
        _assert_ownership_partition(db)

    def test_wishlist_mode_leaves_a_wishlisted_isbn_alone(self, admin_client, db):
        item_id = _insert_item(db, title="Still Wished", isbn=self.ISBN, owned=0, wishlisted=True)
        db.commit()

        resp = self._scan(admin_client, mode="wishlist")

        assert 'data-scan-status="duplicate"' in resp.text
        assert self._state(db, item_id) == (0, True)
        log = self._last_scan(db)
        assert (log["result"], log["mode"]) == ("duplicate", "wishlist")
        _assert_ownership_partition(db)

    def test_the_guard_reads_under_the_write_lock(self, admin_client, db, monkeypatch):
        """G18 — see `_install_lock_probe` in tests/test_intake.py."""
        from app.routers import items as items_router
        from tests.test_intake import _install_lock_probe

        _insert_item(db, title="Probe Dune", isbn=self.ISBN, owned=0, wishlisted=True)
        db.commit()
        probe_results = []
        _install_lock_probe(
            monkeypatch, items_router,
            lambda sql: "FROM items_live WHERE isbn = ? AND media_type = ?" in sql,
            probe_results,
        )

        resp = self._scan(admin_client)

        assert 'data-scan-status="promoted"' in resp.text
        assert probe_results, "the guard query never ran — the probe did not fire"
        assert probe_results[0].startswith("locked"), (
            f"a rival writer could take the write lock while manual_add's duplicate "
            f"guard was being read (got {probe_results[0]!r}) — BEGIN IMMEDIATE is "
            "missing or below the guard SELECT (G18)"
        )

    def test_the_scan_is_logged_after_the_lock_is_released(self, admin_client, db):
        """G3 — `_log_scan` opens its own connection; called under the
        request's write lock it waits out SQLite's 5s busy timeout."""
        _insert_item(db, title="Timed Dune", isbn=self.ISBN, owned=0, wishlisted=True)
        db.commit()

        start = time.monotonic()
        resp = self._scan(admin_client)
        elapsed = time.monotonic() - start

        assert resp.status_code == 200
        assert self._last_scan(db)["result"] == "promoted"
        assert elapsed < 2.0, (
            f"the promoted manual add took {elapsed:.2f}s — the scan log is being "
            "written while the request still holds the write lock (G3)"
        )


def _legacy_db(tmp_path, skip_versions):
    """A database with every migration applied except `skip_versions`."""
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version in skip_versions:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(MIGRATION_TABLES)
    conn.commit()
    return conn


class TestManualAddSurvivesACoverFailure:
    """B1: the item row commits before the cover is written.

    A filesystem failure in that second half used to escape as a 500 over an
    add that had already succeeded. The user, told the add failed, retried —
    and a title-only manual add carries no identifier, so
    `_find_duplicate_item` could not recognise the row already stored and the
    retry filed a second one. The cover is enrichment; the item is what was
    asked for.
    """

    def test_a_cover_write_failure_still_adds_the_item(self, admin_client, db):
        with patch("app.routers.items.covers.save_uploaded_cover",
                   side_effect=OSError("simulated disk full")):
            resp = admin_client.post(
                "/api/items/manual",
                data={"title": "Cover Failure Atlas", "media_type": "book"},
                files={"cover": ("c.png", b"x" * 200, "image/png")},
            )

        assert resp.status_code == 200
        # G62: the card's declared attribute, not loose page text.
        assert 'data-scan-status="added"' in resp.text
        rows = db.execute(
            "SELECT id, cover_path FROM items WHERE title = ?", ("Cover Failure Atlas",)
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["cover_path"] is None

    def test_the_toast_says_the_cover_was_not_saved(self, admin_client, db):
        """Silently dropping it would leave a coverless item and no reason
        why. The item page can retry the upload."""
        with patch("app.routers.items.covers.save_uploaded_cover",
                   side_effect=OSError("simulated disk full")):
            resp = admin_client.post(
                "/api/items/manual",
                data={"title": "Cover Toast Atlas", "media_type": "book"},
                files={"cover": ("c.png", b"x" * 200, "image/png")},
            )

        toast = json.loads(resp.headers["HX-Trigger"])["showToast"]
        assert toast["type"] == "warning"
        assert "Added: Cover Toast Atlas" in toast["message"]
        assert "cover could not be saved" in toast["message"]

    def test_a_cover_write_failure_keeps_wishlist_state(self, admin_client, db):
        """The wishlist update is a second committed transaction, also before
        the cover. Swallowing the cover failure must not swallow it too."""
        with patch("app.routers.items.covers.save_uploaded_cover",
                   side_effect=OSError("simulated disk full")):
            resp = admin_client.post(
                "/api/items/manual",
                data={"title": "Cover Failure Wishlist", "media_type": "book",
                      "mode": "wishlist"},
                files={"cover": ("c.png", b"x" * 200, "image/png")},
            )

        assert resp.status_code == 200
        assert 'data-scan-status="wishlisted"' in resp.text
        rows = db.execute(
            "SELECT owned FROM items WHERE title = ?", ("Cover Failure Wishlist",)
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["owned"] == 0
        _assert_ownership_partition(db)

    def test_a_successful_cover_still_toasts_as_success(self, admin_client, db):
        """The warning arm must not become the only arm."""
        with patch("app.routers.items.covers.save_uploaded_cover",
                   return_value="covers/1.jpg"):
            resp = admin_client.post(
                "/api/items/manual",
                data={"title": "Cover Success Atlas", "media_type": "book"},
                files={"cover": ("c.png", b"x" * 200, "image/png")},
            )

        toast = json.loads(resp.headers["HX-Trigger"])["showToast"]
        assert toast["type"] == "success"
        assert "cover could not be saved" not in toast["message"]
        row = db.execute(
            "SELECT cover_path FROM items WHERE title = ?", ("Cover Success Atlas",)
        ).fetchone()
        assert row["cover_path"] == "covers/1.jpg"


class TestRefileMigrations:
    """Migrations 20-21 repair rows written before the fix."""

    def test_fresh_db_records_both_versions(self, db):
        applied = {r["version"] for r in db.execute("SELECT version FROM schema_version")}
        assert {20, 21} <= applied

    def test_misfiled_isbn_moves_to_upc(self, tmp_path):
        conn = _legacy_db(tmp_path, {20, 21})
        conn.execute(
            "INSERT INTO items (title, isbn, isbn10, media_type, source) VALUES (?, ?, ?, ?, 'manual')",
            ("Old Disc", UPC_EAN, None, "dvd"),
        )
        conn.commit()

        _run_migrations(conn)
        conn.commit()

        row = conn.execute("SELECT isbn, isbn10, upc FROM items WHERE title = 'Old Disc'").fetchone()
        assert row["upc"] == UPC_EAN
        assert row["isbn"] is None
        assert row["isbn10"] is None
        conn.close()

    def test_real_isbn_is_left_alone(self, tmp_path):
        conn = _legacy_db(tmp_path, {20, 21})
        conn.execute(
            "INSERT INTO items (title, isbn, isbn10, media_type, source) VALUES (?, ?, ?, ?, 'manual')",
            ("Real Book", "9780306406157", "0306406152", "book"),
        )
        conn.commit()

        _run_migrations(conn)
        conn.commit()

        row = conn.execute("SELECT isbn, isbn10, upc FROM items WHERE title = 'Real Book'").fetchone()
        assert row["isbn"] == "9780306406157"
        assert row["isbn10"] == "0306406152"
        assert row["upc"] is None
        conn.close()

    def test_twelve_digit_upc_is_padded(self, tmp_path):
        conn = _legacy_db(tmp_path, {20, 21})
        conn.execute(
            "INSERT INTO items (title, upc, media_type, source) VALUES (?, ?, ?, 'tmdb')",
            ("Scanned Disc", UPC_A, "dvd"),
        )
        conn.commit()

        _run_migrations(conn)
        conn.commit()

        row = conn.execute("SELECT upc FROM items WHERE title = 'Scanned Disc'").fetchone()
        assert row["upc"] == UPC_EAN
        conn.close()

    def test_collision_leaves_both_rows_intact(self, tmp_path):
        """The mis-filed row and a correctly-filed one for the same disc.

        Re-filing would violate the (upc, media_type) unique index, which
        _backfill_versions does not swallow — so the migration must skip the
        row and leave the duplicate for the user to merge.
        """
        conn = _legacy_db(tmp_path, {20, 21})
        conn.execute(
            "INSERT INTO items (title, upc, media_type, source) VALUES (?, ?, ?, 'tmdb')",
            ("Scanned Copy", UPC_EAN, "dvd"),
        )
        conn.execute(
            "INSERT INTO items (title, isbn, media_type, source) VALUES (?, ?, ?, 'manual')",
            ("Manual Copy", UPC_EAN, "dvd"),
        )
        conn.commit()

        _run_migrations(conn)
        conn.commit()

        scanned = conn.execute("SELECT upc, isbn FROM items WHERE title = 'Scanned Copy'").fetchone()
        manual = conn.execute("SELECT upc, isbn FROM items WHERE title = 'Manual Copy'").fetchone()
        assert scanned["upc"] == UPC_EAN
        assert manual["upc"] is None
        assert manual["isbn"] == UPC_EAN
        conn.close()

    def test_migrations_are_idempotent(self, tmp_path):
        """_backfill_versions replays every migration on a pre-tracking DB."""
        conn = _legacy_db(tmp_path, {20, 21})
        conn.execute(
            "INSERT INTO items (title, isbn, media_type, source) VALUES (?, ?, ?, 'manual')",
            ("Replay Disc", UPC_EAN, "dvd"),
        )
        conn.commit()

        for version, _desc, sql in MIGRATIONS:
            if version not in (20, 21):
                continue
            conn.execute(sql)
            conn.execute(sql)
        conn.commit()

        row = conn.execute("SELECT isbn, upc FROM items WHERE title = 'Replay Disc'").fetchone()
        assert row["upc"] == UPC_EAN
        assert row["isbn"] is None
        conn.close()
