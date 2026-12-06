"""Migration 111: `series_meta.hc_books`, the cached Hardcover book list.

The legacy fixture is a v110 database built *without* the current
`MIGRATION_TABLES` (G98, G109): `SCHEMA`, every entry up to 110 replayed as
the runner would, then `bootstrap_sql_before(110)`. Running the current
CREATE first would give the table the column, and the ALTER above the
pre-atomic amnesty would then raise `duplicate column name`. The upgrade test
asserts the column is absent before it runs the migrations, so a fixture that
stopped being a legacy one fails there rather than passing vacuously.

The pre-84 test pins the copy-text edit: `_COPY_SERIES_META_NEW` must still be
found verbatim in `MIGRATION_TABLES`, and `_COPY_SERIES_META_OLD` must carry
the column last so the strip removes it (G193).
"""

import re
import sqlite3

import pytest

from app.database import MIGRATIONS, SCHEMA, _run_migrations
from tests.conftest import bootstrap_sql_before, replay_entry


def _legacy(path, up_to):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > up_to:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(bootstrap_sql_before(up_to))
    conn.commit()
    return conn


@pytest.fixture
def legacy(tmp_path):
    conn = _legacy(tmp_path / "legacy.db", 110)
    yield conn
    conn.close()


def _names(conn):
    return [r[1] for r in conn.execute("PRAGMA table_info(series_meta)")]


def _versions(conn):
    return {r[0] for r in conn.execute("SELECT version FROM schema_version")}


def test_migration_111_is_the_series_meta_entry():
    got = [(v, d) for v, d, _ in MIGRATIONS if v == 111]
    assert got == [(111, "Add series_meta Hardcover book list")]


def test_a_fresh_database_has_the_column(db):
    assert "hc_books" in _names(db)


def test_an_upgrade_from_110_adds_the_column_and_keeps_the_row(legacy):
    # The fixture really predates the entry (G98).
    assert "hc_books" not in _names(legacy)
    assert 110 in _versions(legacy)
    assert 111 not in _versions(legacy)
    legacy.execute(
        "INSERT INTO series_meta (name, household_id, hc_total, hc_missing, hc_checked_at)"
        " VALUES ('Kept Series', 1, 7, 2, '2026-12-01T00:00:00')"
    )
    legacy.commit()

    _run_migrations(legacy)

    assert "hc_books" in _names(legacy)
    row = legacy.execute(
        "SELECT name, hc_total, hc_missing, hc_checked_at, hc_books FROM series_meta"
    ).fetchall()
    assert [tuple(r) for r in row] == [
        ("Kept Series", 7, 2, "2026-12-01T00:00:00", None)
    ]
    assert 111 in _versions(legacy)


def test_a_pre_84_bootstrap_builds_without_the_column(tmp_path):
    sql = bootstrap_sql_before(83)
    body = re.search(
        r"CREATE TABLE IF NOT EXISTS series_meta \((.*?)\n\);", sql, re.S
    ).group(1)
    assert re.search(r"\bname\s+TEXT PRIMARY KEY COLLATE NOCASE\b", body)
    assert "hc_books" not in body
    conn = _legacy(tmp_path / "pre84.db", 83)
    try:
        names = _names(conn)
        assert "hc_checked_at" in names
        assert "hc_books" not in names
    finally:
        conn.close()
