"""Households 2a: the server-admin flag, each token's library, the invites table.

The legacy fixture is a v89 database (13b shipped): `SCHEMA`, every string
entry up to 89, and the bootstrap tables as they stood then, with the
`household_invites` CREATE stripped (G98, G109). It is upgraded by `init_db()`.
"""

import re
import sqlite3

import pytest

import app.config as config
import app.database as database
from app.database import MIGRATIONS, SCHEMA, init_db
from tests.conftest import bootstrap_sql_before, replay_entry

LAST = 89


def _without_invites(sql):
    out = re.sub(r"CREATE TABLE IF NOT EXISTS household_invites \(.*?\n\);", "", sql, flags=re.S)
    assert out != sql
    return out


def _build_v89(path):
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
    conn.executescript(_without_invites(bootstrap_sql_before(LAST)))
    conn.commit()
    return conn


def _cols(conn, table):
    return [tuple(r[1:6]) for r in conn.execute(f"PRAGMA table_info({table})")]


def _fks(conn, table):
    return sorted(tuple(r[2:7]) for r in conn.execute(f"PRAGMA foreign_key_list({table})"))


@pytest.fixture
def v89(tmp_path, monkeypatch):
    path = tmp_path / "v89.db"
    conn = _build_v89(path)
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    users = {}
    for name, role in (("ada", "admin"), ("ed", "editor"), ("vi", "viewer"), ("lone", "editor")):
        users[name] = conn.execute(
            "INSERT INTO users (username, password, role) VALUES (?, 'x', ?) RETURNING id",
            (name, role)).fetchone()[0]
    for name, hid, mrole in (("ada", 1, "owner"), ("ed", 2, "member"), ("ed", 1, "member"), ("vi", 2, "viewer")):
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, ?)",
                     (hid, users[name], mrole))
    tokens = {}
    for name in ("ada", "ed", "vi", "lone"):
        tokens[name] = conn.execute(
            "INSERT INTO api_tokens (user_id, name, token_hash, prefix) VALUES (?, 't', ?, 'p') RETURNING id",
            (users[name], f"hash-{name}")).fetchone()[0]
    conn.commit()
    return conn, users, tokens, path


def test_the_fixture_predates_the_entries(v89):
    conn, *_ = v89
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'household_invites'").fetchone() is None
    assert "is_server_admin" not in {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    assert "household_id" not in {r[1] for r in conn.execute("PRAGMA table_info(api_tokens)")}


def test_the_upgrade_sets_server_admins_and_token_libraries(v89):
    conn, users, tokens, path = v89
    conn.close()
    init_db()
    db = sqlite3.connect(path)
    admins = {r[0] for r in db.execute("SELECT id FROM users WHERE is_server_admin = 1")}
    assert admins == {users["ada"]}
    lib = dict(db.execute("SELECT id, household_id FROM api_tokens"))
    assert lib[tokens["ada"]] == 1
    assert lib[tokens["ed"]] == 1      # lowest of {1, 2}: what it reads today
    assert lib[tokens["vi"]] == 2
    assert lib[tokens["lone"]] is None  # no membership: never resolves
    assert db.execute("SELECT COUNT(*) FROM household_invites").fetchone()[0] == 0


def test_a_second_boot_writes_nothing(v89):
    conn, _u, _t, path = v89
    conn.close()
    init_db()
    obs = sqlite3.connect(path)
    before = obs.execute("PRAGMA data_version").fetchone()[0]
    init_db()
    assert obs.execute("PRAGMA data_version").fetchone()[0] == before


def test_fresh_and_upgraded_have_the_same_shape(v89, tmp_path, monkeypatch):
    conn, _u, _t, path = v89
    conn.close()
    init_db()
    up = sqlite3.connect(path)
    fresh_path = tmp_path / "fresh.db"
    monkeypatch.setattr(config, "DATABASE_PATH", fresh_path)
    monkeypatch.setattr(database, "DATABASE_PATH", fresh_path)
    init_db()
    fresh = sqlite3.connect(fresh_path)
    for table in ("users", "api_tokens", "household_invites"):
        assert sorted(_cols(fresh, table)) == sorted(_cols(up, table)), table
        assert _fks(fresh, table) == _fks(up, table), table
