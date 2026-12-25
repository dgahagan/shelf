"""`prepare_database(path)` and `get_db(path)` work on a named file.

A restore migrates the uploaded backup before it replaces the library, so the
schema setup must reach that file and nothing else. These tests never use the
`db` fixture: it holds a connection to the live database open, and a `-wal`
file would then exist for the wrong reason.
"""

import logging
import sqlite3
from contextlib import closing

import pytest

from app import database
from tests.conftest import _insert_item
from tests.legacy_v78 import LAST, build_v78

SUPPORTED = max(v for v, _, _ in database.MIGRATIONS)


def _versions(path) -> set[int]:
    with closing(sqlite3.connect(path)) as conn:
        return {r[0] for r in conn.execute("SELECT version FROM schema_version")}


def _titles(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT title FROM items ORDER BY id")]


def _folder(path) -> dict[str, bytes]:
    """Every file beside `path`, itself included, with its bytes."""
    return {p.name: p.read_bytes() for p in path.parent.iterdir() if p.is_file()}


@pytest.fixture
def live(tmp_path, monkeypatch):
    """A live database at this release's version with one book, cleanly closed."""
    path = tmp_path / "live" / "shelf.db"
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    database.init_db()
    with database.get_db() as conn:
        _insert_item(conn, title="Live Book")
    return path


@pytest.fixture
def old(tmp_path):
    """A database at version 78, in another folder.

    Its `kids_book` row makes the setup run the step that needs the household
    scope and returns a log line of its own.
    """
    path = tmp_path / "other" / "backup.db"
    path.parent.mkdir()
    with closing(build_v78(path)) as conn:
        conn.execute("INSERT INTO items (title, media_type) VALUES ('Old Book', 'kids_book')")
        conn.commit()
    assert max(_versions(path)) == LAST
    return path


def test_the_named_file_is_migrated_and_the_live_one_is_untouched(live, old):
    before = _folder(live)
    assert list(before) == ["shelf.db"]

    lines = database.prepare_database(old)

    assert _folder(live) == before
    every = {v for v, _, _ in database.MIGRATIONS}
    assert _versions(old) == every
    applied = [line for line in lines if line.startswith("Applied migration ")]
    assert applied == [
        f"Applied migration {v}: {description}"
        for v, description, _ in database.MIGRATIONS
        if v > LAST
    ]
    assert "Retired kids_book: 1 rewritten, 0 merged into existing books" in lines
    with closing(sqlite3.connect(old)) as conn:
        assert conn.execute("SELECT title, media_type FROM items").fetchall() == [
            ("Old Book", "book")
        ]
        # The planner statistics belong to the named file too (G180).
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'sqlite_stat1'"
        ).fetchone()


def test_it_returns_its_log_lines_and_logs_nothing(live, old, caplog):
    with caplog.at_level(logging.DEBUG):
        lines = database.prepare_database(old)

    assert lines
    assert caplog.records == []


def test_without_a_path_it_prepares_the_live_database(tmp_path, monkeypatch):
    path = tmp_path / "fresh.db"
    monkeypatch.setattr(database, "DATABASE_PATH", path)

    assert database.prepare_database()

    assert max(_versions(path)) == SUPPORTED


def test_init_db_logs_the_lines_it_was_given(live, monkeypatch, caplog):
    monkeypatch.setattr(database, "prepare_database", lambda: ["first line", "second line"])

    with caplog.at_level(logging.INFO, logger="app.database"):
        database.init_db()

    assert [r.getMessage() for r in caplog.records] == ["first line", "second line"]


def test_get_db_opens_the_named_file(live, tmp_path):
    other = tmp_path / "other.db"
    database.prepare_database(other)

    with database.get_db(other) as conn:
        _insert_item(conn, title="Other Book")

    with database.get_db(other) as conn:
        assert _titles(conn) == ["Other Book"]
    with database.get_db() as conn:
        assert _titles(conn) == ["Live Book"]


def test_get_db_without_a_path_follows_a_patched_database_path(live, tmp_path, monkeypatch):
    other = tmp_path / "other.db"
    database.prepare_database(other)
    with database.get_db(other) as conn:
        _insert_item(conn, title="Other Book")

    monkeypatch.setattr(database, "DATABASE_PATH", other)

    with database.get_db() as conn:
        assert _titles(conn) == ["Other Book"]
