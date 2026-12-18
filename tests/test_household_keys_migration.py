"""Households 1b: the identifier keys become unique per household.

The legacy fixture is a v78 database (Households 1a shipped) built from `SCHEMA`, the
string entries up to 78 and `bootstrap_sql_before(78)`, with a row in every
table that references a rebuilt table. It is upgraded with `init_db()` on a
real `get_db()` connection, so the TEMP views exist and the envelope matters.
"""

import sqlite3

import pytest

import app.config as config
import app.database as database
from app import household
from app.database import KEY_SPECS, get_db, init_db
from tests.legacy_v78 import build_v78

REBUILT = tuple(KEY_SPECS)


def _fk_parents(conn, table):
    return {fk[3]: fk[2] for fk in conn.execute(f'PRAGMA foreign_key_list("{table}")')}


def _seed(conn, table, made, overrides=None):
    """One row in `table`, creating any NOT NULL foreign-key parent first."""
    if table in made:
        return made[table]
    values = dict(overrides or {})
    parents = _fk_parents(conn, table)
    info = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    sole_pk = sum(1 for c in info if c[5]) == 1
    for col in info:
        name, ctype, notnull, default, pk = col[1], col[2].upper(), col[3], col[4], col[5]
        if name in values or (pk and sole_pk and "INT" in ctype and name not in parents):
            continue
        if name in parents:
            if notnull and parents[name] != table:
                values[name] = _seed(conn, parents[name], made)
            continue
        if pk or (notnull and default is None):
            values[name] = 1 if ("INT" in ctype or "REAL" in ctype) else f"{table}-{name}"
    if table == "audit_sessions":
        values["scope"] = "library"
    if table in ("komga_records",):
        values["kind"] = "comic"
    if table == "fill_entries":
        values["result"] = "deferred"
    if not values:
        made[table] = conn.execute(f'INSERT INTO "{table}" DEFAULT VALUES').lastrowid
        return made[table]
    cols = ", ".join(f'"{c}"' for c in values)
    marks = ", ".join("?" for _ in values)
    cur = conn.execute(f'INSERT INTO "{table}" ({cols}) VALUES ({marks})', tuple(values.values()))
    made[table] = cur.lastrowid
    return made[table]


def _legacy(path):
    conn = build_v78(path)
    made = {}
    item = _seed(conn, "items", made, {"title": "Kept", "isbn": "9789000900015", "media_type": "book"})
    _seed(conn, "locations", made, {"name": "Shelf"})
    conn.execute("UPDATE items SET location_id = ? WHERE id = ?", (made["locations"], item))
    referrers = sorted({t for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
                        if set(_fk_parents(conn, t).values()) & set(REBUILT)})
    other = conn.execute("INSERT INTO items (title) VALUES ('Pair') RETURNING id").fetchone()[0]
    pair = {"item_a_id": min(item, other), "item_b_id": max(item, other)}
    for t in referrers:
        _seed(conn, t, made, pair if t in ("duplicate_dismissals", "item_links") else None)
    # Non-default payloads, a self-referencing child, and a sequence that is
    # ahead of MAX(id): the three things a copy-and-rename can silently lose.
    conn.execute("UPDATE borrowers SET created_at = '2006-06-07'")
    room = conn.execute("INSERT INTO locations (name) VALUES ('Room') RETURNING id").fetchone()[0]
    conn.execute("INSERT INTO locations (name, parent_id) VALUES ('Room / Nook', ?)", (room,))
    trashed = conn.execute(
        "INSERT INTO items (title, upc, media_type, deleted_at) VALUES ('Gone', '0000009000012', 'dvd', datetime('now')) RETURNING id"
    ).fetchone()[0]
    conn.execute("INSERT INTO item_copies (item_id, copy_number, is_primary, deleted_at) VALUES (?, 1, 0, datetime('now'))", (trashed,))
    for table in REBUILT:
        stored = conn.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
        if "AUTOINCREMENT" not in stored.upper():
            continue
        ghost = {} if table == "items" else {KEY_SPECS[table].columns[-1]: "ghost"}
        gid = _seed(conn, table, {}, ghost)
        conn.execute(f'DELETE FROM "{table}" WHERE id = ?', (gid,))
    conn.commit()
    return conn, referrers


