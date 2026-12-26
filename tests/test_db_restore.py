"""A restore checks and migrates the backup before it replaces the library, and
keeps a copy of the library it replaced (`app/services/db_restore.py`).

"Unchanged" means that every table but `log_entries` compares equal and that
the data folder holds the same names. A refusal is allowed to log.
"""
import logging
import re
import sqlite3
import stat
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from app import config, currency, database, household
from app.auth import create_token
from app.services import db_restore, trash
from tests import test_backup_passphrase
from tests.conftest import _add_member, _insert_item

EVERY_VERSION = {v for v, _, _ in database.MIGRATIONS}
NEXT = max(EVERY_VERSION) + 1
KEPT = "Added after the backup"
SIDES = ("-wal", "-shm", "-journal")

DAMAGED = (
    "This backup is damaged, so it was not restored. "
    "Your library is unchanged. Try another backup."
)
NOT_UPDATED = (
    "This backup could not be updated to this version of Shelf, so it was not restored. "
    "Your library is unchanged. The log has the details."
)
NOT_STORED = (
    "Shelf could not store the uploaded backup, so nothing was restored. "
    "Your library is unchanged. Check that the disk has free space."
)
NOT_FINISHED = (
    "The restore did not finish. Your library is unchanged. The details are in the container's log "
    "(docker logs). The Logs page may not have them."
)


def _query(sql, path=None):
    with closing(sqlite3.connect(path or config.DATABASE_PATH)) as conn:
        return conn.execute(sql).fetchall()


def _titles(path=None):
    return {row[0] for row in _query("SELECT title FROM items", path)}


def _integrity(path=None, check="integrity_check"):
    try:
        return _query(f"PRAGMA {check}", path)[0][0]
    except sqlite3.DatabaseError as e:
        return str(e)


def _folder():
    """Every name in the data folder but the live database's own side files."""
    live = {config.DATABASE_PATH.name + side for side in SIDES}
    return sorted(p.name for p in config.DATA_DIR.iterdir() if p.name not in live)


