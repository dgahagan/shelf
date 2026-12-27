"""Tests for item deletion (editor role, FK handling) and browse lent_out filter."""

import io
import logging
import re
import sqlite3

import httpx
import respx
from unittest.mock import AsyncMock, patch

import pytest

from app.config import DEFAULT_PAGE_SIZE
from app.database import (
    MIGRATION_TABLES,
    MIGRATIONS,
    SCHEMA,
    _run_migrations,
    get_db,
    init_db,
)
from app.routers import items_common
from app.services import item_copies, provider_result
from tests.conftest import (
    replay_entry,
    _insert_item,
    _insert_borrower,
    _insert_location,
    bootstrap_sql_before,
    personal_state,
)


class TestDeleteItem:
    def test_admin_can_delete(self, admin_client, db):
        item_id = _insert_item(db, title="Delete Me", isbn="9780000000200")
        db.commit()
        resp = admin_client.delete(f"/api/items/{item_id}")
        assert resp.status_code == 200
        with get_db() as check_db:
            row = check_db.execute("SELECT id FROM items_live WHERE id = ?", (item_id,)).fetchone()
        assert row is None

    def test_editor_can_delete(self, editor_client, db):
        item_id = _insert_item(db, title="Editor Delete", isbn="9780000002013")
        db.commit()
        resp = editor_client.delete(f"/api/items/{item_id}")
        assert resp.status_code == 200
        with get_db() as check_db:
            row = check_db.execute("SELECT id FROM items_live WHERE id = ?", (item_id,)).fetchone()
        assert row is None

    def test_viewer_cannot_delete(self, client, viewer_user):
        from app.auth import create_token
        token = create_token(viewer_user["id"], viewer_user["username"], viewer_user["role"], viewer_user["display_name"])
        client.cookies.set("access_token", token)
        from app.database import get_db
        with get_db() as db:
            item_id = _insert_item(db, title="Protected", isbn="9780000002020")
        resp = client.delete(f"/api/items/{item_id}")
        assert resp.status_code in (401, 403)

    def test_delete_with_scan_log_entries(self, admin_client, db):
        """Delete moves the item to Trash and leaves its scan history linked,
        so a restore finds it; the recent-scans strip renders the row unlinked
        meanwhile, because it joins items_live."""
        item_id = _insert_item(db, title="Scanned Book", isbn="9780000002037")
        db.execute(
            "INSERT INTO scan_log (isbn, media_type, result, item_id, mode) VALUES (?, ?, ?, ?, ?)",
            ("9780000002037", "book", "added", item_id, "add"),
        )
        db.commit()
        resp = admin_client.delete(f"/api/items/{item_id}")
        assert resp.status_code == 200

        # Verify item is gone but scan_log entry remains with null item_id
        with get_db() as check_db:
            item = check_db.execute("SELECT id FROM items_live WHERE id = ?", (item_id,)).fetchone()
            assert item is None
            log = check_db.execute("SELECT item_id FROM scan_log WHERE isbn = '9780000002037'").fetchone()
            assert log is not None
            assert log["item_id"] == item_id
        # The strip still lists the scan, unlinked: its item is in Trash.
        strip = admin_client.get("/api/recent-scans", params={"mode": "add"}).text
        assert "9780000002037" in strip
        assert f'href="/item/{item_id}"' not in strip

    def test_delete_moves_the_row_to_trash(self, admin_client, db):
        item_id = _insert_item(db, title="Trash Bound", isbn="9780000002051")
        db.commit()
        resp = admin_client.delete(f"/api/items/{item_id}")
        assert resp.status_code == 200
        assert "Moved to Trash: Trash Bound" in resp.headers["HX-Trigger"]
        with get_db() as check_db:
            row = check_db.execute(
                "SELECT deleted_at FROM items WHERE id = ?", (item_id,)
            ).fetchone()
            assert row is not None and row["deleted_at"] is not None
            assert check_db.execute(
                "SELECT 1 FROM items_live WHERE id = ?", (item_id,)
            ).fetchone() is None
        # A second delete is a no-op, not an error.
        assert admin_client.delete(f"/api/items/{item_id}").status_code == 200

    def test_delete_keeps_the_loan_hidden_and_restore_brings_it_back(self, admin_client, db):
        """Delete no longer cascades: the loan survives, hidden from every
        lent-out count, and returns with the item."""
        item_id = _insert_item(db, title="Checked Out", isbn="9780000002044")
        bid = _insert_borrower(db, "Test")
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out) VALUES (?, ?, datetime('now'))",
            (item_id, bid),
        )
        db.commit()
        resp = admin_client.delete(f"/api/items/{item_id}")
        assert resp.status_code == 200

        from app.services import item_write
        from app.services.home_dashboard import dashboard_summary

        with get_db() as check_db:
            checkout = check_db.execute("SELECT id FROM checkouts WHERE item_id = ?", (item_id,)).fetchone()
            assert checkout is not None
            assert dashboard_summary(check_db)["lent_out_count"] == 0
        browse = admin_client.get("/api/search", params={"lent_out": "1"}).text
        assert "Checked Out" not in browse

        with get_db() as check_db:
            assert item_write.restore_item(check_db, item_id)
        with get_db() as check_db:
            assert dashboard_summary(check_db)["lent_out_count"] == 1


class TestBrowseLentOutFilter:
    def test_lent_out_filter(self, admin_client, db):
        item1 = _insert_item(db, title="Lent Book", isbn="9780000002105")
        _insert_item(db, title="Home Book", isbn="9780000002112")
        bid = _insert_borrower(db, "Tester")
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out) VALUES (?, ?, datetime('now'))",
            (item1, bid),
        )
        db.commit()

        # Without filter, both items appear
        resp_all = admin_client.get("/api/search")
        assert resp_all.status_code == 200
        assert b"Lent Book" in resp_all.content
        assert b"Home Book" in resp_all.content

        # With lent_out filter, only lent item appears
        resp_lent = admin_client.get("/api/search?lent_out=1")
        assert resp_lent.status_code == 200
        assert b"Lent Book" in resp_lent.content
        assert b"Home Book" not in resp_lent.content

    def test_returned_items_not_in_lent_filter(self, admin_client, db):
        item_id = _insert_item(db, title="Returned Book", isbn="9780000002129")
        bid = _insert_borrower(db, "Returner")
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out, checked_in) VALUES (?, ?, datetime('now'), datetime('now'))",
            (item_id, bid),
        )
        db.commit()
        resp = admin_client.get("/api/search?lent_out=1")
        assert resp.status_code == 200
        assert b"Returned Book" not in resp.content


class TestBrowseViewModePagination:
    """Template selection for /api/search must key off the `view` param sent by the
    client (via hx-include="[name='view']" on the load-more sentinel), not just page
    number — otherwise list-view infinite scroll appends grid cards. See issue #7."""

    def test_page1_returns_full_grid_wrapper(self, admin_client, db):
        _insert_item(db, title="Grid Wrapper Book", isbn="9780000002204")
        db.commit()
        resp = admin_client.get("/api/search?page=1")
        assert resp.status_code == 200
        assert b'data-testid="item-grid"' in resp.content

    def test_page2_list_view_returns_rows(self, admin_client, db):
        _insert_item(db, title="List Page2 First", isbn="9780000002211")
        _insert_item(db, title="List Page2 Second", isbn="9780000002228")
        db.commit()
        resp = admin_client.get("/api/search?view=list&page=2&per_page=1")
        assert resp.status_code == 200
        assert b"<tr" in resp.content
        assert b"cover-card" not in resp.content

    def test_page2_without_view_returns_cards(self, admin_client, db):
        _insert_item(db, title="Cards Page2 First", isbn="9780000002235")
        _insert_item(db, title="Cards Page2 Second", isbn="9780000000224")
        db.commit()
        resp = admin_client.get("/api/search?page=2&per_page=1")
        assert resp.status_code == 200
        assert b"cover-card" in resp.content
        assert b"<tr" not in resp.content

    def test_page2_grid_view_returns_cards(self, admin_client, db):
        _insert_item(db, title="Grid Page2 First", isbn="9780000002259")
        _insert_item(db, title="Grid Page2 Second", isbn="9780000002266")
        db.commit()
        resp = admin_client.get("/api/search?view=grid&page=2&per_page=1")
        assert resp.status_code == 200
        assert b"cover-card" in resp.content
        assert b"<tr" not in resp.content


class TestSearchPagingBounds:
    """/api/search and /logs bound their paging integers; per_page rejects
    rather than clamps, and page<=0 still means page 1."""

    @pytest.mark.parametrize("per_page,status", [(-1, 422), (0, 422), (201, 422), (1, 200), (200, 200)])
    def test_per_page_bounds(self, viewer_client, per_page, status):
        assert viewer_client.get(f"/api/search?per_page={per_page}").status_code == status

    def test_per_page_200_returns_exactly_200_rows(self, viewer_client, db):
        for i in range(201):
            _insert_item(db, title=f"Bound Book {i}", isbn=None)
        db.commit()
        resp = viewer_client.get("/api/search?view=list&per_page=200")
        assert resp.status_code == 200
        rows = resp.content.count(b'<tr class="border-b border-shelf-border hover:bg-shelf-hover/50')
        assert rows > 0
        assert rows == 200

    @pytest.mark.parametrize("page,status", [
        ("99999999999999999999999", 422), ("1000001", 422), ("1000000", 200),
    ])
    def test_page_upper_bound(self, viewer_client, page, status):
        assert viewer_client.get(f"/api/search?page={page}").status_code == status

    @pytest.mark.parametrize("page", [0, -5])
    def test_page_nonpositive_is_page_one(self, viewer_client, db, page):
        _insert_item(db, title="Page One Book", isbn=None)
        db.commit()
        resp = viewer_client.get(f"/api/search?page={page}")
        assert resp.status_code == 200
        assert b'data-testid="item-grid"' in resp.content

    def test_logs_page_bounds(self, admin_client):
        assert admin_client.get("/logs?page=99999999999999999999999").status_code == 422
        assert admin_client.get("/logs?page=0").status_code == 200
        assert admin_client.get("/logs").status_code == 200


class TestBulkUpdateSeries:
    def test_sets_series_name_on_multiple_items(self, admin_client, db):
        item1 = _insert_item(db, title="Bulk Series One", isbn="9780000002303")
        item2 = _insert_item(db, title="Bulk Series Two", isbn="9780000000231")
        db.commit()

        resp = admin_client.post(
            "/api/items/bulk-update",
            json={"item_ids": [item1, item2], "updates": {"series_name": "The Chronicles"}},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["updated"] == 2

        with get_db() as check_db:
            rows = check_db.execute(
                "SELECT id, series_name FROM items WHERE id IN (?, ?)", (item1, item2)
            ).fetchall()
        assert {r["series_name"] for r in rows} == {"The Chronicles"}

    def test_clear_sentinel_sets_series_name_null(self, admin_client, db):
        item_id = _insert_item(
            db, title="Bulk Series Clear", isbn="9780000002327", series_name="Old Series"
        )
        db.commit()

        resp = admin_client.post(
            "/api/items/bulk-update",
            json={"item_ids": [item_id], "updates": {"series_name": "__clear__"}},
        )
        assert resp.status_code == 200
        assert resp.json()["ok"] is True

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT series_name FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["series_name"] is None

    def test_empty_series_name_rejected(self, admin_client, db):
        item_id = _insert_item(
            db, title="Bulk Series Empty", isbn="9780000002334", series_name="Keep Me"
        )
        db.commit()

        resp = admin_client.post(
            "/api/items/bulk-update",
            json={"item_ids": [item_id], "updates": {"series_name": "   "}},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is False

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT series_name FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["series_name"] == "Keep Me"

    def test_disallowed_field_filtered_out(self, admin_client, db):
        item_id = _insert_item(
            db, title="Bulk Series Position", isbn="9780000002341", series_position=1
        )
        db.commit()

        resp = admin_client.post(
            "/api/items/bulk-update",
            json={"item_ids": [item_id], "updates": {"series_position": 5}},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is False

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT series_position FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["series_position"] == 1

    def test_viewer_cannot_bulk_update(self, client, viewer_user, db):
        from app.auth import create_token
        token = create_token(viewer_user["id"], viewer_user["username"], viewer_user["role"], viewer_user["display_name"])
        client.cookies.set("access_token", token)
        item_id = _insert_item(db, title="Bulk Series Role", isbn="9780000002358")
        db.commit()

        resp = client.post(
            "/api/items/bulk-update",
            json={"item_ids": [item_id], "updates": {"series_name": "Nope"}},
        )
        assert resp.status_code in (401, 403)


class TestTitleSearchEndpoints:
    def test_book_search_requires_auth(self, client):
        resp = client.get("/api/books/search?q=test", follow_redirects=False)
        assert resp.status_code in (303, 401)

    def test_dvd_search_requires_auth(self, client):
        resp = client.get("/api/dvds/search?q=test", follow_redirects=False)
        assert resp.status_code in (303, 401)

    def test_title_search_empty_query(self, admin_client):
        resp = admin_client.get("/api/title-search?q=&media_type=book")
        assert resp.status_code == 200
        assert resp.content == b""

    def test_title_search_routes_by_media_type(self, admin_client):
        # Book media_type should route to search_books, which calls Open
        # Library. Mock that call so this test is deterministic and offline.
        fake_results = [
            {
                "title": "Test Driven Development",
                "work_key": "/works/OL123W",
                "languages": ["eng"],
                "authors": "Kent Beck",
                "publish_year": 2002,
                "publisher": "Addison-Wesley",
                "cover_url": None,
                "isbn": "9780321146533",
                "page_count": 240,
            }
        ]
        with patch("app.services.openlibrary.search_books",
                   new=AsyncMock(return_value=provider_result.found("openlibrary", fake_results))):
            resp = admin_client.get("/api/title-search?q=test&media_type=book")
        assert resp.status_code == 200
        assert b"Test Driven Development" in resp.content

    def test_dvd_search_without_api_key(self, admin_client):
        resp = admin_client.get("/api/dvds/search?q=test")
        assert resp.status_code == 200
        assert b"TMDb API key not configured" in resp.content

    @respx.mock
    def test_book_search_defaults_to_en_with_no_setting(self, admin_client, db):
        route = respx.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json={"docs": []})
        )
        admin_client.get("/api/books/search?q=test")
        assert route.calls.last.request.url.params["lang"] == "en"

    @respx.mock
    def test_book_search_forwards_configured_search_lang(self, admin_client, db):
        db.execute("INSERT INTO settings (key, value) VALUES ('metadata_search_lang', 'de')")
        db.execute("COMMIT")
        route = respx.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json={"docs": []})
        )
        admin_client.get("/api/books/search?q=test")
        assert route.calls.last.request.url.params["lang"] == "de"