def _unique_keys(conn, table):
    out = set()
    for idx in conn.execute(f'PRAGMA index_list("{table}")'):
        if idx[2]:
            cols = tuple((r[2], r[4]) for r in conn.execute(f'PRAGMA index_xinfo("{idx[1]}")') if r[5])
            out.add((cols, idx[4]))
    return out


def _dump(conn, tables, columns=None):
    """Every row of `tables`; with `columns` (a previous dump's), only those
    columns, so a column a later entry adds (T6's visibility) is not a diff."""
    out = {}
    for t in tables:
        cols = (columns or {}).get(t) or [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')]
        sel = ", ".join(f'"{c}"' for c in cols)
        out[t] = [tuple(r) for r in conn.execute(f'SELECT {sel} FROM "{t}" ORDER BY rowid')]
    out["__columns__"] = {t: (columns or {}).get(t) or [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')]
                          for t in tables}
    return out


@pytest.fixture
def legacy(tmp_path, monkeypatch):
    path = tmp_path / "v78.db"
    conn, referrers = _legacy(path)
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    return conn, referrers


def test_the_fixture_has_the_old_keys(legacy):
    conn, referrers = legacy
    assert len(referrers) >= 20
    keys = {cols for cols, _partial in _unique_keys(conn, "items")}
    assert (("isbn", "BINARY"), ("media_type", "BINARY")) in keys
    assert (("upc", "BINARY"), ("media_type", "BINARY")) in keys


def _indexes(conn, tables):
    return {t: dict(conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL", (t,)))
        for t in tables}


def _sequences(conn, tables):
    return dict(conn.execute(
        f"SELECT name, seq FROM sqlite_sequence WHERE name IN ({', '.join('?' for _ in tables)})", tuple(tables)))


def test_the_upgrade_keeps_every_row_index_and_referrer(legacy, monkeypatch):
    conn, referrers = legacy
    # Short of migration 119, which moves reading_log (a cascade child of
    # items, so a witness here) into user_reads and drops it.
    monkeypatch.setattr(database, "MIGRATIONS",
                        tuple(m for m in database.MIGRATIONS if m[0] != 119))
    # item_authors is a derived index the boot rebuilds from items.authors
    # (author_index.rebuild_all), not data the migration carries.
    tables = list(dict.fromkeys([*KEY_SPECS, *(t for t in referrers if t != "item_authors")]))
    assert {"item_tags", "checkouts", "upcoming_releases", "periodical_issues", "item_copies"} <= set(tables)
    before = _dump(conn, tables)
    assert ("2006-06-07",) in {(r[before["__columns__"]["borrowers"].index("created_at")],)
                               for r in before["borrowers"]}
    assert sum(1 for r in before["locations"] if r[before["__columns__"]["locations"].index("parent_id")]) >= 1
    indexes = _indexes(conn, KEY_SPECS)
    seqs = _sequences(conn, KEY_SPECS)
    # a deleted highest-id row leaves the sequence ahead of MAX(id)
    ahead = [t for t in seqs if seqs[t] > conn.execute(f'SELECT COALESCE(MAX(id), 0) FROM "{t}"').fetchone()[0]]
    assert {"items", "locations", "tags", "borrowers"} <= set(ahead), (seqs, ahead)
    fk_before = sorted(tuple(r) for r in conn.execute("PRAGMA foreign_key_check"))
    conn.close()
    init_db()
    after = sqlite3.connect(config.DATABASE_PATH)
    assert _dump(after, tables, before["__columns__"]) == before
    now = _indexes(after, KEY_SPECS)
    for t in KEY_SPECS:
        assert set(now[t]) == set(indexes[t]), t
        assert {k: v for k, v in now[t].items() if k != "idx_items_upc_type"} == \
            {k: v for k, v in indexes[t].items() if k != "idx_items_upc_type"}, t
    assert _sequences(after, KEY_SPECS) == seqs
    assert sorted(tuple(r) for r in after.execute("PRAGMA foreign_key_check")) == fk_before
    after.close()
    # With foreign keys on (get_db), the rebuilt self-reference still restricts.
    with get_db() as db:
        parent = db.execute("SELECT id FROM locations WHERE name = 'Room'").fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM locations WHERE id = ?", (parent,))
        db.rollback()
        assert sorted(tuple(r) for r in db.execute("PRAGMA foreign_key_check")) == fk_before


def test_two_households_hold_the_same_isbn_and_upc(legacy):
    conn, _ = legacy
    conn.close()
    init_db()
    db = sqlite3.connect(config.DATABASE_PATH)
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.execute("INSERT INTO items (title, isbn, media_type, household_id) VALUES ('Theirs', '9789000900015', 'book', 2)")
    db.execute("INSERT INTO items (title, upc, media_type, household_id) VALUES ('Theirs', '0000009000012', 'dvd', 2)")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO items (title, isbn, media_type, household_id) VALUES ('Dup', '9789000900015', 'book', 1)")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO items (title, upc, media_type, household_id) VALUES ('Dup', '0000009000012', 'dvd', 1)")
    db.execute("INSERT INTO items (title, household_id) VALUES ('No isbn', 1)")
    db.execute("INSERT INTO items (title, household_id) VALUES ('No isbn either', 1)")


def test_a_second_boot_writes_nothing(legacy):
    conn, _ = legacy
    conn.close()
    init_db()
    db = sqlite3.connect(config.DATABASE_PATH)
    master = db.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_stat%' ORDER BY name").fetchall()
    versions = db.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0]
    db.close()
    init_db()
    db = sqlite3.connect(config.DATABASE_PATH)
    assert db.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_stat%' ORDER BY name").fetchall() == master
    assert db.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == versions


def test_a_second_boot_of_a_fresh_database_writes_nothing(tmp_path, monkeypatch):
    path = tmp_path / "fresh-second.db"
    monkeypatch.setattr(config, "DATABASE_PATH", path)
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    init_db()
    db = sqlite3.connect(path)
    master = db.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_stat%' ORDER BY name").fetchall()
    versions = db.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0]
    db.close()
    init_db()
    db = sqlite3.connect(path)
    assert db.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_stat%' ORDER BY name").fetchall() == master
    assert db.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == versions