def _state():
    """The folder, and every row of every table that a refusal must not touch."""
    tables = [
        row[0] for row in _query("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
        if row[0] not in ("log_entries", "sqlite_sequence")
    ]
    rows = {table: _query(f"SELECT * FROM {table}") for table in tables}
    rows["sqlite_sequence"] = _query("SELECT * FROM sqlite_sequence WHERE name != 'log_entries'")
    return _folder(), rows


def _saved():
    """Names of the saved copies, oldest first where the stamps differ."""
    return sorted(p.name for p in config.DATA_DIR.glob("shelf_before_restore_*"))


def _mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def _add_books(count, title="Book"):
    with database.get_db() as conn:
        for i in range(count):
            _insert_item(conn, title=f"{title} {i} " + "x" * 200, isbn=None)


def _backup(client) -> bytes:
    """Download a backup, then add an item that only the live database has."""
    resp = client.get("/api/settings/backup")
    assert resp.status_code == 200
    with database.get_db() as conn:
        _insert_item(conn, title=KEPT)
    return resp.content


def _restore(client, content):
    resp = client.post("/api/settings/restore", files={"file": ("backup.db", content)})
    assert resp.status_code == 200
    return resp.json()


def _damaged(content: bytes) -> bytes:
    """`content` with ten pages in the middle zeroed."""
    blob = bytearray(content)
    size = int.from_bytes(blob[16:18], "big")
    middle = len(blob) // size // 2
    blob[middle * size:(middle + 10) * size] = b"\0" * size * 10
    return bytes(blob)


def _with_a_wrong_index(content: bytes, path) -> bytes:
    """`content` with a title that its index does not know."""
    path.write_bytes(content)

    # One connection per statement, so each reads the schema again.
    def run(sql, params=()):
        with closing(sqlite3.connect(path, isolation_level=None)) as conn:
            conn.execute("PRAGMA writable_schema=ON")
            conn.execute(sql, params)

    row = _query("SELECT * FROM sqlite_master WHERE name = 'idx_items_title'", path)[0]
    run("DELETE FROM sqlite_master WHERE name = 'idx_items_title'")
    run("UPDATE items SET title = 'Zebra' WHERE id = (SELECT MIN(id) FROM items)")
    run("INSERT INTO sqlite_master VALUES (?, ?, ?, ?, ?)", row)
    return path.read_bytes()


def _prepared(content):
    """`content` as a file outside the data folder."""
    path = config.DATA_DIR.parent / "prepared.db"
    path.write_bytes(content)
    return path


def _signed_in(client):
    # A refused session redirects to the login page.
    return client.get("/browse", follow_redirects=False).status_code == 200


# --- Refused, and nothing changed --------------------------------------------


def test_restore_refuses_a_damaged_backup(admin_client, tmp_path):
    _add_books(3000)
    path = tmp_path / "damaged.db"
    path.write_bytes(_damaged(_backup(admin_client)))
    db_restore._check_schema(path)  # so the refusal is the new check's
    before = _state()

    reply = _restore(admin_client, path.read_bytes())

    assert reply == {"ok": False, "message": DAMAGED}
    assert _state() == before
    assert _integrity() == "ok"


def test_restore_refuses_a_wrong_index(admin_client, tmp_path):
    """`quick_check` accepts this file, which is why the full check runs."""
    _add_books(3)
    path = tmp_path / "index.db"
    content = _with_a_wrong_index(_backup(admin_client), path)
    assert _integrity(path, "quick_check") == "ok"
    before = _state()

    reply = _restore(admin_client, content)

    assert reply == {"ok": False, "message": DAMAGED}
    assert _state() == before


def test_restore_refuses_a_backup_that_cannot_be_migrated(admin_client, monkeypatch):
    content = _backup(admin_client)
    broken = (NEXT, "broken", "INSERT INTO no_such_table VALUES (1)")
    monkeypatch.setattr(database, "MIGRATIONS", (*database.MIGRATIONS, broken))
    before = _state()

    reply = _restore(admin_client, content)

    assert reply == {"ok": False, "message": NOT_UPDATED}
    assert _state() == before
    assert _signed_in(admin_client)
    assert "no such table: no_such_table" in _query(
        "SELECT message FROM log_entries WHERE level = 'ERROR'")[0][0]


def test_a_library_that_stays_locked_refuses_the_restore(admin_client, monkeypatch):
    content = _backup(admin_client)
    monkeypatch.setattr(db_restore, "COPY_BUSY_SECONDS", 0.3)
    # The real handler would wait five seconds for the same lock.
    logger = Mock()
    monkeypatch.setattr(db_restore, "logger", logger)
    before = _state()

    with closing(sqlite3.connect(config.DATABASE_PATH)) as other:
        other.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        with pytest.raises(db_restore.RestoreRefused) as refused:
            db_restore._replace_library(_prepared(content), config.DATA_DIR / "spare.db")
        waited = time.monotonic() - started
        reply = _restore(admin_client, content)

    assert str(refused.value) == NOT_FINISHED
    # SQLite's own five-second timeout must not run before the deadline.
    assert 0.3 <= waited < 4
    assert reply == {"ok": False, "message": NOT_FINISHED}
    # The copy saved just before stays, and the log names it.
    [saved] = _saved()
    assert logger.exception.call_args.args[-1] == saved
    assert _titles(config.DATA_DIR / saved) == _titles()
    folder, rows = _state()
    assert (sorted(set(folder) - {saved}), rows) == before
    assert _signed_in(admin_client)


def test_an_upload_that_cannot_be_stored_refuses_the_restore(admin_client, monkeypatch):
    content = _backup(admin_client)
    before = _state()

    def full_disk(path, content):
        with open(path, "wb") as f:
            f.write(content[:1])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("pathlib.Path.write_bytes", full_disk)

    assert _restore(admin_client, content) == {"ok": False, "message": NOT_STORED}
    assert _state() == before
    assert _signed_in(admin_client)


# --- Restored ----------------------------------------------------------------


def _legacy_backup(tmp_path):
    return test_backup_passphrase.TestRestoreMigratesLegacyBackup()._wedged_legacy_backup(tmp_path)


def test_an_old_backup_ends_at_the_newest_version(admin_client, tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="app")

    assert _restore(admin_client, _legacy_backup(tmp_path))["ok"] is True

    assert {row[0] for row in _query("SELECT version FROM schema_version")} == EVERY_VERSION
    assert _integrity() == "ok"
    # The log rows are in the restored database, not in the one it replaced.
    logged = [row[0] for row in _query("SELECT message FROM log_entries ORDER BY id")]
    assert [m for m in logged if m.startswith("Applied migration ")] == [
        f"Applied migration {v}: {description}"
        for v, description, _ in database.MIGRATIONS if v > 14
    ]


def _sharing():
    return _query("SELECT household_id, user_id FROM household_members WHERE share_finished = 1 ORDER BY 1")


def test_a_restore_turns_finished_sharing_off_in_every_library(admin_client, admin_user):
    """A backup from before a person opted out must not opt them in again."""
    with database.get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(conn, admin_user["id"], household_id=2)
    for library in (1, 2):
        assert admin_client.post(f"/api/account/share-finished/{library}", data={"on": "1"}).json()["ok"]
    content = _backup(admin_client)
    assert _sharing() == [(1, admin_user["id"]), (2, admin_user["id"])]
    for library in (1, 2):
        assert admin_client.post(f"/api/account/share-finished/{library}").json()["ok"]

    assert _restore(admin_client, content)["ok"] is True

    assert KEPT not in _titles()  # the backup is in place
    assert _query("SELECT COUNT(*) FROM household_members WHERE user_id = 1") == [(2,)]
    assert _sharing() == []


def test_a_backup_from_before_the_switch_restores_with_sharing_off(admin_client, tmp_path):
    backup = _legacy_backup(tmp_path)
    assert _restore(admin_client, backup)["ok"] is True
    flags = _query("SELECT share_finished FROM household_members")
    assert flags and set(flags) == {(0,)}


def _trip():
    switch = _query("SELECT value FROM settings WHERE key = 'feature.trip'")
    return switch, _query("SELECT item_id, household_id, packed FROM trip_items ORDER BY 1")


def test_a_backup_carries_the_packing_list_and_its_switch(admin_client):
    """Both come back as they were, whatever the server had at the time."""
    _add_books(2)
    first, second = _query("SELECT id FROM items ORDER BY id LIMIT 2")
    turn = "/api/settings/features/trip"
    assert admin_client.post("/api/trip/add", data={"item_ids": [first[0], second[0]]}).status_code == 200
    assert admin_client.post(f"/api/trip/{first[0]}", data={"state": "packed"}).status_code == 200
    assert admin_client.post(turn, data={"enabled": "1"}, follow_redirects=False).status_code == 303
    content, before = _backup(admin_client), _trip()
    assert before[0] == [("1",)] and before[1] == [(first[0], 1, 1), (second[0], 1, 0)]
    with database.get_db() as conn:
        conn.execute("DELETE FROM trip_items")
        conn.execute("UPDATE settings SET value = '0' WHERE key = 'feature.trip'")

    assert _restore(admin_client, content)["ok"] is True

    assert _trip() == before
    assert admin_client.get("/trip").status_code == 200


def test_a_backup_from_before_the_trip_list_restores_with_it_off(admin_client, tmp_path):
    """The restore is an upgrade, and a new feature starts off on every one."""
    assert _restore(admin_client, _legacy_backup(tmp_path))["ok"] is True
    assert _trip() == ([("0",)], [])


def test_the_migration_runs_with_no_household_and_no_user(admin_client, admin_user, monkeypatch):
    content = _backup(admin_client)
    in_request, in_migration = [], []
    real = db_restore.restore

    def restore(content):
        in_request.append((household.current_household.get(), household.current_user.get()))
        return real(content)

    def step(db):
        in_migration.append((
            household.current_household.get(), household.current_user.get(),
            [tuple(r) for r in db.execute("SELECT household_id, user_id FROM temp._scope")],
        ))

    monkeypatch.setattr(db_restore, "restore", restore)
    monkeypatch.setattr(database, "MIGRATIONS", (*database.MIGRATIONS, (NEXT, "probe", step)))

    assert _restore(admin_client, content)["ok"] is True

    assert in_request == [(1, admin_user["id"])]
    assert len(in_migration) == 1
    assert in_migration[0][:2] == (None, None)
    assert all(row == (None, None) for row in in_migration[0][2])


def _damage_live():
    """Zero pages of the live file. No connection may be open."""
    path = config.DATABASE_PATH
    assert not any(path.with_name(path.name + side).exists() for side in SIDES)
    path.write_bytes(_damaged(path.read_bytes()))
    assert _integrity() != "ok"


def test_a_damaged_library_can_be_replaced(admin_client):
    content = _backup(admin_client)
    _add_books(3000)
    _damage_live()

    assert _restore(admin_client, content)["ok"] is True

    assert _integrity() == "ok"
    assert KEPT not in _titles()


def test_unreadable_session_versions_do_not_stop_a_restore(admin_client):
    """The clock stands in for them, so no earlier session survives."""
    assert _signed_in(admin_client)
    content = _backup(admin_client)
    root = _query("SELECT rootpage FROM sqlite_master WHERE name = 'users'")[0][0]
    blob = bytearray(config.DATABASE_PATH.read_bytes())
    size = int.from_bytes(blob[16:18], "big")
    blob[(root - 1) * size:root * size] = b"\0" * size
    config.DATABASE_PATH.write_bytes(bytes(blob))
    with pytest.raises(sqlite3.DatabaseError):
        _query("SELECT MAX(token_version) FROM users")
    now = int(time.time())

    # Not through the route: signing in reads the same table.
    db_restore.restore(content)

    assert _integrity() == "ok"
    assert _query("SELECT MIN(token_version) FROM users")[0][0] > now
    assert not _signed_in(admin_client)


def test_the_uploads_file_is_private(admin_client, monkeypatch):
    content = _backup(admin_client)
    modes = {}

    def spy(name):
        real = getattr(db_restore, name)

        def wrapper(path, *args):
            if path != config.DATABASE_PATH:
                modes[name] = _mode(path)
            return real(path, *args)
        monkeypatch.setattr(db_restore, name, wrapper)

    spy("_check_schema")
    spy("prepare_database")
    spy("_copy_database")

    assert _restore(admin_client, content)["ok"] is True
    assert modes == dict.fromkeys(("_check_schema", "prepare_database", "_copy_database"), 0o600)


# --- The saved copy ----------------------------------------------------------


def test_a_restore_saves_the_library_it_replaces(admin_client, admin_user):
    content = _backup(admin_client)
    before = _folder()

    reply = _restore(admin_client, content)

    [name] = _saved()
    assert re.fullmatch(r"shelf_before_restore_\d{8}_\d{6}\.db", name)
    assert reply == {"ok": True, "message": (
        "Database restored. All sessions invalidated. Restart the container to apply. "
        f"Your previous library was saved as {name} in the data folder."
    )}
    assert _folder() == sorted([*before, name])
    saved = config.DATA_DIR / name
    assert _mode(saved) == 0o600
    assert KEPT in _titles(saved) and KEPT not in _titles()

    # Uploading it undoes the restore. Every session ended, so sign in again.
    version = _query("SELECT token_version FROM users")[0][0]
    admin_client.cookies.set("access_token", create_token(
        admin_user["id"], "admin", "admin", "Admin User", version))
    assert _restore(admin_client, saved.read_bytes())["ok"] is True
    assert KEPT in _titles()


def test_a_damaged_library_is_saved_page_for_page(admin_client):
    content = _backup(admin_client)
    _add_books(3000)
    _damage_live()
    # The service, not the route: a request may write a log row first.
    live = config.DATABASE_PATH.read_bytes()

    saved = config.DATA_DIR / db_restore.restore(content)

    # SQLite updates counters in the 100-byte file header of a copy.
    assert len(saved.read_bytes()) == len(live)
    assert saved.read_bytes()[100:] == live[100:]
    assert _integrity(saved) != "ok"
    assert _integrity() == "ok"


def _seed(*names):
    for name in names:
        (config.DATA_DIR / name).write_bytes(b"x")


def test_a_fourth_restore_deletes_the_oldest_copy_and_nothing_else(admin_client):
    content = _backup(admin_client)
    oldest = "shelf_before_restore_20200101_000000.db"
    others = ("shelf_before_restore_20200102_000000.db", "shelf_before_restore_20200103_000000.db")
    near_misses = (
        "shelf_before_restore_notes.db", "shelf_before_restore_20191223_081500.db.bak",
        "my_shelf_before_restore_20191223_081500.db", "shelf_before_restore_20191223_081500_.db",
    )
    _seed(oldest, *others, *near_misses)
    link = config.DATA_DIR / "shelf_before_restore_20190101_000000.db"
    link.symlink_to(config.DATA_DIR / near_misses[0])
    # A folder must not take the place of a copy either.
    (config.DATA_DIR / "shelf_before_restore_20200104_000000.db").mkdir()
    before = _folder()

    new = db_restore.restore(content)

    assert _folder() == sorted({*before, new} - {oldest})


def test_copies_of_one_second_are_ordered_by_number(admin_client):
    content = _backup(admin_client)
    stem = "shelf_before_restore_20200101_000000"
    _seed(f"{stem}.db", f"{stem}_2.db", f"{stem}_10.db", f"{stem}_9.db")

    new = db_restore.restore(content)

    assert set(_saved()) == {f"{stem}_9.db", f"{stem}_10.db", new}


def test_the_new_copy_stays_when_others_look_newer(admin_client):
    """In the hour a clock change repeats, the new name can sort first."""
    content = _backup(admin_client)
    _seed(*(f"shelf_before_restore_2999010{day}_000000.db" for day in (1, 2, 3)))

    new = db_restore.restore(content)

    assert set(_saved()) == {
        new, "shelf_before_restore_29990102_000000.db", "shelf_before_restore_29990103_000000.db"}
    assert KEPT in _titles(config.DATA_DIR / new)


def test_a_taken_name_gets_a_number(admin_client, monkeypatch):
    content = _backup(admin_client)
    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 23, 8, 15, 0)
    monkeypatch.setattr(db_restore, "datetime", clock)

    names = [db_restore.restore(content) for _ in range(3)]

    stem = "shelf_before_restore_20261223_081500"
    assert names == [f"{stem}.db", f"{stem}_2.db", f"{stem}_3.db"]
    assert set(_saved()) == set(names)


