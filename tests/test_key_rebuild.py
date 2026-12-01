"""The one-key table rebuild (Households 1b, T2).

`_rebuild_key` changes one unique key and keeps every other byte of the
table: its rows, indexes, sequence and every referrer. It runs inside
`_apply_callable`'s envelope, so these tests do too, on a real `get_db()`
connection (foreign keys on, TEMP views present: the conditions that make the
envelope necessary).
"""

import re
import sqlite3

import pytest

import app.config as config
import app.database as database
from app.database import KEY_SPECS, KeySpec, _apply_callable, _has_key, _rebuild_key, get_db
from tests.legacy_v78 import build_v78

V = 9100


@pytest.fixture(autouse=True)
def v78(tmp_path, monkeypatch):
    """Every test here runs on a pre-1b database: the autouse boot has already
    given every table its new key, which would make `_rebuild_key` a no-op."""
    path = tmp_path / "v78.db"
    conn = build_v78(path)
    # Entry 86 adds this column; the spec for periodical_publications needs it.
    conn.execute("ALTER TABLE periodical_publications ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1")
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    return path


def _rebuilt(db, spec):
    """Rebuild once, proving it started without the key and ended with it."""
    assert not _has_key(db, spec.table, spec.columns), f"{spec.table} already has its key"
    assert _rebuild(db, spec) is True
    assert _has_key(db, spec.table, spec.columns)


def _rebuild(db, spec, version=V):
    return _apply_callable(db, version, f"rebuild {spec.table}", lambda c: _rebuild_key(c, spec))


def _shape(db, table):
    rows = [tuple(r) for r in db.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]
    idx = sorted(tuple(r) for r in db.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL",
        (table,)))
    return rows, idx


def _referrers(db, table):
    out = {}
    for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'"):
        fks = [tuple(r) for r in db.execute(f'PRAGMA foreign_key_list("{t}")') if r[2] == table]
        if fks:
            out[t] = (fks, db.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
    return out


def _seed(db):
    """Rows in every rebuilt table and in the referrers of the big ones."""
    loc = db.execute("INSERT INTO locations (name) VALUES ('Shelf A') RETURNING id").fetchone()[0]
    item = db.execute(
        "INSERT INTO items (title, isbn, media_type, location_id) VALUES ('Book', '9789000800010', 'book', ?) RETURNING id",
        (loc,)).fetchone()[0]
    db.execute("INSERT INTO item_copies (item_id, copy_number, is_primary, location_id) VALUES (?, 1, 1, ?)",
               (item, loc))
    tag = db.execute("INSERT INTO tags (name) VALUES ('Fiction') RETURNING id").fetchone()[0]
    db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item, tag))
    bor = db.execute("INSERT INTO borrowers (name, created_at) VALUES ('Ann', '2006-06-07') RETURNING id").fetchone()[0]
    db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (item, bor))
    db.execute("INSERT INTO series_meta (name) VALUES ('Dune')")
    w = db.execute("INSERT INTO release_watches (series_name) VALUES ('Dune') RETURNING id").fetchone()[0]
    db.execute("INSERT INTO upcoming_releases (watch_id, hc_book_id, title) VALUES (?, 1, 'Next')", (w,))
    pub = db.execute("INSERT INTO periodical_publications (title, issn) VALUES ('Mag', '1234-5679') RETURNING id").fetchone()[0]
    db.execute("INSERT INTO periodical_issues (item_id, publication_id) VALUES (?, ?)", (item, pub))
    db.commit()
    return item


@pytest.mark.parametrize("table", list(KEY_SPECS))
def test_each_key_rebuilds_and_keeps_everything_else(table):
    spec = KEY_SPECS[table]
    with get_db() as db:
        _seed(db)
        before, refs = _shape(db, table), _referrers(db, table)
        _rebuilt(db, spec)
        after_rows, after_idx = _shape(db, table)
        assert after_rows == before[0]
        assert after_idx == before[1]
        assert _referrers(db, table) == refs
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_a_rebuilt_parent_still_cascades():
    with get_db() as db:
        item = _seed(db)
        _rebuilt(db, KEY_SPECS["items"])
        db.execute("DELETE FROM items WHERE id = ?", (item,))
        assert db.execute("SELECT COUNT(*) FROM item_tags").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM item_copies").fetchone()[0] == 0