def test_a_fresh_install_ends_with_the_same_item_keys(legacy, tmp_path, monkeypatch):
    conn, _ = legacy
    conn.close()
    init_db()
    upgraded = _unique_keys(sqlite3.connect(config.DATABASE_PATH), "items")
    fresh_path = tmp_path / "fresh.db"
    monkeypatch.setattr(config, "DATABASE_PATH", fresh_path)
    monkeypatch.setattr(database, "DATABASE_PATH", fresh_path)
    init_db()
    fresh = _unique_keys(sqlite3.connect(fresh_path), "items")
    assert fresh == upgraded


def test_a_failure_after_the_drop_leaves_everything_as_it_was(legacy, monkeypatch):
    conn, referrers = legacy
    tables = ["items", *referrers]
    before = _dump(conn, tables)
    versions = conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0]
    conn.close()
    real = database._rebuild_key

    def failing(db, spec):
        real(db, spec)
        raise RuntimeError("injected after the rename")

    monkeypatch.setattr(database, "_rebuild_key", failing)
    with pytest.raises(RuntimeError, match="injected"):
        init_db()
    after = sqlite3.connect(config.DATABASE_PATH)
    assert _dump(after, tables, before["__columns__"]) == before
    assert after.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == versions
    keys = {cols for cols, _p in _unique_keys(after, "items")}
    assert (("isbn", "BINARY"), ("media_type", "BINARY")) in keys


def test_the_scoped_read_works_after_the_upgrade(legacy):
    conn, _ = legacy
    conn.close()
    init_db()
    with household.household_scope(1), get_db() as db:
        assert db.execute("SELECT title FROM items_live WHERE isbn = '9789000900015'").fetchone()[0] == "Kept"


# --- T4: the name keys -------------------------------------------------------

NAME_KEYS = [
    ("locations", "name", "INSERT INTO locations (name, household_id) VALUES (?, ?)"),
    ("tags", "name", "INSERT INTO tags (name, household_id) VALUES (?, ?)"),
    ("borrowers", "name", "INSERT INTO borrowers (name, household_id) VALUES (?, ?)"),
    ("series_meta", "name", "INSERT INTO series_meta (name, household_id) VALUES (?, ?)"),
    ("release_watches", "series_name", "INSERT INTO release_watches (series_name, household_id) VALUES (?, ?)"),
]