def _three_old_copies():
    _seed(*(f"shelf_before_restore_2020010{day}_000000.db" for day in (1, 2, 3)))


@pytest.mark.parametrize("failing", ["copy", "rename"])
def test_a_library_that_cannot_be_saved_refuses_the_restore(admin_client, monkeypatch, failing):
    content = _backup(admin_client)
    _three_old_copies()
    before = _state()

    def full_disk(*args):
        raise OSError(28, "No space left on device")

    if failing == "copy":
        def half_a_copy(src, dest):
            dest.write_bytes(b"half")
            dest.with_name(dest.name + "-journal").write_bytes(b"half")
            full_disk()
        monkeypatch.setattr(db_restore, "_copy_database", half_a_copy)
    else:
        monkeypatch.setattr("pathlib.Path.rename", full_disk)

    reply = _restore(admin_client, content)

    assert reply == {"ok": False, "message": (
        "Shelf could not save a copy of your current library, so nothing was restored. "
        "Check that the disk has free space."
    )}
    assert _state() == before
    assert _signed_in(admin_client)


def test_a_failed_copy_over_the_library_deletes_no_saved_copy(admin_client, monkeypatch):
    content = _backup(admin_client)
    _three_old_copies()
    old = set(_saved())
    real = db_restore._copy_database

    def copy(src, dest):
        if dest == config.DATABASE_PATH:
            raise sqlite3.OperationalError("disk I/O error")
        real(src, dest)

    monkeypatch.setattr(db_restore, "_copy_database", copy)

    assert _restore(admin_client, content) == {"ok": False, "message": NOT_FINISHED}

    [new] = set(_saved()) - old
    assert old < set(_saved())
    assert KEPT in _titles(config.DATA_DIR / new) and KEPT in _titles()
    [(message,)] = _query("SELECT message FROM log_entries WHERE level = 'ERROR'")
    assert new in message and "disk I/O error" in message


