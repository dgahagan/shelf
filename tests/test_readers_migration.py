"""Migrations 139-141: `users.managed`, the `reader_guardians` table, its index.

The legacy fixture is a v138 database built *without* the current
`MIGRATION_TABLES` (G98, G109): `SCHEMA`, every entry up to 138 replayed as the
runner would, then `bootstrap_sql_before(138)` with the `reader_guardians`
CREATE stripped by hand (R6). `bootstrap_sql_before` derives its column and
index strips from `MIGRATIONS`, so deleting entry 139 or 141 would also stop it
stripping their lines; the fixture strips both by name too (a no-op while the
entries exist) so a deleted entry reds on its own column or index, not on the
fixture's precondition (G109).

`_run_migrations` ends with `executescript(MIGRATION_TABLES)`, so every upgrade
here holds the runtime bootstrap at its pre-139 text: only the numbered entries
can add the column, the table and the index.
"""

import re
import sqlite3

import pytest

import app.config as config
import app.database as database
from app import household
from app.database import MIGRATIONS, SCHEMA, _run_migrations, get_db
from tests.conftest import bootstrap_sql_before, replay_entry

LAST = 138
TABLE = "reader_guardians"
INDEX = "idx_reader_guardians_guardian"


def _bootstrap_sql_before_139():
    sql = bootstrap_sql_before(LAST)
    sql, hits = re.subn(
        rf"CREATE TABLE IF NOT EXISTS {TABLE} \(.*?\n\);\n", "", sql, flags=re.S
    )
    assert hits == 1
    # By name as well as by derivation (G109): no-ops while 139 and 141 exist.
    sql = re.sub(r",\n\s*managed\s+INTEGER NOT NULL DEFAULT 0(?=\n\);)", "", sql)
    sql = re.sub(rf"^CREATE INDEX IF NOT EXISTS {INDEX}\b[^\n]*\n", "", sql, flags=re.M)
    # The comment above the CREATE names the table, so test the statements.
    assert not re.search(rf"(?:EXISTS|ON) {TABLE}\b", sql)
    users = re.search(r"CREATE TABLE IF NOT EXISTS users \((.*?)\n\);", sql, re.S).group(1)
    assert "managed" not in users
    return sql