@pytest.mark.parametrize("table, column, insert", NAME_KEYS)
def test_two_households_hold_the_same_name(legacy, table, column, insert):
    conn, _ = legacy
    conn.execute(insert, ("Shared Name", 1))
    conn.commit()
    conn.close()
    init_db()
    db = sqlite3.connect(config.DATABASE_PATH)
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.execute(insert, ("Shared Name", 2))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(insert, ("Shared Name", 1))


@pytest.mark.parametrize("table, column, insert", [k for k in NAME_KEYS if k[0] != "locations" and k[0] != "borrowers"])
def test_the_name_keeps_its_case_folding(legacy, table, column, insert):
    """triage gemini-R5: the column keeps COLLATE NOCASE, so a lookup in
    another case still finds the row, and the same name in another case is
    still a duplicate within one household."""
    conn, _ = legacy
    conn.execute(insert, ("Mixed Case", 1))
    conn.commit()
    conn.close()
    init_db()
    db = sqlite3.connect(config.DATABASE_PATH)
    assert db.execute(f"SELECT COUNT(*) FROM {table} WHERE {column} = 'MIXED case'").fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(insert, ("mixed CASE", 1))


def test_a_fresh_install_ends_with_the_same_name_keys(legacy, tmp_path, monkeypatch):
    conn, _ = legacy
    conn.close()
    init_db()
    up = sqlite3.connect(config.DATABASE_PATH)
    upgraded = {t: _unique_keys(up, t) for t, _c, _i in NAME_KEYS}
    fresh_path = tmp_path / "fresh-names.db"
    monkeypatch.setattr(config, "DATABASE_PATH", fresh_path)
    monkeypatch.setattr(database, "DATABASE_PATH", fresh_path)
    init_db()
    fresh = sqlite3.connect(fresh_path)
    assert {t: _unique_keys(fresh, t) for t, _c, _i in NAME_KEYS} == upgraded


# --- T5: periodical publications are each household's own --------------------

def test_publications_take_their_issues_household(legacy):
    conn, _ = legacy
    cols = {r[1] for r in conn.execute("PRAGMA table_info(periodical_publications)")}
    assert "household_id" not in cols  # G98: the fixture predates entry 86
    keys = {cols for cols, _p in _unique_keys(conn, "periodical_publications")}
    assert (("issn", "NOCASE"),) in keys
    conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    pubs = {}
    for name, issn in (("Ones", "1111-1111"), ("Lonely", "2222-2222"), ("Moved", "3333-3333")):
        pubs[name] = conn.execute(
            "INSERT INTO periodical_publications (title, issn) VALUES (?, ?) RETURNING id",
            (name, issn)).fetchone()[0]
    for name, hid in (("Ones", 1), ("Moved", 2)):
        item = conn.execute("INSERT INTO items (title, media_type, household_id) VALUES (?, 'magazine', ?) RETURNING id",
                            (f"{name} #1", hid)).fetchone()[0]
        conn.execute("INSERT INTO periodical_issues (item_id, publication_id) VALUES (?, ?)", (item, pubs[name]))
    conn.commit()
    issues_before = conn.execute("SELECT * FROM periodical_issues ORDER BY item_id").fetchall()
    conn.close()
    init_db()
    db = sqlite3.connect(config.DATABASE_PATH)
    got = dict(db.execute("SELECT title, household_id FROM periodical_publications WHERE title IN ('Ones','Lonely','Moved')"))
    assert got == {"Ones": 1, "Lonely": 1, "Moved": 2}
    assert db.execute("SELECT * FROM periodical_issues ORDER BY item_id").fetchall() == issues_before


def test_a_household_gets_its_own_publication_for_a_shared_issn(legacy):
    from app.services import periodical_records

    conn, _ = legacy
    conn.close()
    init_db()
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    with household.household_scope(1), get_db() as db:
        one = periodical_records.upsert_publication(db, title="Mag", issn="12345679", publisher="Pub One")
    with household.household_scope(2), get_db() as db:
        two = periodical_records.upsert_publication(db, title="Mag (H2)", issn="1234-5679", publisher="Pub Two")
        again = periodical_records.upsert_publication(db, title="Mag (H2b)", issn="1234-5679")
        item = db.execute("INSERT INTO items (title, media_type, household_id) VALUES ('Issue', 'magazine', 2) RETURNING id").fetchone()[0]
        with pytest.raises(ValueError):
            periodical_records.link_issue(db, item_id=item, publication_id=one)
        assert db.execute("SELECT COUNT(*) FROM periodical_issues WHERE item_id = ?", (item,)).fetchone()[0] == 0
    assert two != one and again == two
    raw = sqlite3.connect(config.DATABASE_PATH)
    assert raw.execute("SELECT title, publisher, household_id FROM periodical_publications WHERE id = ?", (one,)).fetchone() == ("Mag", "Pub One", 1)
    assert raw.execute("SELECT title, household_id FROM periodical_publications WHERE id = ?", (two,)).fetchone() == ("Mag (H2b)", 2)


