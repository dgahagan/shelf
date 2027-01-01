"""Database temp files: one per request, gone when the response ends, and the
sweep for what a killed process leaves (`app/services/backup_tmp.py`).

Every "no file" check compares the data directory's whole listing. A check for
one fixed name would pass on a leak under any other name."""
import asyncio
import os
import sqlite3
import stat
import time

import pytest

from app import config
from app.crypto import decrypt_backup

URL = "/api/settings/backup"
SQLITE_MAGIC = b"SQLite format 3\x00"
OLD = 6 * 60 * 60 + 60


def _listing() -> set[str]:
    """DATA_DIR's top level, without the live database's WAL sidecars."""
    return {p.name for p in config.DATA_DIR.iterdir()
            if not p.name.endswith(("-wal", "-shm"))}


def _age(path, seconds=OLD):
    then = time.time() - seconds
    os.utime(path, (then, then), follow_symlinks=False)


def _is_shelf_db(data: bytes, tmp_path) -> bool:
    copy = tmp_path / "downloaded.db"
    copy.write_bytes(data)
    conn = sqlite3.connect(copy)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0
    finally:
        conn.close()


async def _send_response(response, send):
    async def receive():
        await asyncio.Event().wait()  # the client stays; only `send` ends it

    scope = {"type": "http", "method": "GET", "headers": [], "extensions": {}}
    await response(scope, receive, send)


async def _body_of(response) -> bytes:
    chunks = []

    async def send(message):
        chunks.append(message.get("body", b""))

    await _send_response(response, send)
    return b"".join(chunks)


class TestNoFileIsLeft:
    @pytest.mark.parametrize("method, passphrase", [
        ("GET", None), ("POST", ""), ("POST", "hunter2"),
    ])
    def test_a_download_leaves_no_file(self, admin_client, tmp_path, method, passphrase):
        before = _listing()
        data = None if passphrase is None else {"passphrase": passphrase}
        resp = admin_client.request(method, URL, data=data)
        assert resp.status_code == 200
        assert _listing() == before

        body = decrypt_backup(resp.content, passphrase) if passphrase else resp.content
        assert body.startswith(SQLITE_MAGIC)
        assert _is_shelf_db(body, tmp_path)
        suffix = ".db.enc" if passphrase else ".db"
        disposition = resp.headers["content-disposition"]
        assert 'filename="shelf_backup_' in disposition
        assert disposition.endswith(f'{suffix}"')

    @pytest.mark.parametrize("method, passphrase", [
        ("GET", None), ("POST", ""), ("POST", "hunter2"),
    ])
    def test_a_download_is_not_cached(self, admin_client, method, passphrase):
        data = None if passphrase is None else {"passphrase": passphrase}
        resp = admin_client.request(method, URL, data=data)
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "no-store"

    def test_a_refused_range_leaves_no_file(self, admin_client):
        # A 416 skips a BackgroundTask (G199). Starlette reads Range on GET only.
        before = _listing()
        resp = admin_client.get(URL, headers={"Range": "bytes=999999999-"})
        assert resp.status_code == 416
        assert _listing() == before

    @pytest.mark.parametrize("passphrase", ["", "hunter2"])
    async def test_an_aborted_send_leaves_no_file(self, admin_client, passphrase):
        from app.routers import settings

        before = _listing()
        response = await settings.download_backup_encrypted(passphrase)
        bodies = []

        async def send(message):
            if message["type"] == "http.response.body":
                bodies.append(message)
                raise OSError("client went away")

        with pytest.raises(OSError, match="client went away"):
            await _send_response(response, send)
        # Cut short: one chunk went out and more were due.
        assert len(bodies) == 1 and bodies[0]["body"] and bodies[0]["more_body"]
        assert _listing() == before

    def test_a_failed_vacuum_leaves_no_file(self, admin_client, monkeypatch):
        from app.routers import settings

        real_get_db = settings.get_db
        written = []

        class _Failing:
            def __init__(self, db):
                self.db = db

            def execute(self, sql, params=()):
                assert sql.startswith("VACUUM INTO")
                self.db.execute(sql, params)  # the copy is on disk, then it fails
                written.append(os.path.getsize(params[0]))
                raise sqlite3.OperationalError("disk I/O error")

        class _Ctx:
            def __enter__(self):
                self.ctx = real_get_db()
                return _Failing(self.ctx.__enter__())

            def __exit__(self, *exc):
                return self.ctx.__exit__(*exc)

        before = _listing()
        monkeypatch.setattr(settings, "get_db", _Ctx)
        with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
            settings._vacuum_backup()
        assert written and written[0] > 0
        assert _listing() == before

    async def test_a_failed_encryption_leaves_no_file(self, admin_client, monkeypatch):
        from app.routers import settings

        before = _listing()
        during = []

        def _boom(data, passphrase):
            assert data.startswith(SQLITE_MAGIC)
            during.append(_listing())
            raise RuntimeError("no memory")

        # Imported inside the route, so patched where it is defined (G37).
        monkeypatch.setattr("app.crypto.encrypt_backup", _boom)
        with pytest.raises(RuntimeError, match="no memory"):
            await settings.download_backup_encrypted("hunter2")
        assert _listing() == before
        # The plain copy was gone before the encryption began.
        assert during == [before]

    async def test_a_failed_encrypted_write_leaves_no_file(self, admin_client, monkeypatch):
        from app.routers import settings

        before = _listing()
        # write_bytes refuses a str after it has opened the file.
        monkeypatch.setattr("app.crypto.encrypt_backup", lambda data, passphrase: "text")
        with pytest.raises(TypeError):
            await settings.download_backup_encrypted("hunter2")
        assert _listing() == before


