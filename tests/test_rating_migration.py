"""Reading life T1: the rating columns (entries 102 and 103).

The legacy fixture is a v101 database: `SCHEMA`, every entry up to 101, and
the bootstrap tables as they stood then — `bootstrap_sql_before(101)` strips
the new `user_item_state.rating` line itself (G98, G109). It is upgraded by
`init_db()`, which runs `_run_migrations`.
"""

import re
import sqlite3

import pytest

import app.config as config
import app.database as database
from app import household
from app.database import MIGRATION_TABLES, MIGRATIONS, SCHEMA, get_db, init_db
from tests.conftest import bootstrap_sql_before, replay_entry

LAST = 101
COLUMNS = (("user_item_state", "rating"), ("items", "rating"))


def _build_v101(path):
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
    conn.executescript(bootstrap_sql_before(LAST))
    user_id = conn.execute(
        "INSERT INTO users (username, password, role) VALUES ('old', 'x', 'editor') "
        "RETURNING id").fetchone()[0]
    conn.execute("INSERT OR IGNORE INTO households (id, name) VALUES (1, 'Home')")
    conn.execute("INSERT OR IGNORE INTO household_members (household_id, user_id, role) "
                 "VALUES (1, ?, 'owner')", (user_id,))
    item_id = conn.execute(
        "INSERT INTO items (title, media_type, household_id) VALUES ('Old Book', 'book', 1) "
        "RETURNING id").fetchone()[0]
    conn.execute("INSERT INTO user_item_state (user_id, item_id, reading_status) "
                 "VALUES (?, ?, 'read')", (user_id, item_id))
    conn.commit()
    return conn, user_id, item_id


def _colnames(conn, table):
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


@pytest.fixture
def v101(tmp_path, monkeypatch):
    path = tmp_path / "v101.db"
    conn, user_id, item_id = _build_v101(path)
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    return conn, path, user_id, item_id


def test_the_fixture_predates_the_entries(v101):
    conn, _, _, _ = v101
    for table, column in COLUMNS:
        assert column not in _colnames(conn, table), (table, column)


def test_the_upgrade_adds_both_columns_and_keeps_the_row(v101):
    conn, path, user_id, item_id = v101
    conn.close()
    init_db()
    up = sqlite3.connect(path)
    for table, column in COLUMNS:
        assert column in _colnames(up, table), (table, column)
    assert up.execute(
        "SELECT reading_status, rating FROM user_item_state WHERE user_id = ? AND item_id = ?",
        (user_id, item_id)).fetchone() == ("read", None)
    applied = {r[0] for r in up.execute("SELECT version FROM schema_version")}
    assert {102, 103} <= applied

    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        view = [d[0] for d in db.execute("SELECT * FROM items_live").description]
        row = db.execute("SELECT reading_status, rating FROM items_live WHERE id = ?",
                         (item_id,)).fetchone()
    assert view == _colnames(up, "items")
    assert "rating" in view
    assert tuple(row) == ("read", None)


def test_the_bootstrap_create_carries_the_column():
    """G1's other half. On every path entry 102's ALTER adds the column
    before `executescript(MIGRATION_TABLES)` runs, so the parity test cannot
    see this line go missing (codex-R3). The CREATE text is pinned directly."""
    create = re.search(r"CREATE TABLE IF NOT EXISTS user_item_state \((.*?)\n\);",
                       MIGRATION_TABLES, flags=re.S)
    conn = sqlite3.connect(":memory:")
    conn.execute(f"CREATE TABLE user_item_state ({create.group(1)})")
    assert "rating" in _colnames(conn, "user_item_state")
    # Before the PRIMARY KEY, after `updated_at`: the place the ALTER puts it.
    assert _colnames(conn, "user_item_state")[-2:] == ["updated_at", "rating"]
