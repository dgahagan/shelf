"""Shelf refuses a database that a newer release has migrated.

An older release does not know what a newer migration changed, so it must not
write to that database. These tests never use the `db` fixture: it holds a
connection open, and a `-wal` file would then exist for the wrong reason.
"""

import logging
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from app import config, database
from app.crypto import encrypt_backup
from tests.conftest import _insert_item

APP_DIR = Path(__file__).resolve().parent.parent
SUPPORTED = max(v for v, _, _ in database.MIGRATIONS)
NEWER = SUPPORTED + 1

# No background worker or scheduled lookup, so a red run calls nothing out.
NO_WORKERS = {
    "SHELF_DISABLE_COVER_ENRICH": "1",
    "SHELF_DISABLE_PRICE_ALERTS": "1",
    "SHELF_DISABLE_RELEASE_RADAR": "1",
}


def _newest(path) -> int | None:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]


def _siblings(path) -> list[str]:
    """Journal files SQLite left beside the database."""
    return sorted(p.name for p in path.parent.glob(path.name + "-*"))


def _make_newer(path, journal_mode="WAL"):
    """Mark the database at `path` as one release ahead, and shut it down cleanly."""
    with closing(sqlite3.connect(path)) as conn:
        mode = conn.execute(f"PRAGMA journal_mode={journal_mode}").fetchone()[0]
        assert mode == journal_mode.lower()
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, 'from a newer release')",
            (NEWER,),
        )
        conn.commit()
    assert _siblings(path) == []


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    """A path with no database yet. The suite's autouse fixture has already
    built one at the usual path."""
    path = tmp_path / "own" / "shelf.db"
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    return path


@pytest.fixture
def current_db(db_path):
    """Path of a database at this release's version, with no connection open."""
    database.init_db()
    assert _newest(db_path) == SUPPORTED
    return db_path


# --- Refused -----------------------------------------------------------------


@pytest.mark.parametrize("journal_mode", ["WAL", "DELETE"])
def test_newer_database_is_refused_and_left_byte_identical(current_db, journal_mode):
    """DELETE is the case that sees a `get_db()` before the check: it sets WAL,
    which rewrites the file header."""
    _make_newer(current_db, journal_mode)
    before = current_db.read_bytes()

    with pytest.raises(database.NewerDatabaseError) as caught:
        database.init_db()

    assert (caught.value.found, caught.value.supported) == (NEWER, SUPPORTED)
    assert f"database version {NEWER};" in str(caught.value)
    assert f"supports up to {SUPPORTED})" in str(caught.value)
    assert current_db.read_bytes() == before
    assert _siblings(current_db) == []


def test_app_does_not_start_on_a_newer_database(current_db, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    for name, value in NO_WORKERS.items():
        monkeypatch.setenv(name, value)
    _make_newer(current_db)

    with pytest.raises(database.NewerDatabaseError):
        with TestClient(app):
            pass


def test_warning_logged_during_import_does_not_write_before_the_check(current_db):
    """An invalid SHELF_SESSION_DAYS logs a warning while `app.main` imports
    `app.config`. If the SQLite log handler is attached by then, the warning
    becomes a row in the database that startup is about to refuse."""
    _make_newer(current_db)
    before = current_db.read_bytes()

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import asyncio, app.main as m\n"
            "async def start():\n"
            "    async with m.lifespan(m.app):\n"
            "        pass\n"
            "asyncio.run(start())\n",
        ],
        env={
            **os.environ,
            **NO_WORKERS,
            "DATA_DIR": str(current_db.parent),
            "SHELF_SESSION_DAYS": "abc",
        },
        cwd=APP_DIR, capture_output=True, text=True, timeout=120,
    )

    assert result.returncode != 0
    assert "SHELF_SESSION_DAYS='abc' is not an integer" in result.stderr
    assert str(database.NewerDatabaseError(NEWER, SUPPORTED)) in result.stderr
    assert current_db.read_bytes() == before
    assert _siblings(current_db) == []


# --- Accepted ----------------------------------------------------------------


def test_missing_database_is_created(db_path):
    assert not db_path.exists()
    database.init_db()
    assert _newest(db_path) == SUPPORTED


@pytest.mark.parametrize("drop_table", [False, True], ids=["empty-table", "no-table"])
def test_database_from_before_version_tracking_is_migrated(db_path, drop_table):
    db_path.parent.mkdir()
    with closing(sqlite3.connect(db_path)) as conn:
        conn.executescript(database.SCHEMA)
        if drop_table:
            conn.execute("DROP TABLE schema_version")
        else:
            assert conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 0
        conn.commit()

    database.init_db()

    assert _newest(db_path) == SUPPORTED


def test_current_database_starts_again(current_db):
    database.init_db()
    assert _newest(current_db) == SUPPORTED


def test_older_database_passes_the_check():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY, description TEXT)")
        conn.executemany(
            "INSERT INTO schema_version VALUES (?, ?)",
            [(v, d) for v, d, _ in database.MIGRATIONS if v < SUPPORTED],
        )
        assert database.refuse_newer_schema(conn) is None


