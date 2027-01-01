"""Migrations 157 and 158: what the library borrowed (#368). The legacy fixture is
the version before them, without the new CREATE (G98); the entries are picked by
exact numbers (G203)."""

import re
import sqlite3

import pytest

import app.database as database
from app.database import MIGRATIONS, SCHEMA, _run_migrations
from tests.conftest import bootstrap_sql_before, replay_entry

TABLE, INDEX = 157, 158
_CREATE = re.compile(r"CREATE TABLE IF NOT EXISTS borrowings \(.*?\n\);\n", re.S)
_INDEX = re.compile(r"CREATE UNIQUE INDEX IF NOT EXISTS idx_borrowings_open .*?;\n")


def _old_bootstrap():
    sql, tables = _CREATE.subn("", _INDEX.sub("", bootstrap_sql_before(TABLE - 1)))
    assert tables == 1
    return sql


@pytest.fixture
def legacy(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version >= TABLE:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)", (version, description))
    conn.executescript(_old_bootstrap())
    conn.commit()
    yield conn
    conn.close()


def _ddl(conn):
    return [" ".join(r["sql"].split()) for r in conn.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name = 'borrowings' AND sql IS NOT NULL ORDER BY name")]


def test_an_upgrade_makes_the_table_of_a_fresh_install(legacy, db, monkeypatch):
    """The bootstrap is held at its old text, so only the entries can build it."""
    assert _ddl(legacy) == []
    legacy.execute("INSERT INTO items (id, title, owned, household_id) VALUES (9, 'Neither', 0, 1)")
    legacy.commit()
    monkeypatch.setattr(database, "MIGRATION_TABLES", _old_bootstrap())
    _run_migrations(legacy)
    assert len(_ddl(legacy)) == 2
    assert _ddl(legacy) == _ddl(db)
    # Shelf cannot know which books were borrowed, so it records none.
    assert legacy.execute("SELECT COUNT(*) FROM borrowings").fetchone()[0] == 0
    assert legacy.execute("SELECT title, owned FROM items").fetchone()[:] == ("Neither", 0)


def test_the_bootstrap_copies_are_the_entries():
    entries = {v: sql for v, _, sql in MIGRATIONS if v in (TABLE, INDEX)}
    copy = _CREATE.search(database.MIGRATION_TABLES).group(0).rstrip().rstrip(";")
    assert copy == entries[TABLE]
    assert _INDEX.search(database.MIGRATION_TABLES).group(0).rstrip().rstrip(";") == entries[INDEX]


def test_one_open_loan_for_each_item_and_any_number_that_ended(db):
    db.execute("INSERT INTO items (id, title, owned) VALUES (9, 'Dune', 0)")
    add = "INSERT INTO borrowings (item_id, borrowed_on, returned_on) VALUES (9, '2027-01-01', ?)"
    db.execute(add, ("2027-01-02",))
    db.execute(add, ("2027-01-03",))
    db.execute(add, (None,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(add, (None,))


def test_159_adds_the_reminder_mark_to_checkouts(tmp_path, monkeypatch):
    """From 158, with the loans that are there already: none of them was announced."""
    old = bootstrap_sql_before(158)
    conn = sqlite3.connect(str(tmp_path / "older.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > 158:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)", (version, description))
    conn.executescript(old)
    assert "soon_sent_for" not in {r["name"] for r in conn.execute("PRAGMA table_info(checkouts)")}
    conn.execute("INSERT INTO items (id, title) VALUES (9, 'Dune')")
    conn.execute("INSERT INTO borrowers (id, name) VALUES (1, 'Anna')")
    conn.execute("INSERT INTO checkouts (item_id, borrower_id, due_date) VALUES (9, 1, '2027-01-05')")
    conn.commit()
    monkeypatch.setattr(database, "MIGRATION_TABLES", old)
    _run_migrations(conn)
    assert conn.execute("SELECT due_date, soon_sent_for FROM checkouts").fetchone()[:] == ("2027-01-05", None)
    conn.close()
