"""Migrations 115-118: the `user_reads` table and its three indexes.

The legacy fixture is a v114 database built *without* the current
`MIGRATION_TABLES` (G98): `SCHEMA`, every entry up to 114 replayed as the
runner would, then `bootstrap_sql_before(114)` with the `user_reads` CREATE
and its three indexes stripped.

`_run_migrations` ends with `executescript(MIGRATION_TABLES)`, so a deleted
entry would only lose its `schema_version` row there.
`test_the_numbered_entries_alone_create_the_schema` holds the runtime
bootstrap at its pre-115 text, so only entries 115-118 can build the table
and its indexes: deleting any one of them reds there (codex-R9).
"""

import re
import sqlite3

import pytest

import app.database as database
from app.database import MIGRATIONS, SCHEMA, _run_migrations, get_db
from tests.conftest import bootstrap_sql_before, replay_entry
from app.database import init_db

_TABLE = "user_reads"
_INDEXES = {"idx_user_reads_user_item", "idx_user_reads_item", "idx_user_reads_open"}
_VERSIONS = {115, 116, 117, 118}


def _bootstrap_sql_before_115():
    sql, hits = re.subn(
        rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);\n",
        "",
        bootstrap_sql_before(114),
        flags=re.S,
    )
    assert hits == 1
    # Its indexes are created above the cutoff, so `bootstrap_sql_before`
    # has already dropped them (codex-M2); the check below proves it.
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
        if version > 114:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(_bootstrap_sql_before_115())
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
    ("id", "INTEGER", 0, None, 1),
    ("user_id", "INTEGER", 1, None, 0),
    ("item_id", "INTEGER", 1, None, 0),
    ("started_at", "TEXT", 0, None, 0),
    ("ended_at", "TEXT", 0, None, 0),
    ("outcome", "TEXT", 0, None, 0),
    ("created_at", "TEXT", 1, "datetime('now')", 0),
    ("hardcover_read_id", "INTEGER", 0, None, 0),
    ("abs_finish_id", "TEXT", 0, None, 0),
    ("session_key", "TEXT", 0, None, 0),
    ("shared", "INTEGER", 1, "0", 0),
]
_DESIGNED_FKS = sorted([
    ("items", "item_id", "id", "CASCADE"),
    ("users", "user_id", "id", "CASCADE"),
])
_DESIGNED_INDEXES = {
    "idx_user_reads_user_item": (0, "c", 0, ("user_id", "item_id")),
    "idx_user_reads_item": (0, "c", 0, ("item_id",)),
    "idx_user_reads_open": (1, "c", 1, ("user_id", "item_id")),
    "idx_user_reads_hardcover": (1, "c", 1, ("user_id", "hardcover_read_id")),
    "idx_user_reads_abs_finish": (1, "c", 1, ("user_id", "abs_finish_id")),
    "idx_user_reads_session": (1, "c", 1, ("user_id", "session_key")),
}


def test_migrations_115_to_118_are_the_reads_entries():
    got = [(v, d) for v, d, _ in MIGRATIONS if 115 <= v <= 118]
    assert got == [
        (115, "Add user reads"),
        (116, "Index user reads by user and item"),
        (117, "Index user reads by item"),
        (118, "Allow one open read per user and item"),
    ]


def test_the_fixture_predates_the_entries(legacy):
    assert _TABLE not in _tables(legacy)
    names = {r[0] for r in legacy.execute("SELECT name FROM sqlite_master")}
    assert not names & _INDEXES
    versions = _versions(legacy)
    assert 114 in versions
    assert not versions & _VERSIONS


def _upgraded_matches_fresh(legacy, fresh):
    assert _TABLE in _tables(legacy)
    assert _columns(legacy, _TABLE) == _DESIGNED_COLUMNS == _columns(fresh, _TABLE)
    assert _fks(legacy, _TABLE) == _DESIGNED_FKS == _fks(fresh, _TABLE)
    indexes = _indexes(legacy)
    assert indexes == _indexes(fresh)
    assert {k: v[:4] for k, v in indexes.items()} == _DESIGNED_INDEXES
    assert indexes["idx_user_reads_open"][4].endswith("WHERE outcome IS NULL")
    assert _VERSIONS <= _versions(legacy)


def test_a_legacy_database_matches_a_fresh_one(legacy, db):
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_the_numbered_entries_alone_create_the_schema(legacy, db, monkeypatch):
    """With the runtime bootstrap held at its pre-115 text, only entries
    115-118 can build the table and its indexes (G98, codex-R9): deleting
    any one reds here."""
    _patch_bootstrap(monkeypatch, _bootstrap_sql_before_115())
    _run_migrations(legacy)
    _upgraded_matches_fresh(legacy, db)


