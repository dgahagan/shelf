"""Migration 119: `reading_log` moves into `user_reads`, and the table goes
(reading life 3a, design § 5, plan R8).

The legacy fixture is a v118 database built *without* the current
`MIGRATION_TABLES` (G98): `SCHEMA`, every entry up to 118 replayed as the
runner would, then `bootstrap_sql_before(118)`, which puts the `reading_log`
CREATE back through the step's `copy_edit`. It is seeded through raw SQL in
the shape the probe found on real databases
(`.devdocs/plan-reading-life-reads-probes/reading-log-shape.txt`): every log
row `read`, no notes, and `read` summaries with no log row at all (30 of 39
on the production copy). It is upgraded by `init_db()`.
"""

import re
import sqlite3

import pytest

import app.config as config
import app.database as database
from app.database import MIGRATIONS, SCHEMA, init_db
from tests.conftest import bootstrap_sql_before, replay_entry
from tests.test_reading_reconcile import _projects

LAST = 118
RETIRE = 119


def _build_v118(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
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
    conn.executescript(bootstrap_sql_before(LAST))
    conn.commit()
    return conn


def _point_at(monkeypatch, path):
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)


def _names(conn, kind):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,))}


@pytest.fixture
def v118(tmp_path, monkeypatch):
    path = tmp_path / "v118.db"
    conn = _build_v118(path)
    _point_at(monkeypatch, path)
    return conn, path


# -- The seed ------------------------------------------------------------------
#
# ann and bob are users; 99 is a user row long gone (G179). Log rows are
# inserted in an order that makes id order and the read order disagree, so
# "the latest log row" has to be found by the order key, not by id.

ANN, BOB, GONE = 1, 2, 99


def _seed(conn):
    conn.executemany(
        "INSERT INTO users (id, username, password, role) VALUES (?, ?, 'x', 'editor')",
        ((ANN, "ann"), (BOB, "bob")),
    )
    items = {}
    for key in ("logged", "summary_wins", "reading", "paused", "dnf", "read_nolog",
                "read_undated", "trashed", "want"):
        items[key] = conn.execute(
            "INSERT INTO items (title, household_id, deleted_at) VALUES (?, 1, ?) RETURNING id",
            (key, "2026-06-01 00:00:00" if key == "trashed" else None),
        ).fetchone()[0]

    def log(key, user, started, finished, created):
        return conn.execute(
            "INSERT INTO reading_log (item_id, status, date_started, date_finished, "
            "created_at, user_id) VALUES (?, 'read', ?, ?, ?, ?) RETURNING id",
            (items[key], started, finished, created, user),
        ).fetchone()[0]

    def state(key, user, status, started=None, finished=None):
        conn.execute(
            "INSERT INTO user_item_state (user_id, item_id, reading_status, date_started, "
            "date_finished) VALUES (?, ?, ?, ?, ?)",
            (user, items[key], status, started, finished),
        )

    logs = {
        "logged_new": log("logged", ANN, "2025-03-01", "2025-03-20", "2025-03-20 09:00:00"),
        "logged_old": log("logged", ANN, None, "2024-01-15", "2024-01-15 09:00:00"),
        "logged_bob": log("logged", BOB, None, "2024-07-07", "2024-07-07 09:00:00"),
        "ownerless": log("logged", None, None, "2023-01-01", "2023-01-01 09:00:00"),
        # The newer finish has the lower id: the order key, not id, picks it.
        "wins_new": log("summary_wins", ANN, "2025-02-01", "2025-02-20", "2025-02-20 09:00:00"),
        "wins_old": log("summary_wins", ANN, None, "2024-02-20", "2024-02-20 09:00:00"),
        "reading_prev": log("reading", ANN, None, "2025-12-31", "2025-12-31 09:00:00"),
        "want_log": log("want", ANN, None, "2022-02-02", "2022-02-02 09:00:00"),
    }
    conn.execute("PRAGMA foreign_keys = OFF")
    logs["gone"] = log("logged", GONE, None, "2022-01-01", "2022-01-01 09:00:00")

    state("logged", ANN, "read", "2025-03-01", "2025-03-20")
    # The summary's dates differ from its latest log row: the summary wins.
    state("summary_wins", ANN, "read", "2025-02-02", "2025-02-21")
    # The old toggle kept date_finished on read -> reading (codex-R3).
    state("reading", ANN, "reading", "2026-01-01", "2025-12-31")
    state("paused", ANN, "paused", "2026-02-01")
    # A DNF's date_finished is outside the projection, and stays (G211).
    state("dnf", ANN, "dnf", "2026-03-01", "2025-05-05")
    state("read_nolog", ANN, "read", "2023-01-01", "2023-02-01")
    state("read_undated", BOB, "read")
    state("trashed", ANN, "read", None, "2026-05-05")
    state("want", ANN, "want_to_read")
    conn.commit()
    return items, logs


