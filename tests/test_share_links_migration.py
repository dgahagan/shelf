"""Migrations 109-110: `share_links.expires_at` and `share_links.created_by`.

The legacy fixture is a v108 database built *without* the current
`MIGRATION_TABLES` (G98, G109): `SCHEMA`, every entry up to 108 replayed as
the runner would, then the pre-109 bootstrap text. Running the current CREATE
first would give the table both columns, and the ALTERs above the
pre-atomic amnesty would then raise `duplicate column name`.

`bootstrap_sql_before(108)` strips both columns by itself, but it derives the
strip from `MIGRATIONS`: delete entry 110 and it keeps `created_by`, so a
fixture built from it alone stops being a legacy one. The fixture therefore
also strips the two lines by name, and
`test_the_helper_strips_both_columns` pins the helper on its own.
"""

import re
import sqlite3

import pytest

from app.database import MIGRATIONS, SCHEMA, _run_migrations
from tests.conftest import bootstrap_sql_before, replay_entry

_NEW = ("expires_at", "created_by")


def _share_links_body(sql):
    return re.search(
        r"CREATE TABLE IF NOT EXISTS share_links \((.*?)\n\);", sql, re.S
    ).group(1)


def _bootstrap_sql_before_109():
    sql = bootstrap_sql_before(108)
    # A no-op while entries 109 and 110 exist; see the module docstring.
    sql = re.sub(r"\n\s*expires_at TEXT,", "", sql)
    sql = re.sub(r",\n\s*created_by INTEGER REFERENCES users\(id\)[^\n]*", "", sql)
    body = _share_links_body(sql)
    assert "expires_at" not in body
    assert "created_by" not in body
    return sql


def test_the_helper_strips_both_columns():
    body = _share_links_body(bootstrap_sql_before(108))
    assert "expires_at" not in body
    assert "created_by" not in body
    assert body.rstrip().endswith("created_at TEXT NOT NULL DEFAULT (datetime('now'))")


@pytest.fixture
def legacy(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > 108:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(_bootstrap_sql_before_109())
    conn.execute(
        "INSERT INTO share_links (token, scope, label, household_id)"
        " VALUES ('kept-token', 'wishlist', 'Kept', 1)"
    )
    conn.commit()
    yield conn
    conn.close()


def _columns(conn):
    # PRAGMA table_info: name 1, type 2, notnull 3, dflt_value 4, pk 5.
    return [tuple(r[1:6]) for r in conn.execute("PRAGMA table_info(share_links)")]


def _names(conn):
    return [c[0] for c in _columns(conn)]


def _versions(conn):
    return {r[0] for r in conn.execute("SELECT version FROM schema_version")}


def test_migrations_109_and_110_are_the_share_link_entries():
    got = [(v, d) for v, d, _ in MIGRATIONS if 109 <= v <= 110]
    assert got == [
        (109, "Add share_links expiry"),
        (110, "Add share_links creator"),
    ]


def test_an_upgrade_adds_both_columns_and_keeps_the_link(legacy):
    # The fixture really predates the entries (G98).
    assert not set(_NEW) & set(_names(legacy))
    assert 108 in _versions(legacy)
    assert not _versions(legacy) & {109, 110}

    _run_migrations(legacy)

    names = _names(legacy)
    assert "expires_at" in names
    assert "created_by" in names
    row = legacy.execute(
        "SELECT token, label, expires_at, created_by FROM share_links"
    ).fetchall()
    assert [tuple(r) for r in row] == [("kept-token", "Kept", None, None)]
    assert {109, 110} <= _versions(legacy)
    fks = [
        (r[2], r[3], r[4], r[6])
        for r in legacy.execute("PRAGMA foreign_key_list(share_links)")
    ]
    assert fks == [("users", "created_by", "id", "SET NULL")]


def test_fresh_and_upgraded_tables_have_the_same_column_order(legacy, db):
    # Decision 5: the CREATE puts both columns after created_at, where the
    # ALTERs leave them, so SELECT * reads the same on both paths.
    _run_migrations(legacy)
    assert _names(db) == [
        "id", "token", "scope", "label", "household_id", "created_at",
        "expires_at", "created_by",
    ]
    assert _columns(legacy) == _columns(db)


def test_deleting_the_creator_keeps_the_link_and_nulls_created_by(db):
    # `db` is a get_db() connection, where foreign keys are on (G149).
    uid = db.execute(
        "INSERT INTO users (username, password, display_name, role)"
        " VALUES ('maker', 'x', 'Maker', 'admin') RETURNING id"
    ).fetchone()[0]
    lid = db.execute(
        "INSERT INTO share_links (token, scope, household_id, created_by)"
        " VALUES ('tok', 'wishlist', 1, ?) RETURNING id",
        (uid,),
    ).fetchone()[0]
    db.execute("DELETE FROM users WHERE id = ?", (uid,))
    row = db.execute(
        "SELECT token, created_by FROM share_links WHERE id = ?", (lid,)
    ).fetchone()
    assert tuple(row) == ("tok", None)