def test_a_failed_deletion_does_not_fail_the_restore(admin_client, monkeypatch):
    content = _backup(admin_client)
    _three_old_copies()
    real = type(config.DATA_DIR).unlink

    def unlink(path, *args, **kwargs):
        if path.name.startswith("shelf_before_restore_"):
            raise PermissionError(13, "Permission denied")
        real(path, *args, **kwargs)

    monkeypatch.setattr("pathlib.Path.unlink", unlink)

    assert _restore(admin_client, content)["ok"] is True

    assert len(_saved()) == 4
    assert KEPT not in _titles()
    assert "Permission denied" in _query("SELECT message FROM log_entries WHERE level = 'ERROR'")[0][0]


def test_a_copy_that_cannot_be_deleted_does_not_keep_the_older_ones(admin_client, monkeypatch):
    content = _backup(admin_client)
    names = [f"shelf_before_restore_2020010{day}_000000.db" for day in range(1, 6)]
    for name in names:
        (config.DATA_DIR / name).write_bytes(b"old")
    real = type(config.DATA_DIR).unlink

    def unlink(path, *args, **kwargs):
        if path.name == names[2]:
            raise PermissionError(13, "Permission denied")
        real(path, *args, **kwargs)

    monkeypatch.setattr("pathlib.Path.unlink", unlink)

    assert _restore(admin_client, content)["ok"] is True

    assert _saved()[:-1] == names[2:]


