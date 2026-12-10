"""Migrations 120-121: the `reading_entries` table and its index.

The legacy fixture is a v119 database built *without* the current
`MIGRATION_TABLES` (G98): `SCHEMA`, every entry up to 119 replayed as the
runner would, then `bootstrap_sql_before(119)` with the `reading_entries`
CREATE and its index stripped.

`_run_migrations` ends with `executescript(MIGRATION_TABLES)`, so a deleted
entry would only lose its `schema_version` row there.
`test_the_numbered_entries_alone_create_the_schema` holds the runtime
bootstrap at its pre-120 text, so only entries 120-121 can build the table
and its index: deleting either one reds there.
"""

import re
import sqlite3

import pytest

import app.database as database
from app.database import MIGRATIONS, SCHEMA, _run_migrations, get_db
from tests.conftest import bootstrap_sql_before, replay_entry

_TABLE = "reading_entries"
_INDEXES = {"idx_reading_entries_read"}
_VERSIONS = {120, 121}


def _bootstrap_sql_before_120():
    sql, hits = re.subn(
        rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);\n",
        "",
        bootstrap_sql_before(119),
        flags=re.S,
    )
    assert hits == 1
    # An index left behind would raise `no such table` on the fixture.
    sql, hits = re.subn(
        rf"CREATE INDEX IF NOT EXISTS idx_{_TABLE}_\w+ ON {_TABLE}\b[^;]*;\n",
        "",
        sql,
    )
    assert hits == 1
    # The comment above the CREATE names the table, so test the statements.
    assert not re.search(rf"(?:EXISTS|ON) {_TABLE}\b", sql)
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
        if version > 119:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(_bootstrap_sql_before_120())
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
        (r[2], r[3], r[4], r[6])
        for r in conn.execute(f"PRAGMA foreign_key_list({table})")
    )


def _ddl(sql):
    return re.sub(r"\s+", " ", sql).strip().rstrip(";")


def _indexes(conn):
    """name -> (unique, origin, partial, columns, normalised SQL) for the table."""
    out = {}
    for idx in conn.execute(f"PRAGMA index_list({_TABLE})"):
        # PRAGMA index_list: name 1, unique 2, origin 3, partial 4.
        name = idx[1]
        cols = tuple(r[2] for r in conn.execute(f"PRAGMA index_info({name})"))
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (name,)
        ).fetchone()[0]
        out[name] = (idx[2], idx[3], idx[4], cols, _ddl(sql) if sql else None)
    return out


def _master(conn):
    """The table's and its index's `sqlite_master` rows, normalised."""
    return sorted(
        (r[0], r[1], r[2], _ddl(r[3]))
        for r in conn.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE tbl_name = ?",
            (_TABLE,),
        )
    )


_DESIGNED_COLUMNS = [
    ("id", "INTEGER", 0, None, 1),
    ("read_id", "INTEGER", 1, None, 0),
    ("entered_on", "TEXT", 1, None, 0),
    ("progress", "INTEGER", 0, None, 0),
    ("progress_unit", "TEXT", 0, None, 0),
    ("kind", "TEXT", 1, "'note'", 0),
    ("body", "TEXT", 0, None, 0),
    ("quote_ref", "TEXT", 0, None, 0),
    ("created_at", "TEXT", 1, "datetime('now')", 0),
]
_DESIGNED_FKS = [("user_reads", "read_id", "id", "CASCADE")]
_DESIGNED_INDEXES = {
    "idx_reading_entries_read": (0, "c", 0, ("read_id", "entered_on")),
}


def test_migrations_120_and_121_are_the_entries_entries():
    got = [(v, d) for v, d, _ in MIGRATIONS if 120 <= v <= 121]
    assert got == [
        (120, "Add reading entries"),
        (121, "Index reading entries by read"),
    ]


def test_the_fixture_predates_the_entries(legacy):
    assert _TABLE not in _tables(legacy)
    names = {r[0] for r in legacy.execute("SELECT name FROM sqlite_master")}
    assert not names & _INDEXES
    versions = _versions(legacy)
    assert 119 in versions
    assert not versions & _VERSIONS


def _upgraded_matches_fresh(legacy, fresh):
    assert _TABLE in _tables(legacy)
    assert _columns(legacy, _TABLE) == _DESIGNED_COLUMNS == _columns(fresh, _TABLE)
    assert _fks(legacy, _TABLE) == _DESIGNED_FKS == _fks(fresh, _TABLE)
    indexes = _indexes(legacy)
    assert indexes == _indexes(fresh)
    assert {k: v[:4] for k, v in indexes.items()} == _DESIGNED_INDEXES
    assert _master(legacy) == _master(fresh)
    assert _VERSIONS <= _versions(legacy)


