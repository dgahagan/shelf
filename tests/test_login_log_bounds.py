"""What a login attempt may write to log_entries: bounded and escaped."""

import logging
import time

import pytest

from app.database import get_db


@pytest.fixture
def info_logging(caplog):
    """The app logger may sit above INFO under pytest; the DB handler needs INFO to see it."""
    caplog.set_level(logging.INFO, logger="app")


def _messages(level=None, like="%"):
    with get_db() as db:
        sql = "SELECT message FROM log_entries WHERE message LIKE ?"
        args = [like]
        if level:
            sql += " AND level = ?"
            args.append(level)
        return [r["message"] for r in db.execute(sql + " ORDER BY id", args).fetchall()]


def test_long_username_is_truncated_in_failed_login_log(client, admin_user):
    name = "a" * 60_000
    r = client.post("/login", data={"username": name, "password": "wrong"})
    assert r.status_code == 401
    msgs = _messages("WARNING", "Failed login attempt%")
    assert len(msgs) == 1
    assert f"username='{'a' * 64}' (truncated)" in msgs[0]
    assert len(msgs[0]) < 300


def test_crlf_in_username_is_escaped(client, admin_user):
    client.post("/login", data={"username": "bob\r\nINFO forged", "password": "x"})
    msgs = _messages("WARNING", "Failed login attempt%")
    assert len(msgs) == 1
    assert "\r" not in msgs[0] and "\n" not in msgs[0]
    assert "(truncated)" not in msgs[0]


def test_successful_login_line_has_single_quotes(client, admin_user, info_logging):
    r = client.post("/login", data={"username": "admin", "password": "password123"},
                    follow_redirects=False)
    assert r.status_code == 303
    msgs = _messages("INFO", "User %logged in%")
    assert len(msgs) == 1
    assert msgs[0].startswith("User 'admin' logged in from ")


def test_setup_log_line_is_bounded_and_escaped(client, info_logging):
    name = "ab\n" + "z" * 5000
    r = client.post("/setup", data={
        "username": name, "password": "password123",
        "password_confirm": "password123",
    }, follow_redirects=False)
    assert r.status_code == 303
    msgs = _messages("INFO", "Setup completed%")
    assert len(msgs) == 1
    assert "\n" not in msgs[0] and "\r" not in msgs[0]
    assert msgs[0].startswith("Setup completed: admin user 'ab\\n")
    assert msgs[0].endswith("' (truncated) created")
    assert len(msgs[0]) < 300


def _fill(db, n):
    for i in range(n):
        db.execute(
            "INSERT INTO log_entries (level, module, message) VALUES ('INFO', 'app.t', ?)",
            (f"row {i}",),
        )
    db.commit()


def test_prune_keeps_newest_rows_by_id(db, monkeypatch):
    from app import log_handler
    _fill(db, 12)
    monkeypatch.setattr(log_handler, "LOG_MAX_ROWS", 5)
    # An hour ago on the monotonic clock, which counts from host boot: 0.0
    # is not "long ago" on a runner up for under an hour.
    monkeypatch.setattr(log_handler, "_last_prune", time.monotonic() - log_handler._PRUNE_INTERVAL - 1)
    monkeypatch.setattr(log_handler, "_emits_since_prune", 0)
    log_handler.SQLiteHandler()._maybe_prune()
    rows = db.execute("SELECT message FROM log_entries ORDER BY id").fetchall()
    assert [r["message"] for r in rows] == [f"row {i}" for i in range(7, 12)]


def test_prune_triggers_on_emit_count_between_hourly_runs(db, monkeypatch):
    from app import log_handler
    _fill(db, 10)
    monkeypatch.setattr(log_handler, "LOG_MAX_ROWS", 5)
    monkeypatch.setattr(log_handler, "_PRUNE_EVERY_EMITS", 3)
    monkeypatch.setattr(log_handler, "_last_prune", time.monotonic())
    monkeypatch.setattr(log_handler, "_emits_since_prune", 0)
    h = log_handler.SQLiteHandler()
    h._maybe_prune()
    h._maybe_prune()
    assert db.execute("SELECT COUNT(*) FROM log_entries").fetchone()[0] == 10
    h._maybe_prune()
    assert db.execute("SELECT COUNT(*) FROM log_entries").fetchone()[0] == 5
    assert log_handler._emits_since_prune == 0


def test_age_prune_still_runs(db, monkeypatch):
    from app import log_handler
    db.execute("INSERT INTO log_entries (timestamp, level, message) "
               "VALUES ('2000-01-01 00:00:00', 'INFO', 'ancient')")
    db.execute("INSERT INTO log_entries (level, message) VALUES ('INFO', 'fresh')")
    db.commit()
    # An hour ago on the monotonic clock, which counts from host boot: 0.0
    # is not "long ago" on a runner up for under an hour.
    monkeypatch.setattr(log_handler, "_last_prune", time.monotonic() - log_handler._PRUNE_INTERVAL - 1)
    log_handler.SQLiteHandler()._maybe_prune()
    msgs = [r["message"] for r in db.execute("SELECT message FROM log_entries")]
    assert msgs == ["fresh"]
