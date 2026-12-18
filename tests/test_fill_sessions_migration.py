"""Migrations 128 and 129: the `fill_sessions` and `fill_entries` tables.

The legacy fixture is a v127 database built *without* the current
`MIGRATION_TABLES` (G98): `SCHEMA`, every entry up to 127 replayed as the
runner would, then `bootstrap_sql_before(127)` with both new CREATEs stripped.

`_run_migrations` ends with `executescript(MIGRATION_TABLES)`, so a deleted
entry would only lose its `schema_version` row there.
`test_the_numbered_entries_alone_create_the_tables` holds the runtime
bootstrap at its pre-128 text, so only entries 128 and 129 can build them.
"""

import re
import sqlite3

import pytest

import app.database as database
from app.database import MIGRATIONS, SCHEMA, _run_migrations, get_db
from tests.conftest import bootstrap_sql_before, replay_entry

_TABLES = ("fill_sessions", "fill_entries")


def _bootstrap_sql_before_128():
    sql = bootstrap_sql_before(127)
    for table in _TABLES:
        sql, hits = re.subn(
            rf"CREATE TABLE IF NOT EXISTS {table} \(.*?\n\);\n", "", sql, flags=re.S
        )
        assert hits == 1, table
        # The comment above the CREATEs names the tables, so test the statements.
        assert not re.search(rf"(?:EXISTS|ON) {table}\b", sql), table
    return sql


