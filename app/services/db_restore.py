"""Restore a database backup over the live one.

Everything that can fail comes before the one step that changes the library:

1. write the upload to a private temp file
2. check its schema
3. check it for damage
4. migrate it to this release
5. end every session in it, and turn off everyone's finished-items sharing
6. save a copy of the live database in the data folder
7. copy the backup over the live database, in one SQLite transaction
8. clear the caches, delete old saved copies, log what the migration did

**The invariant: nothing writes the library in the live database before the
backup has passed every check and the old one is saved.** A failure before or
in step 7 leaves the library as it was and raises `RestoreRefused`, whose text
is the translated message for the page. Only log rows are written earlier.

A saved copy is an ordinary Shelf database: restoring it undoes the restore.
When step 7 fails, the copy from step 6 stays, and earlier copies go if it
holds everything they held. So trying again does not fill the disk.

Paths resolve from `app.config` at call time, never at import (G134).
"""
import logging
import os
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from itertools import zip_longest
from pathlib import Path

from app import config, currency, features, household, i18n
from app.auth import TOKEN_VERSION_HIGH_WATER
from app.database import NewerDatabaseError, get_db, prepare_database, refuse_newer_schema
from app.nav import invalidate_cache as invalidate_nav_cache
from app.services import backup_tmp, trash

logger = logging.getLogger(__name__)

# How long a copy waits for another connection's lock.
COPY_BUSY_SECONDS = 10

# Saved copies of replaced libraries: how many stay, and the only names that
# are ever deleted.
KEEP_SAVED = 3
_SAVED_NAME = re.compile(r"shelf_before_restore_(\d{8}_\d{6})(?:_(\d+))?\.db")

# What SQLite may leave beside a database that somebody opened.
_SIDE_FILES = ("-wal", "-shm", "-journal")

_REQUIRED_COLUMNS = {
    "items": {"id", "title", "media_type"},
    "users": {"id", "username", "password", "role"},
    "settings": {"key", "value"},
}


class RestoreRefused(Exception):
    """The restore did not happen. `str()` is the message for the page."""


def restore(content: bytes) -> str:
    """Replace the live database with the backup in `content`. Returns the
    name of the saved copy of the old one."""
    backup_tmp.sweep_stray()
    tmp = _store_upload(content)
    try:
        _check_schema(tmp)
        _check_damage(tmp)
        migration_logs = _migrate(tmp)
        saved = _save_library()
        try:
            _replace_library(tmp, saved)
        except RestoreRefused:
            _delete_redundant_copies(saved)
            raise
    finally:
        backup_tmp.discard(tmp)

    # The restored database carries its own settings, feature.* rows and Trash.
    invalidate_nav_cache()
    features.invalidate_cache()
    currency.invalidate_cache()
    trash.invalidate()
    _delete_old_copies(saved)
    # Logged only now: earlier, the rows would go into the replaced database.
    for line in migration_logs:
        logger.info("%s", line)
    return saved.name


def _store_upload(content: bytes) -> Path:
    """Write the upload to a private temp file. The caller deletes it."""
    tmp = None
    try:
        tmp = backup_tmp.new_tmp()
        tmp.write_bytes(content)
        return tmp
    except OSError as e:
        if tmp is not None:
            backup_tmp.discard(tmp)
        logger.exception("Restore refused, the uploaded backup could not be stored")
        raise RestoreRefused(
            i18n.gettext("Shelf could not store the uploaded backup, so nothing was restored. Your library is unchanged. Check that the disk has free space.")
        ) from e


def _check_schema(path: Path) -> None:
    """Refuse a file that is not a Shelf database this release can open."""
    try:
        # Closed before the file is deleted, or SQLite keeps using it.
        with closing(sqlite3.connect(str(path))) as conn:
            _check_objects(conn)
            _check_tables(conn)
            refuse_newer_schema(conn)
    except RestoreRefused:
        raise
    except NewerDatabaseError as e:
        raise RestoreRefused(
            i18n.gettext("This backup was made by a newer version of Shelf (database version %(found)s; this version supports up to %(supported)s). Update Shelf, then restore it.")
            % {"found": e.found, "supported": e.supported}
        ) from e
    except Exception as e:
        raise RestoreRefused(
            i18n.gettext("Invalid database file — must be a valid Shelf SQLite database")
        ) from e


