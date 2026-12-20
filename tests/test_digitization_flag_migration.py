"""Migration 135: an upgrade starts digitization the way Valuation stands (G135).

Same shape as migration 55. The fixture is built from the bootstrap SQL as it
stood before 135 (G98); entry 79 is a Python step, so entries replay through
replay_entry.
"""

import sqlite3

import pytest

from app import features
from app.database import MIGRATIONS, SCHEMA, _run_migrations
from tests.conftest import bootstrap_sql_before, replay_entry


def _legacy_db(tmp_path, settings: dict[str, str]):
    """A database at version 134, carrying the given feature rows."""
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > 134:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(bootstrap_sql_before(134))
    conn.executemany("INSERT INTO settings (key, value) VALUES (?, ?)", settings.items())
    conn.commit()
    return conn


def _flag(conn):
    row = conn.execute(
        "SELECT value FROM settings WHERE key = 'feature.digitization'").fetchone()
    return row["value"] if row else None


def test_the_fixture_predates_migration_135(tmp_path):
    conn = _legacy_db(tmp_path, {})
    try:
        assert conn.execute(
            "SELECT 1 FROM schema_version WHERE version = 135").fetchone() is None
    finally:
        conn.close()


@pytest.mark.parametrize("settings, expected", [
    ({"feature.valuation": "0"}, "0"),
    ({"feature.valuation": "1"}, None),
    ({}, None),
    ({"feature.valuation": "0", "feature.digitization": "1"}, "1"),
])
def test_digitization_follows_valuation(tmp_path, settings, expected):
    conn = _legacy_db(tmp_path, settings)
    try:
        _run_migrations(conn)
        assert _flag(conn) == expected
        assert conn.execute(
            "SELECT 1 FROM schema_version WHERE version = 135").fetchone() is not None
    finally:
        conn.close()


def test_rerun_changes_nothing(tmp_path):
    conn = _legacy_db(tmp_path, {"feature.valuation": "0"})
    try:
        _run_migrations(conn)
        conn.execute("UPDATE settings SET value = '1' WHERE key = 'feature.digitization'")
        conn.commit()
        _run_migrations(conn)
        assert _flag(conn) == "1"
    finally:
        conn.close()


def test_fresh_database_has_no_digitization_row(db):
    assert _flag(db) is None


def test_registered_just_before_collector():
    keys = list(features.FEATURES)
    assert keys.index("digitization") == keys.index("collector") - 1
    assert features.FEATURES["digitization"].profile == "everything"


@pytest.mark.parametrize("profile, expected", [
    ("minimal", False), ("standard", False), ("everything", True)])
def test_profiles(db, profile, expected):
    features.apply_profile(db, profile)
    db.commit()
    assert features.feature_enabled("digitization") is expected
