"""Migrations 112-114: `household_members.can_see_wishlist` and `wishlist_claims`.

The legacy fixture is a v111 database built *without* the current
`MIGRATION_TABLES` (G98): `SCHEMA`, every entry up to 111 replayed as the
runner would, then `bootstrap_sql_before(111)` with the `wishlist_claims`
CREATE and its index stripped. The helper strips columns (the new
`household_members` column goes by itself), never tables.

Two paths hide a broken copy, so each gets its own pin:

- `_run_migrations` runs `executescript(MIGRATION_TABLES)` after the numbered
  loop, so a deleted entry 113 or 114 would only lose its `schema_version`
  row. `test_the_numbered_entries_alone_create_the_schema` holds the runtime
  bootstrap at its pre-112 text, so there only the numbered entries can
  build it.
- A fresh boot replays every numbered entry (`_backfill_versions`) before
  `MIGRATION_TABLES` runs, so entry 112's ALTER adds the column even when the
  `MIGRATION_TABLES` copy lacks it, and `test_schema_parity` stays green.
  `test_the_bootstrap_create_alone_carries_the_flag` builds the table from
  `SCHEMA` + `MIGRATION_TABLES` with no numbered entry replayed (plan-review
  codex R11).
"""

import re
import sqlite3

import pytest

import app.database as database
from app.database import MIGRATIONS, SCHEMA, _run_migrations, get_db
from tests.conftest import bootstrap_sql_before, replay_entry

_TABLE = "wishlist_claims"
_INDEX = "idx_wishlist_claims_household"
_VERSIONS = {112, 113, 114}


def _bootstrap_sql_before_112():
    sql, hits = re.subn(
        rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);\n",
        "",
        bootstrap_sql_before(111),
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
    # The comment above the CREATE names the view, so test the statements.
    assert not re.search(rf"(?:EXISTS|ON) {_TABLE}\b", sql)
    assert "can_see_wishlist" not in sql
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
        if version > 111:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(_bootstrap_sql_before_112())
    conn.execute("INSERT OR IGNORE INTO households (id, name) VALUES (1, 'Home')")
    uid = conn.execute(
        "INSERT INTO users (username, password, display_name, role)"
        " VALUES ('old', 'x', 'Old', 'viewer') RETURNING id"
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO household_members (household_id, user_id, role)"
        " VALUES (1, ?, 'viewer')",
        (uid,),
    )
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
    """name -> (unique, origin, columns, normalised SQL) for the new table."""
    out = {}
    for idx in conn.execute(f"PRAGMA index_list({_TABLE})"):
        # PRAGMA index_list: name 1, unique 2, origin 3, partial 4.
        name = idx[1]
        cols = tuple(r[2] for r in conn.execute(f"PRAGMA index_info({name})"))
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (name,)
        ).fetchone()[0]
        out[name] = (idx[2], idx[3], cols, _ddl(sql) if sql else None)
    return out


_DESIGNED_COLUMNS = ["id", "household_id", "item_id", "claimed_by", "created_at"]
_DESIGNED_FKS = sorted([
    ("items", "item_id", "id", "CASCADE"),
    ("users", "claimed_by", "id", "CASCADE"),
])
_MEMBER_COLUMNS = ["household_id", "user_id", "role", "created_at", "can_see_wishlist"]


def test_migrations_112_to_114_are_the_gift_entries():
    got = [(v, d) for v, d, _ in MIGRATIONS if 112 <= v <= 114]
    assert got == [
        (112, "Add household_members wishlist access"),
        (113, "Add wishlist claims"),
        (114, "Index wishlist claims by household"),
    ]


def test_the_fixture_predates_the_entries(legacy):
    assert _TABLE not in _tables(legacy)
    names = {r[0] for r in legacy.execute("SELECT name FROM sqlite_master")}
    assert _INDEX not in names
    assert "can_see_wishlist" not in [c[0] for c in _columns(legacy, "household_members")]
    versions = _versions(legacy)
    assert 111 in versions
    assert not versions & _VERSIONS


def _upgraded_matches_fresh(legacy, fresh):
    assert _TABLE in _tables(legacy)
    assert [c[0] for c in _columns(legacy, _TABLE)] == _DESIGNED_COLUMNS
    assert _columns(legacy, _TABLE) == _columns(fresh, _TABLE)
    assert _fks(legacy, _TABLE) == _DESIGNED_FKS == _fks(fresh, _TABLE)
    assert [c[0] for c in _columns(legacy, "household_members")] == _MEMBER_COLUMNS
    assert _columns(legacy, "household_members") == _columns(fresh, "household_members")
    flag = [c for c in _columns(legacy, "household_members") if c[0] == "can_see_wishlist"]
    assert flag == [("can_see_wishlist", "INTEGER", 1, "0", 0)]
    indexes = _indexes(legacy)
    assert indexes == _indexes(fresh)
    assert indexes[_INDEX][:3] == (0, "c", ("household_id", "claimed_by"))
    # UNIQUE (item_id) is the table's own autoindex.
    unique = [v for v in indexes.values() if v[1] == "u"]
    assert unique == [(1, "u", ("item_id",), None)]
    assert _VERSIONS <= _versions(legacy)
    # The ALTER kept the existing membership, unflagged.
    rows = legacy.execute(
        "SELECT role, can_see_wishlist FROM household_members"
    ).fetchall()
    assert [tuple(r) for r in rows] == [("viewer", 0)]


