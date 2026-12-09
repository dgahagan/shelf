"""Households 2b: the per-user state and settings tables (entries 95-98)
and the upgrade copy of reading state and the reading log (99, 100).

The legacy fixture is a v94 database (14a shipped): `SCHEMA`, every entry up
to 94, and the bootstrap tables as they stood then — `bootstrap_sql_before(94)`
strips the two new columns itself, and `_before_95` strips the two new CREATEs
and the new index (G98, G109). It is upgraded by `init_db()`.

Every upgrade here stops short of migration 119, which moves `reading_log`
into `user_reads` and drops it (`tests/test_retire_reading_log_migration.py`):
these tests are about 95-100 and read `reading_log` after the upgrade. A fresh
install compared with them is built from the bootstrap as it stood before 119.
"""

import re
import sqlite3

import pytest

import app.config as config
import app.database as database
from app.database import MIGRATIONS, SCHEMA, init_db
from tests.conftest import _insert_item, bootstrap_sql_before, replay_entry

LAST = 94
RETIRE = 119
NEW_TABLES = ("user_item_state", "user_settings")
NEW_COLUMNS = (("reading_log", "user_id"), ("checkouts", "lent_by"))


def _before_95():
    sql = bootstrap_sql_before(LAST)
    for table in NEW_TABLES:
        sql, hits = re.subn(
            rf"CREATE TABLE IF NOT EXISTS {table} \(.*?\n\);\n", "", sql, flags=re.S
        )
        assert hits == 1, table
    sql, hits = re.subn(
        r"CREATE INDEX IF NOT EXISTS idx_user_item_state_item[^;]*;\n", "", sql
    )
    assert hits == 1
    return sql


def _build_v94(path):
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > LAST:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)",
                     (version, description))
    conn.executescript(_before_95())
    conn.commit()
    return conn


def _names(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}


def _colnames(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _cols(conn, table):
    return [tuple(r[1:6]) for r in conn.execute(f"PRAGMA table_info({table})")]


def _fks(conn, table):
    return sorted(tuple(r[2:7]) for r in conn.execute(f"PRAGMA foreign_key_list({table})"))


def _point_at(monkeypatch, path):
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)


def _short_of_retirement(monkeypatch):
    """Every entry but 119, so `reading_log` survives the upgrade."""
    monkeypatch.setattr(database, "MIGRATIONS",
                        tuple(m for m in MIGRATIONS if m[0] != RETIRE))


@pytest.fixture
def v94(tmp_path, monkeypatch):
    path = tmp_path / "v94.db"
    conn = _build_v94(path)
    _point_at(monkeypatch, path)
    _short_of_retirement(monkeypatch)
    return conn, path


def test_the_fixture_predates_the_entries(v94):
    conn, _ = v94
    names = _names(conn)
    for table in NEW_TABLES:
        assert table not in names, table
    assert "idx_user_item_state_item" not in names
    for table, column in NEW_COLUMNS:
        assert table in names, table
        assert column not in _colnames(conn, table), (table, column)


def test_the_upgrade_adds_both_tables_and_both_columns(v94):
    conn, path = v94
    conn.close()
    init_db()
    up = sqlite3.connect(path)
    names = _names(up)
    for table in NEW_TABLES:
        assert table in names, table
    assert "idx_user_item_state_item" in names
    for table, column in NEW_COLUMNS:
        assert column in _colnames(up, table), (table, column)
    applied = {r[0] for r in up.execute("SELECT version FROM schema_version")}
    assert {95, 96, 97, 98} <= applied


def test_the_numbered_entries_alone_create_both_tables(v94, monkeypatch):
    """95 and 96 must create their tables in the loop, before
    executescript(MIGRATION_TABLES): T3's copies (99, 100) run there (G98).
    With the bootstrap held at its pre-95 text, only the entries can."""
    conn, path = v94
    conn.close()
    monkeypatch.setattr(database, "MIGRATION_TABLES", _before_95())
    init_db()
    names = _names(sqlite3.connect(path))
    for table in NEW_TABLES:
        assert table in names, f"{table} is missing: its numbered entry did not create it"


def test_a_second_boot_writes_nothing(v94):
    conn, path = v94
    conn.close()
    init_db()
    obs = sqlite3.connect(path)
    before = obs.execute("PRAGMA data_version").fetchone()[0]
    init_db()
    assert obs.execute("PRAGMA data_version").fetchone()[0] == before


