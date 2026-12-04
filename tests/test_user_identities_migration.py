"""Migration 101: the `user_identities` table (external sign-in identities).

The legacy fixture is a v100 database built *without* the current
`MIGRATION_TABLES` (G98): `SCHEMA`, every entry up to 100 replayed as the
runner would (a Python step is called, never passed to `execute`), then
`bootstrap_sql_before(100)` with the user_identities CREATE stripped.

The table has no seed rows, and `_run_migrations` runs
`executescript(MIGRATION_TABLES)` after the numbered loop, so with the normal
bootstrap a deleted entry 101 would only lose its `schema_version` row.
`test_the_numbered_entry_alone_creates_the_table` holds the runtime bootstrap
at its pre-101 text, so there only entry 101 can create the table.
"""

import importlib.util
import re
import sqlite3
from pathlib import Path

import pytest

import app.database as database
from app.database import MIGRATIONS, SCHEMA, _run_migrations
from tests.conftest import bootstrap_sql_before, replay_entry

_N = 101
_TABLE = "user_identities"
_ISSUER = "https://id.example.com"


def _bootstrap_sql_before_101():
    sql, hits = re.subn(
        rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);\n",
        "",
        bootstrap_sql_before(_N - 1),
        flags=re.S,
    )
    assert hits == 1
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
        if version > _N - 1:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(_bootstrap_sql_before_101())
    conn.commit()
    yield conn
    conn.close()


def _tables(conn):
    return {
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }


def _versions(conn):
    return {r[0] for r in conn.execute("SELECT version FROM schema_version")}


def _unique_keys(conn):
    keys = set()
    for idx in conn.execute(f"PRAGMA index_list({_TABLE})"):
        # PRAGMA index_list: name is index 1, unique 2, origin 3.
        if idx[2]:
            cols = tuple(r[2] for r in conn.execute(f"PRAGMA index_info({idx[1]})"))
            keys.add((cols, idx[3]))
    return keys


def _fks(conn):
    # PRAGMA foreign_key_list: table 2, from 3, to 4, on_delete 6.
    return sorted(
        (r[2], r[3], r[4], r[6])
        for r in conn.execute(f"PRAGMA foreign_key_list({_TABLE})")
    )


_DESIGNED_KEYS = {(("issuer", "subject"), "u"), (("user_id", "issuer"), "u")}
_DESIGNED_FKS = [("users", "user_id", "id", "CASCADE")]


def test_migration_101_is_the_user_identities_entry():
    assert [m[1] for m in MIGRATIONS if m[0] == _N] == ["Add user identities"]


def test_the_fixture_predates_the_entry(legacy):
    assert _TABLE not in _tables(legacy)
    assert "users" in _tables(legacy)
    versions = _versions(legacy)
    assert _N - 1 in versions
    assert _N not in versions


def test_a_legacy_database_gains_the_table(legacy):
    _run_migrations(legacy)
    assert _TABLE in _tables(legacy)
    assert _unique_keys(legacy) == _DESIGNED_KEYS
    assert _fks(legacy) == _DESIGNED_FKS
    assert _N in _versions(legacy)


def test_the_numbered_entry_alone_creates_the_table(legacy, monkeypatch):
    """With the runtime bootstrap held at its pre-101 text, only entry 101
    can create the table (G98): deleting it reds here on the table itself."""
    _patch_bootstrap(monkeypatch, _bootstrap_sql_before_101())
    _run_migrations(legacy)
    assert _TABLE in _tables(legacy), "entry 101 did not create user_identities"
    assert _unique_keys(legacy) == _DESIGNED_KEYS
    assert _fks(legacy) == _DESIGNED_FKS
    assert _N in _versions(legacy)


def test_a_second_run_changes_nothing(legacy):
    _run_migrations(legacy)
    before = _versions(legacy)
    _run_migrations(legacy)
    assert _versions(legacy) == before


# -- Fresh database, through get_db() (the `db` fixture) ----------------------


def test_a_fresh_database_has_the_designed_columns(db):
    cols = [r["name"] for r in db.execute(f"PRAGMA table_info({_TABLE})")]
    assert cols == [
        "id", "user_id", "issuer", "subject", "created_at", "last_used_at",
    ]


def test_a_fresh_database_has_both_unique_keys(db):
    assert _unique_keys(db) == _DESIGNED_KEYS


def test_a_fresh_database_cascades_from_users(db):
    assert _fks(db) == _DESIGNED_FKS


def _user(db, name):
    return db.execute(
        "INSERT INTO users (username, password, display_name, role)"
        " VALUES (?, 'x', ?, 'viewer')",
        (name, name),
    ).lastrowid


def _link(db, user_id, issuer, subject):
    return db.execute(
        "INSERT INTO user_identities (user_id, issuer, subject) VALUES (?, ?, ?)",
        (user_id, issuer, subject),
    ).lastrowid


def test_subject_and_issuer_compare_case_sensitively(db):
    ann, bob, cy = _user(db, "ann"), _user(db, "bob"), _user(db, "cy")
    _link(db, ann, _ISSUER, "Abc")
    _link(db, bob, _ISSUER, "abc")
    _link(db, cy, _ISSUER.upper().replace("HTTPS", "https"), "Abc")
    assert db.execute(f"SELECT COUNT(*) FROM {_TABLE}").fetchone()[0] == 3


def test_issuer_subject_is_unique(db):
    ann, bob = _user(db, "ann"), _user(db, "bob")
    _link(db, ann, _ISSUER, "sub-1")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _link(db, bob, _ISSUER, "sub-1")


def test_one_identity_per_user_per_issuer(db):
    ann = _user(db, "ann")
    _link(db, ann, _ISSUER, "sub-1")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _link(db, ann, _ISSUER, "sub-2")
    _link(db, ann, "https://other.example.com", "sub-1")


def test_deleting_a_user_removes_their_identities(db):
    """Through get_db(), where foreign keys are on (G149)."""
    keep, drop = _user(db, "keep"), _user(db, "drop")
    _link(db, keep, _ISSUER, "k")
    _link(db, drop, _ISSUER, "d")
    _link(db, drop, "https://other.example.com", "d")
    db.execute("DELETE FROM users WHERE id = ?", (drop,))
    rows = db.execute(f"SELECT user_id FROM {_TABLE}").fetchall()
    assert [r["user_id"] for r in rows] == [keep]


# -- Households lint: server-wide by absence (plan R2) ------------------------


def test_the_households_lint_treats_the_table_as_server_wide():
    path = Path(__file__).resolve().parents[1] / "scripts" / "check_items_live.py"
    spec = importlib.util.spec_from_file_location("_check_items_live", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert _TABLE not in mod.TENANT_VIEWS
    assert _TABLE not in mod.DIRECT_TABLES


def _ddl(sql):
    return re.sub(r"\s+", " ", sql).strip().rstrip(";")


def test_the_bootstrap_copy_matches_the_numbered_entry():
    # Both paths run entry 101 first, so the MIGRATION_TABLES copy is an
    # IF NOT EXISTS no-op in every test above: pin it to the entry (G1).
    entry = dict((v, sql) for v, _, sql in MIGRATIONS)[101]
    copy = re.search(
        r"CREATE TABLE IF NOT EXISTS user_identities \(.*?\n\);",
        database.MIGRATION_TABLES, re.S,
    ).group(0)
    assert _ddl(copy) == _ddl(entry)