def test_a_restore_forgets_what_the_old_library_had_cached(admin_client):
    with database.get_db() as conn:
        database.set_setting(conn, "currency", "GBP")
    content = _backup(admin_client)
    with database.get_db() as conn:
        database.set_setting(conn, "currency", "EUR")
    currency.invalidate_cache()
    assert currency.get_currency().code == "EUR"
    trash._cache = {1: {"count": 7, "dismissed": 0, "at": time.monotonic()}}

    assert _restore(admin_client, content)["ok"] is True

    assert currency.get_currency().code == "GBP"
    assert trash._cache == {}


# --- Does one saved copy hold all of another? --------------------------------


@pytest.fixture
def copies(admin_user):
    """Two saved copies of one library, the older first."""
    _add_books(2)
    with database.get_db() as conn:
        database.set_setting(conn, "last", "text")
        for message in ("first", "second"):
            conn.execute("INSERT INTO log_entries (level, message) VALUES ('INFO', ?)", (message,))
    return db_restore._save_library(), db_restore._save_library()


def _change(path, sql, params=()):
    """Run one statement on a copy, and leave no side file behind."""
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(sql, params)
    assert not any(path.with_name(path.name + side).exists() for side in SIDES)


def test_an_equal_copy_holds_all_of_the_other(copies):
    before = _folder()
    assert set(before) >= {path.name for path in copies}

    assert db_restore._holds_all_of(*copies) is True

    assert _folder() == before


