"""A MIGRATIONS entry may be a Python step (Households 1b, T1).

`_apply_callable` runs the step, and records it, in one transaction with
foreign keys off and `legacy_alter_table` on, then restores both. A step may
not create a foreign-key violation; one that predates it passes through.
Every case runs on a real `get_db()` connection: only that connection has
`foreign_keys=ON` and the TEMP views, which is what makes the envelope
necessary.
"""

import sqlite3

import pytest

import app.database as database
from app.database import _apply_callable, get_db, init_db

TOY = 9001


def _versions(db):
    return {r[0] for r in db.execute("SELECT version FROM schema_version")}


def _pragmas(db):
    return (db.execute("PRAGMA foreign_keys").fetchone()[0],
            db.execute("PRAGMA legacy_alter_table").fetchone()[0])


def test_the_step_runs_with_foreign_keys_off_and_legacy_alter_on_then_both_restore():
    seen = []
    with get_db() as db:
        assert _pragmas(db) == (1, 0)
        assert _apply_callable(db, TOY, "toy", lambda c: seen.append(_pragmas(c))) is True
        assert seen == [(0, 1)]
        assert _pragmas(db) == (1, 0)
        assert TOY in _versions(db)


def test_a_step_that_raises_changes_nothing_and_restores_the_pragmas():
    def boom(c):
        c.execute("CREATE TABLE toy_half (x)")
        raise ValueError("halfway")

    with get_db() as db:
        before = _versions(db)
        with pytest.raises(ValueError):
            _apply_callable(db, TOY, "toy", boom)
        assert _pragmas(db) == (1, 0)
        assert _versions(db) == before
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name = 'toy_half'").fetchone() is None


def test_a_step_that_orphans_a_child_rolls_back():
    with get_db() as db:
        item = db.execute("INSERT INTO items (title) VALUES ('Parent') RETURNING id").fetchone()[0]
        db.execute("INSERT INTO item_copies (item_id, copy_number, is_primary) VALUES (?, 1, 1)", (item,))
        db.commit()
        with pytest.raises(RuntimeError, match="foreign-key violation"):
            _apply_callable(db, TOY, "toy",
                            lambda c: c.execute("DELETE FROM items WHERE id = ?", (item,)))
        assert db.execute("SELECT COUNT(*) FROM items WHERE id = ?", (item,)).fetchone()[0] == 1
        assert TOY not in _versions(db)


def test_a_violation_that_predates_the_step_passes_through():
    with get_db() as db:
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("INSERT INTO scan_log (isbn, result, item_id) VALUES ('x', 'added', 987654)")
        db.commit()
        db.execute("PRAGMA foreign_keys=ON")
        assert db.execute("PRAGMA foreign_key_check").fetchall()
        assert _apply_callable(db, TOY, "toy", lambda c: c.execute("CREATE TABLE toy_ok (x)")) is True
        assert TOY in _versions(db)


def test_a_recorded_version_is_not_run_again(monkeypatch):
    calls = []
    monkeypatch.setattr(database, "MIGRATIONS",
                        (*database.MIGRATIONS, (TOY, "toy", lambda c: calls.append(1))))
    init_db()
    init_db()
    assert calls == [1]
    with get_db() as db:
        assert TOY in _versions(db)


def test_the_backfill_path_runs_the_step_with_foreign_keys_off(monkeypatch, tmp_path):
    """A database with rows and no schema_version rows: `_backfill_versions`
    replays every entry, and a Python step runs through the envelope."""
    import app.config as config

    path = tmp_path / "pretracking.db"
    raw = sqlite3.connect(path)
    raw.executescript(database.SCHEMA)
    raw.execute("INSERT INTO items (title) VALUES ('Old row')")
    raw.commit()
    raw.close()
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    seen = []
    monkeypatch.setattr(database, "MIGRATIONS",
                        (*database.MIGRATIONS, (TOY, "toy", lambda c: seen.append(_pragmas(c)))))
    init_db()
    assert seen == [(0, 1)]
    with get_db() as db:
        assert {v for v, _d, _s in database.MIGRATIONS} <= _versions(db)
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1