@pytest.fixture
def upgraded(v118):
    conn, path = v118
    items, logs = _seed(conn)
    log_rows = {k: tuple(conn.execute(
        "SELECT user_id, item_id, date_started, date_finished, created_at "
        "FROM reading_log WHERE id = ?", (v,)).fetchone()) for k, v in logs.items()}
    started = conn.execute("SELECT datetime('now')").fetchone()[0]
    conn.close()
    init_db()
    up = sqlite3.connect(path)
    up.row_factory = sqlite3.Row
    return up, items, log_rows, started


def _reads(conn, item_id, user_id=ANN):
    return [tuple(r) for r in conn.execute(
        "SELECT started_at, ended_at, outcome FROM user_reads "
        "WHERE item_id = ? AND user_id = ? ORDER BY id", (item_id, user_id))]


def _summary(conn, item_id, user_id=ANN):
    return tuple(conn.execute(
        "SELECT reading_status, date_started, date_finished FROM user_item_state "
        "WHERE item_id = ? AND user_id = ?", (item_id, user_id)).fetchone())


# -- The entry and the fixture -------------------------------------------------


def test_migration_119_is_the_retirement_step():
    got = [(v, d, s) for v, d, s in MIGRATIONS if v == RETIRE]
    assert got == [(RETIRE, "Move the reading log into reads",
                    database._retire_reading_log_step)]
    assert database.RETIRED_TABLES == {"reading_log": RETIRE}


def test_the_fixture_predates_the_step(v118):
    conn, _ = v118
    tables = _names(conn, "table")
    assert "reading_log" in tables
    assert "user_reads" in tables  # 115-118 ran
    assert "idx_reading_log_item" in _names(conn, "index")
    assert "user_id" in {r[1] for r in conn.execute("PRAGMA table_info(reading_log)")}
    versions = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    assert LAST in versions and RETIRE not in versions


# -- What the step carries -----------------------------------------------------


def test_every_owned_log_row_is_one_finished_read_with_its_dates(upgraded):
    up, items, logs, _ = upgraded
    # In log-id order: the copy keeps the log's order.
    assert [tuple(r) for r in up.execute(
        "SELECT user_id, item_id, started_at, ended_at, created_at FROM user_reads "
        "WHERE item_id = ? AND outcome = 'finished' ORDER BY id", (items["logged"],))] == [
        logs["logged_new"], logs["logged_old"], logs["logged_bob"]]
    assert _summary(up, items["logged"]) == ("read", "2025-03-01", "2025-03-20")


def test_an_ownerless_or_orphaned_log_row_is_not_carried(upgraded):
    up, items, logs, _ = upgraded
    users = {r[0] for r in up.execute(
        "SELECT user_id FROM user_reads WHERE item_id = ?", (items["logged"],))}
    assert users == {ANN, BOB}
    created = {r[0] for r in up.execute("SELECT created_at FROM user_reads")}
    assert logs["ownerless"][4] not in created and logs["gone"][4] not in created


def test_a_reading_and_a_paused_summary_each_have_one_open_read(upgraded):
    up, items, logs, _ = upgraded
    assert _reads(up, items["reading"]) == [
        (None, "2025-12-31", "finished"), ("2026-01-01", None, None)]
    assert _reads(up, items["paused"]) == [("2026-02-01", None, None)]


def test_a_reading_summary_loses_its_stale_finish_date(upgraded):
    """codex-R3: an open read has no end, so the summary's kept finish goes."""
    up, items, *_ = upgraded
    assert _summary(up, items["reading"]) == ("reading", "2026-01-01", None)
    assert _summary(up, items["paused"]) == ("paused", "2026-02-01", None)


def test_a_dnf_summary_has_one_dnf_read_and_keeps_its_finish_date(upgraded):
    up, items, *_ = upgraded
    assert _reads(up, items["dnf"]) == [("2026-03-01", None, "dnf")]
    assert _summary(up, items["dnf"]) == ("dnf", "2026-03-01", "2025-05-05")


def test_a_read_summary_with_no_log_row_has_one_finished_read(upgraded):
    """The 30-of-39 population: marked read, never logged."""
    up, items, _logs, started = upgraded
    assert _reads(up, items["read_nolog"]) == [("2023-01-01", "2023-02-01", "finished")]
    assert _reads(up, items["read_undated"], BOB) == [(None, None, "finished")]
    created = up.execute(
        "SELECT created_at FROM user_reads WHERE item_id = ?", (items["read_nolog"],)
    ).fetchone()[0]
    assert created >= started