def test_a_legacy_database_matches_a_fresh_one(legacy, db):
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_the_numbered_entries_alone_create_the_schema(legacy, db, monkeypatch):
    """With the runtime bootstrap held at its pre-112 text, only entries
    112-114 can build the schema (G98): deleting any one reds here."""
    _patch_bootstrap(monkeypatch, _bootstrap_sql_before_112())
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_a_second_run_changes_nothing(legacy):
    _run_migrations(legacy)
    before = _versions(legacy)
    _run_migrations(legacy)
    assert _versions(legacy) == before


# -- The two schema paths agree (G1) ------------------------------------------


def test_the_bootstrap_copy_matches_the_numbered_entries():
    # Both paths run entries 113-114 first, so the MIGRATION_TABLES copy is an
    # IF NOT EXISTS no-op in every upgrade test above: pin it to the entries.
    entries = dict((v, sql) for v, _, sql in MIGRATIONS)
    copy = database.MIGRATION_TABLES
    table = re.search(
        rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);", copy, re.S
    ).group(0)
    assert _ddl(table) == _ddl(entries[113])
    index = re.search(rf"CREATE INDEX IF NOT EXISTS {_INDEX} [^;]*;", copy)
    assert index
    assert _ddl(index.group(0)) == _ddl(entries[114])


def test_the_bootstrap_create_alone_carries_the_flag():
    """`household_members` built from `SCHEMA` + `MIGRATION_TABLES` alone, no
    numbered entry replayed (codex R11). A fresh boot replays 66 and 112
    before `MIGRATION_TABLES` runs, so the ALTER would hide a copy that lacks
    the column; here nothing can."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(SCHEMA)
        create = re.search(
            r"CREATE TABLE IF NOT EXISTS household_members \(.*?\n\);",
            database.MIGRATION_TABLES,
            re.S,
        )
        assert create
        conn.executescript(create.group(0))
        cols = {r[1]: r for r in conn.execute("PRAGMA table_info(household_members)")}
        assert "can_see_wishlist" in cols
        # type 2, notnull 3, dflt_value 4: the ALTER's own shape.
        assert tuple(cols["can_see_wishlist"][2:5]) == ("INTEGER", 1, "0")
        assert list(cols)[-1] == "can_see_wishlist"
    finally:
        conn.close()


# -- Behaviour, through get_db() where foreign keys are on (G149) -------------


def _user(db, name):
    return db.execute(
        "INSERT INTO users (username, password, display_name, role)"
        " VALUES (?, 'x', ?, 'viewer') RETURNING id",
        (name, name),
    ).fetchone()[0]


def _item(db, title, hid=1):
    return db.execute(
        "INSERT INTO items (title, household_id) VALUES (?, ?) RETURNING id",
        (title, hid),
    ).fetchone()[0]


def _claim(db, item_id, claimed_by, hid=1):
    return db.execute(
        f"INSERT INTO {_TABLE} (household_id, item_id, claimed_by)"
        " VALUES (?, ?, ?) RETURNING id",
        (hid, item_id, claimed_by),
    ).fetchone()[0]


def _claim_ids():
    with get_db() as conn:
        return [r[0] for r in conn.execute(f"SELECT id FROM {_TABLE} ORDER BY id")]


def test_a_new_member_row_is_unflagged(db):
    uid = _user(db, "ann")
    db.execute(
        "INSERT INTO household_members (household_id, user_id, role)"
        " VALUES (1, ?, 'viewer')",
        (uid,),
    )
    assert db.execute(
        "SELECT can_see_wishlist FROM household_members WHERE user_id = ?", (uid,)
    ).fetchone()[0] == 0


def test_deleting_the_item_removes_its_claim():
    with get_db() as conn:
        ann = _user(conn, "ann")
        gone, kept = _item(conn, "Gone"), _item(conn, "Kept")
        _claim(conn, gone, ann)
        keep = _claim(conn, kept, ann)
    with get_db() as conn:
        conn.execute("DELETE FROM items WHERE id = ?", (gone,))
    assert _claim_ids() == [keep]


def test_deleting_the_claimer_removes_their_claim():
    with get_db() as conn:
        ann, bob = _user(conn, "ann"), _user(conn, "bob")
        _claim(conn, _item(conn, "One"), ann)
        keep = _claim(conn, _item(conn, "Two"), bob)
    with get_db() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (ann,))
    assert _claim_ids() == [keep]


def test_an_item_takes_one_claim(db):
    item = _item(db, "One")
    _claim(db, item, _user(db, "ann"))
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _claim(db, item, _user(db, "bob"))
    # Another item is a different slot.
    _claim(db, _item(db, "Two"), _user(db, "cat"))