def _check_objects(conn: sqlite3.Connection) -> None:
    """Refuse schema objects that can run SQL or code of their own."""
    # Triggers could execute arbitrary SQL on queries
    if conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall():
        raise RestoreRefused(i18n.gettext("Database contains triggers — not allowed"))
    # Views could embed malicious SQL
    if conn.execute("SELECT name FROM sqlite_master WHERE type = 'view'").fetchall():
        raise RestoreRefused(i18n.gettext("Database contains views — not allowed"))
    # Virtual tables run their module's code on access
    if conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' "
        "AND sql LIKE 'CREATE VIRTUAL TABLE%'"
    ).fetchall():
        raise RestoreRefused(i18n.gettext("Database contains virtual tables — not allowed"))
    if len(conn.execute("PRAGMA database_list").fetchall()) > 1:
        raise RestoreRefused(i18n.gettext("Database has attached databases — not allowed"))


def _check_tables(conn: sqlite3.Connection) -> None:
    """Refuse a database without the tables and columns every Shelf one has."""
    existing_tables = {
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    missing_tables = _REQUIRED_COLUMNS.keys() - existing_tables
    if missing_tables:
        raise RestoreRefused(
            i18n.gettext("Not a valid Shelf database (missing tables: %(tables)s)")
            % {"tables": ", ".join(sorted(missing_tables))}
        )
    for table, required_cols in _REQUIRED_COLUMNS.items():
        existing_cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        missing_cols = required_cols - existing_cols
        if missing_cols:
            raise RestoreRefused(
                i18n.gettext("Incompatible schema: '%(table)s' table is missing columns: %(columns)s")
                % {"table": table, "columns": ", ".join(sorted(missing_cols))}
            )


def _check_damage(path: Path) -> None:
    """Refuse a damaged file. The full check, not `quick_check`: only the full
    one compares each index with its table."""
    try:
        with closing(sqlite3.connect(str(path))) as conn:
            found = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    except sqlite3.DatabaseError as e:
        found = [str(e)]
    if found != ["ok"]:
        logger.warning("Restore refused, the backup is damaged: %s", "; ".join(found[:3]))
        raise RestoreRefused(
            i18n.gettext("This backup is damaged, so it was not restored. Your library is unchanged. Try another backup.")
        )


def _live_session_version() -> int:
    """The highest session version the live database has given out. Deleted
    users' versions survive only in the high-water setting."""
    try:
        with closing(sqlite3.connect(str(config.DATABASE_PATH))) as conn:
            return conn.execute(
                "SELECT MAX(COALESCE((SELECT MAX(token_version) FROM users), 0), "
                "COALESCE((SELECT CAST(value AS INTEGER) FROM settings WHERE key = ?), 0))",
                (TOKEN_VERSION_HIGH_WATER,),
            ).fetchone()[0]
    except sqlite3.DatabaseError as e:
        # A damaged library is a reason to restore, so this must not stop it.
        # The clock is above any version reached by counting up from 1.
        logger.warning("Could not read the session versions of the current library: %s", e)
        return int(time.time())


def _migrate(path: Path) -> list[str]:
    """Bring the backup to this release's schema, end every session in it,
    and turn off everyone's finished-items sharing.

    Returns the migration's log lines. Runs with no household and no user in
    scope, as a start does; the scopes must enclose the connections (G174).
    """
    try:
        with household.household_scope(None), household.user_scope(None):
            migration_logs = prepare_database(path)
            # The restored rows carry their own, older versions, so a flat bump
            # could land on a version a live cookie still holds; lifting every
            # row above the live maximum refuses all of them. A password change
            # that commits between that read and the copy can still collide;
            # the route is admin-only and that window is accepted.
            #
            # Encrypted settings in the backup stay readable because the
            # encryption key lives outside the database (env var or
            # DATA_DIR/encryption.key). A backup from a *different* install was
            # encrypted with that install's key: startup logs a warning and
            # those credentials must be re-entered. Backups still encrypted
            # under the legacy JWT-derived key are re-encrypted on the
            # required restart.
            live_max = _live_session_version()
            with get_db(path) as db:
                db.execute(
                    "UPDATE users SET token_version = MAX(token_version, ?) + 1, updated_at = datetime('now')",
                    (live_max,),
                )
                # Off for everyone, in every library: this backup may be older
                # than the moment a person opted out, and a restore must not
                # show their name again. Whoever wants it ticks the box again.
                db.execute("UPDATE household_members SET share_finished = 0")
        return migration_logs
    except Exception as e:
        logger.exception("Restore refused, the backup could not be migrated")
        raise RestoreRefused(
            i18n.gettext("This backup could not be updated to this version of Shelf, so it was not restored. Your library is unchanged. The log has the details.")
        ) from e


def _save_library() -> Path:
    """Save the live database beside itself, and return the copy's path.

    Not `VACUUM INTO`, which reads every row and stops on a damaged library.
    Written under a temp name, so a half-written file never has a saved
    copy's name; the rename keeps the temp file's mode 0600.
    """
    tmp = None
    try:
        tmp = backup_tmp.new_tmp()
        _copy_database(config.DATABASE_PATH, tmp)
        return tmp.rename(_free_name())
    except Exception as e:
        logger.exception("Restore refused, the current library could not be saved")
        raise RestoreRefused(
            i18n.gettext("Shelf could not save a copy of your current library, so nothing was restored. Check that the disk has free space.")
        ) from e
    finally:
        if tmp is not None:
            backup_tmp.discard(tmp)


def _free_name() -> Path:
    stem = f"shelf_before_restore_{datetime.now():%Y%m%d_%H%M%S}"
    path, number = config.DATA_DIR / f"{stem}.db", 1
    while os.path.lexists(path):
        number += 1
        path = config.DATA_DIR / f"{stem}_{number}.db"
    return path


def _saved_copies(latest: Path) -> list[tuple[str, int, Path]]:
    """The time stamp, number and path of every saved copy but `latest`."""
    others = []
    for path in config.DATA_DIR.iterdir():
        match = _SAVED_NAME.fullmatch(path.name)
        if match and path != latest and path.is_file() and not path.is_symlink():
            others.append((match[1], int(match[2] or 1), path))
    return others


def _delete_old_copies(latest: Path) -> None:
    """Keep `latest` and the newest `KEEP_SAVED - 1` other saved copies.

    `latest` stays whatever its name says: names carry local time, which goes
    back an hour once a year.
    """
    try:
        others = _saved_copies(latest)
    except OSError:
        logger.exception("Could not look for old copies of replaced libraries")
        return
    for _stamp, _number, path in sorted(others, reverse=True)[KEEP_SAVED - 1:]:
        # One at a time, so a file that will not go does not keep the older ones.
        try:
            path.unlink()
        except OSError:
            logger.exception("Could not delete %s, an old copy of a replaced library", path.name)


def _delete_redundant_copies(latest: Path) -> None:
    """After a failed restore, delete the earlier copies whose whole content is
    in `latest` too. In doubt a copy stays.

    Never raises: the person must see why the restore failed, not this.
    """
    try:
        others = sorted(_saved_copies(latest))
        if not others:
            return
        if not _is_undamaged(latest):
            logger.warning("%s is damaged, so no earlier copy of the library was deleted", latest.name)
            return
        deleted, unclear = [], []
        for _stamp, _number, path in others:
            try:
                redundant = _holds_all_of(path, latest)
            except Exception as e:
                unclear.append(f"{path.name} ({e})")
                continue
            if not redundant:
                continue
            try:
                path.unlink()
            except OSError:
                logger.exception("Could not delete %s, an earlier copy of the library", path.name)
            else:
                deleted.append(path.name)
        # One record for all: each can wait five seconds for a locked database.
        if deleted:
            logger.info(
                "Deleted earlier copies of the library: %s. %s holds everything they held",
                ", ".join(deleted), latest.name,
            )
        if unclear:
            logger.warning(
                "Kept earlier copies of the library that could not be compared: %s", ", ".join(unclear))
    except Exception:
        logger.exception("Could not clean up the earlier copies of the library")


def _is_undamaged(path: Path) -> bool:
    try:
        with closing(_open_saved(path)) as conn:
            return [row[0] for row in conn.execute("PRAGMA integrity_check")] == ["ok"]
    except sqlite3.DatabaseError:
        # Bad damage raises instead of being listed.
        return False


def _holds_all_of(older: Path, newer: Path) -> bool:
    """Whether the saved copy `newer` holds everything `older` does, so that
    `older` can go. Only log lines may have been added in between.

    Raises when it cannot tell, for example on a damaged file.
    """
    # Before opening anything: a side file may hold changes that the main file
    # lacks, and `_open_saved` does not read it.
    for path in (older, newer):
        if any(os.path.lexists(f"{path}{side}") for side in _SIDE_FILES):
            return False
    with closing(_open_saved(older)) as old, closing(_open_saved(newer)) as new:
        schema = "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        if not _same_rows(_rows(old, schema), _rows(new, schema)):
            return False
        tables = [row[0] for row in old.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return all(_table_is_held(old, new, table) for table in tables)


def _open_saved(path: Path) -> sqlite3.Connection:
    """Open a saved copy for reading, without leaving a file beside it.

    A copy carries the WAL flag, so an ordinary connection writes `-wal` and
    `-shm` files, perhaps on a full disk, and so does `mode=ro` alone.
    `immutable=1` does not, but it ignores a WAL or journal that is there. It
    is safe only because nobody writes these files and `_holds_all_of` refuses
    a copy with a side file (G235).
    """
    conn = sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro&immutable=1", uri=True)
    # Never fails on invalid UTF-8 and loses none of it. Plain bytes would make
    # a text equal to a blob.
    conn.text_factory = lambda raw: raw.decode("utf-8", "surrogateescape")
    return conn


def _table_is_held(old: sqlite3.Connection, new: sqlite3.Connection, table: str) -> bool:
    # These read every household's rows on purpose: a copy is the whole
    # instance. `make check-deleted` cannot see a computed table name (G221).
    where = ""
    if table == "sqlite_sequence":
        where = "WHERE name IS NOT 'log_entries'"  # moves with every log line
    name = table.replace('"', '""')
    sql = f'SELECT * FROM "{name}" {where} ORDER BY rowid'
    old_rows, new_rows = _rows(old, sql), _rows(new, sql)
    if table == "log_entries":
        # Both run in the same order, so each search goes on where the last
        # one stopped.
        return all(row in new_rows for row in old_rows)
    return _same_rows(old_rows, new_rows)


def _rows(conn: sqlite3.Connection, sql: str):
    """Each row as (type, value) pairs, because Python has `1 == 1.0`."""
    for row in conn.execute(sql):
        yield tuple((type(value), value) for value in row)


def _same_rows(old_rows, new_rows) -> bool:
    """Compared here and not in SQL, which follows a column's collation: in
    `users.username`, `dan` equals `Dan`."""
    # A missing row reads as None, which no row equals.
    return all(old == new for old, new in zip_longest(old_rows, new_rows))


def _replace_library(path: Path, saved: Path) -> None:
    """Copy the checked backup over the live database. A failure keeps
    `saved`: this is the wrong moment to delete the only spare. `restore` then
    deletes the earlier copies that `saved` makes redundant."""
    try:
        _copy_database(path, config.DATABASE_PATH)
    except Exception as e:
        logger.exception(
            "Restore failed while copying the backup over the library. A copy of the library is in %s",
            saved.name,
        )
        raise RestoreRefused(
            i18n.gettext("The restore did not finish. Your library is unchanged. The details are in the container's log (docker logs). The Logs page may not have them.")
        ) from e


def _copy_database(src_path: Path, dest_path: Path) -> None:
    """Copy one database over another through SQLite, not the filesystem.

    A plain file copy overwrites shelf.db but leaves the live shelf.db-wal
    and -shm sidecars in place, and any connection open at that moment
    keeps them alive. SQLite then replays that stale WAL over the new file:
    either the pre-restore data comes straight back, with the restore
    reporting success while nothing changed, or the mismatch surfaces as
    "database disk image is malformed". backup() copies page by page
    through SQLite, which holds the right locks and leaves the WAL
    consistent with the file it belongs to. It is one transaction on the
    destination, so a failure leaves the old content.

    backup() retries a locked database for ever, which would hang the server,
    so `progress` gives up after COPY_BUSY_SECONDS of waiting. `timeout=0`
    because SQLite would otherwise wait it out before each `progress` call.
    """
    busy_since = None

    def progress(status, _remaining, _total):
        nonlocal busy_since
        # Never raise on SQLITE_DONE: the copy is already committed then.
        if status not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return
        now = time.monotonic()
        if busy_since is None:
            busy_since = now
        if now - busy_since >= COPY_BUSY_SECONDS:
            raise TimeoutError(f"the database stayed locked for {COPY_BUSY_SECONDS} seconds")

    with closing(sqlite3.connect(str(src_path), timeout=0)) as src, \
            closing(sqlite3.connect(str(dest_path), timeout=0)) as dest:
        src.backup(dest, progress=progress)