def _patch_bootstrap(monkeypatch, sql):
    monkeypatch.setattr(database, "MIGRATION_TABLES", sql)
    monkeypatch.setattr(
        database,
        "_MIGRATION_TABLE_NAMES",
        frozenset(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", sql)),
    )


@pytest.fixture
def legacy(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > 127:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(_bootstrap_sql_before_128())
    conn.commit()
    yield conn
    conn.close()


def _tables(conn):
    return {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def _versions(conn):
    return {r[0] for r in conn.execute("SELECT version FROM schema_version")}


def _columns(conn, table):
    # PRAGMA table_info: name 1, type 2, notnull 3, dflt_value 4, pk 5.
    return [tuple(r[1:6]) for r in conn.execute(f"PRAGMA table_info({table})")]


def _fks(conn, table):
    # PRAGMA foreign_key_list: table 2, from 3, to 4, on_delete 6.
    return sorted(
        (r[2], r[3], r[4], r[6]) for r in conn.execute(f"PRAGMA foreign_key_list({table})")
    )


def _indexes(conn, table):
    """name -> (unique, origin, partial, (column, ...))."""
    out = {}
    for idx in conn.execute(f"PRAGMA index_list({table})"):
        # index_list: name 1, unique 2, origin 3, partial 4.
        # index_xinfo: column 2, key 5 (0 for the rowid).
        keys = tuple(r[2] for r in conn.execute(f"PRAGMA index_xinfo({idx[1]})") if r[5])
        out[idx[1]] = (idx[2], idx[3], idx[4], keys)
    return out


def _autoincrement(conn, table):
    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()[0]
    return "AUTOINCREMENT" in sql


def _ddl(sql):
    return re.sub(r"\s+", " ", sql).strip().rstrip(";")


def _entry(version):
    return {v: sql for v, _, sql in MIGRATIONS}.get(version)


_DESIGNED_COLUMNS = {
    "fill_sessions": [
        ("id", "INTEGER", 0, None, 1),
        ("household_id", "INTEGER", 1, None, 0),
        ("name", "TEXT", 1, None, 0),
        ("location_id", "INTEGER", 0, None, 0),
        ("location_name", "TEXT", 1, None, 0),
        ("media_type", "TEXT", 1, "'auto'", 0),
        ("platform", "TEXT", 1, "''", 0),
        ("tags", "TEXT", 1, "''", 0),
        ("started_by", "INTEGER", 0, None, 0),
        ("started_at", "TEXT", 1, "datetime('now')", 0),
        ("finished_at", "TEXT", 0, None, 0),
    ],
    "fill_entries": [
        ("id", "INTEGER", 0, None, 1),
        ("household_id", "INTEGER", 1, None, 0),
        ("session_id", "INTEGER", 1, None, 0),
        ("request_key", "TEXT", 1, None, 0),
        ("barcode", "TEXT", 1, None, 0),
        ("location_id", "INTEGER", 0, None, 0),
        ("location_name", "TEXT", 1, "''", 0),
        ("media_type", "TEXT", 1, "'auto'", 0),
        ("platform", "TEXT", 1, "''", 0),
        ("tags", "TEXT", 1, "''", 0),
        ("result", "TEXT", 1, None, 0),
        ("item_id", "INTEGER", 0, None, 0),
        ("copy_id", "INTEGER", 0, None, 0),
        ("scanned_by", "INTEGER", 0, None, 0),
        ("scanned_at", "TEXT", 1, "datetime('now')", 0),
        ("resolved_at", "TEXT", 0, None, 0),
    ],
}
# No key on household_id: the library sweep finds the tables by that.
_DESIGNED_FKS = {
    "fill_sessions": sorted([
        ("locations", "location_id", "id", "SET NULL"),
        ("users", "started_by", "id", "SET NULL"),
    ]),
    "fill_entries": sorted([
        ("fill_sessions", "session_id", "id", "CASCADE"),
        ("locations", "location_id", "id", "SET NULL"),
        ("items", "item_id", "id", "SET NULL"),
        ("item_copies", "copy_id", "id", "SET NULL"),
        ("users", "scanned_by", "id", "SET NULL"),
    ]),
}
# The unique key leads with session_id; nothing leads with household_id (G180).
_DESIGNED_INDEXES = {
    "fill_sessions": {},
    "fill_entries": {
        "sqlite_autoindex_fill_entries_1": (1, "u", 0, ("session_id", "request_key")),
    },
}


def test_migrations_128_and_129_are_the_fill_entries():
    assert [(v, d) for v, d, _ in MIGRATIONS if v == 128] == [(128, "Add Shelf Fill sessions")]
    assert [(v, d) for v, d, _ in MIGRATIONS if v == 129] == [
        (129, "Add Shelf Fill session entries")
    ]


def test_the_fixture_predates_the_entries(legacy):
    assert not set(_TABLES) & _tables(legacy)
    versions = _versions(legacy)
    assert 127 in versions
    assert 128 not in versions
    assert 129 not in versions


def _upgraded_matches_fresh(legacy, fresh):
    for table in _TABLES:
        assert table in _tables(legacy), table
        assert _columns(legacy, table) == _DESIGNED_COLUMNS[table] == _columns(fresh, table)
        assert _fks(legacy, table) == _DESIGNED_FKS[table] == _fks(fresh, table)
        assert _indexes(legacy, table) == _DESIGNED_INDEXES[table] == _indexes(fresh, table)
        assert _autoincrement(legacy, table) and _autoincrement(fresh, table), table
    assert {128, 129} <= _versions(legacy)


def test_a_legacy_database_matches_a_fresh_one(legacy, db):
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_the_numbered_entries_alone_create_the_tables(legacy, db, monkeypatch):
    """With the runtime bootstrap held at its pre-128 text, only entries 128
    and 129 can build the tables (G98): deleting either reds here."""
    _patch_bootstrap(monkeypatch, _bootstrap_sql_before_128())
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_a_second_run_changes_nothing(legacy):
    def state():
        return _versions(legacy), [
            (_columns(legacy, t), _fks(legacy, t), _indexes(legacy, t),
             [tuple(r) for r in legacy.execute(f"SELECT * FROM {t}")])
            for t in _TABLES
        ]

    _run_migrations(legacy)
    session = legacy.execute(
        "INSERT INTO fill_sessions (household_id, name, location_name)"
        " VALUES (1, 'Den', 'Den') RETURNING id"
    ).fetchone()[0]
    legacy.execute(
        "INSERT INTO fill_entries (household_id, session_id, request_key, barcode, result)"
        " VALUES (1, ?, 'k1', '0123456789012', 'deferred')",
        (session,),
    )
    legacy.commit()
    before = state()
    assert all(len(rows) == 1 for *_, rows in before[1])
    _run_migrations(legacy)
    assert state() == before


def test_both_copies_are_the_designed_ddl():
    # Both upgrade paths run entries 128 and 129 first, so the MIGRATION_TABLES
    # copies are IF NOT EXISTS no-ops in every upgrade test above: pin them here.
    for version, table in ((128, "fill_sessions"), (129, "fill_entries")):
        copy = re.search(
            rf"CREATE TABLE IF NOT EXISTS {table} \(.*?\n\);", database.MIGRATION_TABLES, re.S
        )
        assert copy, table
        assert _ddl(_entry(version)) == _ddl(copy.group(0)), table


def _session(db, hid=1):
    return db.execute(
        "INSERT INTO fill_sessions (household_id, name, location_name)"
        " VALUES (?, 'Den', 'Den') RETURNING id", (hid,),
    ).fetchone()[0]


def test_a_request_key_is_unique_per_session_and_result_is_checked():
    insert = (
        "INSERT INTO fill_entries (household_id, session_id, request_key, barcode, result)"
        " VALUES (1, ?, ?, '0123456789012', ?)"
    )
    with get_db() as db:
        one, two = _session(db), _session(db)
        db.execute(insert, (one, "k1", "added"))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(insert, (one, "k1", "moved"))
        db.execute(insert, (two, "k1", "moved"))
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            db.execute(insert, (one, "k2", "copied"))


def test_deleting_a_session_takes_its_entries_and_a_shelf_leaves_its_name():
    with get_db() as db:
        shelf = db.execute(
            "INSERT INTO locations (name, household_id) VALUES ('Den', 1) RETURNING id"
        ).fetchone()[0]
        session = db.execute(
            "INSERT INTO fill_sessions (household_id, name, location_id, location_name)"
            " VALUES (1, 'Den fill', ?, 'Den') RETURNING id", (shelf,),
        ).fetchone()[0]
        db.execute(
            "INSERT INTO fill_entries (household_id, session_id, request_key, barcode,"
            " location_id, location_name, result) VALUES (1, ?, 'k1', '1', ?, 'Den', 'deferred')",
            (session, shelf),
        )
        db.execute("DELETE FROM locations WHERE id = ?", (shelf,))
        assert tuple(db.execute(
            "SELECT location_id, location_name FROM fill_sessions WHERE id = ?", (session,)
        ).fetchone()) == (None, "Den")
        assert tuple(db.execute(
            "SELECT location_id, location_name, result FROM fill_entries"
        ).fetchone()) == (None, "Den", "deferred")
        db.execute("DELETE FROM fill_sessions WHERE id = ?", (session,))
        assert db.execute("SELECT COUNT(*) FROM fill_entries").fetchone()[0] == 0