def test_a_trashed_item_keeps_its_history(upgraded):
    up, items, *_ = upgraded
    assert _reads(up, items["trashed"]) == [(None, "2026-05-05", "finished")]


def test_the_summary_wins_over_its_latest_log_row(upgraded):
    """The latest log row by the order key (here the lower id) takes the
    summary's dates; the older one keeps its own."""
    up, items, logs, _ = upgraded
    assert _reads(up, items["summary_wins"]) == [
        ("2025-02-02", "2025-02-21", "finished"), (None, "2024-02-20", "finished")]
    created = [r[0] for r in up.execute(
        "SELECT created_at FROM user_reads WHERE item_id = ? ORDER BY id",
        (items["summary_wins"],))]
    assert created == [logs["wins_new"][4], logs["wins_old"][4]]


def test_upgrade_backdated_summary(v118):
    """codex-B4, owner's option A: a `read` summary corrected to a finish
    older than another log row wins. The latest log row takes the corrected
    dates and becomes the summary's read, behind the older row; the summary
    is not re-projected. A later summary date edit through the funnel moves
    that corrected read, never the other one."""
    from app import household
    from app.database import get_db
    from app.services import item_write

    conn, path = v118
    conn.execute("INSERT INTO users (id, username, password, role) "
                 "VALUES (?, 'ann', 'x', 'editor')", (ANN,))
    conn.execute("INSERT OR IGNORE INTO household_members (household_id, user_id, role) "
                 "VALUES (1, ?, 'admin')", (ANN,))
    item = conn.execute("INSERT INTO items (title, household_id) VALUES ('Backdated', 1) "
                        "RETURNING id").fetchone()[0]
    for started, finished, created in (
            ("2024-01-01", "2024-01-10", "2024-01-10 09:00:00"),
            ("2025-01-01", "2025-01-10", "2025-01-10 09:00:00")):
        conn.execute(
            "INSERT INTO reading_log (item_id, status, date_started, date_finished, "
            "created_at, user_id) VALUES (?, 'read', ?, ?, ?, ?)",
            (item, started, finished, created, ANN))
    conn.execute(
        "INSERT INTO user_item_state (user_id, item_id, reading_status, date_started, "
        "date_finished) VALUES (?, ?, 'read', '2023-01-01', '2023-01-10')", (ANN, item))
    conn.commit()
    conn.close()
    init_db()
    up = sqlite3.connect(path)
    up.row_factory = sqlite3.Row
    assert _summary(up, item) == ("read", "2023-01-01", "2023-01-10")
    assert _reads(up, item) == [("2024-01-01", "2024-01-10", "finished"),
                                ("2023-01-01", "2023-01-10", "finished")]
    up.close()

    with household.household_scope(1), household.user_scope(ANN), get_db() as db:
        item_write.update_item_fields(db, item, {"date_finished": "2023-01-12"})
    up = sqlite3.connect(path)
    up.row_factory = sqlite3.Row
    assert _summary(up, item) == ("read", "2023-01-01", "2023-01-12")
    assert _reads(up, item) == [("2024-01-01", "2024-01-10", "finished"),
                                ("2023-01-01", "2023-01-12", "finished")]


def test_a_want_to_read_summary_keeps_its_logged_read_and_has_no_open_read(upgraded):
    up, items, *_ = upgraded
    assert _reads(up, items["want"]) == [(None, "2022-02-02", "finished")]


def test_the_invariant_holds_for_every_user_and_item(upgraded):
    up, *_ = upgraded
    rows = [tuple(r) for r in up.execute(
        "SELECT s.user_id, s.item_id FROM user_item_state s "
        "JOIN items i ON i.id = s.item_id JOIN users u ON u.id = s.user_id")]
    assert len(rows) == 9
    for user_id, item_id in rows:
        assert _projects(user_id, item_id), (user_id, item_id)


# -- The table goes, and the step is safe to repeat or fail ---------------------


def test_reading_log_is_gone_and_the_step_is_recorded(upgraded):
    up, *_ = upgraded
    assert "reading_log" not in _names(up, "table")
    assert "idx_reading_log_item" not in _names(up, "index")
    assert up.execute(
        "SELECT 1 FROM schema_version WHERE version = ?", (RETIRE,)).fetchone()