def test_a_second_run_changes_nothing(legacy):
    _run_migrations(legacy)
    before = _versions(legacy)
    _run_migrations(legacy)
    assert _versions(legacy) == before


def test_the_bootstrap_copy_matches_the_numbered_entries():
    # Both paths run entries 115-118 first, so the MIGRATION_TABLES copy is an
    # IF NOT EXISTS no-op in every upgrade test above: pin it to the entries.
    entries = {v: sql for v, _, sql in MIGRATIONS}
    copy = database.MIGRATION_TABLES
    table = re.search(rf"CREATE TABLE IF NOT EXISTS {_TABLE} \(.*?\n\);", copy, re.S)
    assert table
    # Entries 125, 130, 142 and 143 add columns, which the copy carries last.
    assert _ddl(table.group(0)) == _ddl(entries[115]).replace(
        "created_at TEXT NOT NULL DEFAULT (datetime('now')) )",
        "created_at TEXT NOT NULL DEFAULT (datetime('now')), "
        "hardcover_read_id INTEGER, abs_finish_id TEXT, "
        "session_key TEXT, shared INTEGER NOT NULL DEFAULT 0 )",
    )
    for version, name in (
        (116, "idx_user_reads_user_item"),
        (117, "idx_user_reads_item"),
        (118, "idx_user_reads_open"),
        (126, "idx_user_reads_hardcover"),
        (131, "idx_user_reads_abs_finish"),
        (144, "idx_user_reads_session"),
    ):
        index = re.search(rf"CREATE (?:UNIQUE )?INDEX IF NOT EXISTS {name} [^;]*;", copy)
        assert index, name
        assert _ddl(index.group(0)) == _ddl(entries[version])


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


def test_one_open_read_per_user_and_item(db):
    ann, bob = _user(db, "ann"), _user(db, "bob")
    item = _item(db, "One")
    _read(db, ann, item)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _read(db, ann, item)
    # Another user, and another item, are different slots.
    _read(db, bob, item)
    _read(db, ann, _item(db, "Two"))


def test_closed_reads_are_not_limited(db):
    ann = _user(db, "ann")
    item = _item(db, "One")
    _read(db, ann, item, "finished")
    _read(db, ann, item, "finished")
    _read(db, ann, item, "dnf")
    _read(db, ann, item)
    count = db.execute(
        "SELECT COUNT(*) FROM user_reads WHERE user_id = ? AND item_id = ?", (ann, item)
    ).fetchone()[0]
    assert count == 4


def test_outcome_takes_only_finished_or_dnf(db):
    ann = _user(db, "ann")
    item = _item(db, "One")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _read(db, ann, item, "paused")


def test_deleting_the_item_or_the_user_removes_their_reads():
    with get_db() as conn:
        ann, bob = _user(conn, "ann"), _user(conn, "bob")
        gone, kept = _item(conn, "Gone"), _item(conn, "Kept")
        _read(conn, ann, gone)
        _read(conn, ann, kept)
        keep = _read(conn, bob, kept)
    with get_db() as conn:
        conn.execute("DELETE FROM items WHERE id = ?", (gone,))
        conn.execute("DELETE FROM users WHERE id = ?", (ann,))
    with get_db() as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM user_reads")] == [keep]


# -- Migrations 125-126: the Hardcover read id (Hardcover sync v2) ------------

_HC_INDEX = "idx_user_reads_hardcover"


def _entry(version):
    return next(e for e in MIGRATIONS if e[0] == version)


def _legacy_124(tmp_path, up_to=124, bootstrap=None):
    """A database as an install at version `up_to` (124 by default) left it.
    `bootstrap` replaces the derived `bootstrap_sql_before(up_to)` text."""
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > up_to:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass  # a MIGRATION_TABLES table not created yet
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(bootstrap or bootstrap_sql_before(up_to))
    conn.commit()
    return conn


def _cols(conn):
    return {r[1] for r in conn.execute("PRAGMA table_info(user_reads)")}


def _idx_sql(conn, name=_HC_INDEX):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?",
        (name,),
    ).fetchone()
    return row[0] if row else None


def _seed_reader(conn, username="reader"):
    uid = conn.execute(
        "INSERT INTO users (username, password, role) "
        "VALUES (?, 'x', 'editor')",
        (username,),
    ).lastrowid
    iid = conn.execute("INSERT INTO items (title) VALUES (?)", (username,)).lastrowid
    return uid, iid