def test_added_log_lines_do_not_count(copies):
    older, newer = copies
    _change(newer, "INSERT INTO log_entries (level, message) VALUES ('ERROR', 'third')")
    counter = "SELECT seq FROM sqlite_sequence WHERE name = 'log_entries'"
    assert _query(counter, older) != _query(counter, newer)

    assert db_restore._holds_all_of(older, newer) is True
    # The other way round, a line would be lost.
    assert db_restore._holds_all_of(newer, older) is False


_COUNTER = "SELECT seq, typeof(seq) FROM sqlite_sequence WHERE name = 'items'"
_LOG = "SELECT * FROM log_entries ORDER BY id"
_SCHEMA = "SELECT name, sql FROM sqlite_master ORDER BY name"


@pytest.mark.parametrize("change, look", [
    pytest.param("UPDATE items SET title = 'Other' WHERE id = (SELECT MIN(id) FROM items)",
                 "SELECT title FROM items ORDER BY id", id="value"),
    pytest.param("UPDATE users SET username = 'Admin'",
                 "SELECT username FROM users", id="letter case"),
    pytest.param("UPDATE settings SET value = CAST(value AS BLOB) WHERE key = 'last'",
                 "SELECT typeof(value) FROM settings WHERE key = 'last'", id="text to blob"),
    pytest.param("UPDATE sqlite_sequence SET seq = CAST(seq AS REAL) WHERE name = 'items'",
                 _COUNTER, id="integer to real"),
    pytest.param("INSERT INTO settings (key, value) VALUES ('zzz', '1')",
                 "SELECT COUNT(*) FROM settings", id="row added at the end"),
    pytest.param("DELETE FROM settings WHERE rowid = (SELECT MAX(rowid) FROM settings)",
                 "SELECT COUNT(*) FROM settings", id="row removed at the end"),
    pytest.param("ALTER TABLE settings ADD COLUMN extra TEXT", _SCHEMA, id="column added"),
    pytest.param("DROP INDEX idx_items_title", _SCHEMA, id="index dropped"),
    pytest.param("UPDATE sqlite_sequence SET seq = seq + 1 WHERE name = 'items'",
                 _COUNTER, id="counter of another table"),
    pytest.param("DELETE FROM log_entries WHERE message = 'first'", _LOG, id="log line gone"),
    pytest.param("UPDATE log_entries SET message = 'other' WHERE message = 'first'",
                 _LOG, id="log line changed"),
])
def test_any_one_difference_keeps_the_older_copy(copies, change, look):
    older, newer = copies
    assert _query(look, older) == _query(look, newer)
    _change(newer, change)
    # As text, because `1 == 1.0`.
    assert repr(_query(look, older)) != repr(_query(look, newer))

    assert db_restore._holds_all_of(older, newer) is False


@pytest.mark.parametrize("newer_bytes, held", [("ff", True), ("fe", False)])
def test_invalid_utf8_is_compared(copies, newer_bytes, held):
    for path, raw in zip(copies, ("ff", newer_bytes), strict=True):
        _change(path, f"UPDATE settings SET value = CAST(x'{raw}' AS TEXT) WHERE key = 'last'")
        look = "SELECT typeof(value), hex(value) FROM settings WHERE key = 'last'"
        assert _query(look, path) == [("text", raw.upper())]

    assert db_restore._holds_all_of(*copies) is held


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("which", [0, 1], ids=["older", "newer"])
def test_a_side_file_keeps_the_older_copy(copies, which, side):
    path = copies[which]
    path.with_name(path.name + side).write_bytes(b"")

    assert db_restore._holds_all_of(*copies) is False


def test_a_file_that_is_not_a_database_cannot_be_compared(copies):
    older, newer = copies
    older.write_bytes(b"not a database " * 100)

    with pytest.raises(sqlite3.DatabaseError):
        db_restore._holds_all_of(older, newer)


