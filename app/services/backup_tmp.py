"""Database temp files — what a backup download and a restore upload write.

One file per request, from `tempfile.mkstemp`: created exclusively, mode 0600,
with a random name. A download's response deletes its file
(`app/file_response.py`), and a restore calls `discard`. A process killed
mid-request leaves its file behind, so `sweep_stray` removes old ones at
startup and before each backup and restore.

**Side files.** Opening a temp file as a database can leave a `-wal`, `-shm` or
`-journal` file beside it. `discard` and the sweep take those too, and only
beside a name this module owns: the live `shelf.db-wal` holds data.

**The prefix is not `shelf_backup_`.** That is the name of the file the user
downloads (`shelf_backup_20261215_2130.db`), and some will copy one into the
data directory. A sweep on that prefix would delete a real backup.

Paths resolve from `app.config.DATA_DIR` at call time, never at import (G134).
"""
import os
import tempfile
from pathlib import Path

from app import config
from app.services import archive_tmp

_PREFIX = "shelf_dbcopy_"
_SUFFIX = ".tmp"

# The fixed names older releases wrote, and left behind.
_OLD_NAMES = ("shelf_backup.db", "shelf_backup.db.enc", "shelf_restore_tmp.db")

# What SQLite writes beside a database file.
_SIDE_SUFFIXES = ("-wal", "-shm", "-journal")


def new_tmp() -> Path:
    """Create a fresh, empty, exclusively owned temp file in DATA_DIR and
    return its path. The caller owns the file and deletes it."""
    fd, name = tempfile.mkstemp(prefix=_PREFIX, suffix=_SUFFIX, dir=config.DATA_DIR)
    os.close(fd)
    return Path(name)


def discard(path: Path) -> None:
    """Delete a temp file and its side files. A missing file is fine. An
    `OSError` is ignored: the sweep takes what is left, and a failed cleanup
    must not turn a finished restore into an error."""
    for suffix in ("", *_SIDE_SUFFIXES):
        try:
            path.with_name(path.name + suffix).unlink(missing_ok=True)
        except OSError:
            pass


def _is_backup_tmp(name: str) -> bool:
    for suffix in _SIDE_SUFFIXES:
        if name.endswith(suffix):
            name = name.removesuffix(suffix)
            break
    return name in _OLD_NAMES or (name.startswith(_PREFIX) and name.endswith(_SUFFIX))


def sweep_stray(max_age: int = archive_tmp.STRAY_MAX_AGE_SECONDS) -> None:
    """Delete backup temp files older than `max_age` seconds, under
    `archive_tmp.sweep_old`'s rules. The age covers the old names too, so
    a copy made just before an upgrade goes at a later sweep."""
    archive_tmp.sweep_old(_is_backup_tmp, max_age)
