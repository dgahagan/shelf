"""Migrations 65-78: households, memberships, and `household_id` on every
direct tenant table (Households 1a, decision 8).

The legacy fixture is built *without* the current `MIGRATION_TABLES` (G98):
`bootstrap_sql_before(64)` with the two new CREATEs stripped. Running the
current bootstrap first would pre-create both tables, turn 65 and 66 into
`IF NOT EXISTS` no-ops, and let the seeds run against tables the numbered
entries never made.
"""

import re
import sqlite3

import pytest

from app.database import MIGRATIONS, SCHEMA, _run_migrations
from tests.conftest import bootstrap_sql_before

_LAST_LEGACY = 64

TENANT_TABLES = (
    "items", "locations", "scan_log", "tags", "borrowers", "series_meta",
    "share_links", "valuation_history", "release_watches", "audit_sessions",
)


def _bootstrap_without_households():
    sql = bootstrap_sql_before(_LAST_LEGACY)
    for table in ("households", "household_members"):
        sql = re.sub(
            rf"CREATE TABLE IF NOT EXISTS {table} \(.*?\n?\);\n",
            "",
            sql,
            flags=re.S,
        )
    return sql


def _seed_row(conn, table, **given):
    """Insert one row, filling every NOT NULL column that has no default."""
    values = dict(given)
    for col in conn.execute(f"PRAGMA table_info({table})"):
        name, ctype, notnull, default, pk = col[1], col[2].upper(), col[3], col[4], col[5]
        if name in values or pk or not notnull or default is not None:
            continue
        values[name] = 1 if "INT" in ctype or "REAL" in ctype else f"{table}-{name}"
    if not values:
        conn.execute(f"INSERT INTO {table} DEFAULT VALUES")
        return
    cols = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(values.values()))


def _legacy_db(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > _LAST_LEGACY:
            continue
        try:
            conn.execute(sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(_bootstrap_without_households())
    for username, role in (("ada", "admin"), ("eve", "editor"), ("vic", "viewer")):
        _seed_row(conn, "users", username=username, password="x", role=role)
    seeded = {"audit_sessions": {"scope": "library"}}
    for table in TENANT_TABLES:
        _seed_row(conn, table, **seeded.get(table, {}))
    conn.commit()
    return conn


def _tables(conn):
    return {
        r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }


def _snapshot(conn):
    out = {}
    for table in sorted(_tables(conn)):
        if table.startswith("sqlite_") or table == "log_entries":
            continue
        out[table] = [tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
    return out


def test_the_entries_are_numbered_65_to_78():
    # Households 1a's entries; 1b's start at 79 (tests/test_household_keys_migration.py).
    numbered = {m[0]: m[1] for m in MIGRATIONS if _LAST_LEGACY < m[0] <= 78}
    assert sorted(numbered) == list(range(65, 79))


def test_the_legacy_fixture_has_no_household_tables(tmp_path):
    conn = _legacy_db(tmp_path)
    try:
        assert "households" not in _tables(conn)
        assert "household_members" not in _tables(conn)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(tags)")}
        assert "household_id" not in cols
    finally:
        conn.close()


def test_an_upgrade_puts_every_row_in_household_1(tmp_path):
    conn = _legacy_db(tmp_path)
    try:
        _run_migrations(conn)
        conn.commit()
        for table in TENANT_TABLES:
            rows = conn.execute(f"SELECT household_id FROM {table}").fetchall()
            assert rows, table
            assert {r["household_id"] for r in rows} == {1}, table
        assert [tuple(r) for r in conn.execute("SELECT id, name FROM households")] == [(1, "Library")]
    finally:
        conn.close()


def test_an_upgrade_gives_every_user_one_mapped_membership(tmp_path):
    conn = _legacy_db(tmp_path)
    try:
        _run_migrations(conn)
        conn.commit()
        got = {
            r["username"]: (r["household_id"], r["role"])
            for r in conn.execute(
                "SELECT u.username, m.household_id, m.role FROM users u "
                "JOIN household_members m ON m.user_id = u.id"
            )
        }
        assert got == {"ada": (1, "owner"), "eve": (1, "member"), "vic": (1, "viewer")}
    finally:
        conn.close()


def test_a_second_boot_is_a_no_op(tmp_path):
    """Decision 9: the replay contract is a second boot, not an emptied
    `schema_version` (which fails on `main` at v22 today)."""
    conn = _legacy_db(tmp_path)
    try:
        _run_migrations(conn)
        conn.commit()
        before = _snapshot(conn)
        assert _run_migrations(conn) == []
        conn.commit()
        assert _snapshot(conn) == before
    finally:
        conn.close()


def test_a_fresh_install_has_household_1_and_the_column_everywhere(db):
    assert [tuple(r) for r in db.execute("SELECT id, name FROM households")] == [(1, "Library")]
    for table in TENANT_TABLES:
        cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        assert "household_id" in cols, table
    hm = {r[1] for r in db.execute("PRAGMA table_info(household_members)")}
    assert {"household_id", "user_id", "role"} <= hm


def test_a_fresh_install_stamps_household_1_by_default(db):
    db.execute("INSERT INTO items (title) VALUES ('Default household')")
    row = db.execute(
        "SELECT household_id FROM items WHERE title = 'Default household'"
    ).fetchone()
    assert row["household_id"] == 1


@pytest.mark.parametrize("table", TENANT_TABLES)
def test_the_column_is_not_null_with_default_1(table, db):
    row = db.execute(
        "SELECT dflt_value, \"notnull\" FROM pragma_table_info(?) WHERE name = 'household_id'",
        (table,),
    ).fetchone()
    assert row is not None, table
    assert row["dflt_value"] == "1"
    assert row["notnull"] == 1