def test_the_step_run_a_second_time_writes_nothing(upgraded):
    up, *_ = upgraded

    def counts():
        return [up.execute(sql).fetchone()[0] for sql in (
            "SELECT COUNT(*) FROM user_reads", "SELECT MAX(id) FROM user_reads",
            "SELECT COUNT(*) FROM user_item_state")]

    before, version = counts(), up.execute("PRAGMA data_version").fetchone()[0]
    database._retire_reading_log_step(up)
    up.commit()
    init_db()
    assert counts() == before
    assert up.execute("PRAGMA data_version").fetchone()[0] == version


def test_the_step_failing_leaves_reading_log_intact_and_user_reads_empty(
        v118, monkeypatch):
    """G16: copy, backfill and drop share `_apply_callable`'s transaction."""
    conn, path = v118
    _seed(conn)
    log_before = [tuple(r) for r in conn.execute("SELECT * FROM reading_log ORDER BY id")]
    state_before = [tuple(r) for r in conn.execute(
        "SELECT * FROM user_item_state ORDER BY user_id, item_id")]
    conn.close()

    def broken(db):
        database._retire_reading_log_step(db)
        assert db.execute("SELECT COUNT(*) FROM user_reads").fetchone()[0] > 0
        raise RuntimeError("after the copy")

    monkeypatch.setattr(database, "MIGRATIONS", tuple(
        (v, d, broken if v == RETIRE else s) for v, d, s in MIGRATIONS))
    with pytest.raises(RuntimeError, match="after the copy"):
        init_db()
    after = sqlite3.connect(path)
    assert [tuple(r) for r in after.execute(
        "SELECT * FROM reading_log ORDER BY id")] == log_before
    assert after.execute("SELECT COUNT(*) FROM user_reads").fetchone()[0] == 0
    assert [tuple(r) for r in after.execute(
        "SELECT * FROM user_item_state ORDER BY user_id, item_id")] == state_before
    assert not after.execute(
        "SELECT 1 FROM schema_version WHERE version = ?", (RETIRE,)).fetchone()


# -- A fresh install, and the retired-table machinery ---------------------------


def test_a_fresh_install_has_no_reading_log_and_records_entry_97(
        tmp_path, monkeypatch):
    path = tmp_path / "fresh.db"
    _point_at(monkeypatch, path)
    init_db()
    fresh = sqlite3.connect(path)
    applied = {r[0] for r in fresh.execute("SELECT version FROM schema_version")}
    assert {97, 100, RETIRE} <= applied
    assert "reading_log" not in _names(fresh, "table")
    assert "user_reads" in _names(fresh, "table")
    assert fresh.execute("SELECT COUNT(*) FROM user_reads").fetchone()[0] == 0


def test_the_upgraded_and_fresh_reads_tables_have_one_shape(upgraded, tmp_path, monkeypatch):
    up, *_ = upgraded
    path = tmp_path / "fresh.db"
    _point_at(monkeypatch, path)
    init_db()
    fresh = sqlite3.connect(path)
    for pragma in ("table_info", "foreign_key_list", "index_list"):
        assert ([tuple(r) for r in up.execute(f"PRAGMA {pragma}(user_reads)")]
                == [tuple(r) for r in fresh.execute(f"PRAGMA {pragma}(user_reads)")]), pragma
    assert not {"reading_log"} & (_names(up, "table") | _names(fresh, "table"))


def test_a_retired_table_is_benign_only_to_older_entries():
    benign = database._is_benign_migration_error
    missing = sqlite3.OperationalError("no such table: reading_log")
    assert benign(97, missing) is True
    assert benign(RETIRE - 1, missing) is True
    assert benign(RETIRE, missing) is False
    assert benign(97, sqlite3.OperationalError("no such table: reading_lgo")) is False


def test_the_bootstrap_copy_holds_the_marker_and_the_helper_restores_the_create():
    copy = database.MIGRATION_TABLES
    assert "reading_log" not in database._MIGRATION_TABLE_NAMES
    assert copy.count(database.READING_LOG_RETIRED) == 1
    assert database.READING_LOG_RETIRED.startswith("-- ")
    assert database.READING_LOG_RETIRED.endswith("\n")
    assert database.READING_LOG_CREATE not in copy
    before = bootstrap_sql_before(LAST)
    assert "CREATE TABLE IF NOT EXISTS reading_log" in before
    assert "CREATE INDEX IF NOT EXISTS idx_reading_log_item" in before
    assert database.READING_LOG_RETIRED not in before
    assert "CREATE TABLE IF NOT EXISTS reading_log" not in bootstrap_sql_before(RETIRE)
    # Below 97 the column that entry added is stripped from the restored CREATE.
    table = re.search(r"CREATE TABLE IF NOT EXISTS reading_log \((.*?)\n\);",
                      bootstrap_sql_before(96), re.S)
    assert table and "user_id" not in table.group(1)
