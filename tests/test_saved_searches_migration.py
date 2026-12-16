"""Migration 127: the `saved_searches` table.

The legacy fixture is a v126 database built *without* the current
`MIGRATION_TABLES` (G98): `SCHEMA`, every entry up to 126 replayed as the
runner would, then `bootstrap_sql_before(126)` with the `saved_searches`
CREATE stripped.

`_run_migrations` ends with `executescript(MIGRATION_TABLES)`, so a deleted
entry would only lose its `schema_version` row there.
`test_the_numbered_entry_alone_creates_the_table` holds the runtime bootstrap
at its pre-127 text, so only entry 127 can build the table.
"""

import re
import sqlite3

import pytest

import app.database as database
from app.database import MIGRATIONS, SCHEMA, _run_migrations, get_db
from tests.conftest import bootstrap_sql_before, replay_entry

_TABLE = "saved_searches"


def _bootstrap_sql_before_127():
    sql, hits = re.subn(
        rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);\n",
        "",
        bootstrap_sql_before(126),
        flags=re.S,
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
        if version > 126:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(_bootstrap_sql_before_127())
    conn.commit()
    yield conn
    conn.close()


def _tables(conn):
    return {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def _versions(conn):
    return {r[0] for r in conn.execute("SELECT version FROM schema_version")}


def _columns(conn):
    # PRAGMA table_info: name 1, type 2, notnull 3, dflt_value 4, pk 5.
    return [tuple(r[1:6]) for r in conn.execute(f"PRAGMA table_info({_TABLE})")]


def _fks(conn):
    # PRAGMA foreign_key_list: table 2, from 3, to 4, on_delete 6.
    return [(r[2], r[3], r[4], r[6]) for r in conn.execute(f"PRAGMA foreign_key_list({_TABLE})")]


def _indexes(conn):
    """name -> (unique, origin, partial, ((column, collation), ...))."""
    out = {}
    for idx in conn.execute(f"PRAGMA index_list({_TABLE})"):
        # index_list: name 1, unique 2, origin 3, partial 4.
        # index_xinfo: column 2, collation 4, key 5 (0 for the rowid).
        keys = tuple(
            (r[2], r[4]) for r in conn.execute(f"PRAGMA index_xinfo({idx[1]})") if r[5]
        )
        out[idx[1]] = (idx[2], idx[3], idx[4], keys)
    return out


def _ddl(sql):
    return re.sub(r"\s+", " ", sql).strip().rstrip(";")


def _entry():
    return {v: sql for v, _, sql in MIGRATIONS}.get(127)


_DESIGNED_COLUMNS = [
    ("id", "INTEGER", 0, None, 1),
    ("household_id", "INTEGER", 1, None, 0),
    ("user_id", "INTEGER", 1, None, 0),
    ("name", "TEXT", 1, None, 0),
    ("query", "TEXT", 1, None, 0),
    ("created_at", "TEXT", 1, "datetime('now')", 0),
]
# No key on household_id: the library sweep finds the table by that.
_DESIGNED_FKS = [("users", "user_id", "id", "CASCADE")]
_DESIGNED_INDEXES = {
    "sqlite_autoindex_saved_searches_1": (
        1, "u", 0, (("user_id", "BINARY"), ("household_id", "BINARY"), ("name", "NOCASE"))
    ),
}


def test_migration_127_is_the_saved_searches_entry():
    assert [(v, d) for v, d, _ in MIGRATIONS if v == 127] == [(127, "Add saved searches")]


def test_the_fixture_predates_the_entry(legacy):
    assert _TABLE not in _tables(legacy)
    versions = _versions(legacy)
    assert 126 in versions
    assert 127 not in versions


def _upgraded_matches_fresh(legacy, fresh):
    assert _TABLE in _tables(legacy)
    assert _columns(legacy) == _DESIGNED_COLUMNS == _columns(fresh)
    assert _fks(legacy) == _DESIGNED_FKS == _fks(fresh)
    assert _indexes(legacy) == _DESIGNED_INDEXES == _indexes(fresh)
    assert 127 in _versions(legacy)


def test_a_legacy_database_matches_a_fresh_one(legacy, db):
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_the_numbered_entry_alone_creates_the_table(legacy, db, monkeypatch):
    """With the runtime bootstrap held at its pre-127 text, only entry 127 can
    build the table (G98): deleting it reds here on the missing table."""
    _patch_bootstrap(monkeypatch, _bootstrap_sql_before_127())
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_a_second_run_changes_nothing(legacy):
    def state():
        return _versions(legacy), _columns(legacy), _fks(legacy), _indexes(legacy), [
            tuple(r) for r in legacy.execute(f"SELECT * FROM {_TABLE}")]

    _run_migrations(legacy)
    user = legacy.execute(
        "INSERT INTO users (username, password, display_name, role)"
        " VALUES ('ann', 'x', 'Ann', 'viewer') RETURNING id"
    ).fetchone()[0]
    legacy.execute(
        f"INSERT INTO {_TABLE} (household_id, user_id, name, query) VALUES (1, ?, 'One', 'q=a')",
        (user,),
    )
    legacy.commit()
    before = state()
    assert len(before[-1]) == 1
    _run_migrations(legacy)
    assert state() == before


def test_both_copies_are_the_designed_ddl():
    # Both upgrade paths run entry 127 first, so the MIGRATION_TABLES copy is
    # an IF NOT EXISTS no-op in every upgrade test above: pin it here.
    designed = _ddl(
        """CREATE TABLE IF NOT EXISTS saved_searches (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            household_id INTEGER NOT NULL,
            user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name         TEXT NOT NULL COLLATE NOCASE,
            query        TEXT NOT NULL,
            created_at   TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE (user_id, household_id, name)
        )"""
    )
    copy = re.search(
        rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);", database.MIGRATION_TABLES, re.S
    )
    assert copy
    assert _ddl(_entry()) == designed
    assert _ddl(copy.group(0)) == designed


def test_a_name_is_unique_without_case_per_reader_and_library():
    """The database's own rule, below the service's check."""
    insert = f"INSERT INTO {_TABLE} (household_id, user_id, name, query) VALUES (?, ?, ?, 'q=a')"
    with get_db() as db:
        ann, bob = (
            db.execute(
                "INSERT INTO users (username, password, display_name, role)"
                " VALUES (?, 'x', ?, 'viewer') RETURNING id", (name, name),
            ).fetchone()[0]
            for name in ("ann", "bob")
        )
        db.execute(insert, (1, ann, "Bedtime"))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(insert, (1, ann, "bedtime"))
        db.execute(insert, (2, ann, "bedtime"))
        db.execute(insert, (1, bob, "bedtime"))