class TestMigrationLoggingDefersOutsideTransaction:
    """_run_migrations must not log while its write transaction is open.

    SQLiteHandler writes every record to log_entries on a second connection to
    the same database, so logging from inside the migration transaction waits
    out SQLite's busy timeout and then fails — seen as ~5s and a traceback per
    pending migration on a real upgrade.
    """

    def _legacy_db(self, tmp_path, up_to):
        """A database as a real 0.4.1 install left it: migrations 1-`up_to`
        applied, and series_meta in its pre-#15 four-column shape.

        It must NOT be built from the current MIGRATION_TABLES — that now bakes
        the completeness columns into CREATE TABLE series_meta, so migrations
        16-19 would hit "duplicate column" instead of the ALTER path a genuine
        upgrade takes.
        """
        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        conn.executescript(
            "CREATE TABLE IF NOT EXISTS series_meta ("
            "  name        TEXT PRIMARY KEY COLLATE NOCASE,"
            "  description TEXT,"
            "  source      TEXT,"
            "  updated_at  TEXT"
            ");"
        )
        for version, description, sql in MIGRATIONS:
            if version > up_to:
                continue
            try:
                conn.execute(sql)
            except sqlite3.OperationalError:
                # Tables created by MIGRATION_TABLES don't exist yet; those
                # migrations are baked into their CREATE TABLE anyway.
                pass
            conn.execute(
                "INSERT INTO schema_version (version, description) VALUES (?, ?)",
                (version, description),
            )
        conn.commit()
        return conn

    def test_run_migrations_returns_lines_and_emits_none(self, tmp_path, caplog):
        """The pending work is reported to the caller, not logged in place."""
        conn = self._legacy_db(tmp_path, up_to=14)
        try:
            with caplog.at_level(logging.INFO, logger="app.database"):
                logs = _run_migrations(conn)
            conn.commit()
        finally:
            conn.close()

        # Everything after 14 is pending in this fixture — derived rather than
        # hardcoded so adding a migration doesn't fail this test.
        pending = [m for m in MIGRATIONS if m[0] > 14]
        applied = [line for line in logs if line.startswith("Applied migration")]
        assert len(applied) == len(pending)
        assert any("Applied migration 15" in line for line in logs)
        # The boot steps report through the same list (the author index build).
        assert any(line.startswith("Built author index") for line in logs)
        # Nothing was emitted while the transaction was open.
        assert [r for r in caplog.records if "Applied migration" in r.getMessage()] == []

    def test_init_db_emits_the_deferred_lines(self, tmp_path, monkeypatch, caplog):
        """init_db logs them once the transaction has committed."""
        # A directory of its own — the autouse _isolated_db fixture already
        # owns tmp_path/data. init_db creates whatever is missing.
        data_dir = tmp_path / "fresh"
        covers_dir = data_dir / "covers"
        db_path = data_dir / "shelf.db"
        monkeypatch.setattr("app.database.DATABASE_PATH", db_path)
        monkeypatch.setattr("app.database.COVERS_DIR", covers_dir)

        with caplog.at_level(logging.INFO, logger="app.database"):
            init_db()

        messages = [r.getMessage() for r in caplog.records]
        # A brand-new database takes the backfill path.
        assert any("Backfilled" in m for m in messages)


class TestManualValueMigration:
    """Migration 15 adds items.manual_value (app/database.py MIGRATIONS).

    No dedicated schema-migration test module exists elsewhere in tests/, so
    this coverage lives here with the rest of the manual_value tests.
    """

    def test_fresh_db_has_manual_value_column_and_version_row(self, db):
        # The autouse _isolated_db fixture already ran init_db() on a brand
        # new database before this test — verify migration 15 landed.
        cols = {r["name"] for r in db.execute("PRAGMA table_info(items)").fetchall()}
        assert "manual_value" in cols
        applied = {r["version"] for r in db.execute("SELECT version FROM schema_version").fetchall()}
        assert 15 in applied

    def test_migration_applies_to_legacy_db_missing_column(self, tmp_path):
        """Simulate a pre-#18 database: migrations 1-14 applied, no manual_value."""
        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        # Mirrors app.database._backfill_versions: on first boot, migrations
        # run against the bare SCHEMA before MIGRATION_TABLES creates the
        # auxiliary tables (users, reading_log, etc.), so ALTERs against
        # not-yet-existing tables/columns are expected and swallowed — those
        # tables' base CREATE statements already bake the column in.
        for version, description, sql in MIGRATIONS:
            if version == 15:
                continue
            try:
                replay_entry(conn, sql)
            except sqlite3.OperationalError:
                pass
            conn.execute(
                "INSERT INTO schema_version (version, description) VALUES (?, ?)",
                (version, description),
            )
        # Now create the auxiliary tables, exactly as _run_migrations does
        # after processing MIGRATIONS.
        conn.executescript(MIGRATION_TABLES)
        conn.commit()

        cols_before = {r["name"] for r in conn.execute("PRAGMA table_info(items)").fetchall()}
        assert "manual_value" not in cols_before

        _run_migrations(conn)
        conn.commit()

        cols_after = {r["name"] for r in conn.execute("PRAGMA table_info(items)").fetchall()}
        assert "manual_value" in cols_after
        applied = {r["version"] for r in conn.execute("SELECT version FROM schema_version").fetchall()}
        assert 15 in applied
        conn.close()

    def test_migration_self_heals_column_present_without_version_row(self, tmp_path):
        """Regression test: a real pre-0.5.0 -> 0.5.0+ upgrade can be
        interrupted between migration 15's ALTER (which sqlite3 commits
        immediately as DDL, independent of the pending transaction) and the
        schema_version INSERT that records it — see G3's busy-timeout note
        for how a real upgrade stalls mid-migration. That leaves
        items.manual_value present but version 15 unrecorded, and every
        subsequent startup replayed the same ALTER and crashed forever with
        "duplicate column name: manual_value" instead of self-healing like
        _backfill_versions already does for a first-run legacy DB.
        """
        db_path = tmp_path / "wedged.db"
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        for version, description, sql in MIGRATIONS:
            if version >= 15:
                continue
            try:
                conn.execute(sql)
            except sqlite3.OperationalError:
                pass
            conn.execute(
                "INSERT INTO schema_version (version, description) VALUES (?, ?)",
                (version, description),
            )
        conn.executescript(bootstrap_sql_before(14))
        conn.commit()

        # Simulate the interrupted upgrade: the ALTER landed, its
        # schema_version row didn't.
        conn.execute("ALTER TABLE items ADD COLUMN manual_value REAL DEFAULT NULL")
        conn.commit()

        # A crashing restart must not raise, and must still finish applying
        # every later migration (16-21) that never got a chance to run.
        _run_migrations(conn)
        conn.commit()

        applied = {r["version"] for r in conn.execute("SELECT version FROM schema_version").fetchall()}
        assert applied == {v for v, _, _ in MIGRATIONS}
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(series_meta)").fetchall()}
        assert {"complete", "hc_total", "hc_missing", "hc_checked_at"} <= cols
        conn.close()

    # -- atomicity (#24 part 2) ------------------------------------------

    def _legacy_db_path(self, tmp_path, up_to):
        """A 0.4.1-era database on disk: migrations 1-`up_to` recorded, and
        series_meta still in its pre-#15 four-column shape.

        Deliberately NOT built from the current MIGRATION_TABLES — that bakes
        the completeness columns into CREATE TABLE series_meta, which would
        route migrations 16-19 through the duplicate-column tolerance instead
        of the real ALTER path a genuine upgrade takes.
        """
        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        conn.executescript(
            "CREATE TABLE IF NOT EXISTS series_meta ("
            "  name        TEXT PRIMARY KEY COLLATE NOCASE,"
            "  description TEXT,"
            "  source      TEXT,"
            "  updated_at  TEXT"
            ");"
        )
        for version, description, sql in MIGRATIONS:
            if version > up_to:
                continue
            try:
                conn.execute(sql)
            except sqlite3.OperationalError:
                pass
            conn.execute(
                "INSERT INTO schema_version (version, description) VALUES (?, ?)",
                (version, description),
            )
        conn.commit()
        conn.close()
        return db_path

    def test_migration_and_version_record_commit_together(self, tmp_path):
        """A crash between a migration's ALTER and its schema_version row must
        roll BOTH back, not leave the column behind.

        This is the assertion that would have made #24 impossible. On the
        pre-transaction code the ALTER ran with no transaction open, so
        sqlite3 autocommitted it (legacy transaction control opens an implicit
        transaction before DML only, never DDL) and the column survived a
        crash that lost its version row -- wedging the database forever.
        """

        class _Rows:
            def __init__(self, rows):
                self._rows = rows

            def fetchall(self):
                return self._rows

            def fetchone(self):
                return self._rows[0] if self._rows else None

        class _FailOnVersionInsert:
            """Raises when migration `version`'s schema_version row is written
            -- the exact historical crash point, after the ALTER."""

            def __init__(self, conn, version):
                self._conn = conn
                self._version = version

            def execute(self, sql, params=()):
                if "INSERT INTO schema_version" in sql and params and params[0] == self._version:
                    raise RuntimeError("simulated crash before the version row committed")
                return self._conn.execute(sql, params)

            def __getattr__(self, name):
                return getattr(self._conn, name)

        db_path = self._legacy_db_path(tmp_path, up_to=15)

        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        with pytest.raises(RuntimeError):
            _run_migrations(_FailOnVersionInsert(conn, 16))
        # Drop the connection without committing, as a killed container would.
        conn.close()

        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(series_meta)").fetchall()}
        applied = {r["version"] for r in conn.execute("SELECT version FROM schema_version").fetchall()}
        assert "complete" not in cols, "migration 16's ALTER outlived its transaction"
        assert 16 not in applied

        # ...and the next boot completes the upgrade cleanly.
        _run_migrations(conn)
        conn.commit()
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(series_meta)").fetchall()}
        applied = {r["version"] for r in conn.execute("SELECT version FROM schema_version").fetchall()}
        assert {"complete", "hc_total", "hc_missing", "hc_checked_at"} <= cols
        assert applied == {v for v, _, _ in MIGRATIONS}
        conn.close()

    def test_overlapping_runners_do_not_double_apply(self, tmp_path):
        """Two runners that snapshot `applied` before either takes the write
        lock must both finish cleanly.

        The loser used to tolerate the winner's duplicate column and then die
        on the duplicate schema_version row (version is INTEGER PRIMARY KEY),
        crashing one startup. Reachable on a single container: the restore
        endpoint migrates the live database while a boot may be running.
        """

        class _Rows:
            def __init__(self, rows):
                self._rows = rows

            def fetchall(self):
                return self._rows

            def fetchone(self):
                return self._rows[0] if self._rows else None

        class _LetOtherRunnerFinish:
            """Runs `other` to completion between this runner's snapshot and
            its loop, so this runner enters the loop with a stale snapshot."""

            def __init__(self, conn, other):
                self._conn = conn
                self._other = other
                self._fired = False

            def execute(self, sql, params=()):
                cur = self._conn.execute(sql, params)
                if not self._fired and "SELECT version FROM schema_version" in sql:
                    self._fired = True
                    rows = cur.fetchall()
                    _run_migrations(self._other)
                    self._other.commit()
                    return _Rows(rows)
                return cur

            def __getattr__(self, name):
                return getattr(self._conn, name)

        db_path = self._legacy_db_path(tmp_path, up_to=15)

        winner = sqlite3.connect(str(db_path))
        winner.row_factory = sqlite3.Row
        loser = sqlite3.connect(str(db_path))
        loser.row_factory = sqlite3.Row

        # The loser snapshots {1..15}, the winner then applies and commits
        # 16-21, and only afterwards does the loser walk its stale list.
        _run_migrations(_LetOtherRunnerFinish(loser, winner))
        loser.commit()

        dupes = loser.execute(
            "SELECT version FROM schema_version GROUP BY version HAVING COUNT(*) > 1"
        ).fetchall()
        assert dupes == []
        applied = {r["version"] for r in loser.execute("SELECT version FROM schema_version").fetchall()}
        assert applied == {v for v, _, _ in MIGRATIONS}
        cols = {r["name"] for r in loser.execute("PRAGMA table_info(series_meta)").fetchall()}
        assert {"complete", "hc_total", "hc_missing", "hc_checked_at"} <= cols
        winner.close()
        loser.close()


