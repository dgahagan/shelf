"""Database backup — the temp files a backup download writes.

One file per request, from `tempfile.mkstemp`: created exclusively, mode 0600,
with a random name. The response deletes it (`app/file_response.py`). A process
killed mid-request leaves its file behind, so `sweep_stray` removes old ones at
startup and before each backup.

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
_OLD_NAMES = ("shelf_backup.db", "shelf_backup.db.enc")


def new_tmp() -> Path:
    """Create a fresh, empty, exclusively owned temp file in DATA_DIR and
    return its path. The caller owns the file and deletes it."""
    fd, name = tempfile.mkstemp(prefix=_PREFIX, suffix=_SUFFIX, dir=config.DATA_DIR)
    os.close(fd)
    return Path(name)


def _is_backup_tmp(name: str) -> bool:
    return name in _OLD_NAMES or (name.startswith(_PREFIX) and name.endswith(_SUFFIX))


def sweep_stray(max_age: int = archive_tmp.STRAY_MAX_AGE_SECONDS) -> None:
    """Delete backup temp files older than `max_age` seconds, under
    `archive_tmp.sweep_old`'s rules. The age covers the two old names too, so
    a copy made just before an upgrade goes at a later start or backup."""
    archive_tmp.sweep_old(_is_backup_tmp, max_age)
