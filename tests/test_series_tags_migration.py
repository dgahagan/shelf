"""The migrations for the tags of a series (#342): `series_tags`, its index, and
`item_tags_removed`.

The legacy fixture is built from the bootstrap SQL as it stood before them (G98).
The entries are picked by exact number (G203), and the numbers stand only here
and in `MIGRATIONS`.
"""

import re
import sqlite3

import pytest

import app.database as database
from app.database import MIGRATIONS, SCHEMA, _run_migrations
from tests.conftest import bootstrap_sql_before, replay_entry

SERIES, INDEX, REMOVED = 149, 150, 151
OBJECTS = {SERIES: "series_tags", INDEX: "idx_series_tags_tag", REMOVED: "item_tags_removed"}
_COPIES = {
    SERIES: re.compile(r"CREATE TABLE IF NOT EXISTS series_tags \(.*?\n\);\n", re.S),
    INDEX: re.compile(r"CREATE INDEX IF NOT EXISTS idx_series_tags_tag [^;]*;\n"),
    REMOVED: re.compile(r"CREATE TABLE IF NOT EXISTS item_tags_removed \(.*?\n\);\n", re.S),
}


def _old_bootstrap():
    sql = bootstrap_sql_before(SERIES - 1)
    for pattern in _COPIES.values():
        sql = pattern.sub("", sql)
    assert not any(name in re.sub(r"--.*", "", sql) for name in OBJECTS.values())
    return sql


@pytest.fixture
def legacy(tmp_path):
    """A database of the version before the tables, with one tagged item."""
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version >= SERIES:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)",
                     (version, description))
    conn.executescript(_old_bootstrap())
    conn.execute("INSERT INTO items (id, title, series_name, household_id) VALUES (9, 'Kept', 'Dune', 1)")
    conn.execute("INSERT INTO tags (id, name, household_id) VALUES (4, 'Signed', 1)")
    conn.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (9, 4)")
    conn.commit()
    yield conn
    conn.close()


def _ddl(conn, name):
    row = conn.execute("SELECT sql FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return row and " ".join(row["sql"].split())


def test_the_numbered_entries_alone_make_what_a_fresh_install_has(legacy, db, monkeypatch):
    """The bootstrap is held at its old text, so only the entries can build it."""
    assert not any(_ddl(legacy, name) for name in OBJECTS.values())
    monkeypatch.setattr(database, "MIGRATION_TABLES", _old_bootstrap())
    _run_migrations(legacy)
    for name in OBJECTS.values():
        assert _ddl(legacy, name) and _ddl(legacy, name) == _ddl(db, name)


@pytest.mark.parametrize("version", OBJECTS)
def test_the_bootstrap_copy_is_the_entry(version):
    entry = next(sql for v, _, sql in MIGRATIONS if v == version)
    copy = _COPIES[version].search(database.MIGRATION_TABLES).group(0)
    assert copy.strip().rstrip(";") == entry


def test_an_upgrade_adds_no_row_and_a_second_run_changes_nothing(legacy):
    _run_migrations(legacy)
    for table in ("series_tags", "item_tags_removed"):
        assert legacy.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert [tuple(r) for r in legacy.execute("SELECT * FROM item_tags")] == [(9, 4)]
    legacy.execute("INSERT INTO series_tags VALUES (1, 'Dune', 4)")
    legacy.execute("INSERT INTO item_tags_removed VALUES (9, 4)")
    legacy.commit()
    assert _run_migrations(legacy) == []
    assert [tuple(r) for r in legacy.execute("SELECT * FROM series_tags")] == [(1, "Dune", 4)]
    assert [tuple(r) for r in legacy.execute("SELECT * FROM item_tags_removed")] == [(9, 4)]
