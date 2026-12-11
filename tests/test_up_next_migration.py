"""Migrations 123-124: the `user_up_next` table and its index.

The legacy fixture is a v114 database built *without* the current
`MIGRATION_TABLES` (G98): `SCHEMA`, every entry up to 122 replayed as the
runner would, then `bootstrap_sql_before(122)` with the `user_up_next` CREATE
and its index stripped.

`_run_migrations` ends with `executescript(MIGRATION_TABLES)`, so a deleted
entry would only lose its `schema_version` row there.
`test_the_numbered_entries_alone_create_the_schema` holds the runtime
bootstrap at its pre-123 text, so only entries 123-124 can build the table
and its indexes: deleting any one of them reds there (codex-R9).
"""

import re
import sqlite3

import pytest

import app.database as database
from app.database import MIGRATIONS, SCHEMA, _run_migrations, get_db
from tests.conftest import bootstrap_sql_before, replay_entry

_TABLE = "user_up_next"
_INDEXES = {"idx_user_up_next_item"}
_VERSIONS = {123, 124}


def _bootstrap_sql_before_123():
    sql, hits = re.subn(
        rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);\n",
        "",
        bootstrap_sql_before(122),
        flags=re.S,
    )
    assert hits == 1
    # An index left behind would raise `no such table` on the fixture.
    sql, hits = re.subn(
        rf"CREATE (?:UNIQUE )?INDEX IF NOT EXISTS idx_{_TABLE}_\w+ ON {_TABLE}\b[^;]*;\n",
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
        if version > 122:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(_bootstrap_sql_before_123())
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


_DESIGNED_COLUMNS = [
    ("user_id", "INTEGER", 1, None, 1),
    ("item_id", "INTEGER", 1, None, 2),
    ("position", "INTEGER", 1, None, 0),
    ("created_at", "TEXT", 1, "datetime('now')", 0),
]
_DESIGNED_FKS = sorted([
    ("items", "item_id", "id", "CASCADE"),
    ("users", "user_id", "id", "CASCADE"),
])
# The primary key is the table's own autoindex, so index_list shows it too.
_DESIGNED_INDEXES = {
    "idx_user_up_next_item": (0, "c", 0, ("item_id",)),
    "sqlite_autoindex_user_up_next_1": (1, "pk", 0, ("user_id", "item_id")),
}


def test_migrations_123_to_124_are_the_up_next_entries():
    got = [(v, d) for v, d, _ in MIGRATIONS if 123 <= v <= 124]
    assert got == [
        (123, "Add the Up Next queue"),
        (124, "Index the Up Next queue by item"),
    ]


def test_the_fixture_predates_the_entries(legacy):
    assert _TABLE not in _tables(legacy)
    names = {r[0] for r in legacy.execute("SELECT name FROM sqlite_master")}
    assert not names & _INDEXES
    versions = _versions(legacy)
    assert 122 in versions
    assert not versions & _VERSIONS


def _upgraded_matches_fresh(legacy, fresh):
    assert _TABLE in _tables(legacy)
    assert _columns(legacy, _TABLE) == _DESIGNED_COLUMNS == _columns(fresh, _TABLE)
    assert _fks(legacy, _TABLE) == _DESIGNED_FKS == _fks(fresh, _TABLE)
    indexes = _indexes(legacy)
    assert indexes == _indexes(fresh)
    assert {k: v[:4] for k, v in indexes.items()} == _DESIGNED_INDEXES
    assert _VERSIONS <= _versions(legacy)


def test_a_legacy_database_matches_a_fresh_one(legacy, db):
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_the_numbered_entries_alone_create_the_schema(legacy, db, monkeypatch):
    """With the runtime bootstrap held at its pre-123 text, only entries
    123-124 can build the table and its indexes (G98, codex-R9): deleting
    any one reds here."""
    _patch_bootstrap(monkeypatch, _bootstrap_sql_before_123())
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_a_second_run_changes_nothing(legacy):
    _run_migrations(legacy)
    before = _versions(legacy)
    _run_migrations(legacy)
    assert _versions(legacy) == before


def test_the_bootstrap_copy_matches_the_numbered_entries():
    # Both paths run entries 123-124 first, so the MIGRATION_TABLES copy is an
    # IF NOT EXISTS no-op in every upgrade test above: pin it to the entries.
    entries = {v: sql for v, _, sql in MIGRATIONS}
    copy = database.MIGRATION_TABLES
    table = re.search(rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);", copy, re.S)
    assert table
    assert _ddl(table.group(0)) == _ddl(entries[123])
    index = re.search(r"CREATE INDEX IF NOT EXISTS idx_user_up_next_item [^;]*;", copy)
    assert index
    assert _ddl(index.group(0)) == _ddl(entries[124])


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


def _read(db, user_id, item_id, outcome=None):
    return db.execute(
        "INSERT INTO user_reads (user_id, item_id, outcome) VALUES (?, ?, ?) RETURNING id",
        (user_id, item_id, outcome),
    ).fetchone()[0]


def test_the_designed_ddl_is_the_one_in_the_design():
    """Entry 123 is the design's CREATE, word for word (design § 1)."""
    entries = {v: sql for v, _, sql in MIGRATIONS}
    assert _ddl(entries[123]) == _ddl(
        """CREATE TABLE IF NOT EXISTS user_up_next (
            user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            item_id    INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
            position   INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (user_id, item_id)
        )"""
    )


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


def _queue(db, user_id, item_id, position=1):
    db.execute(
        "INSERT INTO user_up_next (user_id, item_id, position) VALUES (?, ?, ?)",
        (user_id, item_id, position),
    )


def test_an_item_is_queued_once_per_user(db):
    ann, bob = _user(db, "ann"), _user(db, "bob")
    item = _item(db, "One")
    _queue(db, ann, item)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _queue(db, ann, item, 2)
    # Another user, and another item, are different slots.
    _queue(db, bob, item)
    _queue(db, ann, _item(db, "Two"), 2)


def test_position_is_required(db):
    ann = _user(db, "ann")
    with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
        db.execute(
            "INSERT INTO user_up_next (user_id, item_id) VALUES (?, ?)",
            (ann, _item(db, "One")),
        )


def test_deleting_the_item_or_the_user_removes_their_rows():
    with get_db() as conn:
        ann, bob = _user(conn, "ann"), _user(conn, "bob")
        gone, kept = _item(conn, "Gone"), _item(conn, "Kept")
        _queue(conn, ann, gone)
        _queue(conn, ann, kept, 2)
        _queue(conn, bob, kept)
    with get_db() as conn:
        conn.execute("DELETE FROM items WHERE id = ?", (gone,))
        conn.execute("DELETE FROM users WHERE id = ?", (ann,))
    with get_db() as conn:
        assert [tuple(r) for r in conn.execute(
            "SELECT user_id, item_id FROM user_up_next")] == [(bob, kept)]
