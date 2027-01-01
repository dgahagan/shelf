"""Migration 155: the contents of an item (#312). The legacy fixture is the version
before it, without the new CREATE (G98); the entry is picked by exact number (G203)."""

import re
import sqlite3

import pytest

import app.database as database
from app.database import MIGRATIONS, SCHEMA, _run_migrations
from tests.conftest import bootstrap_sql_before, replay_entry

VERSION = 155
_CREATE = re.compile(r"CREATE TABLE IF NOT EXISTS item_contents \(.*?\n\);\n", re.S)


def _old_bootstrap():
    sql, hits = _CREATE.subn("", bootstrap_sql_before(VERSION - 1))
    assert hits == 1
    return sql


@pytest.fixture
def legacy(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version >= VERSION:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)", (version, description))
    conn.executescript(_old_bootstrap())
    conn.commit()
    yield conn
    conn.close()


def _ddl(conn):
    row = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'item_contents'").fetchone()
    return row and " ".join(row["sql"].split())


def test_an_upgrade_makes_the_table_of_a_fresh_install(legacy, db, monkeypatch):
    """The bootstrap is held at its old text, so only the entry can build it."""
    assert _ddl(legacy) is None
    legacy.execute("INSERT INTO items (id, title, media_type, household_id) VALUES (9, 'Kept', 'magazine', 1)")
    legacy.commit()
    monkeypatch.setattr(database, "MIGRATION_TABLES", _old_bootstrap())
    _run_migrations(legacy)
    assert _ddl(legacy) is not None
    assert _ddl(legacy) == _ddl(db)
    assert [tuple(r)[2:7] for r in legacy.execute("PRAGMA foreign_key_list(item_contents)")] == [
        ("items", "item_id", "id", "NO ACTION", "CASCADE")]
    assert legacy.execute("SELECT title FROM items").fetchone()[0] == "Kept"
    assert legacy.execute("SELECT COUNT(*) FROM item_contents").fetchone()[0] == 0


def test_the_bootstrap_copy_is_the_entry():
    entry = [sql for v, _, sql in MIGRATIONS if v == VERSION]
    copy = _CREATE.search(database.MIGRATION_TABLES).group(0)
    assert [copy.rstrip().rstrip(";")] == entry


def test_a_second_run_keeps_the_rows(legacy):
    _run_migrations(legacy)
    legacy.execute("INSERT INTO items (id, title, household_id) VALUES (9, 'Kept', 1)")
    legacy.execute("INSERT INTO item_contents (household_id, item_id, position, title, search_text) "
                   "VALUES (1, 9, 1, 'A', ' a ')")
    legacy.commit()
    assert _run_migrations(legacy) == []
    assert legacy.execute("SELECT COUNT(*) FROM item_contents").fetchone()[0] == 1


def test_the_rows_of_an_item_are_found_by_its_index(db):
    plan = " ".join(r["detail"] for r in db.execute(
        "EXPLAIN QUERY PLAN DELETE FROM item_contents WHERE item_id = 1"))
    assert "item_id=?" in plan
