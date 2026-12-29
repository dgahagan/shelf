#!/usr/bin/env python3
"""Run the query-plan tests on the SQLite that GitHub's runners have.

SQLite's planner differs between releases, so a query plan pinned by a test can
hold here and fail on GitHub. This builds 3.45.1 once from the official
amalgamation into `.temp/` (git-ignored), puts it first in LD_LIBRARY_PATH, and
runs every unit test file that holds `EXPLAIN QUERY PLAN` with it. The files are
found by searching, so a new one is not forgotten.

The first run needs gcc and the network. Run via `make test-sqlite`.
"""

import hashlib
import io
import os
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

VERSION = "3.45.1"
ZIP_URL = "https://sqlite.org/2024/sqlite-amalgamation-3450100.zip"
SOURCE_MEMBER = "sqlite-amalgamation-3450100/sqlite3.c"
# The published SHA3-256 of sqlite3.c (not of the zip), under "Hashes" in
# https://sqlite.org/releaselog/3_45_1.html
SOURCE_SHA3_256 = "0474604df9e1b69a5544295dd046aad954749279780d557da80f44b958100295"

BUILD_DIR = ROOT / ".temp" / f"sqlite-{VERSION}"
LIBRARY = BUILD_DIR / "libsqlite3.so.0"
CFLAGS = [
    "-O2", "-fPIC", "-shared",
    "-DSQLITE_ENABLE_FTS5",
    "-DSQLITE_ENABLE_MATH_FUNCTIONS",
    "-DSQLITE_ENABLE_COLUMN_METADATA",
    "-Wl,-soname,libsqlite3.so.0",
]
LIBS = ["-lm", "-ldl", "-lpthread"]


def fetch_source() -> bytes:
    """sqlite3.c out of the downloaded zip, only if it is the published one."""
    print(f"Downloading {ZIP_URL}", flush=True)
    with urllib.request.urlopen(ZIP_URL, timeout=60) as response:
        archive = response.read()
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        source = zf.read(SOURCE_MEMBER)
    digest = hashlib.sha3_256(source).hexdigest()
    if digest != SOURCE_SHA3_256:
        sys.exit(f"ERROR: sqlite3.c has SHA3-256 {digest}, expected {SOURCE_SHA3_256}. "
                 "Not compiling it.")
    return source


def build() -> None:
    """Compile the library, once. An interrupted build leaves no LIBRARY."""
    if LIBRARY.exists():
        return
    source = fetch_source()
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    # A folder of its own, so that two first runs at once do not share a file, and
    # inside BUILD_DIR, because a rename cannot cross file systems.
    with tempfile.TemporaryDirectory(dir=BUILD_DIR) as tmp:
        c_file, partial = Path(tmp) / "sqlite3.c", Path(tmp) / LIBRARY.name
        c_file.write_bytes(source)
        print(f"Compiling SQLite {VERSION}", flush=True)
        subprocess.run(["gcc", *CFLAGS, str(c_file), "-o", str(partial), *LIBS], check=True)
        partial.replace(LIBRARY)


def library_env() -> dict[str, str]:
    env = dict(os.environ)
    # No empty entry: the loader reads one as the current directory.
    env["LD_LIBRARY_PATH"] = os.pathsep.join(
        p for p in (str(BUILD_DIR), env.get("LD_LIBRARY_PATH")) if p)
    return env


def plan_test_files() -> list[str]:
    """By both names that pytest collects, without the folders `make test` leaves out."""
    tests = ROOT / "tests"
    return [
        str(path.relative_to(ROOT))
        for path in sorted({*tests.rglob("test_*.py"), *tests.rglob("*_test.py")})
        if path.relative_to(tests).parts[0] not in ("e2e", "contract")
        and "EXPLAIN QUERY PLAN" in path.read_text(encoding="utf-8")
    ]


def main() -> int:
    build()
    env = library_env()
    loaded = subprocess.run(
        [sys.executable, "-c", "import sqlite3; print(sqlite3.sqlite_version)"],
        env=env, capture_output=True, text=True, check=True,
    ).stdout.strip()
    if loaded != VERSION:
        print(f"ERROR: Python loads SQLite {loaded}, not {VERSION}: the tests would prove "
              "nothing about GitHub's planner.")
        return 1
    files = plan_test_files()
    if not files:
        print("ERROR: no test file holds EXPLAIN QUERY PLAN.")
        return 1
    print(f"SQLite {loaded}, {len(files)} file(s) with query plans:")
    for name in files:
        print(f"  {name}")
    sys.stdout.flush()
    return subprocess.run(
        [sys.executable, "-m", "pytest", *files, "-m", "not live", "-q", "--tb=short"], cwd=ROOT, env=env,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
