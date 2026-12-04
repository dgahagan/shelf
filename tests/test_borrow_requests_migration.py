"""Migrations 104-108: the `borrow_requests` table and `borrowers.user_id`.

The legacy fixture is a v103 database built *without* the current
`MIGRATION_TABLES` (G98): `SCHEMA`, every entry up to 103 replayed as the
runner would, then `bootstrap_sql_before(103)` with the borrow_requests
CREATE and its three indexes stripped. The helper strips columns
(`borrowers.user_id` goes by itself), never tables.

The table has no seed rows, and `_run_migrations` runs
`executescript(MIGRATION_TABLES)` after the numbered loop, so with the normal
bootstrap a deleted entry 104-107 would only lose its `schema_version` row.
`test_the_numbered_entries_alone_create_the_table` holds the runtime
bootstrap at its pre-104 text, so there only the numbered entries can create
the table and its indexes.
"""

import re
import sqlite3

import pytest

import app.database as database
from app import household
from app.database import MIGRATIONS, SCHEMA, _run_migrations, get_db
from tests.conftest import bootstrap_sql_before, replay_entry

_TABLE = "borrow_requests"
_INDEXES = (
    "idx_borrow_requests_pending",
    "idx_borrow_requests_household",
    "idx_borrow_requests_requester",
)


def _bootstrap_sql_before_104():
    sql, hits = re.subn(
        rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);\n",
        "",
        bootstrap_sql_before(103),
        flags=re.S,
    )
    assert hits == 1
    # An index left behind would raise `no such table` on the fixture.
    sql, hits = re.subn(
        rf"CREATE (?:UNIQUE )?INDEX IF NOT EXISTS idx_{_TABLE}_\w+ ON {_TABLE}\b[^;]*;\n",
        "",
        sql,
    )
    assert hits == 3
    assert _TABLE not in sql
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
        if version > 103:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(_bootstrap_sql_before_104())
    conn.execute("INSERT INTO borrowers (name) VALUES ('Kept')")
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
    """name -> (unique, partial, columns, normalised SQL) for the new table."""
    out = {}
    for idx in conn.execute(f"PRAGMA index_list({_TABLE})"):
        # PRAGMA index_list: name 1, unique 2, origin 3, partial 4.
        name = idx[1]
        cols = tuple(r[2] for r in conn.execute(f"PRAGMA index_info({name})"))
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (name,)
        ).fetchone()[0]
        out[name] = (idx[2], idx[4], cols, _ddl(sql) if sql else None)
    return out


_DESIGNED_COLUMNS = [
    "id", "household_id", "item_id", "requester_id", "status", "note",
    "reply", "decided_by", "decided_at", "checkout_id", "created_at",
]
_DESIGNED_FKS = sorted([
    ("items", "item_id", "id", "CASCADE"),
    ("users", "requester_id", "id", "CASCADE"),
    ("users", "decided_by", "id", "SET NULL"),
    ("checkouts", "checkout_id", "id", "SET NULL"),
])
_BORROWER_COLUMNS = ["id", "name", "household_id", "created_at", "user_id"]


def test_migrations_104_to_108_are_the_borrow_request_entries():
    got = [(v, d) for v, d, _ in MIGRATIONS if 104 <= v <= 108]
    assert got == [
        (104, "Add borrow requests"),
        (105, "Add borrow requests pending key"),
        (106, "Add borrow requests household index"),
        (107, "Add borrow requests requester index"),
        (108, "Add borrowers user"),
    ]


def test_the_fixture_predates_the_entries(legacy):
    assert _TABLE not in _tables(legacy)
    names = {r[0] for r in legacy.execute("SELECT name FROM sqlite_master")}
    assert not names & set(_INDEXES)
    assert "user_id" not in [c[0] for c in _columns(legacy, "borrowers")]
    versions = _versions(legacy)
    assert 103 in versions
    assert not versions & {104, 105, 106, 107, 108}