def test_fresh_and_upgraded_have_the_same_shape(v94, tmp_path, monkeypatch):
    conn, path = v94
    conn.close()
    init_db()
    up = sqlite3.connect(path)
    fresh_path = tmp_path / "fresh.db"
    _point_at(monkeypatch, fresh_path)
    # 119's copy edit reversed by hand: `bootstrap_sql_before` reads the
    # capped MIGRATIONS, which no longer hold the step that carries it.
    before_119 = database.MIGRATION_TABLES.replace(
        database.READING_LOG_RETIRED, database.READING_LOG_CREATE)
    monkeypatch.setattr(database, "MIGRATION_TABLES", before_119)
    monkeypatch.setattr(database, "_MIGRATION_TABLE_NAMES", frozenset(
        re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", before_119)))
    init_db()
    fresh = sqlite3.connect(fresh_path)
    for table in (*NEW_TABLES, "reading_log", "checkouts"):
        assert _cols(up, table), table
        assert _cols(fresh, table) == _cols(up, table), table
        assert _fks(fresh, table) == _fks(up, table), table
    index = "SELECT sql FROM sqlite_master WHERE name = 'idx_user_item_state_item'"
    assert fresh.execute(index).fetchone() == up.execute(index).fetchone()


# -- Cascades, through get_db() so foreign keys are on (G149) ------------------


def _user(db, name):
    uid = db.execute(
        "INSERT INTO users (username, password, role) VALUES (?, 'x', 'editor') RETURNING id",
        (name,),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'member')",
        (uid,),
    )
    return uid


def _state(db, uid, item_id, status="read"):
    db.execute(
        "INSERT INTO user_item_state (user_id, item_id, reading_status) VALUES (?, ?, ?)",
        (uid, item_id, status),
    )


def _loan(db, item_id, lender):
    bid = db.execute("INSERT INTO borrowers (name) VALUES ('Bea') RETURNING id").fetchone()[0]
    return db.execute(
        "INSERT INTO checkouts (item_id, borrower_id, lent_by) VALUES (?, ?, ?) RETURNING id",
        (item_id, bid, lender),
    ).fetchone()[0]


def _count(db, sql, *args):
    return db.execute(sql, args).fetchone()[0]


def test_deleting_a_user_removes_their_rows_and_unsets_their_loans(db):
    ann, bob = _user(db, "ann"), _user(db, "bob")
    item = _insert_item(db)
    for uid in (ann, bob):
        _state(db, uid, item)
        db.execute("INSERT INTO user_settings (user_id, key, value) VALUES (?, 'notify_url', 'x')",
                   (uid,))
        db.execute("INSERT INTO user_reads (user_id, item_id, outcome) VALUES (?, ?, 'finished')",
                   (uid, item))
    loan = _loan(db, item, ann)

    db.execute("DELETE FROM users WHERE id = ?", (ann,))

    for table in ("user_item_state", "user_settings", "user_reads"):
        assert _count(db, f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", ann) == 0, table
        assert _count(db, f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", bob) == 1, table
    row = db.execute("SELECT lent_by FROM checkouts WHERE id = ?", (loan,)).fetchone()
    assert row is not None and row[0] is None


def test_purging_an_item_removes_every_users_state_for_it(db):
    ann, bob = _user(db, "ann"), _user(db, "bob")
    gone = _insert_item(db, title="Gone", isbn="9780000000033")
    kept = _insert_item(db, title="Kept", isbn="9780000000040")
    for uid in (ann, bob):
        _state(db, uid, gone)
        _state(db, uid, kept)

    db.execute("DELETE FROM items WHERE id = ?", (gone,))

    assert _count(db, "SELECT COUNT(*) FROM user_item_state WHERE item_id = ?", gone) == 0
    assert _count(db, "SELECT COUNT(*) FROM user_item_state WHERE item_id = ?", kept) == 2


# -- The upgrade copy (entries 99 and 100, decision 8) ------------------------
#
# Households: 1 and 2 have members; 3 has none. Users, in id order:
#   ann  — server admin (lowest id), owner of 1 only
#   bob  — member of 1, member of 2
#   cat  — viewer of 1
#   dan  — server admin (higher id), owner of 2
#   eve  — belongs to no household

ANN, BOB, CAT, DAN, EVE = 1, 2, 3, 4, 5
HH1_MEMBERS = {ANN, BOB, CAT}
HH2_MEMBERS = {BOB, DAN}


def _seed_v94(conn):
    conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second'), (3, 'Empty')")
    users = (
        (ANN, "ann", "admin", 1), (BOB, "bob", "editor", 0), (CAT, "cat", "viewer", 0),
        (DAN, "dan", "admin", 1), (EVE, "eve", "viewer", 0),
    )
    conn.executemany(
        "INSERT INTO users (id, username, password, role, is_server_admin) "
        "VALUES (?, ?, 'x', ?, ?)", users,
    )
    conn.executemany(
        "INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, ?)",
        ((1, ANN, "owner"), (1, BOB, "member"), (1, CAT, "viewer"),
         (2, BOB, "member"), (2, DAN, "owner")),
    )
    items = {}

    def item(key, hh, status=None, started=None, finished=None, hc=None,
             owned=1, deleted_at=None):
        items[key] = conn.execute(
            "INSERT INTO items (title, household_id, reading_status, date_started, "
            "date_finished, hardcover_user_book_id, owned, deleted_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (key, hh, status, started, finished, hc, owned, deleted_at),
        ).fetchone()[0]

    item("reading", 1, "reading", started="2026-01-01", hc=111)
    item("trashed", 1, "read", finished="2026-02-02", deleted_at="2026-03-03")
    item("neither", 1, "want_to_read", owned=0)
    item("hc_only", 1, hc=444)
    item("blank", 1, "")
    item("blank_dated", 1, "", started="2026-04-04")
    item("untouched", 1)
    item("hh2_read", 2, "read", finished="2026-05-05", hc=888)
    item("hh2_hc_only", 2, hc=999)
    item("hh3_read", 3, "read")
    logs = (
        (items["reading"], "read", "2025-01-01 10:00:00", "first"),
        (items["reading"], "read", "2025-06-01 10:00:00", None),
        (items["trashed"], "read", "2025-07-01 10:00:00", None),
        (items["hh2_read"], "read", "2025-08-01 10:00:00", None),
        (items["hh3_read"], "read", "2025-09-01 10:00:00", None),
    )
    conn.executemany(
        "INSERT INTO reading_log (item_id, status, date_finished, created_at, notes) "
        "VALUES (?, ?, '2025-01-01', ?, ?)", logs,
    )
    conn.commit()
    return items, logs


FROZEN = ("reading_status", "date_started", "date_finished", "hardcover_user_book_id")


def _frozen(conn):
    cols = ", ".join(FROZEN)
    return conn.execute(f"SELECT id, {cols} FROM items ORDER BY id").fetchall()


@pytest.fixture
def upgraded(v94):
    conn, path = v94
    items, logs = _seed_v94(conn)
    frozen = _frozen(conn)
    conn.close()
    init_db()
    up = sqlite3.connect(path)
    return up, items, logs, frozen, path


def _state_rows(conn, item_id):
    return {
        r[0]: tuple(r[1:])
        for r in conn.execute(
            "SELECT user_id, reading_status, date_started, date_finished, "
            "hardcover_user_book_id FROM user_item_state WHERE item_id = ?", (item_id,)
        )
    }


def test_every_member_of_the_items_household_gets_its_state(upgraded):
    up, items, *_ = upgraded
    rows = _state_rows(up, items["reading"])
    assert set(rows) == HH1_MEMBERS  # viewer cat included; dan and eve not
    for uid in (BOB, CAT):
        assert rows[uid] == ("reading", "2026-01-01", None, None)
    rows = _state_rows(up, items["hh2_read"])
    assert set(rows) == HH2_MEMBERS
    assert rows[BOB] == ("read", None, "2026-05-05", None)


def test_trashed_and_neither_items_are_copied(upgraded):
    up, items, *_ = upgraded
    assert {u: r[0] for u, r in _state_rows(up, items["trashed"]).items()} == dict.fromkeys(
        HH1_MEMBERS, "read")
    assert {u: r[0] for u, r in _state_rows(up, items["neither"]).items()} == dict.fromkeys(
        HH1_MEMBERS, "want_to_read")


def test_the_account_id_goes_to_the_lowest_admin_in_their_households_only(upgraded):
    up, items, *_ = upgraded
    assert _state_rows(up, items["reading"])[ANN] == ("reading", "2026-01-01", None, 111)
    # An item whose only personal value is the account id: ann's row alone.
    assert _state_rows(up, items["hc_only"]) == {ANN: (None, None, None, 444)}
    # Household 2: ann is not a member, and dan is not the lowest admin.
    assert _state_rows(up, items["hh2_read"])[DAN] == ("read", None, "2026-05-05", None)
    assert _state_rows(up, items["hh2_hc_only"]) == {}
    held = up.execute(
        "SELECT user_id FROM user_item_state WHERE hardcover_user_book_id IS NOT NULL"
    ).fetchall()
    assert {r[0] for r in held} == {ANN}


def test_a_blank_status_copies_as_null_and_no_all_null_row_is_made(upgraded):
    up, items, *_ = upgraded
    assert _state_rows(up, items["blank"]) == {}
    assert _state_rows(up, items["untouched"]) == {}
    rows = _state_rows(up, items["blank_dated"])
    assert rows == dict.fromkeys(HH1_MEMBERS, (None, "2026-04-04", None, None))
    all_null = up.execute(
        "SELECT COUNT(*) FROM user_item_state WHERE reading_status IS NULL "
        "AND date_started IS NULL AND date_finished IS NULL "
        "AND hardcover_user_book_id IS NULL"
    ).fetchone()[0]
    assert all_null == 0


def test_nobody_outside_the_household_gets_a_row(upgraded):
    up, items, *_ = upgraded
    for key, item_id in items.items():
        hh = up.execute("SELECT household_id FROM items WHERE id = ?", (item_id,)).fetchone()[0]
        allowed = {1: HH1_MEMBERS, 2: HH2_MEMBERS, 3: set()}[hh]
        assert set(_state_rows(up, item_id)) <= allowed, key
    assert up.execute("SELECT COUNT(*) FROM user_item_state WHERE user_id = ?",
                      (EVE,)).fetchone()[0] == 0


def _log(conn, item_id):
    return sorted(
        tuple(r) for r in conn.execute(
            "SELECT user_id, status, date_finished, created_at, notes FROM reading_log "
            "WHERE item_id = ?", (item_id,)
        )
    )


def test_each_log_row_is_copied_once_per_member_and_the_originals_go(upgraded):
    up, items, logs, *_ = upgraded
    for key, members in (("reading", HH1_MEMBERS), ("trashed", HH1_MEMBERS),
                         ("hh2_read", HH2_MEMBERS)):
        originals = [(created, notes) for iid, _s, created, notes in logs
                     if iid == items[key]]
        expected = sorted(
            (uid, "read", "2025-01-01", created, notes)
            for uid in members for created, notes in originals
        )
        assert _log(up, items[key]) == expected, key
    nulls = up.execute(
        "SELECT COUNT(*) FROM reading_log r JOIN items i ON i.id = r.item_id "
        "WHERE r.user_id IS NULL AND i.household_id IN (1, 2)"
    ).fetchone()[0]
    assert nulls == 0


def test_a_household_with_no_member_keeps_its_log_and_gets_no_state(upgraded):
    up, items, *_ = upgraded
    assert _log(up, items["hh3_read"]) == [
        (None, "read", "2025-01-01", "2025-09-01 10:00:00", None)]
    assert _state_rows(up, items["hh3_read"]) == {}


def test_the_frozen_item_columns_are_unchanged(upgraded):
    up, _items, _logs, frozen, _path = upgraded
    assert _frozen(up) == frozen


def test_a_second_boot_of_a_seeded_upgrade_writes_nothing(upgraded):
    up, *_ = upgraded
    before = up.execute("PRAGMA data_version").fetchone()[0]
    counts = [up.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("user_item_state", "reading_log")]
    init_db()
    assert up.execute("PRAGMA data_version").fetchone()[0] == before
    assert [up.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("user_item_state", "reading_log")] == counts


def test_both_copies_are_recorded(upgraded):
    up, *_ = upgraded
    applied = {r[0] for r in up.execute("SELECT version FROM schema_version")}
    assert {99, 100} <= applied


def test_a_fresh_install_runs_both_copies_as_no_ops(tmp_path, monkeypatch):
    path = tmp_path / "fresh.db"
    _point_at(monkeypatch, path)
    init_db()
    fresh = sqlite3.connect(path)
    applied = {r[0] for r in fresh.execute("SELECT version FROM schema_version")}
    assert {99, 100} <= applied
    assert fresh.execute("SELECT COUNT(*) FROM user_item_state").fetchone()[0] == 0
    # A fresh install never has the log: migration 119 retired it.
    assert "reading_log" not in _names(fresh)


def test_an_orphan_membership_gets_nothing_and_does_not_stop_the_boot(v94):
    """Diff review (codex B5): a membership whose user row is long gone (G179:
    rows from before foreign keys were enforced) must not fail the copies'
    new foreign keys. Library 4's only member is an orphan, so its log stays."""
    conn, path = v94
    items, _logs = _seed_v94(conn)
    conn.execute("INSERT INTO households (id, name) VALUES (4, 'Orphaned')")
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executemany(
        "INSERT INTO household_members (household_id, user_id, role) VALUES (?, 99, 'member')",
        ((1,), (4,)),
    )
    hh4 = conn.execute(
        "INSERT INTO items (title, household_id, reading_status) VALUES ('hh4', 4, 'read') "
        "RETURNING id").fetchone()[0]
    conn.execute("INSERT INTO reading_log (item_id, status, created_at) "
                 "VALUES (?, 'read', '2025-10-01 10:00:00')", (hh4,))
    conn.commit()
    conn.close()
    init_db()
    up = sqlite3.connect(path)
    assert set(_state_rows(up, items["reading"])) == HH1_MEMBERS
    assert _state_rows(up, hh4) == {}
    assert [r[0] for r in up.execute(
        "SELECT user_id FROM reading_log WHERE item_id = ?", (hh4,))] == [None]
    assert up.execute("SELECT COUNT(*) FROM reading_log WHERE user_id = 99").fetchone()[0] == 0
    assert {99, 100} <= {r[0] for r in up.execute("SELECT version FROM schema_version")}