def test_a_steps_no_such_table_is_never_benign(monkeypatch):
    def missing(c):
        c.execute("SELECT * FROM tags_that_never_existed")

    monkeypatch.setattr(database, "MIGRATIONS", (*database.MIGRATIONS, (TOY, "toy", missing)))
    with pytest.raises(sqlite3.OperationalError):
        init_db()
    with get_db() as db:
        assert TOY not in _versions(db)


def test_a_second_boot_of_an_unchanged_database_writes_nothing(tmp_path, monkeypatch):
    """Diff review codex M1: ANALYZE runs only when a migration ran or no
    statistics exist, so a second boot leaves the file's data_version alone."""
    import app.config as config

    path = tmp_path / "twice.db"
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    init_db()
    observer = sqlite3.connect(path)
    before = observer.execute("PRAGMA data_version").fetchone()[0]
    init_db()
    assert observer.execute("PRAGMA data_version").fetchone()[0] == before
    assert observer.execute("SELECT 1 FROM sqlite_master WHERE name = 'sqlite_stat1'").fetchone()


def test_the_backfill_reopens_its_transaction_after_a_step(monkeypatch, tmp_path):
    """Diff review gemini DR-m2 (G16): after a step commits, the next string
    entry and its schema_version row land in one transaction, so a crash
    between them leaves neither."""
    import app.config as config

    path = tmp_path / "pretracking2.db"
    raw = sqlite3.connect(path)
    raw.executescript(database.SCHEMA)
    raw.execute("INSERT INTO items (title) VALUES ('Old row')")
    raw.commit()
    raw.close()
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    seen = []
    entries = (
        (TOY, "toy step", lambda c: None),
        (TOY + 1, "toy alter", "ALTER TABLE items ADD COLUMN toy_col TEXT"),
    )
    monkeypatch.setattr(database, "MIGRATIONS", (*database.MIGRATIONS, *entries))

    orig = database._apply_callable

    def spy(db, version, description, step):
        result = orig(db, version, description, step)
        if version == TOY:
            # What the backfill does next must already be inside a transaction.
            seen.append("after-step")
        return result

    monkeypatch.setattr(database, "_apply_callable", spy)

    class Crash(Exception):
        pass

    def crashing_backfill(db):
        # Run the real backfill on a connection wrapper that dies right after
        # the toy ALTER executes, before its schema_version INSERT.
        class Conn:
            def __init__(self, inner):
                self._inner = inner

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def execute(self, sql, *args):
                cur = self._inner.execute(sql, *args)
                if isinstance(sql, str) and "toy_col" in sql:
                    raise Crash()
                return cur

        return orig_backfill(Conn(db))

    orig_backfill = database._backfill_versions
    monkeypatch.setattr(database, "_backfill_versions", crashing_backfill)
    with pytest.raises(Crash):
        init_db()
    assert seen == ["after-step"]
    check = sqlite3.connect(path)
    assert "toy_col" not in {r[1] for r in check.execute("PRAGMA table_info(items)")}
    check.close()
    monkeypatch.setattr(database, "_backfill_versions", orig_backfill)
    init_db()  # the reboot is not wedged on `duplicate column name`
    with get_db() as db:
        assert {TOY, TOY + 1} <= _versions(db)


def test_a_final_column_with_a_trailing_comment_still_rebuilds():
    """Diff review gemini DR-m4: the appended constraint opens its own line."""
    from app.database import KeySpec, _rebuild_key

    with get_db() as db:
        db.execute("CREATE TABLE scratch_comment (id INTEGER PRIMARY KEY, name TEXT UNIQUE, "
                   "household_id INTEGER NOT NULL DEFAULT 1 -- the tenant\n)")
        db.commit()
        spec = KeySpec("scratch_comment", ("household_id", "name"),
                       r"(\bname\s+TEXT)\s+UNIQUE\b", r"\1", append="UNIQUE(household_id, name)")
        assert _apply_callable(db, TOY, "comment", lambda c: _rebuild_key(c, spec)) is True
        cols = {r[2] for idx in db.execute("PRAGMA index_list(scratch_comment)") if idx[2]
                for r in db.execute(f'PRAGMA index_info("{idx[1]}")')}
        assert cols == {"household_id", "name"}
