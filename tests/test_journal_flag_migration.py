"""Migration 122: an upgrade starts the reading journal the way Statistics stands.

A feature with no `feature.<key>` row reads as on, so without this entry an
upgrade would switch the new Standard feature `journal` on for every install,
including ones that applied Minimal (G135). Entry 119 is a Python step, so the
fixture replays entries through `replay_entry`, never `conn.execute`.
"""

import sqlite3

import pytest

from app.database import MIGRATIONS, SCHEMA, _run_migrations
from app.features import apply_profile
from tests.conftest import bootstrap_sql_before, replay_entry


def _legacy_db(tmp_path, settings: dict[str, str]):
    """A database at version 121, carrying the given feature rows."""
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > 121:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(bootstrap_sql_before(121))
    conn.executemany("INSERT INTO settings (key, value) VALUES (?, ?)", settings.items())
    conn.commit()
    return conn


def _flag(conn):
    row = conn.execute(
        "SELECT value FROM settings WHERE key = 'feature.journal'").fetchone()
    return row["value"] if row else None


def _has_122(conn):
    return conn.execute(
        "SELECT 1 FROM schema_version WHERE version = 122").fetchone() is not None


def test_the_fixture_predates_migration_122(tmp_path):
    conn = _legacy_db(tmp_path, {})
    try:
        assert not _has_122(conn)
        assert [v for v, _d, _s in MIGRATIONS if v == 122], "no entry 122"
    finally:
        conn.close()


@pytest.mark.parametrize("settings, expected", [
    ({"feature.stats": "0"}, "0"),                                  # Minimal, or Statistics turned off
    ({"feature.stats": "1"}, None),                                 # Statistics explicitly on: reads on
    ({}, None),                                                     # never chose a profile: reads on
    ({"feature.stats": "0", "feature.journal": "1"}, "1"),          # a choice already made stands
])
def test_journal_follows_statistics(tmp_path, settings, expected):
    conn = _legacy_db(tmp_path, settings)
    try:
        _run_migrations(conn)
        assert _flag(conn) == expected
        assert _has_122(conn)
    finally:
        conn.close()


def test_fresh_database_has_no_journal_row(db):
    assert _flag(db) is None


@pytest.mark.parametrize("profile, expected", [
    ("minimal", "0"),
    ("standard", "1"),
])
def test_fresh_install_reads_journal_from_its_profile(db, profile, expected):
    apply_profile(db, profile)
    db.commit()
    assert _flag(db) == expected