@pytest.mark.parametrize("passphrase", ["", "hunter2"])
async def test_two_backups_at_once_do_not_share_a_file(admin_client, tmp_path, passphrase):
    from app.routers import settings

    before = _listing()
    first = await settings.download_backup_encrypted(passphrase)
    second = await settings.download_backup_encrypted(passphrase)
    assert first.path != second.path
    for response in (first, second):
        assert stat.S_IMODE(os.stat(response.path).st_mode) == 0o600
        body = await _body_of(response)
        if passphrase:
            body = decrypt_backup(body, passphrase)
        assert _is_shelf_db(body, tmp_path)
    assert _listing() == before


def test_the_vacuumed_file_is_private(admin_client):
    from app.routers import settings

    path = settings._vacuum_backup()
    assert path.parent == config.DATA_DIR
    assert path.stat().st_size > 0
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


SIDES = ("-wal", "-shm", "-journal")
GONE = (
    "shelf_dbcopy_old.tmp", "shelf_backup.db", "shelf_backup.db.enc",
    "shelf_restore_tmp.db", "shelf_restore_tmp.db-wal", "shelf_restore_tmp.db-shm",
    *(f"shelf_dbcopy_old.tmp{side}" for side in SIDES),
)
KEPT = (
    "shelf_backup_20261215_2130.db",      # a download someone copied here
    "shelf_backup_20261215_2130.db.enc",
    "shelf.db",
    "shelf_dbcopy_old.txt",
    "other_shelf_dbcopy_.tmp",
    "shelf_backup_20261215_2130.db-wal",
    "shelf_before_restore_20261223_081500.db",   # a saved copy
)
# Never seeded: tests here open the live database, and a fake side file breaks it.
LIVE_SIDES = tuple(f"shelf.db{side}" for side in SIDES)


def _seed_strays():
    d = config.DATA_DIR
    for name in GONE + KEPT:
        if not (d / name).exists():
            (d / name).write_bytes(b"x")
        _age(d / name)
    (d / "shelf_dbcopy_fresh.tmp").write_bytes(b"x")
    (d / "shelf_dbcopy_link.tmp").symlink_to(d / "shelf.db")
    _age(d / "shelf_dbcopy_link.tmp")


def _assert_swept():
    # The whole folder: `_listing` hides the side files.
    names = {p.name for p in config.DATA_DIR.iterdir()}
    assert not names & set(GONE)
    assert set(KEPT) | {"shelf_dbcopy_fresh.tmp", "shelf_dbcopy_link.tmp"} <= names


class TestSweep:
    def test_removes_only_old_backup_temp_files(self):
        from app.services import backup_tmp

        _seed_strays()
        backup_tmp.sweep_stray()
        _assert_swept()

    @pytest.mark.parametrize("name", [
        *LIVE_SIDES,
        "shelf_before_restore_20261223_081500.db",
        "shelf_before_restore_20261223_081500_2.db",
        *(f"shelf_before_restore_20261223_081500.db{side}" for side in SIDES),
    ])
    def test_never_matches_live_side_files_or_saved_copies(self, name):
        from app.services import backup_tmp

        assert not backup_tmp._is_backup_tmp(name)

    def test_keeps_a_fresh_file_under_an_old_name(self):
        from app.services import backup_tmp

        (config.DATA_DIR / "shelf_backup.db").write_bytes(b"x")
        backup_tmp.sweep_stray()
        assert (config.DATA_DIR / "shelf_backup.db").exists()

    def test_a_missing_data_dir_is_a_no_op(self, monkeypatch, tmp_path):
        from app.services import backup_tmp

        monkeypatch.setattr(config, "DATA_DIR", tmp_path / "nowhere")
        backup_tmp.sweep_stray()

    def test_a_backup_sweeps_first(self, admin_client):
        _seed_strays()
        assert admin_client.get(URL).status_code == 200
        _assert_swept()

    async def test_startup_sweeps(self, monkeypatch):
        from app import main

        async def _forever():
            await asyncio.Event().wait()

        monkeypatch.setenv("SHELF_DISABLE_COVER_ENRICH", "1")
        for attr in ("_periodic_abs_sync", "_periodic_kavita_sync", "_periodic_hardcover_sync",
                     "_periodic_loan_reminders", "_periodic_price_alerts",
                     "_periodic_release_radar", "_periodic_update_check"):
            monkeypatch.setattr(main, attr, _forever)
        _seed_strays()
        async with main.lifespan(main.app):
            _assert_swept()


class TestDiscard:
    def test_deletes_the_file_and_its_side_files_only(self):
        from app.services import backup_tmp

        path = backup_tmp.new_tmp()
        other = config.DATA_DIR / "shelf_dbcopy_other.tmp"
        other.write_bytes(b"x")
        for side in SIDES:
            path.with_name(path.name + side).write_bytes(b"x")
        backup_tmp.discard(path)
        assert [p.name for p in config.DATA_DIR.iterdir()
                if p.name.startswith("shelf_dbcopy_")] == [other.name]

    def test_a_missing_file_is_fine(self):
        from app.services import backup_tmp

        backup_tmp.discard(config.DATA_DIR / "shelf_dbcopy_none.tmp")

    def test_an_error_on_one_file_does_not_stop_the_rest(self):
        from app.services import backup_tmp

        # A folder cannot be unlinked, so the first delete raises OSError.
        path = config.DATA_DIR / "shelf_dbcopy_dir.tmp"
        path.mkdir()
        wal = path.with_name(path.name + "-wal")
        wal.write_bytes(b"x")
        backup_tmp.discard(path)
        assert path.is_dir() and not wal.exists()