def test_database_with_a_hot_rollback_journal_still_starts(current_db):
    """A crash can leave a rollback journal that SQLite must replay. A
    `mode=ro` connection cannot do that, so it would refuse a healthy database."""
    with closing(sqlite3.connect(current_db)) as conn:
        assert conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete"
        conn.executemany(
            "INSERT INTO log_entries (timestamp, level, module, message) VALUES ('t', 'INFO', 'hot', ?)",
            [("a" * 500,)] * 4000,
        )
        conn.commit()

    # A two-page cache spills the uncommitted update into the file, and
    # os._exit skips the rollback, as a crash does.
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, sqlite3, sys\n"
            "conn = sqlite3.connect(sys.argv[1])\n"
            "conn.execute('PRAGMA cache_size=2')\n"
            "conn.execute('PRAGMA cache_spill=1')\n"
            "conn.execute(\"UPDATE log_entries SET message = 'uncommitted' || message WHERE module = 'hot'\")\n"
            "os._exit(0)\n",
            str(current_db),
        ],
        check=True, timeout=60,
    )
    assert _siblings(current_db) == [current_db.name + "-journal"]
    with closing(sqlite3.connect(f"file:{current_db}?mode=ro", uri=True)) as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("SELECT MAX(version) FROM schema_version").fetchone()

    database.init_db()

    with closing(sqlite3.connect(current_db)) as conn:
        messages = conn.execute("SELECT message FROM log_entries WHERE module = 'hot'").fetchall()
    assert messages == [("a" * 500,)] * 4000


# --- Restore -----------------------------------------------------------------

PASSPHRASE = "hunter2"
KEPT = "Added after the backup"


def _download_backup(client, path):
    """Save a backup at `path`, then add an item that only the live database has."""
    resp = client.get("/api/settings/backup")
    assert resp.status_code == 200
    path.write_bytes(resp.content)
    with database.get_db() as conn:
        _insert_item(conn, title=KEPT)


def _restore(client, content):
    resp = client.post(
        "/api/settings/restore",
        files={"file": ("backup.db", content, "application/octet-stream")},
        data={"passphrase": PASSPHRASE},
    )
    assert resp.status_code == 200
    return resp.json()


def _live(sql):
    with closing(sqlite3.connect(config.DATABASE_PATH)) as conn:
        return conn.execute(sql).fetchall()


def _live_has_kept_item():
    return _live(f"SELECT COUNT(*) FROM items WHERE title = '{KEPT}'") == [(1,)]


def _folder():
    """Every name in the data folder but the live database's own side files."""
    live = {config.DATABASE_PATH.name + side for side in ("-wal", "-shm", "-journal")}
    return sorted(p.name for p in config.DATA_DIR.iterdir() if p.name not in live)


@pytest.mark.parametrize(
    "journal_mode, encrypted",
    [("DELETE", False), ("DELETE", True), ("WAL", False)],
    ids=["plain", "encrypted", "wal"],
)
def test_restore_refuses_a_newer_backup_and_changes_nothing(
    admin_client, tmp_path, journal_mode, encrypted
):
    backup = tmp_path / "backup.db"
    _download_backup(admin_client, backup)
    _make_newer(backup, journal_mode)
    content = backup.read_bytes()
    if encrypted:
        content = encrypt_backup(content, PASSPHRASE)
    versions = _live("SELECT id, token_version FROM users ORDER BY id")
    assert versions
    before = _folder()

    data = _restore(admin_client, content)

    assert _live_has_kept_item()
    assert _live("SELECT id, token_version FROM users ORDER BY id") == versions
    assert _newest(config.DATABASE_PATH) == SUPPORTED
    assert data == {
        "ok": False,
        "message": (
            "This backup was made by a newer version of Shelf "
            f"(database version {NEWER}; this version supports up to {SUPPORTED}). "
            "Update Shelf, then restore it."
        ),
    }
    # A refused session would redirect to the login page, which also answers 200.
    assert admin_client.get("/browse", follow_redirects=False).status_code == 200
    assert _folder() == before


@pytest.mark.parametrize("journal_mode", ["DELETE", "WAL"], ids=["plain", "wal"])
def test_restore_refuses_a_malformed_version_table(admin_client, tmp_path, journal_mode):
    """The WAL case also pins that no side file of the upload is left."""
    backup = tmp_path / "backup.db"
    _download_backup(admin_client, backup)
    with closing(sqlite3.connect(backup)) as conn:
        mode = conn.execute(f"PRAGMA journal_mode={journal_mode}").fetchone()[0]
        assert mode == journal_mode.lower()
        conn.execute("DROP TABLE schema_version")
        conn.execute("CREATE TABLE schema_version (description TEXT)")
        conn.commit()
    before = _folder()

    data = _restore(admin_client, backup.read_bytes())

    assert _live_has_kept_item()
    assert data == {
        "ok": False,
        "message": "Invalid database file — must be a valid Shelf SQLite database",
    }
    assert _folder() == before


def test_restore_accepts_the_same_backup_unmodified(admin_client, tmp_path):
    """So the refusals above come from the version table, not from the upload."""
    backup = tmp_path / "backup.db"
    _download_backup(admin_client, backup)
    assert _live_has_kept_item()

    data = _restore(admin_client, backup.read_bytes())

    assert data["ok"] is True, data
    assert not _live_has_kept_item()


# --- The log handler ---------------------------------------------------------


def test_app_logger_has_one_sqlite_handler():
    """Attached at import, not in the lifespan: much of the suite uses the app
    without starting it."""
    import app.main  # noqa: F401
    from app.log_handler import SQLiteHandler

    handlers = logging.getLogger("app").handlers
    assert sum(isinstance(h, SQLiteHandler) for h in handlers) == 1