def test_an_issueless_publication_lists_for_its_own_household_only(legacy):
    conn, _ = legacy
    conn.close()
    init_db()
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        db.execute("INSERT INTO periodical_publications (title, household_id) VALUES ('Alone', 1)")
    with household.household_scope(1), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM periodical_publications_live WHERE title = 'Alone'").fetchone()[0] == 1
    with household.household_scope(2), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM periodical_publications_live WHERE title = 'Alone'").fetchone()[0] == 0


def test_a_fresh_install_ends_with_the_same_publication_table(legacy, tmp_path, monkeypatch):
    conn, _ = legacy
    conn.close()
    init_db()
    up = sqlite3.connect(config.DATABASE_PATH)
    shape = lambda c: (sorted(r[1] for r in c.execute("PRAGMA table_info(periodical_publications)")),
                       _unique_keys(c, "periodical_publications"))
    upgraded = shape(up)
    fresh_path = tmp_path / "fresh-pubs.db"
    monkeypatch.setattr(config, "DATABASE_PATH", fresh_path)
    monkeypatch.setattr(database, "DATABASE_PATH", fresh_path)
    init_db()
    assert shape(sqlite3.connect(fresh_path)) == upgraded


# --- T6: the visibility column ------------------------------------------------

def _visibility(conn):
    return next((r for r in conn.execute("PRAGMA table_info(items)") if r[1] == "visibility"), None)


def test_visibility_exists_on_upgrade_and_fresh(legacy, tmp_path, monkeypatch):
    conn, _ = legacy
    assert _visibility(conn) is None
    conn.close()
    init_db()
    up = sqlite3.connect(config.DATABASE_PATH)
    col = _visibility(up)
    assert col[3] == 1 and col[4] == "'household'"
    assert {r[0] for r in up.execute("SELECT visibility FROM items")} == {"household"}
    with pytest.raises(sqlite3.IntegrityError):
        up.execute("UPDATE items SET visibility = 'secret'")
    for v in ("public", "household", "private"):
        up.execute("UPDATE items SET visibility = ? WHERE title = 'Kept'", (v,))
    fresh_path = tmp_path / "fresh-vis.db"
    monkeypatch.setattr(config, "DATABASE_PATH", fresh_path)
    monkeypatch.setattr(database, "DATABASE_PATH", fresh_path)
    init_db()
    assert _visibility(sqlite3.connect(fresh_path))[2:5] == col[2:5]


def test_the_isbn_rebuild_still_matches_once_with_visibility_present():
    import re

    from app.database import KEY_SPECS

    with get_db() as db:
        sql = db.execute("SELECT sql FROM sqlite_master WHERE name = 'items'").fetchone()[0]
    assert "visibility" in sql
    old = re.sub(r"UNIQUE\s*\(\s*household_id\s*,\s*isbn\s*,\s*media_type\s*\)", "UNIQUE(isbn, media_type)", sql)
    spec = KEY_SPECS["items"]
    assert len(re.findall(spec.pattern, old, flags=re.I)) == 1


def test_insert_refuses_visibility_and_update_accepts_only_household_or_private():
    """Row 14d: the update funnel writes `visibility`; insert never does."""
    from app.services import item_write

    with get_db() as db:
        for value in ("public", "household", "private"):
            with pytest.raises(ValueError, match="database assigns it"):
                item_write.insert_item(db, {"title": "V", "visibility": value})
        item = item_write.insert_item(db, {"title": "W"})
        for value in ("private", "household"):
            item_write.update_item_fields(db, item, {"visibility": value})
            assert db.execute(
                "SELECT visibility FROM items WHERE id = ?", (item,)
            ).fetchone()[0] == value
        for value in ("public", "", None, "secret"):
            with pytest.raises(item_write.InvalidVisibility):
                item_write.update_item_fields(db, item, {"visibility": value})