def test_the_sequence_survives_so_no_id_is_reused():
    with get_db() as db:
        ids = [db.execute("INSERT INTO tags (name) VALUES (?) RETURNING id", (f"t{i}",)).fetchone()[0]
               for i in range(3)]
        db.execute("DELETE FROM tags WHERE id = ?", (ids[-1],))
        db.commit()
        _rebuilt(db, KEY_SPECS["tags"])
        new = db.execute("INSERT INTO tags (name) VALUES ('after') RETURNING id").fetchone()[0]
        assert new > ids[-1]


def test_a_second_rebuild_writes_nothing():
    with get_db() as db:
        _rebuilt(db, KEY_SPECS["locations"])
        master = db.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
        version = db.execute("PRAGMA schema_version").fetchone()[0]
        _rebuild_key(db, KEY_SPECS["locations"])
        assert db.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall() == master
        assert db.execute("PRAGMA schema_version").fetchone()[0] == version


def test_an_absent_table_is_a_no_op():
    with get_db() as db:
        _rebuild_key(db, KeySpec("no_such_table", ("a",), "x", "y"))


@pytest.mark.parametrize("pattern", [r"NOT_IN_THE_TEXT", r"\bNOT NULL\b"])
def test_a_pattern_that_does_not_match_exactly_once_raises_and_changes_nothing(pattern):
    with get_db() as db:
        db.execute("CREATE TABLE scratch_keys (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, household_id INTEGER NOT NULL DEFAULT 1)")
        db.commit()
        before = db.execute("SELECT sql FROM sqlite_master WHERE name = 'scratch_keys'").fetchone()[0]
        bad = KeySpec("scratch_keys", ("household_id", "name"), pattern, "X", append="UNIQUE(household_id, name)")
        with pytest.raises(RuntimeError, match="matched"):
            _rebuild(db, bad)
        assert db.execute("SELECT sql FROM sqlite_master WHERE name = 'scratch_keys'").fetchone()[0] == before


def test_a_self_reference_keeps_pointing_at_itself():
    """locations.parent_id REFERENCES locations ON DELETE RESTRICT: only the
    CREATE head is renamed, never the REFERENCES in the body."""
    with get_db() as db:
        parent = db.execute("INSERT INTO locations (name) VALUES ('Room') RETURNING id").fetchone()[0]
        db.execute("INSERT INTO locations (name, parent_id) VALUES ('Room / Shelf', ?)", (parent,))
        db.commit()
        _rebuilt(db, KEY_SPECS["locations"])
        fks = [tuple(r) for r in db.execute("PRAGMA foreign_key_list(locations)")]
        assert any(f[2] == "locations" and f[3] == "parent_id" and f[6] == "RESTRICT" for f in fks), fks
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM locations WHERE id = ?", (parent,))


@pytest.mark.parametrize("spelling", [
    "name       TEXT PRIMARY KEY COLLATE NOCASE,",     # data-dev (P11)
    "name          TEXT PRIMARY KEY COLLATE NOCASE,",  # MIGRATION_TABLES today
    "name TEXT PRIMARY KEY COLLATE NOCASE,",           # the single-line test fixtures
])
def test_every_series_meta_spelling_matches_once(spelling):
    spec = KEY_SPECS["series_meta"]
    text = f"CREATE TABLE series_meta (\n    {spelling}\n    description TEXT\n)"
    out, hits = re.subn(spec.pattern, spec.replacement, text, flags=re.I)
    assert hits == 1
    assert "PRIMARY KEY" not in out and "COLLATE NOCASE" in out


def test_specs_keep_the_columns_collation():
    """triage gemini-R5: strip UNIQUE only; the column's own COLLATE NOCASE
    is what every `WHERE name = ?` lookup reads."""
    for table, col in (("tags", "name"), ("release_watches", "series_name"),
                       ("periodical_publications", "issn")):
        spec = KEY_SPECS[table]
        text = f"CREATE TABLE {table} (\n    {col} TEXT NOT NULL UNIQUE COLLATE NOCASE,\n    x INT\n)"
        out = re.sub(spec.pattern, spec.replacement, text, flags=re.I)
        assert re.search(rf"\b{col}\s+TEXT NOT NULL\s+COLLATE NOCASE", out), out