def _upgraded_matches_fresh(legacy, fresh):
    assert _TABLE in _tables(legacy)
    assert [c[0] for c in _columns(legacy, _TABLE)] == _DESIGNED_COLUMNS
    assert _columns(legacy, _TABLE) == _columns(fresh, _TABLE)
    assert _fks(legacy, _TABLE) == _DESIGNED_FKS == _fks(fresh, _TABLE)
    assert [c[0] for c in _columns(legacy, "borrowers")] == _BORROWER_COLUMNS
    assert _columns(legacy, "borrowers") == _columns(fresh, "borrowers")
    assert ("users", "user_id", "id", "SET NULL") in _fks(legacy, "borrowers")
    assert _fks(legacy, "borrowers") == _fks(fresh, "borrowers")
    indexes = _indexes(legacy)
    assert set(indexes) == set(_INDEXES)
    assert indexes == _indexes(fresh)
    unique, partial, cols, sql = indexes["idx_borrow_requests_pending"]
    assert (unique, partial, cols) == (1, 1, ("item_id", "requester_id"))
    assert sql.endswith("WHERE status = 'pending'")
    assert indexes["idx_borrow_requests_household"][:3] == (
        0, 0, ("household_id", "status"))
    assert indexes["idx_borrow_requests_requester"][:3] == (0, 0, ("requester_id",))
    assert {104, 105, 106, 107, 108} <= _versions(legacy)
    # The ALTER kept the existing borrower, unlinked.
    rows = legacy.execute("SELECT name, user_id FROM borrowers").fetchall()
    assert [tuple(r) for r in rows] == [("Kept", None)]


def test_a_legacy_database_matches_a_fresh_one(legacy, db):
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_the_numbered_entries_alone_create_the_table(legacy, db, monkeypatch):
    """With the runtime bootstrap held at its pre-104 text, only entries
    104-108 can build the schema (G98): deleting any one reds here."""
    _patch_bootstrap(monkeypatch, _bootstrap_sql_before_104())
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_a_second_run_changes_nothing(legacy):
    _run_migrations(legacy)
    before = _versions(legacy)
    _run_migrations(legacy)
    assert _versions(legacy) == before


# -- The two schema paths agree (G1) ------------------------------------------


def test_the_bootstrap_copy_matches_the_numbered_entries():
    # Both paths run entries 104-107 first, so the MIGRATION_TABLES copy is an
    # IF NOT EXISTS no-op in every upgrade test above: pin it to the entries.
    entries = dict((v, sql) for v, _, sql in MIGRATIONS)
    copy = database.MIGRATION_TABLES
    table = re.search(
        rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);", copy, re.S
    ).group(0)
    assert _ddl(table) == _ddl(entries[104])
    for version, name in zip((105, 106, 107), _INDEXES):
        index = re.search(rf"CREATE (?:UNIQUE )?INDEX IF NOT EXISTS {name} [^;]*;", copy)
        assert index, name
        assert _ddl(index.group(0)) == _ddl(entries[version])


def _borrowers_create(sql):
    return re.search(
        r"CREATE TABLE IF NOT EXISTS borrowers \((.*?)\n\);", sql, re.S
    ).group(1)


def test_a_pre_83_bootstrap_has_the_old_key_and_no_user_id():
    body = _borrowers_create(bootstrap_sql_before(82))
    assert re.search(r"\bname\s+TEXT NOT NULL UNIQUE\b", body)
    assert "UNIQUE(household_id, name)" not in body
    assert "user_id" not in body
    assert "REFERENCES users" not in body


def test_a_pre_104_bootstrap_has_the_household_key_and_no_user_id():
    body = _borrowers_create(bootstrap_sql_before(103))
    assert "UNIQUE(household_id, name)" in body
    assert "user_id" not in body
    assert "REFERENCES users" not in body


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


def _request(db, item_id, requester_id, hid=1, status="pending", **extra):
    cols = {"household_id": hid, "item_id": item_id, "requester_id": requester_id,
            "status": status, **extra}
    return db.execute(
        f"INSERT INTO {_TABLE} ({', '.join(cols)}) "
        f"VALUES ({', '.join('?' for _ in cols)}) RETURNING id",
        tuple(cols.values()),
    ).fetchone()[0]


def test_a_fresh_request_defaults_to_pending(db):
    rid = _request(db, _item(db, "One"), _user(db, "ann"), status="pending")
    row = db.execute(f"SELECT * FROM {_TABLE} WHERE id = ?", (rid,)).fetchone()
    assert row["status"] == "pending"
    assert row["created_at"]
    db.execute(
        f"INSERT INTO {_TABLE} (household_id, item_id, requester_id) VALUES (1, ?, ?)",
        (_item(db, "Two"), _user(db, "bob")),
    )
    assert db.execute(
        f"SELECT status FROM {_TABLE} ORDER BY id DESC LIMIT 1"
    ).fetchone()[0] == "pending"


def test_status_outside_the_four_states_is_refused(db):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _request(db, _item(db, "One"), _user(db, "ann"), status="fulfilled")