def test_a_legacy_database_matches_a_fresh_one(legacy, db):
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_the_numbered_entries_alone_create_the_schema(legacy, db, monkeypatch):
    """With the runtime bootstrap held at its pre-120 text, only entries
    120-121 can build the table and its index (G98): deleting either reds
    here."""
    _patch_bootstrap(monkeypatch, _bootstrap_sql_before_120())
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_a_second_run_changes_nothing(legacy):
    _run_migrations(legacy)
    before = _versions(legacy)
    _run_migrations(legacy)
    assert _versions(legacy) == before


def test_the_bootstrap_copy_matches_the_numbered_entries():
    # Both paths run entries 120-121 first, so the MIGRATION_TABLES copy is an
    # IF NOT EXISTS no-op in every upgrade test above: pin it to the entries.
    entries = {v: sql for v, _, sql in MIGRATIONS}
    copy = database.MIGRATION_TABLES
    table = re.search(rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);", copy, re.S)
    assert table
    assert _ddl(table.group(0)) == _ddl(entries[120])
    index = re.search(r"CREATE INDEX IF NOT EXISTS idx_reading_entries_read [^;]*;", copy)
    assert index
    assert _ddl(index.group(0)) == _ddl(entries[121])


# -- Behaviour, through get_db() where foreign keys are on (G149) -------------


def _user(db, name):
    return db.execute(
        "INSERT INTO users (username, password, display_name, role)"
        " VALUES (?, 'x', ?, 'viewer') RETURNING id",
        (name, name),
    ).fetchone()[0]


def _item(db, title):
    return db.execute(
        "INSERT INTO items (title, household_id) VALUES (?, 1) RETURNING id", (title,)
    ).fetchone()[0]


def _read(db, user_id, item_id, outcome="finished"):
    return db.execute(
        "INSERT INTO user_reads (user_id, item_id, outcome) VALUES (?, ?, ?) RETURNING id",
        (user_id, item_id, outcome),
    ).fetchone()[0]


def _entry(db, read_id, **fields):
    row = {"read_id": read_id, "entered_on": "2026-12-01", "body": "x", **fields}
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    return db.execute(
        f"INSERT INTO reading_entries ({cols}) VALUES ({marks}) RETURNING id",
        tuple(row.values()),
    ).fetchone()[0]


def _entry_ids(conn):
    return sorted(r[0] for r in conn.execute("SELECT id FROM reading_entries"))


def test_an_entry_takes_the_designed_defaults(db):
    read = _read(db, _user(db, "ann"), _item(db, "One"))
    entry = _entry(db, read)
    row = db.execute("SELECT * FROM reading_entries WHERE id = ?", (entry,)).fetchone()
    assert row["kind"] == "note"
    assert row["progress"] is None and row["progress_unit"] is None
    assert row["created_at"]


def test_kind_takes_only_note_or_quote(db):
    read = _read(db, _user(db, "ann"), _item(db, "One"))
    _entry(db, read, kind="quote")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _entry(db, read, kind="progress")


def test_progress_unit_takes_only_percent_page_or_minute(db):
    read = _read(db, _user(db, "ann"), _item(db, "One"))
    for unit in ("percent", "page", "minute"):
        _entry(db, read, progress=10, progress_unit=unit)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _entry(db, read, progress=10, progress_unit="chapter")


def test_deleting_a_read_removes_its_entries():
    with get_db() as conn:
        ann = _user(conn, "ann")
        item = _item(conn, "One")
        gone, kept = _read(conn, ann, item), _read(conn, ann, item)
        _entry(conn, gone)
        _entry(conn, gone)
        keep = _entry(conn, kept)
    with get_db() as conn:
        conn.execute("DELETE FROM user_reads WHERE id = ?", (gone,))
    with get_db() as conn:
        assert _entry_ids(conn) == [keep]


def test_deleting_the_user_or_purging_the_item_cascades_through_the_read():
    with get_db() as conn:
        ann, bob = _user(conn, "ann"), _user(conn, "bob")
        gone, kept = _item(conn, "Gone"), _item(conn, "Kept")
        _entry(conn, _read(conn, bob, gone))
        _entry(conn, _read(conn, ann, kept))
        keep = _entry(conn, _read(conn, bob, kept))
    with get_db() as conn:
        conn.execute("DELETE FROM items WHERE id = ?", (gone,))
        conn.execute("DELETE FROM users WHERE id = ?", (ann,))
    with get_db() as conn:
        assert _entry_ids(conn) == [keep]
