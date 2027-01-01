"""The Kavita migration on a database from before it.

An upgrade gets the table and starts Kavita off where Komga is off (G135): a
flag without a row reads as on.
"""

import sqlite3

import pytest

from app import features
from app.database import MIGRATIONS, SCHEMA, _run_migrations
from tests.conftest import bootstrap_sql_before, replay_entry

NUMBER = next(version for version, description, _step in MIGRATIONS if description == "Add Kavita ebooks")


def _old_database(tmp_path, settings=None):
    conn = sqlite3.connect(str(tmp_path / "old.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, step in MIGRATIONS:
        if version >= NUMBER:
            continue
        try:
            replay_entry(conn, step)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)", (version, description))
    conn.executescript(bootstrap_sql_before(NUMBER - 1))
    conn.execute("DROP TABLE kavita_records")
    for table in ("komga_records", "romm_records"):  # a Python step: not in bootstrap_sql_before
        if "merged" in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} DROP COLUMN merged")
    conn.executemany("INSERT INTO settings (key, value) VALUES (?, ?)", (settings or {}).items())
    conn.commit()
    return conn


def _columns(conn, table):
    return [row["name"] for row in conn.execute(f"PRAGMA table_info({table})")]


def _flag(conn):
    row = conn.execute("SELECT value FROM settings WHERE key = 'feature.kavita'").fetchone()
    return row["value"] if row else None


def _table(conn):
    return [tuple(row) for row in conn.execute("PRAGMA table_info(kavita_records)")], sorted(
        row["name"] for row in conn.execute("PRAGMA index_list(kavita_records)"))


@pytest.mark.parametrize("settings, expected", [
    ({"feature.komga": "0"}, "0"), ({"feature.komga": "1"}, None), ({}, None),
    ({"feature.komga": "0", "feature.kavita": "1"}, "1")])
def test_kavita_starts_as_komga_stands(tmp_path, settings, expected):
    conn = _old_database(tmp_path, settings)
    try:
        _run_migrations(conn)
        assert _flag(conn) == expected
        conn.execute("UPDATE settings SET value = '1' WHERE key = 'feature.kavita'")
        conn.commit()
        _run_migrations(conn)
        assert _flag(conn) in (None, "1")
    finally:
        conn.close()


def test_the_step_alone_makes_the_table_of_a_new_install(tmp_path, db):
    # A later step may change the table, so it must not wait for MIGRATION_TABLES.
    conn = _old_database(tmp_path)
    try:
        dict((version, step) for version, _d, step in MIGRATIONS)[NUMBER](conn)
        assert _table(conn) == _table(db)
    finally:
        conn.close()


def test_the_komga_and_romm_records_stay_and_none_counts_as_merged(tmp_path, db):
    conn = _old_database(tmp_path)
    try:
        assert "merged" not in _columns(conn, "komga_records") + _columns(conn, "romm_records")
        conn.execute("INSERT INTO items (id, title, media_type, source) VALUES (1, 'A', 'comic', 'komga')")
        conn.execute("INSERT INTO items (id, title, media_type, source) VALUES (2, 'B', 'video_game', 'romm')")
        conn.execute("INSERT INTO komga_records (komga_id, item_id, library_id, kind, created_at) "
                     "VALUES ('k', 1, 'lib', 'comic', '2026-01-01 00:00:00')")
        conn.execute("INSERT INTO romm_records (romm_id, item_id, platform_id) VALUES ('r', 2, '7')")
        conn.commit()
        before = [dict(row) for table in ("komga_records", "romm_records")
                  for row in conn.execute(f"SELECT * FROM {table}")]
        _run_migrations(conn)
        after = [dict(row) for table in ("komga_records", "romm_records")
                 for row in conn.execute(f"SELECT * FROM {table}")]
        assert after == [{**row, "merged": 0} for row in before]
        for table in ("komga_records", "romm_records"):
            info = f"PRAGMA table_info({table})"
            assert [tuple(row) for row in conn.execute(info)] == [tuple(row) for row in db.execute(info)]
    finally:
        conn.close()


def test_a_database_from_before_the_komga_table(tmp_path):
    """That table is made after the numbered steps, so step and table must not need each other."""
    conn = _old_database(tmp_path)
    try:
        conn.execute("DROP TABLE komga_records")
        conn.commit()
        _run_migrations(conn)
        assert "merged" in _columns(conn, "komga_records")
    finally:
        conn.close()


def test_a_new_install_has_no_row_for_the_switch(db):
    assert _flag(db) is None


@pytest.mark.parametrize("profile, expected", [("minimal", False), ("standard", False), ("everything", True)])
def test_profiles(db, profile, expected):
    features.apply_profile(db, profile)
    db.commit()
    assert features.feature_enabled("kavita") is expected