def test_entries_125_and_126_are_pinned_by_text():
    """By text, not by len(MIGRATIONS) (G203)."""
    assert _entry(125) == (
        125,
        "Link reads to Hardcover",
        "ALTER TABLE user_reads ADD COLUMN hardcover_read_id INTEGER",
    )
    version, description, sql = _entry(126)
    assert description == "Index Hardcover read ids per reader"
    assert sql == (
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reads_hardcover "
        "ON user_reads(user_id, hardcover_read_id) "
        "WHERE hardcover_read_id IS NOT NULL"
    )


def test_a_fresh_database_has_the_column_and_the_index(tmp_path, monkeypatch):
    
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "fresh" / "shelf.db")
    monkeypatch.setattr(database, "COVERS_DIR", tmp_path / "fresh" / "covers")
    init_db()
    with get_db() as db:
        assert "hardcover_read_id" in {
            r[1] for r in db.execute("PRAGMA table_info(user_reads)")
        }
        sql = _idx_sql(db)
        assert sql and "WHERE hardcover_read_id IS NOT NULL" in sql
        assert {126} <= {
            r[0] for r in db.execute("SELECT version FROM schema_version")
        }


def test_the_fixture_predates_the_column_and_the_index(tmp_path):
    conn = _legacy_124(tmp_path)
    try:
        assert "hardcover_read_id" not in _cols(conn)
        assert _idx_sql(conn) is None
        assert "outcome" in _cols(conn)
    finally:
        conn.close()


def test_bootstrap_sql_before_drops_the_index_below_126():
    assert _HC_INDEX not in bootstrap_sql_before(124)
    # At 125 the column exists but the index does not yet: migration 126
    # makes it, so the fixture must not (codex-M2, G98).
    assert _HC_INDEX not in bootstrap_sql_before(125)
    assert "hardcover_read_id" not in bootstrap_sql_before(124)
    assert _HC_INDEX in bootstrap_sql_before(126)
    assert "hardcover_read_id" in bootstrap_sql_before(125)


def test_a_125_install_has_the_column_and_126_alone_adds_the_index(tmp_path):
    """codex-M2. *Mutation:* keeping an above-cutoff index whose columns the
    cutoff already has (the codex-R5 rule) puts the index in the 125 fixture,
    and the first assertion reds."""
    conn = _legacy_124(tmp_path, up_to=125)
    try:
        assert "hardcover_read_id" in _cols(conn)
        assert _idx_sql(conn) is None
        _run_migrations(conn)
        assert "WHERE hardcover_read_id IS NOT NULL" in (_idx_sql(conn) or "")
    finally:
        conn.close()


def test_an_upgrade_gains_both_and_keeps_existing_reads(tmp_path):
    conn = _legacy_124(tmp_path)
    try:
        uid, iid = _seed_reader(conn)
        conn.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, "
            "outcome, created_at) VALUES (?, ?, '2024-01-02', '2024-02-03', "
            "'finished', '2024-03-04 05:06:07')",
            (uid, iid),
        )
        conn.commit()
        before = dict(conn.execute("SELECT * FROM user_reads").fetchone())

        _run_migrations(conn)

        assert "hardcover_read_id" in _cols(conn)
        assert _idx_sql(conn) is not None
        after = dict(conn.execute("SELECT * FROM user_reads").fetchone())
        assert after.pop("hardcover_read_id") is None
        assert after.pop("abs_finish_id") is None
        assert after.pop("session_key") is None
        assert after.pop("shared") == 0
        assert after == before
    finally:
        conn.close()


def test_the_index_is_unique_per_reader_and_ignores_nulls(tmp_path):
    conn = _legacy_124(tmp_path)
    try:
        u1, iid = _seed_reader(conn, "one")
        u2, _ = _seed_reader(conn, "two")
        conn.commit()
        _run_migrations(conn)

        def add(uid, hid):
            conn.execute(
                "INSERT INTO user_reads (user_id, item_id, outcome, "
                "hardcover_read_id) VALUES (?, ?, 'finished', ?)",
                (uid, iid, hid),
            )

        add(u1, 7)
        with pytest.raises(sqlite3.IntegrityError):
            add(u1, 7)
        add(u2, 7)  # the same id for another user is allowed
        for _ in range(3):
            add(u1, None)  # any number of NULLs
        add(u1, 8)
    finally:
        conn.close()


# -- Migrations 130-131: the Audiobookshelf finish id -------------------------

_ABS_INDEX = "idx_user_reads_abs_finish"


