"""Portable library archive — the temp files an archive request writes.

**One file per request.** An export builds its zip on disk so it can stream
every cover without holding the archive in memory, and an import writes the
upload to disk because `read_archive` takes a path. Those files used to share
one fixed name each (`shelf_archive_tmp.zip`, `shelf_import_tmp.zip`), so two
requests in flight at once — two libraries, or one owner in two tabs — wrote
the same file, and one could stream or read the other's library. A name per
library would still race inside one library, so the name is per request:
`tempfile.mkstemp` creates it exclusively, mode 0600, with a random name.

**The sweep.** A process killed mid-request leaves its file behind, and a
unique name no longer caps that at one file. `sweep_stray` removes
`shelf_archive_*.zip` / `shelf_import_*.zip` at the top of `DATA_DIR` once
they are older than `STRAY_MAX_AGE_SECONDS` (6 hours — no request lives that
long, even an export streaming every cover over a slow link). The two old
fixed names match the prefixes, so a pre-upgrade leftover goes too. It never
descends into a subdirectory (`import_staging/`, `covers/`, `certs/`).

Paths resolve from `app.config.DATA_DIR` at call time, never at import, so a
test that redirects `DATA_DIR` sees them (G134). Imports only `app.config`.
"""
import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from app import config

STRAY_MAX_AGE_SECONDS = 6 * 60 * 60

_PREFIXES = ("shelf_archive_", "shelf_import_")


def new_tmp_zip(prefix: str) -> Path:
    """Create a fresh, empty, exclusively owned `<prefix>*.zip` in DATA_DIR
    and return its path. The caller owns the file and deletes it."""
    data_dir = config.DATA_DIR
    data_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=prefix, suffix=".zip", dir=data_dir)
    os.close(fd)
    return Path(name)


def sweep_old(matches: Callable[[str], bool], max_age: int) -> None:
    """Best effort: delete the files at the top level of DATA_DIR whose name
    passes `matches` and that are older than `max_age` seconds. Skips symlinks
    and directories. An error on one file is ignored and the sweep carries on;
    a DATA_DIR that cannot be listed is ignored too. `backup_tmp` shares it."""
    data_dir = config.DATA_DIR
    try:
        entries = list(data_dir.iterdir())
    except OSError:
        return
    cutoff = time.time() - max_age
    for entry in entries:
        if not matches(entry.name):
            continue
        try:
            if entry.is_symlink() or not entry.is_file():
                continue
            if entry.stat().st_mtime < cutoff:
                entry.unlink(missing_ok=True)
        except OSError:
            continue


def _is_archive_tmp(name: str) -> bool:
    return name.startswith(_PREFIXES) and name.endswith(".zip")


def sweep_stray(max_age: int = STRAY_MAX_AGE_SECONDS) -> None:
    """Delete archive temp files older than `max_age` seconds: an archive
    prefix and a `.zip` suffix, under `sweep_old`'s rules."""
    sweep_old(_is_archive_tmp, max_age)