class TestLanguageMigrations:
    """Migrations 22 (items.language column) and 23 (backfill language from
    the ISBN-13 registration group) in app/database.py MIGRATIONS.
    """

    def _legacy_db_up_to_21(self, tmp_path):
        """A pre-#22 database: migrations 1-21 applied, no language column."""
        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        for version, description, sql in MIGRATIONS:
            if version >= 22:
                continue
            try:
                conn.execute(sql)
            except sqlite3.OperationalError:
                pass
            conn.execute(
                "INSERT INTO schema_version (version, description) VALUES (?, ?)",
                (version, description),
            )
        conn.executescript(bootstrap_sql_before(21))
        conn.commit()
        return conn

    def test_fresh_db_has_language_column_and_version_rows(self, db):
        # The autouse _isolated_db fixture already ran init_db() on a brand
        # new database before this test — verify migrations 22/23 landed.
        cols = {r["name"] for r in db.execute("PRAGMA table_info(items)").fetchall()}
        assert "language" in cols
        applied = {r["version"] for r in db.execute("SELECT version FROM schema_version").fetchall()}
        assert {22, 23} <= applied

    def test_migrations_apply_to_legacy_db_missing_column(self, tmp_path):
        conn = self._legacy_db_up_to_21(tmp_path)

        cols_before = {r["name"] for r in conn.execute("PRAGMA table_info(items)").fetchall()}
        assert "language" not in cols_before

        _run_migrations(conn)
        conn.commit()

        cols_after = {r["name"] for r in conn.execute("PRAGMA table_info(items)").fetchall()}
        assert "language" in cols_after
        applied = {r["version"] for r in conn.execute("SELECT version FROM schema_version").fetchall()}
        assert {22, 23} <= applied
        conn.close()

    def test_backfill_sets_language_from_isbn_registration_group(self, tmp_path):
        conn = self._legacy_db_up_to_21(tmp_path)

        de_id = _insert_item(conn, title="German", isbn="9783161484100")
        es_id = _insert_item(conn, title="Spanish", isbn="9788408175940")
        conn.commit()

        _run_migrations(conn)
        conn.commit()

        de_lang = conn.execute("SELECT language FROM items WHERE id = ?", (de_id,)).fetchone()["language"]
        es_lang = conn.execute("SELECT language FROM items WHERE id = ?", (es_id,)).fetchone()["language"]
        assert de_lang == "de"
        assert es_lang == "es"
        conn.close()

    def test_backfill_never_overwrites_existing_language(self, tmp_path):
        conn = self._legacy_db_up_to_21(tmp_path)

        # language column doesn't exist yet on this legacy DB, so the
        # explicit value is set immediately after migration 22 adds it and
        # before migration 23's backfill runs.
        item_id = _insert_item(conn, title="Already Tagged", isbn="9783161484100")
        conn.commit()

        for version, description, sql in MIGRATIONS:
            if version == 22:
                conn.execute(sql)
                conn.execute("UPDATE items SET language = 'fr' WHERE id = ?", (item_id,))
                conn.execute(
                    "INSERT INTO schema_version (version, description) VALUES (?, ?)",
                    (version, description),
                )
            elif version == 23:
                conn.execute(sql)
                conn.execute(
                    "INSERT INTO schema_version (version, description) VALUES (?, ?)",
                    (version, description),
                )
        conn.commit()

        lang = conn.execute("SELECT language FROM items WHERE id = ?", (item_id,)).fetchone()["language"]
        assert lang == "fr"
        conn.close()

    def test_backfill_leaves_unlisted_group_null(self, tmp_path):
        conn = self._legacy_db_up_to_21(tmp_path)

        item_id = _insert_item(conn, title="Unlisted Group", isbn="9786500000009")
        conn.commit()

        _run_migrations(conn)
        conn.commit()

        lang = conn.execute("SELECT language FROM items WHERE id = ?", (item_id,)).fetchone()["language"]
        assert lang is None
        conn.close()

    def test_backfill_leaves_null_isbn_untouched(self, tmp_path):
        conn = self._legacy_db_up_to_21(tmp_path)

        item_id = _insert_item(conn, title="No ISBN", isbn=None)
        conn.commit()

        _run_migrations(conn)
        conn.commit()

        lang = conn.execute("SELECT language FROM items WHERE id = ?", (item_id,)).fetchone()["language"]
        assert lang is None
        conn.close()


class TestMigrationDefectsPropagate:
    """A genuine defect in migration SQL must reach the caller, not be
    recorded as applied (#24 part 3).

    The tolerance that heals a wedged database is bound to the invariants
    that make it safe: "duplicate column name" only for migrations that
    shipped before the loop became atomic, "no such table" only for tables
    MIGRATION_TABLES actually creates. Anything else is a defect, and
    swallowing it would make the schema divergence permanent and silent.
    """

    # Not "ADD COLUM oops TEXT": SQLite's COLUMN keyword is optional, so that
    # SUCCEEDS, adding a column literally named "COLUM". This one really is
    # malformed ("unrecognized token: 9bad").
    BAD_SYNTAX = "ALTER TABLE items ADD COLUMN 9bad TEXT"
    # "itemz" is a prefix of no managed table, so this case never caught C28.
    UNMANAGED_TABLE = "ALTER TABLE itemz ADD COLUMN oops TEXT"
    EXISTING_COLUMN = "ALTER TABLE items ADD COLUMN title TEXT"
    # A strict prefix of a managed table ("tags"): must not be forgiven (C28).
    PREFIX_OF_MANAGED_TABLE = "ALTER TABLE tag ADD COLUMN oops TEXT"
    # The broken entry's version: one past the last real entry, so it never
    # collides with a shipped one (99 did, at Households 2b).
    BROKEN = max(v for v, _, _ in MIGRATIONS) + 1

    def _current_db(self, tmp_path):
        """A fully up-to-date database — forces the incremental branch."""
        conn = sqlite3.connect(str(tmp_path / "current.db"))
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        for version, description, sql in MIGRATIONS:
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

    def _pre_versioning_db(self, tmp_path):
        """A pre-version-tracking database — empty schema_version forces the
        backfill branch."""
        conn = sqlite3.connect(str(tmp_path / "legacy.db"))
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        conn.commit()
        return conn

    def _patch(self, monkeypatch, sql):
        monkeypatch.setattr(
            "app.database.MIGRATIONS",
            tuple(MIGRATIONS) + ((self.BROKEN, "Deliberately broken migration", sql),),
        )

    def _assert_raises_and_unrecorded(self, conn):
        with pytest.raises(sqlite3.OperationalError):
            _run_migrations(conn)
        # The failed migration deliberately leaves its transaction open for
        # the caller to dispose of (get_db rolls back in production).
        conn.rollback()
        applied = {r["version"] for r in conn.execute("SELECT version FROM schema_version").fetchall()}
        assert self.BROKEN not in applied
        conn.close()

    @pytest.mark.parametrize("sql_attr", ["BAD_SYNTAX", "UNMANAGED_TABLE", "EXISTING_COLUMN", "PREFIX_OF_MANAGED_TABLE"])
    def test_defect_propagates_on_incremental_path(self, tmp_path, monkeypatch, sql_attr):
        self._patch(monkeypatch, getattr(self, sql_attr))
        self._assert_raises_and_unrecorded(self._current_db(tmp_path))

    @pytest.mark.parametrize("sql_attr", ["BAD_SYNTAX", "UNMANAGED_TABLE", "EXISTING_COLUMN", "PREFIX_OF_MANAGED_TABLE"])
    def test_defect_propagates_on_backfill_path(self, tmp_path, monkeypatch, sql_attr):
        self._patch(monkeypatch, getattr(self, sql_attr))
        self._assert_raises_and_unrecorded(self._pre_versioning_db(tmp_path))

    def test_shipped_migrations_still_tolerate_their_benign_replays(self, tmp_path):
        """The tightening must not break the two live benign cases: a legacy
        database replays every shipped ALTER (duplicate columns) and ALTERs
        series_meta/users before MIGRATION_TABLES creates them."""
        conn = self._pre_versioning_db(tmp_path)
        _run_migrations(conn)
        conn.commit()
        applied = {r["version"] for r in conn.execute("SELECT version FROM schema_version").fetchall()}
        assert applied == {v for v, _, _ in MIGRATIONS}
        conn.close()


class TestManualValueEdit:
    """POST /api/items/{id} write-path support for manual_value (#18)."""

    def test_update_item_stores_manual_value_as_float(self, editor_client, db):
        item_id = _insert_item(db, title="Manual Value Book", isbn="9789000007011")
        db.commit()

        resp = editor_client.post(f"/api/items/{item_id}", data={"manual_value": "19.99"})
        assert resp.status_code == 200

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT manual_value FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["manual_value"] == 19.99

    def test_update_item_manual_value_zero_is_stored_not_dropped(self, editor_client, db):
        item_id = _insert_item(db, title="Manual Value Zero", isbn="9789000007028")
        db.commit()

        resp = editor_client.post(f"/api/items/{item_id}", data={"manual_value": "0"})
        assert resp.status_code == 200

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT manual_value FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["manual_value"] == 0.0

    def test_update_item_empty_manual_value_clears_override(self, editor_client, db):
        item_id = _insert_item(
            db, title="Manual Value Clear", isbn="9789000007035", manual_value=42.0
        )
        db.commit()

        resp = editor_client.post(f"/api/items/{item_id}", data={"manual_value": ""})
        assert resp.status_code == 200

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT manual_value FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["manual_value"] is None


class TestManualValueCsvExport:
    """GET /api/export/csv carries manual_value as its own column (#18)."""

    def test_export_includes_both_estimated_and_manual_value_columns(self, admin_client, db):
        import csv
        import io

        _insert_item(
            db, title="Csv Value Book", isbn="9789000008018",
            estimated_value=9.99, manual_value=15.00,
        )
        db.commit()

        resp = admin_client.get("/api/export/csv")
        assert resp.status_code == 200

        reader = csv.reader(io.StringIO(resp.text))
        header = next(reader)
        assert "estimated_value" in header
        assert "manual_value" in header

        row = dict(zip(header, next(reader)))
        assert row["estimated_value"] == "9.99"
        assert row["manual_value"] == "15.0"


class TestManualValueBatchValuation:
    """Batch ISBNdb valuation (valuation.py:116, POST /api/valuate/all) must
    only ever write estimated_value — manual_value is a separate, user-owned
    field it should never touch."""

    def test_batch_valuation_leaves_manual_value_untouched(self, admin_client, db):
        item_id = _insert_item(
            db, title="Batch Valuation Book", isbn="9789000009015", manual_value=99.99,
        )
        db.execute("INSERT INTO settings (key, value) VALUES ('isbndb_api_key', 'k')")
        db.commit()

        with patch("app.services.isbndb.lookup_price", new=AsyncMock(return_value={"book": {}})), \
             patch("app.services.isbndb.parse_price", return_value=12.5), \
             patch("app.services.isbndb._load_cache", return_value={}), \
             patch("app.services.isbndb._save_cache"):
            resp = admin_client.post("/api/valuate/all")
        assert resp.json()["priced"] == 1

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT estimated_value, manual_value FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["estimated_value"] == 12.5
        assert row["manual_value"] == 99.99


class TestCopyTemplate:
    """GET /api/items/{id}/copy-template — copyable field subset for the
    manual-add "copy from" picker (#19)."""

    def test_returns_exact_field_subset(self, editor_client, db):
        loc_id = _insert_location(db, name="Copy Template Shelf")
        item_id = _insert_item(
            db, title="Copy Source Book", isbn="9789000010011",
            authors="Jane Author", publisher="Acme Press", publish_year=2020,
            media_type="book", platform=None, series_name="The Great Series",
            location_id=loc_id, notes="private notes", estimated_value=9.99,
            manual_value=15.0, reading_status="reading", cover_path="covers/1.jpg",
        )
        db.commit()

        resp = editor_client.get(f"/api/items/{item_id}/copy-template")
        assert resp.status_code == 200
        body = resp.json()

        assert set(body.keys()) == {
            "authors", "publisher", "publish_year", "media_type",
            "platform", "series_name", "location_id",
        }
        assert body["authors"] == "Jane Author"
        assert body["publisher"] == "Acme Press"
        assert body["publish_year"] == 2020
        assert body["media_type"] == "book"
        assert body["platform"] is None
        assert body["series_name"] == "The Great Series"
        assert body["location_id"] == loc_id

    def test_404_on_missing_id(self, editor_client, db):
        resp = editor_client.get("/api/items/999999/copy-template")
        assert resp.status_code == 404

    def test_viewer_forbidden(self, viewer_client, db):
        item_id = _insert_item(db, title="Copy Forbidden", isbn="9789000010028")
        db.commit()
        resp = viewer_client.get(f"/api/items/{item_id}/copy-template")
        assert resp.status_code in (401, 403)


class TestSuggestItems:
    """GET /api/items/suggest?q= — title-prefix suggestions for the
    manual-add "copy from" picker (#19)."""

    def test_matches_prefix_and_respects_limit(self, editor_client, db):
        for i in range(15):
            _insert_item(db, title=f"Suggest Prefix {i:02d}", isbn=f"97809000020{i:02d}")
        _insert_item(db, title="Unrelated Title", isbn="9789000020997")
        db.commit()

        resp = editor_client.get("/api/items/suggest", params={"q": "Suggest Prefix"})
        assert resp.status_code == 200
        results = resp.json()
        assert len(results) == 10
        assert all(r["title"].startswith("Suggest Prefix") for r in results)
        assert set(results[0].keys()) == {"id", "title", "authors"}

    def test_empty_query_returns_empty_list(self, editor_client, db):
        resp = editor_client.get("/api/items/suggest", params={"q": ""})
        assert resp.status_code == 200
        assert resp.json() == []

    def test_viewer_forbidden(self, viewer_client, db):
        resp = viewer_client.get("/api/items/suggest", params={"q": "x"})
        assert resp.status_code in (401, 403)


class TestManualAddCopyFields:
    """POST /api/items/manual accepts optional series_name + location_id so
    the "copy from" picker can prefill them (#19)."""

    def test_persists_series_name_and_location_id(self, editor_client, db):
        loc_id = _insert_location(db, name="Manual Add Shelf")
        db.commit()

        resp = editor_client.post(
            "/api/items/manual",
            data={
                "title": "Manual Add With Series",
                "authors": "Some Author",
                "series_name": "Manual Series",
                "location_id": str(loc_id),
            },
        )
        assert resp.status_code == 200

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT series_name, location_id FROM items WHERE title = ?",
                ("Manual Add With Series",),
            ).fetchone()
        assert row["series_name"] == "Manual Series"
        assert row["location_id"] == loc_id

    def test_unknown_location_id_is_refused(self, editor_client, db):
        """Was `..._becomes_null`: a stale location used to be silently
        dropped. The funnel refuses it and the card says so (#54)."""
        loc_id = _insert_location(db, name="Gone")
        db.execute("DELETE FROM locations WHERE id = ?", (loc_id,))
        db.commit()
        resp = editor_client.post(
            "/api/items/manual",
            data={"title": "Manual Add Bad Location", "location_id": str(loc_id)},
        )
        assert resp.status_code == 200
        assert 'data-scan-error' in resp.text
        assert f"Location {loc_id} not found" in resp.text

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT location_id FROM items WHERE title = ?",
                ("Manual Add Bad Location",),
            ).fetchone()
        assert row is None

    def test_series_name_over_max_length_is_capped(self, editor_client, db):
        """items.py caps series_name at MAX_SERIES_NAME (1000, shared with the
        CSV importer / series rename) rather than rejecting the request."""
        long_name = "x" * 1200

        resp = editor_client.post(
            "/api/items/manual",
            data={"title": "Manual Add Long Series", "series_name": long_name},
        )
        assert resp.status_code == 200

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT series_name FROM items WHERE title = ?",
                ("Manual Add Long Series",),
            ).fetchone()
        assert len(row["series_name"]) == 1000
        assert row["series_name"] == "x" * 1000

    def test_manual_add_without_new_fields_is_unaffected(self, editor_client, db):
        """Regression: manual add with neither series_name nor location_id
        must behave exactly as it did before #19."""
        resp = editor_client.post(
            "/api/items/manual",
            data={"title": "Manual Add Plain", "authors": "Plain Author"},
        )
        assert resp.status_code == 200

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT series_name, location_id FROM items WHERE title = ?",
                ("Manual Add Plain",),
            ).fetchone()
        assert row["series_name"] is None
        assert row["location_id"] is None