def _bootstrap_sql_before_130():
    """`bootstrap_sql_before(129)`, with both additions also stripped by name:
    the helper reads them from MIGRATIONS, so with an entry deleted it would
    leave its column or index in the fixture (G109)."""
    sql = bootstrap_sql_before(129)
    sql = re.sub(r",\n\s*abs_finish_id TEXT(?=\n)", "", sql)
    sql = re.sub(rf"CREATE UNIQUE INDEX IF NOT EXISTS {_ABS_INDEX} [^\n]*\n", "", sql)
    assert "abs_finish_id" not in sql
    return sql


def _legacy_129(tmp_path, monkeypatch):
    """A database as a version 129 install left it. The runtime bootstrap is
    held at the same text, so only the numbered entries can add anything (G98)."""
    sql = _bootstrap_sql_before_130()
    conn = _legacy_124(tmp_path, up_to=129, bootstrap=sql)
    _patch_bootstrap(monkeypatch, sql)
    return conn


def test_entries_130_and_131_are_pinned_by_text():
    got = [e for e in MIGRATIONS if 130 <= e[0] <= 131]
    assert got == [
        (130, "Link reads to Audiobookshelf finishes",
         "ALTER TABLE user_reads ADD COLUMN abs_finish_id TEXT"),
        (131, "Index Audiobookshelf finishes per reader",
         "CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reads_abs_finish "
         "ON user_reads(user_id, abs_finish_id) "
         "WHERE abs_finish_id IS NOT NULL"),
    ]


def test_bootstrap_sql_before_drops_the_abs_column_and_index():
    assert "abs_finish_id" not in bootstrap_sql_before(129)
    at_130 = bootstrap_sql_before(130)
    assert "abs_finish_id TEXT" in at_130
    assert _ABS_INDEX not in at_130
    assert _ABS_INDEX in bootstrap_sql_before(131)


def test_an_upgrade_from_129_gains_both_and_keeps_existing_reads(tmp_path, monkeypatch):
    conn = _legacy_129(tmp_path, monkeypatch)
    try:
        assert "hardcover_read_id" in _cols(conn)
        assert "abs_finish_id" not in _cols(conn)
        assert _idx_sql(conn, _ABS_INDEX) is None
        uid, iid = _seed_reader(conn)
        conn.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, "
            "outcome, created_at, hardcover_read_id) VALUES (?, ?, '2024-01-02', "
            "'2024-02-03', 'finished', '2024-03-04 05:06:07', 55)",
            (uid, iid),
        )
        conn.commit()
        before = dict(conn.execute("SELECT * FROM user_reads").fetchone())

        _run_migrations(conn)

        assert "abs_finish_id" in _cols(conn)
        assert "WHERE abs_finish_id IS NOT NULL" in (_idx_sql(conn, _ABS_INDEX) or "")
        after = dict(conn.execute("SELECT * FROM user_reads").fetchone())
        assert after.pop("abs_finish_id") is None
        assert after.pop("session_key") is None
        assert after.pop("shared") == 0
        assert after == before
    finally:
        conn.close()


def test_a_130_install_has_the_column_and_131_alone_adds_the_index(tmp_path, monkeypatch):
    sql = bootstrap_sql_before(130)
    conn = _legacy_124(tmp_path, up_to=130, bootstrap=sql)
    try:
        assert "abs_finish_id" in _cols(conn)
        assert _idx_sql(conn, _ABS_INDEX) is None
        _patch_bootstrap(monkeypatch, sql)
        _run_migrations(conn)
        assert "WHERE abs_finish_id IS NOT NULL" in (_idx_sql(conn, _ABS_INDEX) or "")
    finally:
        conn.close()


def test_the_abs_index_is_unique_per_reader_and_ignores_nulls(tmp_path, monkeypatch):
    conn = _legacy_129(tmp_path, monkeypatch)
    try:
        u1, iid = _seed_reader(conn, "one")
        u2, _ = _seed_reader(conn, "two")
        conn.commit()
        _run_migrations(conn)

        def add(uid, finish):
            conn.execute(
                "INSERT INTO user_reads (user_id, item_id, outcome, "
                "abs_finish_id) VALUES (?, ?, 'finished', ?)",
                (uid, iid, finish),
            )

        add(u1, "p1:1000")
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            add(u1, "p1:1000")
        add(u2, "p1:1000")  # the same id for another reader is allowed
        add(u1, "p1:2000")  # a later finish on the same progress row
        for _ in range(3):
            add(u1, None)  # any number of NULLs
    finally:
        conn.close()


# -- Migrations 142-144: the session key and the shared mark ------------------

_SESSION_INDEX = "idx_user_reads_session"