def _patch_bootstrap(monkeypatch, sql):
    monkeypatch.setattr(database, "MIGRATION_TABLES", sql)
    monkeypatch.setattr(
        database,
        "_MIGRATION_TABLE_NAMES",
        frozenset(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", sql)),
    )


def _build_v138(path):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > LAST:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(_bootstrap_sql_before_139())
    conn.commit()
    return conn


@pytest.fixture
def legacy(tmp_path):
    conn = _build_v138(tmp_path / "legacy.db")
    yield conn
    conn.close()


def _tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _index_names(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}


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
        keys = tuple(r[2] for r in conn.execute(f"PRAGMA index_xinfo({idx[1]})") if r[5])
        out[idx[1]] = (idx[2], idx[3], idx[4], keys)
    return out


def _ddl(sql):
    return re.sub(r"\s+", " ", sql).strip().rstrip(";")


def _entry(version):
    return {v: sql for v, _, sql in MIGRATIONS}.get(version)


_DESIGNED_COLUMNS = [
    ("reader_id", "INTEGER", 1, None, 1),
    ("guardian_id", "INTEGER", 1, None, 2),
    ("household_id", "INTEGER", 1, None, 0),
    ("created_at", "TEXT", 1, "datetime('now')", 0),
]
_DESIGNED_FKS = sorted([
    ("users", "reader_id", "id", "CASCADE"),
    ("users", "guardian_id", "id", "CASCADE"),
    ("households", "household_id", "id", "CASCADE"),
])
# The key is (reader_id, guardian_id); the index leads with guardian_id.
# Nothing leads with household_id (G180).
_DESIGNED_INDEXES = {
    "sqlite_autoindex_reader_guardians_1": (1, "pk", 0, ("reader_id", "guardian_id")),
    INDEX: (0, "c", 0, ("guardian_id",)),
}
_MANAGED = ("managed", "INTEGER", 1, "0", 0)


def test_migrations_139_to_141_are_the_reader_entries():
    assert [(v, d) for v, d, _ in MIGRATIONS if 139 <= v <= 141] == [
        (139, "Add users managed flag"),
        (140, "Add reader guardians"),
        (141, "Index reader guardians by guardian"),
    ]


def test_the_fixture_predates_the_entries(legacy):
    assert TABLE not in _tables(legacy)
    assert INDEX not in _index_names(legacy)
    assert "managed" not in {c[0] for c in _columns(legacy, "users")}
    versions = _versions(legacy)
    assert LAST in versions
    assert not versions & {139, 140, 141}


def test_the_numbered_entries_alone_build_the_schema(legacy, db, monkeypatch):
    """With the runtime bootstrap held at its pre-139 text, only entries
    139-141 can add the column, the table and the index (G98): deleting
    139 reds on the column, 140 on the table."""
    _patch_bootstrap(monkeypatch, _bootstrap_sql_before_139())
    _run_migrations(legacy)
    assert _MANAGED in _columns(legacy, "users")
    assert _columns(legacy, "users") == _columns(db, "users")
    assert TABLE in _tables(legacy)
    assert _columns(legacy, TABLE) == _DESIGNED_COLUMNS == _columns(db, TABLE)
    assert _fks(legacy, TABLE) == _DESIGNED_FKS == _fks(db, TABLE)
    assert _indexes(legacy, TABLE) == _DESIGNED_INDEXES == _indexes(db, TABLE)
    assert {139, 140, 141} <= _versions(legacy)


def test_existing_users_upgrade_as_ordinary_accounts(legacy, monkeypatch):
    for name in ("ada", "ed"):
        legacy.execute(
            "INSERT INTO users (username, password, role) VALUES (?, 'x', 'editor')", (name,)
        )
    legacy.commit()
    _patch_bootstrap(monkeypatch, _bootstrap_sql_before_139())
    _run_migrations(legacy)
    rows = legacy.execute("SELECT username, managed FROM users ORDER BY username").fetchall()
    assert [tuple(r) for r in rows] == [("ada", 0), ("ed", 0)]


def test_a_second_run_changes_nothing(legacy, monkeypatch):
    _patch_bootstrap(monkeypatch, _bootstrap_sql_before_139())
    _run_migrations(legacy)

    def state():
        return (_versions(legacy), _columns(legacy, "users"), _columns(legacy, TABLE),
                _indexes(legacy, TABLE))

    before = state()
    _run_migrations(legacy)
    assert state() == before


def test_both_copies_are_the_designed_ddl():
    # Both upgrade paths run entry 140 first, so the MIGRATION_TABLES copy is an
    # IF NOT EXISTS no-op in every upgrade test above: pin it here.
    copy = re.search(
        rf"CREATE TABLE IF NOT EXISTS {TABLE} \(.*?\n\);", database.MIGRATION_TABLES, re.S
    )
    assert copy
    assert _ddl(_entry(140)) == _ddl(copy.group(0))
    line = re.search(rf"^CREATE INDEX IF NOT EXISTS {INDEX}\b[^\n]*", database.MIGRATION_TABLES,
                     re.M)
    assert line
    assert _ddl(_entry(141)) == _ddl(line.group(0))


# --- the upgraded database, read through get_db() (foreign keys on, G149) ----

@pytest.fixture
def upgraded(legacy, tmp_path, monkeypatch):
    """The legacy file upgraded, then opened only through get_db() (R4)."""
    _patch_bootstrap(monkeypatch, _bootstrap_sql_before_139())
    _run_migrations(legacy)
    legacy.commit()
    path = tmp_path / "legacy.db"
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        ids = {}
        for name, managed in (("kid", 1), ("mum", 0), ("kid2", 1), ("dad", 0)):
            ids[name] = conn.execute(
                "INSERT INTO users (username, password, managed) VALUES (?, 'x', ?)"
                " RETURNING id", (name, managed),
            ).fetchone()[0]
        conn.execute(
            "INSERT INTO reader_guardians (reader_id, guardian_id, household_id)"
            " VALUES (?, ?, 1)", (ids["kid"], ids["mum"]),
        )
        conn.execute(
            "INSERT INTO reader_guardians (reader_id, guardian_id, household_id)"
            " VALUES (?, ?, 2)", (ids["kid2"], ids["dad"]),
        )
    return ids


def _guardian_rows():
    with household.household_scope(None), get_db() as conn:
        return sorted(
            tuple(r) for r in conn.execute(
                "SELECT reader_id, guardian_id, household_id FROM reader_guardians"
            )
        )


def _delete(sql, *args):
    with household.household_scope(None), get_db() as conn:
        conn.execute(sql, args)


def test_deleting_the_reader_removes_its_row(upgraded):
    _delete("DELETE FROM users WHERE id = ?", upgraded["kid"])
    assert _guardian_rows() == [(upgraded["kid2"], upgraded["dad"], 2)]


def test_deleting_the_guardian_removes_its_row(upgraded):
    _delete("DELETE FROM users WHERE id = ?", upgraded["mum"])
    assert _guardian_rows() == [(upgraded["kid2"], upgraded["dad"], 2)]


def test_deleting_the_library_removes_its_rows(upgraded):
    _delete("DELETE FROM households WHERE id = ?", 2)
    assert _guardian_rows() == [(upgraded["kid"], upgraded["mum"], 1)]


def test_the_live_view_reads_only_the_scoped_library(upgraded):
    for hid, expected in ((1, upgraded["kid"]), (2, upgraded["kid2"])):
        with household.household_scope(hid), get_db() as conn:
            got = [tuple(r) for r in conn.execute(
                "SELECT reader_id, household_id FROM reader_guardians_live"
            )]
        assert got == [(expected, hid)], hid
    with household.household_scope(None), get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM reader_guardians_live").fetchone()[0] == 0