class TestDnbRoutingAndLanguageCapture:
    """T4 — 978-3 lookups route through DNB first; edition language is
    captured from every source and persisted by _save_item."""

    DNB_META = {"title": "Deutsches Buch", "authors": "Erika Autorin", "language": "de"}

    async def test_9783_scan_consults_dnb_first(self):
        from app.routers.items_common import _lookup_metadata

        dnb_calls = []

        async def dnb_lookup(isbn13, client):
            # Strict two-argument signature: passing the removed
            # `on_rate_limit` keyword must raise TypeError here, not be
            # absorbed by a `**kw` catch-all.
            dnb_calls.append((isbn13, client))
            return provider_result.found("dnb", dict(self.DNB_META))

        ol_mock = AsyncMock()
        with patch("app.services.dnb.lookup", new=dnb_lookup), \
             patch("app.services.openlibrary.lookup", new=ol_mock):
            metadata, source, hc_ids, _ = await _lookup_metadata("9783608963762", None, None)

        assert source == "dnb"
        assert metadata["language"] == "de"
        assert dnb_calls == [("9783608963762", None)]
        ol_mock.assert_not_awaited()

    async def test_dnb_miss_falls_through_to_openlibrary(self):
        from app.routers.items_common import _lookup_metadata

        ol_meta = {"title": "OL Book"}
        with patch("app.services.dnb.lookup", new=AsyncMock(return_value=provider_result.no_match("dnb"))), \
             patch("app.services.openlibrary.lookup",
                   new=AsyncMock(return_value=provider_result.found("openlibrary", dict(ol_meta)))):
            metadata, source, _, _rl = await _lookup_metadata("9783608963762", None, None)

        assert source == "openlibrary"
        assert metadata["title"] == "OL Book"

    async def test_non_german_isbn_never_touches_dnb(self):
        from app.routers.items_common import _lookup_metadata

        dnb_mock = AsyncMock()
        with patch("app.services.dnb.lookup", new=dnb_mock), \
             patch("app.services.openlibrary.lookup",
                   new=AsyncMock(return_value=provider_result.found("openlibrary", {"title": "US Book"}))):
            metadata, source, _, _rl = await _lookup_metadata("9780441172719", None, None)

        assert source == "openlibrary"
        dnb_mock.assert_not_awaited()

    async def test_dnb_raising_now_propagates(self):
        """T2 removed items_common's broad `except Exception` around the
        national-provider call — the client itself now converts transport
        errors to `transport_failed` (never raises), so a raise reaching
        here is a genuine bug and must surface rather than be swallowed."""
        from app.routers.items_common import _lookup_metadata

        with patch("app.services.dnb.lookup", new=AsyncMock(side_effect=RuntimeError("boom"))), \
             patch("app.services.openlibrary.lookup",
                   new=AsyncMock(return_value=provider_result.found("openlibrary", {"title": "OL Book"}))):
            with pytest.raises(RuntimeError, match="boom"):
                await _lookup_metadata("9783608963762", None, None)

    async def test_hardcover_enrich_fires_for_dnb_hit(self):
        from app.routers.items_common import _lookup_metadata

        hc_data = {
            "series_name": "Die Reihe", "series_position": 2,
            "description": "Klappentext", "hardcover_book_id": 5,
            "hardcover_edition_id": 7, "cover_url": None,
        }
        with patch("app.services.dnb.lookup",
                   new=AsyncMock(return_value=provider_result.found("dnb", dict(self.DNB_META)))), \
             patch("app.services.hardcover.lookup_by_isbn",
                   new=AsyncMock(return_value=provider_result.found("hardcover", hc_data))):
            metadata, source, hc_ids, _ = await _lookup_metadata("9783608963762", "tok", None)

        assert source == "dnb"
        assert metadata["series_name"] == "Die Reihe"
        assert metadata["description"] == "Klappentext"
        assert hc_ids["hardcover_book_id"] == 5

    @pytest.mark.parametrize("own, hardcover, ebook, expected, asked", [
        (None, "Hardcover", "E-book", "Hardcover", False),
        ("DNB", "Hardcover", "E-book", "Hardcover", False),
        ("DNB", None, "E-book", "DNB", False),
        (None, None, "E-book", "E-book", True),
        (None, None, None, None, True),
    ])
    async def test_series_from_hardcover_then_dnb_then_its_ebook(
        self, own, hardcover, ebook, expected, asked
    ):
        """Hardcover keeps the last word: the completeness check looks a series
        up by Hardcover's name. The DNB is asked again only for a book that
        would otherwise have no series."""
        from app.routers.items_common import _lookup_metadata

        def series(name):
            return {"series_name": name, "series_position": 2} if name else {}

        ebook_mock = AsyncMock(return_value=series(ebook))
        with patch("app.services.dnb.lookup", new=AsyncMock(
                 return_value=provider_result.found("dnb", {**self.DNB_META, **series(own)}))), \
             patch("app.services.dnb.ebook_series", new=ebook_mock), \
             patch("app.services.hardcover.lookup_by_isbn", new=AsyncMock(
                 return_value=provider_result.found("hardcover", series(hardcover)))):
            metadata, _, _, _ = await _lookup_metadata("9783608963762", "tok", None)

        assert metadata.get("series_name") == expected
        assert ebook_mock.await_count == asked

    @pytest.mark.parametrize("hardcover, expected", [
        ({"series_name": "Black Butler", "series_position": None}, ("Black Butler", 26)),
        ({"series_name": "Black Butler", "series_position": 25}, ("Black Butler", 25)),
        ({"series_name": "Kuroshitsuji", "series_position": None}, ("Kuroshitsuji", None)),
    ])
    async def test_a_volume_survives_hardcover_naming_the_same_series_without_one(
        self, hardcover, expected
    ):
        """A volume belongs to its series: under another name it may count differently."""
        from app.routers.items_common import _lookup_metadata

        own = {"series_name": "Black butler", "series_position": 26}
        with patch("app.services.dnb.lookup", new=AsyncMock(
                 return_value=provider_result.found("dnb", {**self.DNB_META, **own}))), \
             patch("app.services.hardcover.lookup_by_isbn", new=AsyncMock(
                 return_value=provider_result.found("hardcover", hardcover))):
            metadata, _, _, _ = await _lookup_metadata("9783608963762", "tok", None)

        assert (metadata["series_name"], metadata["series_position"]) == expected

    async def test_google_fallback_receives_optional_api_key(self):
        from app.routers.items_common import _lookup_metadata

        google = AsyncMock(return_value=provider_result.found("google", {"title": "Google Book"}))
        with patch("app.services.openlibrary.lookup",
                   new=AsyncMock(return_value=provider_result.no_match("openlibrary"))), \
             patch("app.services.googlebooks.lookup", new=google):
            metadata, source, _, _ = await _lookup_metadata(
                "9780441172719", None, None, google_api_key="google-key"
            )

        assert metadata["title"] == "Google Book"
        assert source == "google"
        assert google.await_args.kwargs["api_key"] == "google-key"
        # The removed keyword must not be forwarded at all — not just
        # tolerated (see GOTCHAS G61/T2).
        assert "on_rate_limit" not in google.await_args.kwargs

    def test_save_item_persists_language(self, db):
        from app.routers.items_common import _save_item

        item_id = _save_item(dict(self.DNB_META), "9783608963762", "book", None, "dnb", {})
        with get_db() as check_db:
            row = check_db.execute(
                "SELECT language, source FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["language"] == "de"
        assert row["source"] == "dnb"

    def test_save_item_without_language_stores_null(self, db):
        from app.routers.items_common import _save_item

        item_id = _save_item({"title": "No Lang"}, "9780441172719", "book", None, "openlibrary", {})
        with get_db() as check_db:
            row = check_db.execute(
                "SELECT language FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["language"] is None

    @respx.mock
    async def test_openlibrary_lookup_captures_edition_language(self):
        respx.get("https://openlibrary.org/isbn/9783161484100.json").mock(
            return_value=httpx.Response(200, json={
                "title": "Buch", "languages": [{"key": "/languages/ger"}],
            })
        )
        from app.services import openlibrary

        async with httpx.AsyncClient() as client:
            result = await openlibrary.lookup("9783161484100", client)
        assert result.payload["language"] == "de"

    @respx.mock
    async def test_googlebooks_lookup_captures_language(self):
        respx.get("https://www.googleapis.com/books/v1/volumes").mock(
            return_value=httpx.Response(200, json={
                "items": [{"volumeInfo": {"title": "Buch", "language": "de"}}],
            })
        )
        from app.services import googlebooks

        async with httpx.AsyncClient() as client:
            result = await googlebooks.lookup("9783161484100", client)
        assert result.payload["language"] == "de"


class TestLanguageOnEditAndDetail:
    """T6 — language on manual add, edit form, and item detail."""

    def test_update_item_sets_language(self, editor_client, db):
        item_id = _insert_item(db, title="Language Edit Book", isbn="9789000011018")
        db.commit()

        resp = editor_client.post(f"/api/items/{item_id}", data={"language": "de"})
        assert resp.status_code == 200

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT language FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["language"] == "de"

    def test_update_item_empty_language_clears_to_null(self, editor_client, db):
        item_id = _insert_item(
            db, title="Language Clear Book", isbn="9789000011025", language="de",
        )
        db.commit()

        resp = editor_client.post(f"/api/items/{item_id}", data={"language": ""})
        assert resp.status_code == 200

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT language FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["language"] is None

    def test_manual_add_persists_language(self, editor_client, db):
        resp = editor_client.post(
            "/api/items/manual",
            data={"title": "Manual Add With Language", "language": "de"},
        )
        assert resp.status_code == 200

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT language FROM items WHERE title = ?",
                ("Manual Add With Language",),
            ).fetchone()
        assert row["language"] == "de"

    def test_detail_page_shows_language_display_name(self, admin_client, db):
        item_id = _insert_item(
            db, title="Language Detail Book", isbn="9789000011032", language="de",
        )
        db.commit()

        resp = admin_client.get(f"/item/{item_id}")
        assert resp.status_code == 200
        assert "German" in resp.text

    def test_edit_form_renders_unmappable_stored_code_as_selected(self, editor_client, db):
        item_id = _insert_item(
            db, title="Language Unmappable Book", isbn="9789000011049", language="tlh",
        )
        db.commit()

        resp = editor_client.get(f"/item/{item_id}/edit")
        assert resp.status_code == 200
        assert '<option value="tlh" selected>tlh</option>' in resp.text


class TestSeriesPositionEditField:
    """T4 — series_position input on the edit form."""

    def test_edit_form_renders_series_position_with_current_value(self, editor_client, db):
        item_id = _insert_item(
            db, title="Series Position Book", isbn="9789000011087", series_position=2.5,
        )
        db.commit()

        resp = editor_client.get(f"/item/{item_id}/edit")
        assert resp.status_code == 200
        assert (
            '<input type="text" id="series_position" name="series_position" '
            'value="2.5" placeholder=""'
        ) in resp.text
        assert 'inputmode' not in re.search(r'<input[^>]*id="series_position"[^>]*>', resp.text).group(0)

    def test_edit_form_round_trips_series_position(self, editor_client, db):
        item_id = _insert_item(db, title="Series Position Round Trip", isbn="9780900001109")
        db.commit()

        resp = editor_client.post(f"/api/items/{item_id}", data={"series_position": "4.5"})
        assert resp.status_code == 200

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT series_position FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["series_position"] == 4.5

        resp = editor_client.post(f"/api/items/{item_id}", data={"series_position": ""})
        assert resp.status_code == 200

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT series_position FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["series_position"] is None

    def test_edit_form_preserves_zero_series_position(self, editor_client, db):
        item_id = _insert_item(
            db, title="Series Position Zero Book", isbn="9789000011100", series_position=0,
        )
        db.commit()

        resp = editor_client.get(f"/item/{item_id}/edit")
        assert resp.status_code == 200
        assert (
            '<input type="text" id="series_position" name="series_position" '
            'value="0" placeholder=""'
        ) in resp.text

        # Replay what the rendered form actually submits. Posting only `title`
        # would never send series_position at all, so the endpoint would leave
        # it alone no matter what the macro rendered — that shape passes even
        # against the bug. The loss path is: the macro blanks the input, the
        # browser submits series_position="", and update_item maps "" to NULL.
        rendered = re.search(
            r'name="series_position" value="([^"]*)"', resp.text
        ).group(1)
        resp = editor_client.post(
            f"/api/items/{item_id}",
            data={"title": "Series Position Zero Book Updated", "series_position": rendered},
        )
        assert resp.status_code == 200

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT series_position FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        assert row["series_position"] == 0.0

    def _row(self, item_id):
        with get_db() as check_db:
            r = check_db.execute(
                "SELECT series_position, series_label FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        return (r["series_position"], r["series_label"])

    def test_typed_decimal_label_is_kept(self, editor_client, db):
        item_id = _insert_item(db, title="Label Keep", isbn="9789000011201")
        db.commit()
        resp = editor_client.post(f"/api/items/{item_id}", data={"series_position": "3.10"})
        assert resp.status_code == 200
        assert self._row(item_id) == (3.1, "3.10")
        # The detail page does not read the label until T5; the edit input does.
        resp = editor_client.get(f"/item/{item_id}/edit")
        assert 'name="series_position" value="3.10"' in resp.text

    def test_letter_suffix_label_is_kept(self, editor_client, db):
        item_id = _insert_item(db, title="Label Letter", isbn="9789000011218")
        db.commit()
        editor_client.post(f"/api/items/{item_id}", data={"series_position": "44a"})
        assert self._row(item_id) == (44.0, "44a")

    def test_plain_number_clears_stored_label(self, editor_client, db):
        item_id = _insert_item(
            db, title="Label Clear", isbn="9789000011225", series_position=3.1,
        )
        db.execute("UPDATE items SET series_label = '3.10' WHERE id = ?", (item_id,))
        db.commit()
        editor_client.post(f"/api/items/{item_id}", data={"series_position": "3"})
        assert self._row(item_id) == (3.0, None)

    def test_non_numeric_series_number_is_refused(self, editor_client, db):
        item_id = _insert_item(
            db, title="Label Refuse", isbn="9789000011232", series_position=2,
        )
        db.commit()
        resp = editor_client.post(
            f"/api/items/{item_id}", data={"series_position": "Prequel"}, follow_redirects=False,
        )
        assert resp.status_code == 303
        assert "error=invalid_number" in resp.headers["location"]
        assert self._row(item_id) == (2.0, None)

    def test_blank_series_number_clears_both(self, editor_client, db):
        item_id = _insert_item(
            db, title="Label Blank", isbn="9789000011249", series_position=3.1,
        )
        db.execute("UPDATE items SET series_label = '3.10' WHERE id = ?", (item_id,))
        db.commit()
        editor_client.post(f"/api/items/{item_id}", data={"series_position": ""})
        assert self._row(item_id) == (None, None)


class TestLanguageFilter:
    """T7 — Browse language filter, both server sites (/browse and /api/search)."""

    def _seed(self, db):
        loc = _insert_location(db, "Office")
        _insert_item(db, title="German Novel", isbn="9780000000170",
                     language="de", location_id=loc, reading_status="read")
        _insert_item(db, title="German Comic", isbn="9780000000194",
                     language="de", media_type="comic")
        _insert_item(db, title="English Novel", isbn="9780000000101",
                     language="en", location_id=loc, reading_status="read")
        _insert_item(db, title="No Lang", isbn="9780000001023")
        db.commit()
        return loc

    def test_search_filter_narrows(self, viewer_client, db):
        self._seed(db)
        resp = viewer_client.get("/api/search", params={"language": "de"})
        assert resp.status_code == 200
        assert b"German Novel" in resp.content
        assert b"German Comic" in resp.content
        assert b"English Novel" not in resp.content

    def test_search_absent_param_no_condition(self, viewer_client, db):
        self._seed(db)
        resp = viewer_client.get("/api/search")
        assert b"German Novel" in resp.content
        assert b"English Novel" in resp.content
        assert b"No Lang" in resp.content

    def test_search_composes_with_media_type_and_q(self, viewer_client, db):
        self._seed(db)
        resp = viewer_client.get("/api/search", params={
            "language": "de", "media_type_filter": "book", "q": "Novel",
        })
        assert b"German Novel" in resp.content
        assert b"German Comic" not in resp.content
        assert b"English Novel" not in resp.content

    def test_load_more_querystring_roundtrips_language(self, viewer_client, db):
        for i in range(70):
            _insert_item(db, title=f"DE Book {i}", isbn=f"97830000100{i:02d}",
                         language="de")
        db.commit()
        resp = viewer_client.get("/api/search", params={"language": "de"})
        assert b"language=de" in resp.content  # load-more URL carries it

    @pytest.mark.parametrize("path", ["/browse", "/api/search"])
    @pytest.mark.parametrize("term", ["C++", "C#", "a&b", "50%20off"])
    def test_load_more_follows_a_search_with_reserved_characters(
        self, admin_client, db, path, term
    ):
        """Page two must ask for what page one was given (G48: commit first)."""
        import html
        import re
        from urllib.parse import parse_qs, urlsplit

        # What the cut-off terms "C" and "a" would match.
        for n in range(3):
            _insert_item(db, title=f"Other cabinet {n}", isbn=f"97800009{n:05d}")
        # More matches than one page holds, so page one has a sentinel.
        for n in range(DEFAULT_PAGE_SIZE + 10):
            _insert_item(db, title=f"{term} volume {n:03d}", isbn=f"97800008{n:05d}")
        db.commit()

        first = admin_client.get(path, params={"q": term})
        urls = re.findall(r'hx-get="([^"]*page=2[^"]*)"', first.text)
        assert urls, "page one has no load-more sentinel"
        # The browser decodes the attribute before it requests the address.
        url = html.unescape(urls[0])
        assert parse_qs(urlsplit(url).query)["q"] == [term]

        second = admin_client.get(url)
        assert "volume" in second.text
        assert "Other cabinet" not in second.text

    @pytest.mark.parametrize("path", ["/browse", "/api/search"])
    def test_load_more_follows_a_language_code_with_an_ampersand(
        self, admin_client, db, path
    ):
        import html
        import re
        from urllib.parse import parse_qs, urlsplit

        code = "x&y"
        for n in range(DEFAULT_PAGE_SIZE + 10):
            _insert_item(db, title=f"Tongue volume {n:03d}", isbn=f"97800010{n:05d}",
                         language=code)
        for n in range(3):
            _insert_item(db, title=f"Other shelf {n}", isbn=f"97800011{n:05d}",
                         language="de")
        db.commit()

        first = admin_client.get(path, params={"language": code})
        urls = re.findall(r'hx-get="([^"]*page=2[^"]*)"', first.text)
        assert urls, "page one has no load-more sentinel"
        url = html.unescape(urls[0])
        assert parse_qs(urlsplit(url).query)["language"] == [code]

        second = admin_client.get(url)
        assert "Tongue volume" in second.text
        assert "Other shelf" not in second.text

    def test_oob_selects_include_language_in_hx_include(self, viewer_client, db):
        """R1: the OOB-swapped selects must re-include [name='language'] or
        the next filter change after a swap silently drops the filter."""
        self._seed(db)
        resp = viewer_client.get("/api/search", params={"language": "de"})
        html = resp.content.decode()
        import re
        oob_selects = re.findall(r'<select[^>]*hx-swap-oob="true"[^>]*>', html)
        assert len(oob_selects) >= 4
        for sel in oob_selects:
            assert "[name='language']" in sel, sel

    def test_location_counts_respect_language(self, viewer_client, db):
        """R3: loc_conds is rebuilt from scratch — it must include the
        language condition."""
        self._seed(db)
        resp = viewer_client.get("/api/search", params={"language": "de"})
        html = resp.content.decode()
        # Office holds 1 German item (German Novel) and 1 English item;
        # with language=de active the location option must count only 1.
        import re
        m = re.search(r"<option[^>]*>Office(?: \((\d+)\))?</option>", html)
        assert m, "Office option missing"
        assert m.group(1) == "1", html[m.start()-200:m.end()+100]

    def test_reading_status_counts_respect_language(self, viewer_client, db):
        """R3: rs_conds_clean is rebuilt from scratch — it must include the
        language condition."""
        self._seed(db)
        resp = viewer_client.get("/api/search", params={
            "language": "de", "reading_status": "read",
        })
        html = resp.content.decode()
        import re
        # No media_type_filter is active, so the option carries the neutral
        # word ("Finished"), not the book word "Read".
        m = re.search(r'<option value="read"[^>]*>Finished(?: \((\d+)\))?</option>', html)
        assert m, "Finished option missing"
        # 2 items are 'read' overall but only 1 is German.
        assert m.group(1) == "1", m.group(0)

    def test_browse_renders_select_only_when_languages_exist(self, viewer_client, db):
        resp = viewer_client.get("/browse")
        assert b'id="language-filter"' not in resp.content
        self._seed(db)
        resp = viewer_client.get("/browse")
        assert b'id="language-filter"' in resp.content
        # Display names come from the book-language list
        assert b">German<" in resp.content

    def test_browse_language_param_filters_page(self, viewer_client, db):
        self._seed(db)
        resp = viewer_client.get("/browse", params={"language": "de"})
        assert b"German Novel" in resp.content
        assert b"English Novel" not in resp.content


class TestManualAddValueFunnel:
    """#54 at the manual-add boundary. Every pin reads the stored row (G31)."""

    def _row(self, title):
        with get_db() as check_db:
            return check_db.execute(
                "SELECT isbn, isbn10, platform, media_type FROM items WHERE title = ?",
                (title,),
            ).fetchone()

    def test_bad_check_digit_is_refused(self, editor_client, db):
        resp = editor_client.post(
            "/api/items/manual",
            data={"title": "Bad Digit", "isbn": "9780441172710"},
        )
        assert resp.status_code == 200
        assert "data-scan-error" in resp.text
        assert "Invalid ISBN" in resp.text
        assert self._row("Bad Digit") is None

    def test_isbn10_stores_the_canonical_pair(self, editor_client, db):
        """The #54 add repro."""
        with patch("app.routers.items.covers.download_cover", new=AsyncMock(return_value=None)):
            resp = editor_client.post(
                "/api/items/manual",
                data={"title": "Hobbit", "isbn": "054792822X"},
            )
        assert resp.status_code == 200
        row = self._row("Hobbit")
        assert (row["isbn"], row["isbn10"]) == ("9780547928227", "054792822X")

    def test_unknown_platform_is_refused(self, editor_client, db):
        resp = editor_client.post(
            "/api/items/manual",
            data={"title": "PS9 Game", "media_type": "video_game", "platform": "ps9"},
        )
        assert resp.status_code == 200
        assert "data-scan-error" in resp.text
        assert "ps9" in resp.text
        assert self._row("PS9 Game") is None

    def test_unknown_media_type_is_refused_by_the_funnel(self, editor_client, db):
        """The route's "Guard 3 of 3" block is deleted; this pin is what
        proves it was redundant."""
        resp = editor_client.post(
            "/api/items/manual",
            data={"title": "Widget", "media_type": "widget"},
        )
        assert resp.status_code == 200
        assert "data-scan-error" in resp.text
        assert "Unknown media type" in resp.text
        assert self._row("Widget") is None


class TestBooksAddValueFunnel:
    """`/api/books/add` checks the digit before its lookup, like scan add."""

    def test_bad_check_digit_costs_no_lookup(self, editor_client, db):
        with patch("app.routers.items_common._lookup_metadata", new=AsyncMock()) as lookup:
            resp = editor_client.post(
                "/api/books/add",
                data={"isbn": "9780441172710", "media_type": "book"},
            )
        assert resp.status_code == 200
        assert "data-scan-error" in resp.text
        assert "Invalid ISBN" in resp.text
        lookup.assert_not_awaited()
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 0

    @staticmethod
    def _post(client, isbn):
        """Post one book add with the lookup and the cover download patched."""
        meta = {"title": "Typed Book", "authors": "Some Author"}
        found = (meta, "openlibrary", {}, provider_result.found("openlibrary", meta))
        with patch("app.routers.items_common._lookup_metadata",
                   new=AsyncMock(return_value=found)) as lookup, \
             patch("app.routers.items_catalog.covers.download_cover",
                   new=AsyncMock(return_value=None)):
            resp = client.post("/api/books/add", data={"isbn": isbn, "media_type": "book"})
        return resp, lookup

    def test_wrong_isbn10_check_digit_is_refused(self, editor_client, db):
        # 0547928220: the right digit is X. `to_isbn13` would recompute it.
        resp, lookup = self._post(editor_client, "0547928220")
        assert resp.status_code == 200
        assert "Invalid ISBN" in resp.text
        lookup.assert_not_awaited()
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 0

    @pytest.mark.parametrize("typed", ["054792822X", "0-547-92822-x", "9780547928227"])
    def test_valid_isbn_files_the_canonical_pair(self, editor_client, db, typed):
        resp, lookup = self._post(editor_client, typed)
        assert resp.status_code == 200
        assert "Invalid ISBN" not in resp.text
        lookup.assert_awaited_once()
        assert lookup.await_args.args[0] == "9780547928227"
        rows = db.execute("SELECT isbn, isbn10 FROM items").fetchall()
        assert [(r["isbn"], r["isbn10"]) for r in rows] == [("9780547928227", "054792822X")]

    def test_blank_isbn_is_refused(self, editor_client, db):
        resp, lookup = self._post(editor_client, "   ")
        assert "Invalid ISBN" in resp.text
        lookup.assert_not_awaited()
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 0

    def test_stale_location_costs_no_lookup(self, editor_client, db):
        loc_id = _insert_location(db, name="Gone")
        db.execute("DELETE FROM locations WHERE id = ?", (loc_id,))
        db.commit()
        with patch("app.routers.items_common._lookup_metadata", new=AsyncMock()) as lookup:
            resp = editor_client.post(
                "/api/books/add",
                data={"isbn": "9780547928227", "media_type": "book",
                      "location_id": str(loc_id)},
            )
        assert resp.status_code == 200
        assert "data-scan-error" in resp.text
        assert f"Location {loc_id} not found" in resp.text
        lookup.assert_not_awaited()
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 0


# ---------------------------------------------------------------------------
# Item edits through the update funnel (issue #54). The edit-form pins scrape
# the rendered form and post it back, changing one field (G36) — a subset
# POST would never exercise the fields the form actually carries. Every pin
# reads the stored row (G31).
# ---------------------------------------------------------------------------


def _rendered_form(client, item_id):
    """Every named control the edit form renders, as a browser would submit it."""
    html = client.get(f"/item/{item_id}/edit").text
    fields = {}
    for m in re.finditer(r'<input type="(?!file|checkbox)[^"]*" id="([^"]+)" name="\1" value="([^"]*)"', html):
        fields[m.group(1)] = m.group(2)
    for m in re.finditer(r'<select id="([^"]+)" name="\1"[^>]*>(.*?)</select>', html, re.S):
        sel = re.search(r'<option value="([^"]*)"[^>]*\bselected\b', m.group(2))
        fields[m.group(1)] = sel.group(1) if sel else ""
    # owned: hidden 0 + checkbox 1 (checked or not)
    fields["owned"] = "1" if re.search(r'name="owned" value="1"[^>]*checked', html) else "0"
    # wishlisted: the same pair; a disabled box does not submit, so the
    # hidden 0 is what the browser sends (G90).
    wish = re.search(r'<input type="checkbox" name="wishlisted" value="1"([^>]*)>', html)
    assert wish, "the edit form must render the wishlist checkbox"
    # Bare attributes only: drop quoted values (the class list carries
    # `disabled:opacity-50`) and bound ones (`:disabled="owned"`).
    attrs = re.sub(r'\s[:@]?[\w:.-]+="[^"]*"', " ", wish.group(1)).split()
    checked = "checked" in attrs and "disabled" not in attrs
    fields["wishlisted"] = "1" if checked else "0"
    return fields, html


def _shelf_state(item_id):
    """(owned, location_id, shelves of every physical copy) of one item."""
    with get_db() as check_db:
        row = check_db.execute(
            "SELECT owned, location_id FROM items WHERE id = ?", (item_id,)).fetchone()
        shelves = [r["location_id"] for r in check_db.execute(
            "SELECT location_id FROM item_copies WHERE item_id = ? ORDER BY copy_number",
            (item_id,))]
    return row["owned"], row["location_id"], shelves


class TestEditFormShelfAndOwnership:
    """The form posts the shelf and `owned` on every save. A save may only
    create a copy when it marks the item owned or changes an owned item's shelf."""

    def _save(self, client, item_id, **changes):
        fields, _ = _rendered_form(client, item_id)
        assert "location_id" in fields and "owned" in fields
        fields.update(changes)
        resp = client.post(f"/api/items/{item_id}", data=fields, follow_redirects=False)
        assert resp.status_code == 303 and "error=" not in resp.headers["location"]
        return fields

    @pytest.mark.parametrize("owned", [0, 1])
    def test_an_unchanged_save_creates_no_copy(self, editor_client, db, owned):
        shelf = _insert_location(db, "Shelf A")
        item_id = _insert_item(db, title="Placed", owned=owned, location_id=shelf)
        db.commit()
        posted = self._save(editor_client, item_id)
        assert (posted["location_id"], posted["owned"]) == (str(shelf), str(owned))
        assert _shelf_state(item_id) == (owned, shelf, [])

    def test_a_new_shelf_on_an_unowned_item_creates_no_copy(self, editor_client, db):
        a, b = _insert_location(db, "Shelf A"), _insert_location(db, "Shelf B")
        item_id = _insert_item(db, title="Wished", owned=0, wishlisted=True, location_id=a)
        db.commit()
        self._save(editor_client, item_id, location_id=str(b))
        assert _shelf_state(item_id) == (0, b, [])

    def test_a_new_shelf_on_an_owned_item_creates_its_copy(self, editor_client, db):
        a, b = _insert_location(db, "Shelf A"), _insert_location(db, "Shelf B")
        item_id = _insert_item(db, title="Owned", owned=1, location_id=a)
        db.commit()
        self._save(editor_client, item_id, location_id=str(b))
        assert _shelf_state(item_id) == (1, b, [b])

    def test_marking_it_owned_creates_one_copy_at_its_shelf(self, editor_client, db):
        shelf = _insert_location(db, "Shelf A")
        item_id = _insert_item(db, title="Bought", owned=0, wishlisted=True, location_id=shelf)
        db.commit()
        self._save(editor_client, item_id, owned="1", wishlisted="0")
        assert _shelf_state(item_id) == (1, shelf, [shelf])
        self._save(editor_client, item_id)
        assert _shelf_state(item_id) == (1, shelf, [shelf])

    def test_an_unchanged_shelf_still_repairs_a_copy_that_disagrees(self, editor_client, db):
        a, b = _insert_location(db, "Shelf A"), _insert_location(db, "Shelf B")
        item_id = _insert_item(db, title="Adrift", owned=1, location_id=a)
        item_copies.insert_copy(db, {
            "item_id": item_id, "copy_number": 1, "location_id": b, "is_primary": 1})
        db.commit()
        self._save(editor_client, item_id)
        assert _shelf_state(item_id) == (1, a, [a])


class TestBulkEditShelfAndOwnership:
    def _bulk(self, client, item_ids, **updates):
        body = client.post(
            "/api/items/bulk-update", json={"item_ids": item_ids, "updates": updates}).json()
        assert body == {"ok": True, "updated": len(item_ids)}

    def test_a_shelf_change_on_an_unowned_item_creates_no_copy(self, admin_client, db):
        a, b = _insert_location(db, "Shelf A"), _insert_location(db, "Shelf B")
        wished = _insert_item(db, title="Wished", isbn=None, owned=0, location_id=a)
        owned = _insert_item(db, title="Owned", isbn=None, owned=1, location_id=a)
        db.commit()
        self._bulk(admin_client, [wished, owned], location_id=b)
        assert _shelf_state(wished) == (0, b, [])
        assert _shelf_state(owned) == (1, b, [b])

    def test_marking_a_mixed_selection_owned(self, admin_client, db):
        shelf = _insert_location(db, "Shelf A")
        wished = _insert_item(db, title="Wished", isbn=None, owned=0, wishlisted=True,
                              location_id=shelf)
        owned = _insert_item(db, title="Owned", isbn=None, owned=1, location_id=shelf)
        db.commit()
        self._bulk(admin_client, [wished, owned], owned=1)
        assert _shelf_state(wished) == (1, shelf, [shelf])
        assert _shelf_state(owned) == (1, shelf, [])

    def test_the_unowned_items_are_read_under_the_write_lock(self, admin_client, db, monkeypatch):
        """G18: a rival cannot change `owned` between that read and the write."""
        from app.routers import items as items_router
        from tests.test_intake import _install_lock_probe

        item_id = _insert_item(db, title="Wished", owned=0)
        db.commit()
        probe_results = []
        _install_lock_probe(
            monkeypatch, items_router,
            lambda sql: "FROM items_live" in sql and "owned = 0" in sql, probe_results)
        self._bulk(admin_client, [item_id], owned=1)
        assert probe_results, "the read never ran, so the probe did not fire"
        assert all(r.startswith("locked") for r in probe_results), probe_results


class TestEditFormValueFunnel:
    def _post(self, client, item_id, **changes):
        fields, _ = _rendered_form(client, item_id)
        fields.update(changes)
        return client.post(f"/api/items/{item_id}", data=fields, follow_redirects=False)

    def _row(self, item_id, *cols):
        with get_db() as check_db:
            return check_db.execute(
                f"SELECT {', '.join(cols)} FROM items WHERE id = ?", (item_id,)
            ).fetchone()

    def test_editing_isbn_to_isbn10_stores_the_canonical_pair(self, editor_client, db):
        """The #54 edit repro."""
        item_id = _insert_item(db, title="Edit Pair", isbn="9780000000026", isbn10="0000000027")
        db.commit()
        resp = self._post(editor_client, item_id, isbn="054792822X")
        assert resp.status_code == 303
        assert resp.headers["location"].startswith(f"/item/{item_id}")
        row = self._row(item_id, "isbn", "isbn10")
        assert (row["isbn"], row["isbn10"]) == ("9780547928227", "054792822X")

    def test_a_dvd_edit_form_carries_watch_words_and_round_trips_status(self, editor_client, db):
        item_id = _insert_item(db, title="Edit DVD", isbn=None, media_type="dvd")
        db.commit()
        _, html = _rendered_form(editor_client, item_id)
        select = re.search(r'<select id="reading_status".*?</select>', html, re.S)
        assert select and ">Want to Watch</option>" in select.group(0)

        resp = self._post(editor_client, item_id, reading_status="read")
        assert resp.status_code == 303
        assert personal_state(db, item_id)["reading_status"] == "read"

    def test_bad_check_digit_redirects_back_with_the_code_and_saves_nothing(self, editor_client, db):
        item_id = _insert_item(db, title="Edit Bad", isbn="9780000000026")
        db.commit()
        resp = self._post(editor_client, item_id, isbn="9780441172710", title="Should Not Save")
        assert resp.status_code == 303
        assert resp.headers["location"] == f"/item/{item_id}/edit?error=invalid_isbn"
        row = self._row(item_id, "title", "isbn")
        assert (row["title"], row["isbn"]) == ("Edit Bad", "9780000000026")

    def test_the_banner_renders_for_the_code_and_not_without_it(self, editor_client, db):
        item_id = _insert_item(db, title="Banner", isbn="9780000000026")
        db.commit()
        with_error = editor_client.get(f"/item/{item_id}/edit?error=invalid_isbn").text
        assert 'data-testid="edit-error"' in with_error
        assert "check digit" in with_error
        without = editor_client.get(f"/item/{item_id}/edit").text
        assert 'data-testid="edit-error"' not in without  # the element, not the words (G69)
        unknown = editor_client.get(f"/item/{item_id}/edit?error=nonsense").text
        assert 'data-testid="edit-error"' not in unknown

    @pytest.mark.parametrize("change,code", [
        ({"media_type": "widget"}, "unknown_media_type"),
        ({"location_id": "999999"}, "unknown_location"),
        ({"platform": "ps9"}, "unknown_platform"),
        ({"disc_format": "laserdisc"}, "invalid_disc_format"),
        ({"reading_status": "done"}, "invalid_reading_status"),
        ({"owned": "2"}, "invalid_owned"),
        ({"wishlisted": "2"}, "invalid_wishlisted"),
        ({"publish_year": "abc"}, "invalid_number"),
    ])
    def test_each_refusal_redirects_with_its_code_and_leaves_the_row(self, editor_client, db, change, code):
        item_id = _insert_item(db, title="Refused", isbn="9780000000026", publish_year=1999)
        db.commit()
        before = dict(self._row(item_id, "title", "isbn", "media_type", "location_id",
                                "platform", "reading_status", "owned", "publish_year"))
        resp = self._post(editor_client, item_id, title="Changed Too", **change)
        assert resp.status_code == 303
        assert resp.headers["location"] == f"/item/{item_id}/edit?error={code}"
        after = dict(self._row(item_id, "title", "isbn", "media_type", "location_id",
                               "platform", "reading_status", "owned", "publish_year"))
        assert after == before
        banner = editor_client.get(resp.headers["location"]).text
        assert 'data-testid="edit-error"' in banner

    def test_a_film_keeps_its_disc_format_through_the_rendered_form(self, editor_client, db):
        film = _insert_item(db, title="Combo Film", isbn=None, upc="012345678905",
                            media_type="dvd", disc_format="bluray,uhd")
        db.commit()
        fields, html = _rendered_form(editor_client, film)
        assert fields["disc_format"] == "bluray,uhd"
        assert self._post(editor_client, film).status_code == 303
        assert self._row(film, "disc_format")["disc_format"] == "bluray,uhd"
        # The label reads best format first; the stored value does not.
        assert "4K UHD + Blu-ray" in html

    def test_a_dormant_disc_format_survives_a_save_and_a_type_round_trip(self, editor_client, db):
        cd = _insert_item(db, title="Dormant", isbn=None, upc="036000291452",
                          media_type="cd", disc_format="dvd,bluray")
        db.commit()
        fields, _ = _rendered_form(editor_client, cd)
        assert fields["disc_format"] == "dvd,bluray"
        assert self._post(editor_client, cd).status_code == 303
        assert self._row(cd, "disc_format")["disc_format"] == "dvd,bluray"
        for media_type in ("dvd", "cd"):
            assert self._post(editor_client, cd, media_type=media_type).status_code == 303
        fields, _ = _rendered_form(editor_client, cd)
        assert fields["disc_format"] == "dvd,bluray"
        assert self._row(cd, "disc_format")["disc_format"] == "dvd,bluray"

    def test_choosing_a_set_stores_it_unspecified_clears_it_and_absence_leaves_it(self, editor_client, db):
        film = _insert_item(db, title="Choose", isbn=None, upc="012345678905", media_type="dvd")
        db.commit()
        assert self._post(editor_client, film, disc_format="uhd,dvd").status_code == 303
        assert self._row(film, "disc_format")["disc_format"] == "dvd,uhd"
        # No such key in the form: left alone (G87).
        resp = editor_client.post(f"/api/items/{film}", data={"title": "Choose"}, follow_redirects=False)
        assert resp.status_code == 303
        assert self._row(film, "disc_format")["disc_format"] == "dvd,uhd"
        assert self._post(editor_client, film, disc_format="").status_code == 303
        assert self._row(film, "disc_format")["disc_format"] is None

    def test_the_bad_format_banner_uses_the_plan_wording(self, editor_client, db):
        film = _insert_item(db, title="Banner Film", isbn=None, upc="012345678905", media_type="dvd")
        db.commit()
        html = editor_client.get(f"/item/{film}/edit?error=invalid_disc_format").text
        assert 'data-testid="edit-error"' in html
        assert "That disc format isn&#39;t one Shelf knows" in html or "That disc format isn't one Shelf knows" in html
        assert "Nothing was saved." in html

    def test_the_item_page_shows_the_set_for_a_film_only(self, editor_client, db):
        combo = _insert_item(db, title="Combo Page", isbn=None, upc="012345678905",
                             media_type="dvd", disc_format="bluray,uhd")
        plain = _insert_item(db, title="Plain Page", isbn=None, upc="036000291452", media_type="dvd")
        cd = _insert_item(db, title="Cd Page", isbn=None, upc="096009311212",
                          media_type="cd", disc_format="dvd")
        db.commit()
        page = editor_client.get(f"/item/{combo}").text
        assert 'data-testid="disc-format"' in page
        assert "4K UHD + Blu-ray" in page
        for other in (plain, cd):
            assert 'data-testid="disc-format"' not in editor_client.get(f"/item/{other}").text

    def test_wishlist_state_round_trips_through_the_rendered_form(self, editor_client, db):
        """G36: the edit page renders a wishlisted row's box checked, and
        posting the form back unchanged leaves the membership alone."""
        from app.services import lists

        item_id = _insert_item(db, title="Round Trip Wish", isbn="9780000000026", owned=0,
                               wishlisted=True)
        neither_id = _insert_item(db, title="Round Trip Neither", isbn="9780000000033", owned=0)
        db.commit()

        fields, html = _rendered_form(editor_client, item_id)
        assert fields["wishlisted"] == "1"
        assert fields["owned"] == "0"
        resp = self._post(editor_client, item_id)
        assert resp.status_code == 303
        assert lists.is_member(db, lists.WISHLIST, item_id)
        assert self._row(item_id, "owned")["owned"] == 0

        fields, _ = _rendered_form(editor_client, neither_id)
        assert fields["wishlisted"] == "0"
        resp = self._post(editor_client, neither_id)
        assert resp.status_code == 303
        assert not lists.is_member(db, lists.WISHLIST, neither_id)
        assert self._row(neither_id, "owned")["owned"] == 0

    def test_refusal_keeps_the_from_key(self, editor_client, db):
        item_id = _insert_item(db, title="From Key", isbn="9780000000026")
        db.commit()
        fields, _ = _rendered_form(editor_client, item_id)
        from app.nav import BACK_TARGETS
        key = next(iter(BACK_TARGETS))
        fields.update({"isbn": "9780441172710", "from": key})
        resp = editor_client.post(f"/api/items/{item_id}", data=fields, follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == f"/item/{item_id}/edit?from={key}&error=invalid_isbn"

    def test_full_round_trip_with_no_change_leaves_every_column(self, editor_client, db):
        loc = _insert_location(db, name="Shelf A")
        item_id = _insert_item(
            db, title="Round Trip", isbn="9780547928227", isbn10="054792822X",
            media_type="book", publisher="Ace", publish_year=1965, page_count=412,
            series_name="Dune Saga", series_position=1.0, location_id=loc,
            reading_status="read", owned=1, language="en", manual_value=12.5,
        )
        db.commit()
        with get_db() as check_db:
            before = dict(check_db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())
            before_state = personal_state(check_db, item_id)
        resp = self._post(editor_client, item_id)
        assert resp.status_code == 303
        with get_db() as check_db:
            after = dict(check_db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())
            after_state = personal_state(check_db, item_id)
        before.pop("updated_at"); after.pop("updated_at")
        # The personal columns are one reader's state, compared through
        # the helper; the physical copies are no longer the record of them.
        for col in before_state:
            before.pop(col); after.pop(col)
        assert after == before
        assert after_state == before_state == {
            "reading_status": "read", "date_started": None, "date_finished": None,
            "hardcover_user_book_id": None, "rating": None,
        }

    def test_legacy_junk_isbn_is_left_alone_until_the_field_is_touched(self, editor_client, db):
        """Older Audiobookshelf syncs stored ASINs in `isbn`. #87: reposting
        the form unchanged no longer bounces on the stale ASIN (it is
        unchanged *and* refused, so it is exempt) — the row only actually
        clears once you touch the field yourself, with isbn10 cleared
        alongside (the docs sentence)."""
        item_id = _insert_item(db, title="ASIN Row", isbn="B00EXAMPLE", isbn10="junk10")
        db.commit()
        resp = self._post(editor_client, item_id)
        assert resp.status_code == 303
        # Not `startswith("/item/<id>")` — the refusal URL satisfies that too
        # (`/item/<id>/edit?error=…`), so the pin would survive the bug.
        assert resp.headers["location"] == f"/item/{item_id}"
        row = self._row(item_id, "isbn", "isbn10")
        assert row["isbn"] == "B00EXAMPLE"
        assert row["isbn10"] == "junk10"

        resp = self._post(editor_client, item_id, isbn="")
        assert resp.status_code == 303
        assert resp.headers["location"].startswith(f"/item/{item_id}")
        row = self._row(item_id, "isbn", "isbn10")
        assert row["isbn"] is None
        assert row["isbn10"] is None

    # #87: the edit form re-posts the stored `isbn`/`upc` verbatim on every
    # save, so a row whose identifier predates the validator used to bounce
    # on *every* edit, even one that never touches the field. INVALID_ISBN
    # is the tree's sanctioned checksum-invalid ISBN-13 literal (G71,
    # already used by the negative pins at lines 1526, 1574 and 1655).
    # INVALID_ISBN_2 and INVALID_UPC/INVALID_UPC_2 are shaped the same way:
    # 13 digits, checksum-invalid, and (for the UPC pair) not a 978/979
    # Bookland prefix.
    INVALID_ISBN = "9780441172710"
    INVALID_ISBN_2 = "9780547928220"
    INVALID_UPC = "1234567890120"
    INVALID_UPC_2 = "1234567890129"

    def test_unchanged_legacy_isbn_does_not_block_an_unrelated_edit(self, editor_client, db):
        """The exemption fires: unchanged AND refused."""
        item_id = _insert_item(db, title="Legacy ISBN Row", isbn=self.INVALID_ISBN)
        db.commit()
        resp = self._post(editor_client, item_id, title="Legacy ISBN Row Renamed")
        assert resp.status_code == 303
        assert resp.headers["location"] == f"/item/{item_id}"
        row = self._row(item_id, "title", "isbn", "isbn10")
        assert row["title"] == "Legacy ISBN Row Renamed"
        assert row["isbn"] == self.INVALID_ISBN
        assert row["isbn10"] is None

    def test_legacy_isbn_row_actually_touching_the_field_is_still_judged(self, editor_client, db):
        """The rule is narrow: it only exempts the *unchanged* value.
        Changing it — even to another invalid value — goes through the
        funnel exactly like any other edit."""
        item_id = _insert_item(db, title="Legacy ISBN Row", isbn=self.INVALID_ISBN)
        db.commit()

        # A different invalid value: refused, nothing stored.
        resp = self._post(editor_client, item_id, isbn=self.INVALID_ISBN_2)
        assert resp.status_code == 303
        assert resp.headers["location"] == f"/item/{item_id}/edit?error=invalid_isbn"
        row = self._row(item_id, "isbn", "isbn10")
        assert row["isbn"] == self.INVALID_ISBN
        assert row["isbn10"] is None

        # A valid ISBN-10: the canonical pair is stored.
        resp = self._post(editor_client, item_id, isbn="054792822X")
        assert resp.status_code == 303
        assert resp.headers["location"].startswith(f"/item/{item_id}")
        row = self._row(item_id, "isbn", "isbn10")
        assert (row["isbn"], row["isbn10"]) == ("9780547928227", "054792822X")

        # Cleared: both columns NULL, and an unrelated title change still lands.
        resp = self._post(editor_client, item_id, isbn="", title="Legacy ISBN Row Cleared")
        assert resp.status_code == 303
        assert resp.headers["location"].startswith(f"/item/{item_id}")
        row = self._row(item_id, "title", "isbn", "isbn10")
        assert row["title"] == "Legacy ISBN Row Cleared"
        assert row["isbn"] is None
        assert row["isbn10"] is None

    def test_valid_isbn_with_stale_isbn10_still_gets_repaired(self, editor_client, db):
        """G71: valid is not consistent — a row can hold a genuinely valid
        ISBN-13 with a stale, wrong `isbn10` (8 such rows in the real DB).
        The ISBN here is NOT refused, so the exemption never fires and an
        unrelated edit still reaches the funnel, which repairs isbn10 from
        the canonical pair."""
        item_id = _insert_item(db, title="Repair Row", isbn="9780547928227", isbn10="0000000000")
        db.commit()
        resp = self._post(editor_client, item_id, title="Repair Row Renamed")
        assert resp.status_code == 303
        assert resp.headers["location"].startswith(f"/item/{item_id}")
        row = self._row(item_id, "title", "isbn", "isbn10")
        assert row["title"] == "Repair Row Renamed"
        assert (row["isbn"], row["isbn10"]) == ("9780547928227", "054792822X")

    def test_unchanged_legacy_upc_does_not_block_an_unrelated_edit(self, editor_client, db):
        """Same #87 exemption, on the UPC side."""
        item_id = _insert_item(db, title="Legacy UPC Row", isbn=None, upc=self.INVALID_UPC)
        db.commit()
        resp = self._post(editor_client, item_id, title="Legacy UPC Row Renamed")
        assert resp.status_code == 303
        assert resp.headers["location"] == f"/item/{item_id}"
        row = self._row(item_id, "title", "upc")
        assert row["title"] == "Legacy UPC Row Renamed"
        assert row["upc"] == self.INVALID_UPC

        # Changed to another invalid UPC: refused, nothing stored (the
        # narrow rule — touching the field re-enters the validator).
        resp = self._post(editor_client, item_id, upc=self.INVALID_UPC_2)
        assert resp.status_code == 303
        assert resp.headers["location"] == f"/item/{item_id}/edit?error=invalid_upc"
        row = self._row(item_id, "upc")
        assert row["upc"] == self.INVALID_UPC


class TestEditFormLegacyInvalidIdentifierNote:
    """#87 T2: the edit form marks a stored isbn/upc that the T1 exemption
    keeps as-is, so the silent pass-through is visible to the editor."""

    def test_isbn_note_renders_for_a_legacy_invalid_isbn(self, editor_client, db):
        item_id = _insert_item(db, title="Legacy ISBN Note",
                               isbn=TestEditFormValueFunnel.INVALID_ISBN)
        db.commit()
        html = editor_client.get(f"/item/{item_id}/edit").text
        assert 'data-testid="isbn-stored-invalid"' in html

    def test_isbn_note_absent_for_a_valid_isbn(self, editor_client, db):
        item_id = _insert_item(db, title="Valid ISBN Note", isbn="9780547928227")
        db.commit()
        html = editor_client.get(f"/item/{item_id}/edit").text
        assert 'data-testid="isbn-stored-invalid"' not in html  # the element, not the words (G69)

    def test_isbn_note_absent_for_an_empty_isbn(self, editor_client, db):
        item_id = _insert_item(db, title="Empty ISBN Note", isbn=None)
        db.commit()
        html = editor_client.get(f"/item/{item_id}/edit").text
        assert 'data-testid="isbn-stored-invalid"' not in html

    def test_upc_note_renders_for_a_legacy_invalid_upc(self, editor_client, db):
        item_id = _insert_item(db, title="Legacy UPC Note", isbn=None,
                               upc=TestEditFormValueFunnel.INVALID_UPC)
        db.commit()
        html = editor_client.get(f"/item/{item_id}/edit").text
        assert 'data-testid="upc-stored-invalid"' in html

    def test_upc_note_absent_for_a_valid_upc(self, editor_client, db):
        item_id = _insert_item(db, title="Valid UPC Note", isbn=None, upc="078073003501")
        db.commit()
        html = editor_client.get(f"/item/{item_id}/edit").text
        assert 'data-testid="upc-stored-invalid"' not in html

    def test_upc_note_absent_for_an_empty_upc(self, editor_client, db):
        item_id = _insert_item(db, title="Empty UPC Note", isbn=None, upc=None)
        db.commit()
        html = editor_client.get(f"/item/{item_id}/edit").text
        assert 'data-testid="upc-stored-invalid"' not in html


class TestRefusedEditSaveLeavesTheCoverAlone:
    """#127: a refused edit save must not write the uploaded cover — the
    existing file stays byte-identical and no new file appears."""

    OLD = b"\xff\xd8\xff" + b"old-cover" * 40
    NEW = b"\xff\xd8\xff" + b"new-cover" * 50

    def _cover(self, item_id):
        import app.config
        return app.config.COVERS_DIR / f"{item_id}.jpg"

    def _seed_cover(self, db, item_id):
        path = self._cover(item_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.OLD)
        db.execute("UPDATE items SET cover_path = ? WHERE id = ?", (f"covers/{item_id}.jpg", item_id))
        db.commit()

    def _post(self, client, item_id, data=None, **changes):
        if data is None:
            data, _ = _rendered_form(client, item_id)
            data.update(changes)
        return client.post(f"/api/items/{item_id}", data=data,
                           files={"cover": ("c.jpg", io.BytesIO(self.NEW), "image/jpeg")},
                           follow_redirects=False)

    def _row(self, item_id):
        with get_db() as check_db:
            return check_db.execute(
                "SELECT title, cover_path FROM items WHERE id = ?", (item_id,)
            ).fetchone()

    def _assert_refused_untouched(self, resp, item_id, code):
        assert resp.status_code == 303
        assert resp.headers["location"] == f"/item/{item_id}/edit?error={code}"
        assert self._cover(item_id).read_bytes() == self.OLD
        assert self._row(item_id)["cover_path"] == f"covers/{item_id}.jpg"

    def test_invalid_isbn_keeps_the_existing_cover(self, editor_client, db):
        item_id = _insert_item(db, title="Cover ISBN", isbn="9780000000026")
        self._seed_cover(db, item_id)
        resp = self._post(editor_client, item_id, isbn=TestEditFormValueFunnel.INVALID_ISBN)
        self._assert_refused_untouched(resp, item_id, "invalid_isbn")

    def test_invalid_upc_keeps_the_existing_cover(self, editor_client, db):
        item_id = _insert_item(db, title="Cover UPC", isbn=None, upc="078073003501", media_type="dvd")
        self._seed_cover(db, item_id)
        resp = self._post(editor_client, item_id, upc=TestEditFormValueFunnel.INVALID_UPC)
        self._assert_refused_untouched(resp, item_id, "invalid_upc")

    def test_funnel_refusal_keeps_the_existing_cover(self, editor_client, db):
        item_id = _insert_item(db, title="Cover Location", isbn="9780000000026")
        self._seed_cover(db, item_id)
        resp = self._post(editor_client, item_id, location_id="999999")
        self._assert_refused_untouched(resp, item_id, "unknown_location")

    def test_refusal_on_a_coverless_row_writes_no_file(self, editor_client, db):
        item_id = _insert_item(db, title="No Cover", isbn="9780000000026")
        db.commit()
        resp = self._post(editor_client, item_id, isbn=TestEditFormValueFunnel.INVALID_ISBN)
        assert resp.headers["location"] == f"/item/{item_id}/edit?error=invalid_isbn"
        assert not self._cover(item_id).exists()
        assert self._row(item_id)["cover_path"] is None

    def test_stale_form_for_a_trashed_item_writes_no_file(self, editor_client, db):
        from app.services.item_write import trash_item
        item_id = _insert_item(db, title="Trashed", isbn="9780000000026")
        trash_item(db, item_id)
        db.commit()
        resp = self._post(editor_client, item_id, data={"title": "Stale"})
        assert resp.status_code == 404
        assert not self._cover(item_id).exists()

    def test_a_successful_save_writes_the_cover(self, editor_client, db):
        item_id = _insert_item(db, title="Cover Saved", isbn="9780000000026")
        self._seed_cover(db, item_id)
        resp = self._post(editor_client, item_id, title="Cover Saved 2")
        assert resp.headers["location"] == f"/item/{item_id}"
        assert self._cover(item_id).read_bytes() == self.NEW
        row = self._row(item_id)
        assert (row["title"], row["cover_path"]) == ("Cover Saved 2", f"covers/{item_id}.jpg")

    def test_a_failed_cover_write_rolls_the_row_back(self, editor_client, db):
        item_id = _insert_item(db, title="Rollback", isbn="9780000000026")
        db.commit()
        with patch("app.services.covers.write_uploaded_cover", side_effect=OSError("disk full")):
            with pytest.raises(OSError):
                self._post(editor_client, item_id, title="Should Roll Back")
        row = self._row(item_id)
        assert (row["title"], row["cover_path"]) == ("Rollback", None)


class TestBulkUpdateValueFunnel:
    def _ids(self, db, n=3):
        ids = [_insert_item(db, title=f"Bulk {i}", isbn=None) for i in range(n)]
        db.commit()
        return ids

    def test_unknown_media_type_moves_nothing(self, admin_client, db):
        ids = self._ids(db)
        resp = admin_client.post("/api/items/bulk-update",
                                 json={"item_ids": ids, "updates": {"media_type": "widget"}})
        body = resp.json()
        assert body["ok"] is False
        assert "widget" in body["message"]
        for i in ids:
            assert db.execute("SELECT media_type FROM items WHERE id = ?", (i,)).fetchone()["media_type"] == "book"

    def test_unknown_location_moves_nothing(self, admin_client, db):
        ids = self._ids(db)
        resp = admin_client.post("/api/items/bulk-update",
                                 json={"item_ids": ids, "updates": {"location_id": 999999}})
        assert resp.json()["ok"] is False
        for i in ids:
            assert db.execute("SELECT location_id FROM items WHERE id = ?", (i,)).fetchone()["location_id"] is None

    def test_valid_location_moves_every_id_and_stamps_updated_at(self, admin_client, db):
        ids = self._ids(db)
        loc = _insert_location(db, name="Bulk Target")
        for i in ids:
            db.execute("UPDATE items SET updated_at = '2000-01-01 00:00:00' WHERE id = ?", (i,))
        db.commit()
        resp = admin_client.post("/api/items/bulk-update",
                                 json={"item_ids": ids, "updates": {"location_id": loc}})
        assert resp.json() == {"ok": True, "updated": 3}
        for i in ids:
            row = db.execute("SELECT location_id, updated_at FROM items WHERE id = ?", (i,)).fetchone()
            assert row["location_id"] == loc
            assert row["updated_at"] != "2000-01-01 00:00:00"


class TestMergeValueFunnel:
    def test_primary_gains_a_valid_isbn_and_its_derived_isbn10(self, admin_client, db):
        keep = _insert_item(db, title="Keep", isbn=None)
        other = _insert_item(db, title="Other", isbn="9780547928227", isbn10=None)
        db.commit()
        resp = admin_client.post("/api/items/merge", json={"keep_id": keep, "merge_ids": [other]})
        assert resp.json() == {"ok": True, "merged": 1}
        row = db.execute("SELECT isbn, isbn10 FROM items WHERE id = ?", (keep,)).fetchone()
        assert (row["isbn"], row["isbn10"]) == ("9780547928227", "054792822X")
        assert db.execute("SELECT 1 FROM items WHERE id = ?", (other,)).fetchone() is None

    def test_junk_isbn_refuses_the_merge_and_keeps_both_rows(self, admin_client, db):
        keep = _insert_item(db, title="Keep", isbn=None)
        other = _insert_item(db, title="Other", isbn="B00EXAMPLE")
        db.commit()
        resp = admin_client.post("/api/items/merge", json={"keep_id": keep, "merge_ids": [other]})
        body = resp.json()
        assert body["ok"] is False
        # The message names the offending row, not just the offending value
        # (test-drive Observation 5) — a multi-row merge stops on the first bad
        # one and otherwise gives no way to tell which item carried it.
        assert body["message"] == f'Cannot merge "Other" (#{other}): Invalid ISBN: B00EXAMPLE'
        assert body["item_id"] == other
        assert db.execute("SELECT isbn FROM items WHERE id = ?", (keep,)).fetchone()["isbn"] is None
        assert db.execute("SELECT 1 FROM items WHERE id = ?", (other,)).fetchone() is not None


class TestMergeDiscFormat:
    def _merge(self, admin_client, db, keep_fmt, other_fmt):
        keep = _insert_item(db, title="Film", isbn=None, media_type="dvd", disc_format=keep_fmt)
        other = _insert_item(db, title="Film", isbn=None, media_type="dvd", disc_format=other_fmt)
        db.commit()
        resp = admin_client.post("/api/items/merge", json={"keep_id": keep, "merge_ids": [other]})
        assert resp.json() == {"ok": True, "merged": 1}
        return db.execute("SELECT disc_format FROM items WHERE id = ?", (keep,)).fetchone()[0]

    def test_an_unspecified_kept_film_takes_the_others_set(self, admin_client, db):
        assert self._merge(admin_client, db, None, "bluray,uhd") == "bluray,uhd"

    def test_a_kept_format_is_never_joined_with_the_others(self, admin_client, db):
        assert self._merge(admin_client, db, "dvd", "bluray") == "dvd"


class TestMergeDigitization:
    def _merge(self, admin_client, db, kept, *others):
        def seed(pair):
            state, note = pair
            return _insert_item(db, title="Disc", isbn=None, media_type="cd",
                                digitization=state, digitization_note=note)
        keep = seed(kept)
        ids = [seed(o) for o in others]
        db.commit()
        resp = admin_client.post("/api/items/merge", json={"keep_id": keep, "merge_ids": ids})
        assert resp.json() == {"ok": True, "merged": len(ids)}
        row = db.execute("SELECT digitization, digitization_note FROM items WHERE id = ?",
                         (keep,)).fetchone()
        return tuple(row)

    def test_a_kept_item_with_neither_half_takes_both(self, admin_client, db):
        assert self._merge(admin_client, db, (None, None), ("verified", "disc 2")) == ("verified", "disc 2")

    def test_a_kept_item_with_only_a_note_keeps_exactly_that(self, admin_client, db):
        assert self._merge(admin_client, db, (None, "mine"), ("done", "theirs")) == (None, "mine")

    def test_a_kept_item_with_only_a_state_keeps_exactly_that(self, admin_client, db):
        assert self._merge(admin_client, db, ("skipped", None), ("done", "theirs")) == ("skipped", None)

    def test_with_two_merged_rows_the_first_pair_wins_whole(self, admin_client, db):
        got = self._merge(admin_client, db, (None, None), (None, "only a note"), ("done", "second"))
        assert got == (None, "only a note")


class TestReadingStatusValueFunnel:
    def test_out_of_domain_status_is_a_400_and_stores_nothing(self, admin_client, db):
        item_id = _insert_item(db, title="Status", isbn=None, reading_status="reading")
        db.commit()
        resp = admin_client.post(f"/api/items/{item_id}/reading-status", data={"status": "done"})
        assert resp.status_code == 400
        assert "done" in resp.text
        assert personal_state(db, item_id)["reading_status"] == "reading"

    def test_blank_status_still_clears(self, admin_client, db):
        item_id = _insert_item(db, title="Status", isbn=None, reading_status="reading",
                               date_started="2024-01-01")
        db.commit()
        resp = admin_client.post(f"/api/items/{item_id}/reading-status", data={"status": ""})
        assert resp.status_code == 200
        row = personal_state(db, item_id)
        assert row["reading_status"] is None
        assert row["date_started"] is None


class TestManualAddEntryPoints:
    """T7 — links to the /scan?add=manual panel from Home and the item page."""

    def test_home_offers_add_by_hand_for_admin(self, admin_client):
        html = admin_client.get("/").text
        assert 'href="/scan?add=manual"' in html
        assert "Add by hand" in html

    def test_home_offers_add_by_hand_for_editor(self, editor_client):
        html = editor_client.get("/").text
        assert 'href="/scan?add=manual"' in html
        assert "Add by hand" in html

    def test_home_does_not_offer_add_by_hand_for_viewer(self, viewer_client):
        html = viewer_client.get("/").text
        assert "Add by hand" not in html
        assert 'href="/scan?add=manual"' not in html

    def test_item_page_offers_add_another_like_this_for_editor(self, editor_client, db):
        item_id = _insert_item(db, title="Manual Add Entry Point Book", isbn="9789000011124")
        db.commit()

        resp = editor_client.get(f"/item/{item_id}")
        assert resp.status_code == 200
        assert f'href="/scan?add=manual&from={item_id}"' in resp.text
        assert "Add another like this" in resp.text

    def test_item_page_does_not_offer_add_another_like_this_for_viewer(self, viewer_client, db):
        item_id = _insert_item(db, title="Manual Add Entry Point Viewer Book", isbn="9789000011131")
        db.commit()

        resp = viewer_client.get(f"/item/{item_id}")
        assert resp.status_code == 200
        assert "Add another like this" not in resp.text
        assert "/scan?add=manual" not in resp.text

    def test_home_and_item_page_never_say_add_a_copy(self, admin_client, db):
        item_id = _insert_item(db, title="Add A Copy Wording Book", isbn="9789000011148")
        db.commit()

        assert "Add a copy" not in admin_client.get("/").text
        assert "Add a copy" not in admin_client.get(f"/item/{item_id}").text


class TestTheRetiredKidsBookAliasOnEdit:
    """The edit route canonicalises before its UPC-conflict read, which keys
    on `media_type`. A raw retired value would miss a conflicting row stored
    under `book` and hand the collision to the database.

    Both pins here are on the **outcome**, and both stay green with the
    canonicalisation removed: the write funnel canonicalises anyway, and
    this route already catches the resulting IntegrityError as a handled
    refusal. What the earlier canonicalisation buys is the *right* refusal —
    the conflict card naming the row — instead of the race handler. The
    discriminating pin for the alias being wired at all is in
    `tests/test_manual_add_boundaries.py`, on a route with no such net.
    """

    def test_editing_to_kids_book_stores_a_book(self, editor_client, db):
        item_id = _insert_item(db, title="A Book", isbn="9789000030019")
        db.execute("COMMIT")

        resp = editor_client.post(
            f"/api/items/{item_id}", data={"media_type": "kids_book"}
        )

        assert resp.status_code in (200, 303)
        assert db.execute(
            "SELECT media_type FROM items WHERE id = ?", (item_id,)
        ).fetchone()["media_type"] == "book"

    def test_the_upc_conflict_guard_sees_the_canonical_type(
        self, editor_client, db
    ):
        upc = "0012345678905"
        _insert_item(db, title="Owner Of The Barcode", isbn=None, upc=upc,
                     media_type="book")
        item_id = _insert_item(db, title="Editing This", isbn="9789000030026")
        db.execute("COMMIT")

        resp = editor_client.post(
            f"/api/items/{item_id}",
            data={"media_type": "kids_book", "upc": upc},
        )

        assert resp.status_code in (200, 303)
        assert db.execute(
            "SELECT COUNT(*) AS c FROM items WHERE upc = ? AND media_type = 'book'",
            (upc,),
        ).fetchone()["c"] == 1, (
            "the conflict must be caught, leaving the original owner alone"
        )


class TestScanAddIntegrityErrorGuard:
    """F-BUG-1 (review 2026-09-23): the ISBN scan-add and title-search-add
    paths saved through `_save_item` with no `sqlite3.IntegrityError` catch,
    unlike the UPC path (`items_common._scan_upc`, see
    `TestScanIntegrityErrorGuard` in test_scan_upc_enrichment.py) and Photo
    Intake (`intake.py`). A rival insert landing during this request's own
    metadata lookup — a double submit, or two devices scanning the same
    ISBN — tripped `UNIQUE(isbn, media_type)` as an uncaught 500 instead of
    the duplicate card the pre-check above already knows how to render."""

    ISBN13 = "9780000009005"

    def _race_during_lookup(self, monkeypatch, media_type="book", title="Raced In",
                             **rival_kwargs):
        async def lookup(isbn13, hc_token, client, *, google_api_key=None):
            # The rival writer commits on a separate connection, inside the
            # window this request's own lookup occupies — exactly the
            # `TestScanIntegrityErrorGuard._race_during_lookup` shape.
            with get_db() as rival:
                _insert_item(rival, title=title, isbn=isbn13, media_type=media_type,
                             **rival_kwargs)
            return {"title": "Winner", "authors": None}, "openlibrary", {}, None

        monkeypatch.setattr(items_common, "_lookup_metadata", lookup)

    def test_scan_add_reports_duplicate_not_500(self, editor_client, db, monkeypatch):
        self._race_during_lookup(monkeypatch)

        resp = editor_client.post(
            "/api/scan", data={"isbn": self.ISBN13, "media_type": "book", "mode": "add"},
        )

        assert resp.status_code == 200
        assert "duplicate" in resp.text.lower()
        assert db.execute(
            "SELECT COUNT(*) c FROM items WHERE isbn = ?", (self.ISBN13,)
        ).fetchone()["c"] == 1

    def test_scan_add_promotes_a_wishlisted_row_that_lands_during_the_race(
        self, editor_client, db, monkeypatch
    ):
        """The pre-check promotes a wishlisted row it finds before the
        lookup starts (#125); the race catch must apply the same rule to
        one that lands during it, not just report it as a plain
        duplicate — G100's "apply the transition at every guard"."""
        self._race_during_lookup(monkeypatch, owned=0, wishlisted=True)

        resp = editor_client.post(
            "/api/scan", data={"isbn": self.ISBN13, "media_type": "book", "mode": "add"},
        )

        assert resp.status_code == 200
        assert "Now owned" in resp.text
        row = db.execute(
            "SELECT owned FROM items WHERE isbn = ?", (self.ISBN13,)
        ).fetchone()
        assert row["owned"] == 1

    def test_scan_add_in_wishlist_mode_does_not_promote_the_raced_in_row(
        self, editor_client, db, monkeypatch
    ):
        """A wishlist-mode scan must never promote, even a row that lands
        owned during the race — the same `mode != "wishlist"` gate the
        pre-check applies."""
        self._race_during_lookup(monkeypatch)  # owned=1 (default), not wishlisted

        resp = editor_client.post(
            "/api/scan", data={"isbn": self.ISBN13, "media_type": "book", "mode": "wishlist"},
        )

        assert resp.status_code == 200
        assert "duplicate" in resp.text.lower()
        row = db.execute(
            "SELECT owned FROM items WHERE isbn = ?", (self.ISBN13,)
        ).fetchone()
        assert row["owned"] == 1, "the rival's own ownership must be left alone"

    def test_book_search_add_reports_duplicate_not_500(self, editor_client, db, monkeypatch):
        self._race_during_lookup(monkeypatch)

        resp = editor_client.post(
            "/api/books/add", data={"isbn": self.ISBN13, "media_type": "book"},
        )

        assert resp.status_code == 200
        assert "duplicate" in resp.text.lower()
        assert db.execute(
            "SELECT COUNT(*) c FROM items WHERE isbn = ?", (self.ISBN13,)
        ).fetchone()["c"] == 1