def test_copies_in_a_relative_folder_can_be_compared(copies, monkeypatch):
    monkeypatch.chdir(config.DATA_DIR)

    assert db_restore._holds_all_of(*(Path(path.name) for path in copies)) is True


# --- After a failed restore, redundant copies go -----------------------------

OLD = "shelf_before_restore_20200101_000000.db"
OLD_2 = "shelf_before_restore_20200102_000000.db"


def _attempts(monkeypatch):
    """Give each attempt its own second. Returns the names they will use."""
    clock = Mock()
    clock.now.side_effect = [datetime(2026, 12, 23, 8, 15, second) for second in range(3)]
    monkeypatch.setattr(db_restore, "datetime", clock)
    return [f"shelf_before_restore_20261223_08150{second}.db" for second in range(3)]


def _fail_the_last_step(monkeypatch):
    real = db_restore._copy_database

    def copy(src, dest):
        if dest == config.DATABASE_PATH:
            raise sqlite3.OperationalError("disk I/O error")
        real(src, dest)

    monkeypatch.setattr(db_restore, "_copy_database", copy)


def _save_as(name):
    """A saved copy of the library as it is now, under `name`."""
    return db_restore._save_library().rename(config.DATA_DIR / name)


def _logged(level):
    return [row[0] for row in _query(
        f"SELECT message FROM log_entries WHERE level = '{level}' AND module = 'app.services.db_restore'")]


def test_failed_restores_leave_one_copy_after_a_write_error(admin_client, monkeypatch):
    content = _backup(admin_client)
    names = _attempts(monkeypatch)
    _fail_the_last_step(monkeypatch)
    before = _state()

    for name in names:
        assert _restore(admin_client, content) == {"ok": False, "message": NOT_FINISHED}
        # The list holds side files too, so none was left behind.
        assert _saved() == [name]

    assert _integrity(config.DATA_DIR / names[-1]) == "ok"
    assert KEPT in _titles(config.DATA_DIR / names[-1])
    folder, rows = _state()
    assert (sorted({*folder} - {names[-1]}), rows) == before


def test_failed_restores_leave_one_copy_of_a_locked_library(admin_client, monkeypatch):
    content = _backup(admin_client)
    names = _attempts(monkeypatch)
    monkeypatch.setattr(db_restore, "COPY_BUSY_SECONDS", 0.1)
    # The real handler would wait five seconds for the same lock.
    monkeypatch.setattr(db_restore, "logger", Mock())
    before = _state()

    with closing(sqlite3.connect(config.DATABASE_PATH)) as other:
        other.execute("BEGIN IMMEDIATE")
        for name in names:
            assert _restore(admin_client, content) == {"ok": False, "message": NOT_FINISHED}
            assert _saved() == [name]

    assert _integrity(config.DATA_DIR / names[-1]) == "ok"
    assert KEPT in _titles(config.DATA_DIR / names[-1])
    folder, rows = _state()
    assert (sorted({*folder} - {names[-1]}), rows) == before


def test_a_book_added_between_two_attempts_keeps_both_copies(admin_client, monkeypatch):
    content = _backup(admin_client)
    first, second, third = _attempts(monkeypatch)
    _fail_the_last_step(monkeypatch)

    _restore(admin_client, content)
    _add_books(1, title="Between")
    _restore(admin_client, content)
    assert _saved() == [first, second]

    _restore(admin_client, content)
    assert _saved() == [first, third]


def test_only_a_saved_copy_that_can_be_compared_is_deleted(admin_client, monkeypatch):
    content = _backup(admin_client)
    _fail_the_last_step(monkeypatch)
    _save_as(OLD)
    damaged = _save_as("shelf_before_restore_20200103_000000.db")
    damaged.write_bytes(_damaged(damaged.read_bytes()))
    opened = _save_as("shelf_before_restore_20200104_000000.db")
    opened.with_name(opened.name + "-wal").write_bytes(b"")
    near_miss = _save_as(f"{OLD}.bak")
    (config.DATA_DIR / "shelf_before_restore_20200105_000000.db").symlink_to(near_miss)
    (config.DATA_DIR / "shelf_before_restore_20200106_000000.db").mkdir()
    before = set(_folder())

    assert _restore(admin_client, content) == {"ok": False, "message": NOT_FINISHED}

    after = set(_folder())
    assert before - after == {OLD}
    assert len(after - before) == 1
    [message] = _logged("WARNING")
    assert damaged.name in message and message.count("shelf_before_restore_") == 1


