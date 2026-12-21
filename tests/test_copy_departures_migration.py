"""Migrations 136 to 138: the three departure columns on `item_copies` (G98).

They are added by migration only, so the legacy fixture is the database as it
stood at version 135, and the columns must be absent from it before the
upgrade. The boot test drives `init_db()` instead: its connection creates
`copies_live`, which names `left_on`, before the migrations have added it.
"""

import sqlite3

import app.config as config
import app.database as database
from app.database import (
    MIGRATION_TABLES,
    MIGRATIONS,
    SCHEMA,
    _run_migrations,
    get_db,
    init_db,
)
from tests.conftest import bootstrap_sql_before, replay_entry
from tests.legacy_v78 import build_v78

LAST = 135
NEW = ["left_on", "left_reason", "left_note"]


def _columns(conn):
    return [r[1] for r in conn.execute("PRAGMA table_info(item_copies)")]


def _legacy_db(tmp_path):
    """A database at version 135, holding one copy with every detail set."""
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > LAST:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.executescript(bootstrap_sql_before(LAST))
    room = conn.execute("INSERT INTO locations (name) VALUES ('Room')").lastrowid
    item = conn.execute(
        "INSERT INTO items (title, location_id) VALUES ('Kept', ?)", (room,)
    ).lastrowid
    conn.execute(
        "INSERT INTO item_copies (item_id, copy_number, location_id, is_primary, "
        "position_order, condition, acquired_date, acquisition_source, "
        "acquisition_price, provenance, notes, copy_barcode, missing_since) "
        "VALUES (?, 3, ?, 1, 4, 'Good', '2020-01-02', 'Shop', '9.50', 'Signed', "
        "'Dog-eared', 'SHF-000003', '2026-01-01')",
        (item, room),
    )
    conn.commit()
    return conn


def test_the_three_entries_are_pinned_by_number():
    entries = {v: sql for v, _description, sql in MIGRATIONS if 136 <= v <= 138}
    assert entries == {
        136: "ALTER TABLE item_copies ADD COLUMN left_on TEXT",
        137: "ALTER TABLE item_copies ADD COLUMN left_reason TEXT",
        138: "ALTER TABLE item_copies ADD COLUMN left_note TEXT",
    }


def test_no_create_names_the_columns():
    """In a CREATE they would make a fresh install's ALTER fail, and startup
    with it."""
    creates = [SCHEMA, MIGRATION_TABLES] + [
        sql for _v, _d, sql in MIGRATIONS
        if isinstance(sql, str) and "CREATE TABLE" in sql.upper()
    ]
    for name in NEW:
        assert not any(name in sql for sql in creates), name


def test_upgrade_adds_the_columns_and_keeps_the_copy(tmp_path):
    conn = _legacy_db(tmp_path)
    try:
        old_columns = _columns(conn)
        assert not set(NEW) & set(old_columns)
        before = tuple(conn.execute("SELECT * FROM item_copies").fetchone())

        _run_migrations(conn)

        assert set(_columns(conn)) == set(old_columns) | set(NEW)
        kept = conn.execute(
            f"SELECT {', '.join(old_columns)} FROM item_copies").fetchall()
        assert [tuple(r) for r in kept] == [before]
        new = conn.execute(f"SELECT {', '.join(NEW)} FROM item_copies").fetchone()
        assert tuple(new) == (None, None, None)
        recorded = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
        assert {136, 137, 138} <= recorded
    finally:
        conn.close()


def test_fresh_and_upgraded_databases_have_the_same_columns(tmp_path, db):
    conn = _legacy_db(tmp_path)
    try:
        _run_migrations(conn)
        upgraded = {tuple(r)[1:] for r in conn.execute("PRAGMA table_info(item_copies)")}
    finally:
        conn.close()
    fresh = {tuple(r)[1:] for r in db.execute("PRAGMA table_info(item_copies)")}
    assert fresh == upgraded


def test_an_old_database_boots_with_its_copies(tmp_path, monkeypatch):
    """The whole boot, from before the table rebuilds (79 to 88) run.

    `copies_live` already exists then and names a column the table lacks. The
    `kids_book` with a `book` twin makes the boot step that reads the view,
    `_retire_kids_book`, really merge.
    """
    path = tmp_path / "v78.db"
    conn = build_v78(path)
    isbn = "9789000900015"
    room = conn.execute("INSERT INTO locations (name) VALUES ('Room')").lastrowid
    book = conn.execute(
        "INSERT INTO items (title, isbn, media_type, location_id) "
        "VALUES ('Twin', ?, 'book', ?)", (isbn, room)).lastrowid
    kid = conn.execute(
        "INSERT INTO items (title, isbn, media_type, location_id) "
        "VALUES ('Twin', ?, 'kids_book', ?)", (isbn, room)).lastrowid
    for item, condition in ((book, "Good"), (kid, "Worn")):
        conn.execute(
            "INSERT INTO item_copies (item_id, copy_number, location_id, is_primary, "
            "condition) VALUES (?, 1, ?, 1, ?)", (item, room, condition))
    conn.commit()
    assert not set(NEW) & set(_columns(conn))
    conn.close()
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)

    init_db()

    with get_db() as db:
        rows = db.execute(
            "SELECT item_id, copy_number, location_id, is_primary, condition, "
            "left_on, left_reason, left_note FROM copies_live ORDER BY copy_number"
        ).fetchall()
        assert [tuple(r) for r in rows] == [
            (book, 1, room, 1, "Good", None, None, None),
            (book, 2, room, 0, "Worn", None, None, None),
        ]
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
