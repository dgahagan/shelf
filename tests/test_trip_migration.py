"""The two migrations of the trip list: the `trip_items` table, and the switch
that starts the feature off on every upgrade (G135).

The legacy fixture is built from the bootstrap SQL as it stood before the first
of them, without the new CREATE (G98). The entries are picked by exact number
(G203), and the two numbers stand only here and in `MIGRATIONS`.
"""

import re
import sqlite3

import pytest

import app.database as database
from app import features
from app.database import MIGRATIONS, SCHEMA, _run_migrations, get_db, init_db
from tests.conftest import bootstrap_sql_before, replay_entry

TABLE_VERSION, SWITCH_VERSION = 147, 148
_CREATE = re.compile(r"CREATE TABLE IF NOT EXISTS trip_items \(.*?\n\);\n", re.S)


def _old_bootstrap():
    sql, hits = _CREATE.subn("", bootstrap_sql_before(TABLE_VERSION - 1))
    assert hits == 1
    return sql


@pytest.fixture
def legacy(tmp_path):
    """A database of the version before the table, with no user and no row."""
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version >= TABLE_VERSION:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)",
                     (version, description))
    conn.executescript(_old_bootstrap())
    conn.commit()
    yield conn
    conn.close()


def _ddl(conn):
    row = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'trip_items'").fetchone()
    return row and " ".join(row["sql"].split())


def _flag(conn):
    row = conn.execute("SELECT value FROM settings WHERE key = 'feature.trip'").fetchone()
    return row and row["value"]


def _add_user(conn):
    conn.execute("INSERT INTO users (username, password, role) VALUES ('dan', 'x', 'admin')")
    conn.commit()


def test_the_two_entries():
    got = {v: d for v, d, _ in MIGRATIONS if v in (TABLE_VERSION, SWITCH_VERSION)}
    assert got == {TABLE_VERSION: "Add the trip list",
                   SWITCH_VERSION: "Start the trip list off on upgrade"}


def test_the_fixture_is_older(legacy):
    assert _ddl(legacy) is None
    versions = {r[0] for r in legacy.execute("SELECT version FROM schema_version")}
    assert TABLE_VERSION - 2 in versions
    assert not versions & {TABLE_VERSION, SWITCH_VERSION}


def test_the_numbered_entry_alone_makes_the_table_of_a_fresh_install(legacy, db, monkeypatch):
    """The bootstrap is held at its old text, so only the entry can build it."""
    monkeypatch.setattr(database, "MIGRATION_TABLES", _old_bootstrap())
    _run_migrations(legacy)
    assert _ddl(legacy) == _ddl(db)
    assert [tuple(r)[2:7] for r in legacy.execute("PRAGMA foreign_key_list(trip_items)")] == [
        ("items", "item_id", "id", "NO ACTION", "CASCADE")]


def test_the_bootstrap_copy_is_the_entry():
    entry = next(sql for v, _, sql in MIGRATIONS if v == TABLE_VERSION)
    copy = _CREATE.search(database.MIGRATION_TABLES).group(0)
    assert copy.rstrip().rstrip(";") == entry


def test_an_upgrade_adds_no_column_to_items(legacy):
    before = [c[0] for c in legacy.execute("SELECT * FROM items").description]
    _run_migrations(legacy)
    after = [c[0] for c in legacy.execute("SELECT * FROM items").description]
    # Migration 153 adds the pieces of a jigsaw puzzle; the trip adds nothing.
    assert after == [*before, "piece_count"]


@pytest.mark.parametrize("rows, expected", [
    ({}, "0"),
    ({"feature.valuation": "1"}, "0"),
    ({"feature.valuation": "0"}, "0"),
    ({"feature.trip": "1"}, "1"),
])
def test_an_upgrade_starts_it_off_and_keeps_a_choice(legacy, rows, expected):
    _add_user(legacy)
    legacy.executemany("INSERT INTO settings (key, value) VALUES (?, ?)", rows.items())
    legacy.commit()
    _run_migrations(legacy)
    assert _flag(legacy) == expected


def test_no_user_no_row(legacy):
    """Nobody has set this install up: the wizard's profile writes the row."""
    _run_migrations(legacy)
    assert _flag(legacy) is None


def test_a_second_run_changes_nothing(legacy):
    _add_user(legacy)
    _run_migrations(legacy)
    legacy.execute("UPDATE settings SET value = '1' WHERE key = 'feature.trip'")
    legacy.execute("INSERT INTO items (id, title, household_id) VALUES (9, 'Kept', 1)")
    legacy.execute("INSERT INTO trip_items (item_id, household_id, packed) VALUES (9, 1, 1)")
    legacy.commit()
    assert _run_migrations(legacy) == []
    assert _flag(legacy) == "1"
    assert [tuple(r) for r in legacy.execute("SELECT * FROM trip_items")] == [(9, 1, 1)]


def test_a_new_install_starts_from_an_empty_path(tmp_path, monkeypatch):
    monkeypatch.setattr("app.config.DATABASE_PATH", tmp_path / "new" / "shelf.db", raising=False)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "new" / "shelf.db", raising=False)
    (tmp_path / "new").mkdir()
    init_db()
    assert (tmp_path / "new" / "shelf.db").exists()
    with get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM trip_items").fetchone()[0] == 0
        assert _flag(db) is None
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_registered_just_before_digitization():
    keys = list(features.FEATURES)
    assert keys.index("trip") == keys.index("digitization") - 1


@pytest.mark.parametrize("profile, expected", [
    ("minimal", "0"), ("standard", "0"), ("everything", "1")])
def test_a_profile_writes_the_row(db, profile, expected):
    features.apply_profile(db, profile)
    db.commit()
    assert _flag(db) == expected
    assert features.feature_enabled("trip") is (expected == "1")