def _restore_a_damaged_library(content, caplog):
    """Fail to restore over it, with an equal copy there. The older one stays."""
    older = _save_as(OLD)
    caplog.clear()

    # The service, not the route: a request may write a log row first.
    with pytest.raises(db_restore.RestoreRefused):
        db_restore.restore(content)

    [new] = set(_saved()) - {OLD}
    latest = config.DATA_DIR / new
    # SQLite updates counters in the 100-byte file header of a copy.
    assert older.read_bytes()[100:] == latest.read_bytes()[100:]
    [warning] = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert warning == f"{new} is damaged, so no earlier copy of the library was deleted"
    return older, latest


def test_a_new_copy_with_a_wrong_index_deletes_nothing(admin_client, monkeypatch, caplog):
    content = _backup(admin_client)
    _with_a_wrong_index(config.DATABASE_PATH.read_bytes(), config.DATABASE_PATH)
    _fail_the_last_step(monkeypatch)

    older, latest = _restore_a_damaged_library(content, caplog)

    # Every row reads as equal, so only the damage check kept the older one.
    assert db_restore._holds_all_of(older, latest) is True


def test_a_new_copy_that_is_malformed_deletes_nothing(admin_client, monkeypatch, caplog):
    """Here the check raises instead of listing the damage."""
    content = _backup(admin_client)
    _add_books(3000)
    _damage_live()
    _fail_the_last_step(monkeypatch)

    _older, latest = _restore_a_damaged_library(content, caplog)

    with pytest.raises(sqlite3.DatabaseError):
        _query("PRAGMA integrity_check", latest)


def test_a_library_that_cannot_be_saved_deletes_no_redundant_copy(admin_client, monkeypatch):
    content = _backup(admin_client)
    _save_as(OLD)
    before = _state()
    monkeypatch.setattr(db_restore, "_copy_database", Mock(side_effect=OSError(28, "No space left")))
    clean_up = Mock(wraps=db_restore._delete_redundant_copies)
    monkeypatch.setattr(db_restore, "_delete_redundant_copies", clean_up)

    reply = _restore(admin_client, content)

    assert reply["ok"] is False and "could not save a copy" in reply["message"]
    assert _state() == before
    clean_up.assert_not_called()


def test_a_redundant_copy_that_will_not_go_does_not_keep_the_next(admin_client, monkeypatch):
    content = _backup(admin_client)
    _fail_the_last_step(monkeypatch)
    _save_as(OLD)
    _save_as(OLD_2)
    real = type(config.DATA_DIR).unlink

    def unlink(path, *args, **kwargs):
        if path.name == OLD:
            raise PermissionError(13, "Permission denied")
        real(path, *args, **kwargs)

    monkeypatch.setattr("pathlib.Path.unlink", unlink)

    assert _restore(admin_client, content) == {"ok": False, "message": NOT_FINISHED}

    assert OLD in _saved() and OLD_2 not in _saved()
    assert len(_saved()) == 2
    assert any(OLD in m and "Permission denied" in m for m in _logged("ERROR"))


def test_an_error_in_the_clean_up_changes_nothing(admin_client, monkeypatch):
    content = _backup(admin_client)
    _fail_the_last_step(monkeypatch)
    _save_as(OLD)
    before = _state()
    listing = Mock(side_effect=RuntimeError("listing broke"))
    monkeypatch.setattr(db_restore, "_saved_copies", listing)

    assert _restore(admin_client, content) == {"ok": False, "message": NOT_FINISHED}

    [new] = set(_saved()) - {OLD}
    listing.assert_called_once_with(config.DATA_DIR / new)
    folder, rows = _state()
    assert (sorted({*folder} - {new}), rows) == before
    assert any("listing broke" in m for m in _logged("ERROR"))


def test_the_log_names_the_deleted_copies_and_the_new_one(admin_client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="app")
    content = _backup(admin_client)
    _fail_the_last_step(monkeypatch)
    _save_as(OLD)
    _save_as(OLD_2)

    _restore(admin_client, content)

    [new] = _saved()
    assert _logged("INFO") == [
        f"Deleted earlier copies of the library: {OLD}, {OLD_2}. {new} holds everything they held"]


# --- The copy ----------------------------------------------------------------


def test_a_finished_copy_never_raises(admin_client, monkeypatch):
    """The deadline is for a locked database. A copy that is done is committed."""
    content = _backup(admin_client)
    monkeypatch.setattr(db_restore, "COPY_BUSY_SECONDS", -1)

    db_restore._copy_database(_prepared(content), config.DATABASE_PATH)

    assert KEPT not in _titles()