def _bootstrap_sql_before_142():
    """`bootstrap_sql_before(141)`, with the three additions also stripped by
    name, for the reason in `_bootstrap_sql_before_130` (G109)."""
    sql = bootstrap_sql_before(141)
    sql = re.sub(r",\n\s*session_key TEXT(?=[,\n])", "", sql)
    sql = re.sub(r",\n\s*shared INTEGER NOT NULL DEFAULT 0(?=[,\n])", "", sql)
    sql = re.sub(rf"CREATE UNIQUE INDEX IF NOT EXISTS {_SESSION_INDEX} [^\n]*\n", "", sql)
    # The comment above the CREATE names the columns, so test the statements.
    assert not re.search(r"\n\s*(?:session_key|shared)\s", sql)
    assert _SESSION_INDEX not in sql
    return sql


def _legacy_141(tmp_path, monkeypatch):
    """A database as a version 141 install left it. The runtime bootstrap is
    held at the same text, so only the numbered entries can add anything (G98)."""
    sql = _bootstrap_sql_before_142()
    conn = _legacy_124(tmp_path, up_to=141, bootstrap=sql)
    _patch_bootstrap(monkeypatch, sql)
    return conn


def test_entries_142_to_144_are_pinned_by_text():
    got = [e for e in MIGRATIONS if 142 <= e[0] <= 144]
    assert got == [
        (142, "Add session key to reads",
         "ALTER TABLE user_reads ADD COLUMN session_key TEXT"),
        (143, "Add shared mark to reads",
         "ALTER TABLE user_reads ADD COLUMN shared INTEGER NOT NULL DEFAULT 0"),
        (144, "Allow one read per user and session key",
         "CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reads_session "
         "ON user_reads(user_id, session_key) WHERE session_key IS NOT NULL"),
    ]


def test_bootstrap_sql_before_drops_the_session_columns_and_index():
    at_141, at_142, at_143 = (bootstrap_sql_before(v) for v in (141, 142, 143))
    assert at_141 == _bootstrap_sql_before_142()
    assert "    session_key TEXT" in at_142
    assert "    shared INTEGER" not in at_142
    assert "    shared INTEGER" in at_143
    assert _SESSION_INDEX not in at_143
    assert _SESSION_INDEX in bootstrap_sql_before(144)


def test_an_upgrade_from_141_reads_every_existing_read_as_not_shared(
        tmp_path, db, monkeypatch):
    conn = _legacy_141(tmp_path, monkeypatch)
    try:
        assert "abs_finish_id" in _cols(conn)
        assert not {"session_key", "shared"} & _cols(conn)
        assert _idx_sql(conn, _SESSION_INDEX) is None
        uid, iid = _seed_reader(conn)
        conn.executemany(
            "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, "
            "outcome, created_at, hardcover_read_id, abs_finish_id) "
            "VALUES (?, ?, ?, ?, ?, '2024-03-04 05:06:07', ?, ?)",
            [
                (uid, iid, "2024-01-02", "2024-02-03", "finished", 55, "p1:1"),
                (uid, iid, "2024-02-04", None, "dnf", None, None),
                (uid, iid, "2024-03-04", None, None, None, None),
            ],
        )
        conn.commit()
        rows = "SELECT * FROM user_reads ORDER BY id"
        before = [dict(r) for r in conn.execute(rows)]
        assert len(before) == 3

        _run_migrations(conn)

        after = [dict(r) for r in conn.execute(rows)]
        assert after == [{**r, "session_key": None, "shared": 0} for r in before]
        assert _columns(conn, _TABLE) == _DESIGNED_COLUMNS == _columns(db, _TABLE)
        assert _indexes(conn) == _indexes(db)
        assert {142, 143, 144} <= _versions(conn)
    finally:
        conn.close()


def test_the_session_index_is_unique_per_user_and_ignores_nulls(tmp_path, monkeypatch):
    conn = _legacy_141(tmp_path, monkeypatch)
    try:
        u1, i1 = _seed_reader(conn, "one")
        u2, i2 = _seed_reader(conn, "two")
        conn.commit()
        _run_migrations(conn)

        def add(uid, iid, key):
            conn.execute(
                "INSERT INTO user_reads (user_id, item_id, outcome, session_key) "
                "VALUES (?, ?, 'finished', ?)",
                (uid, iid, key),
            )

        add(u1, i1, "k1")
        for item in (i1, i2):  # one read per submission, whatever the item
            with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
                add(u1, item, "k1")
        add(u2, i1, "k1")  # everyone in one submission shares its key
        add(u1, i1, "k2")  # a second submission for the same book
        for _ in range(3):
            add(u1, i1, None)  # any number of NULLs
    finally:
        conn.close()