def test_one_pending_request_per_item_and_requester(db):
    item, ann = _item(db, "One"), _user(db, "ann")
    first = _request(db, item, ann)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _request(db, item, ann)
    # Another requester, or another item, is a different slot.
    _request(db, item, _user(db, "bob"))
    _request(db, _item(db, "Two"), ann)
    # A decided row frees the slot; decided rows never collide.
    db.execute(f"UPDATE {_TABLE} SET status = 'declined' WHERE id = ?", (first,))
    second = _request(db, item, ann)
    db.execute(f"UPDATE {_TABLE} SET status = 'cancelled' WHERE id = ?", (second,))
    _request(db, item, ann)
    assert db.execute(
        f"SELECT COUNT(*) FROM {_TABLE} WHERE item_id = ? AND requester_id = ?",
        (item, ann),
    ).fetchone()[0] == 3


def test_deleting_a_user_removes_their_requests_and_unlinks_them(db):
    keep, drop = _user(db, "keep"), _user(db, "drop")
    item = _item(db, "One")
    mine = _request(db, item, drop)
    decided = _request(db, _item(db, "Two"), keep, status="declined",
                       decided_by=drop, decided_at="2026-12-01")
    bor = db.execute(
        "INSERT INTO borrowers (name, user_id) VALUES ('Linked', ?) RETURNING id",
        (drop,),
    ).fetchone()[0]
    db.execute("DELETE FROM users WHERE id = ?", (drop,))
    ids = [r[0] for r in db.execute(f"SELECT id FROM {_TABLE}")]
    assert mine not in ids
    assert ids == [decided]
    row = db.execute(
        f"SELECT status, decided_by FROM {_TABLE} WHERE id = ?", (decided,)
    ).fetchone()
    assert tuple(row) == ("declined", None)
    # The borrower and its record stay; only the link goes.
    assert tuple(db.execute(
        "SELECT name, user_id FROM borrowers WHERE id = ?", (bor,)
    ).fetchone()) == ("Linked", None)


def test_deleting_an_item_removes_its_requests(db):
    ann = _user(db, "ann")
    gone, kept = _item(db, "Gone"), _item(db, "Kept")
    _request(db, gone, ann)
    keep = _request(db, kept, ann)
    db.execute("DELETE FROM items WHERE id = ?", (gone,))
    assert [r[0] for r in db.execute(f"SELECT id FROM {_TABLE}")] == [keep]


def test_deleting_the_loan_nulls_checkout_id(db):
    ann = _user(db, "ann")
    item = _item(db, "One")
    bor = db.execute(
        "INSERT INTO borrowers (name, user_id) VALUES ('Ann', ?) RETURNING id", (ann,)
    ).fetchone()[0]
    loan = db.execute(
        "INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?) RETURNING id",
        (item, bor),
    ).fetchone()[0]
    rid = _request(db, item, ann, status="approved", checkout_id=loan,
                   decided_at="2026-12-01")
    db.execute("DELETE FROM checkouts WHERE id = ?", (loan,))
    row = db.execute(
        f"SELECT status, checkout_id FROM {_TABLE} WHERE id = ?", (rid,)
    ).fetchone()
    assert tuple(row) == ("approved", None)


def test_the_live_view_reads_only_its_households_requests():
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        ann = _user(conn, "ann")
        one = _request(conn, _item(conn, "One", 1), ann, hid=1)
        two = _request(conn, _item(conn, "Two", 2), ann, hid=2)
    with household.household_scope(None), get_db() as conn:
        assert conn.execute(f"SELECT COUNT(*) FROM {_TABLE}_live").fetchone()[0] == 0
    with household.household_scope(2), get_db() as conn:
        assert [r[0] for r in conn.execute(f"SELECT id FROM {_TABLE}_live")] == [two]
    with household.household_scope(1), get_db() as conn:
        assert [r[0] for r in conn.execute(f"SELECT id FROM {_TABLE}_live")] == [one]


# -- Planner (G180) ------------------------------------------------------------

# The shape of T5's pending count: the live view, pending only, and the item
# tested through items_live by EXISTS so the view is not materialised.
_PENDING_COUNT = (
    f"SELECT COUNT(*) FROM {_TABLE}_live r WHERE r.status = 'pending' "
    "AND EXISTS (SELECT 1 FROM items_live i WHERE i.id = r.item_id)"
)


def test_the_pending_count_uses_the_household_index_once_analyzed(db):
    ann = _user(db, "ann")
    for n in range(40):
        item = _item(db, f"Item {n}")
        _request(db, item, ann, status="pending" if n % 4 == 0 else "declined")
    db.commit()
    db.execute("ANALYZE")
    plan = [r[3] for r in db.execute(f"EXPLAIN QUERY PLAN {_PENDING_COUNT}")]
    assert any("idx_borrow_requests_household" in line for line in plan), plan
    assert not any("MATERIALIZE" in line for line in plan), plan
    assert db.execute(_PENDING_COUNT).fetchone()[0] == 10
