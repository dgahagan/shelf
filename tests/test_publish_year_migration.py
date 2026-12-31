"""Migration 145: a publication date stored as text becomes its year.

It cannot be undone on a real library, so the upgrade runs on a database built
as version 144 left it (G98), through the function that both a boot and a
restored backup use.
"""
import json
import sqlite3

import httpx
import pytest
import respx

from app import household
from app.database import MIGRATIONS, SCHEMA, get_db, prepare_database
from app.services.audiobookshelf import sync
from app.services.item_write import trash_item
from app.services.location_order import auto_order_copies
from tests.conftest import _insert_item, _insert_location, bootstrap_sql_before, replay_entry
from tests.test_publish_year import LEADING_YEAR_SAMPLES

ABS = "http://abs.example:13378"
OLD_STAMP = "2000-01-01 00:00:00"
(ENTRY,) = [e for e in MIGRATIONS if e[0] == 145]

# title -> (stored before, household, trashed, stored after)
ROWS = {
    "Live": ("2016-12-13", 1, False, 2016),
    "Trashed": ("1999-01-02T00:00:00.000Z", 1, True, 1999),
    "Other library": ("2001-05", 2, False, 2001),
    "No year": ("c. 2023", 1, False, "c. 2023"),
    "Year zero": ("0000-01-01", 1, False, "0000-01-01"),
    "Plain": (1984, 1, False, 1984),
    "Empty": (None, 1, False, None),
}


@pytest.fixture
def v144(tmp_path):
    """The path of a version 144 database holding ROWS."""
    path = tmp_path / "v144.db"
    conn = sqlite3.connect(str(path))
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > 144:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)",
                     (version, description))
    conn.executescript(bootstrap_sql_before(144))
    conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    for title, (stored, hid, trashed, _) in ROWS.items():
        conn.execute(
            "INSERT INTO items (title, media_type, publish_year, household_id, deleted_at, updated_at) "
            "VALUES (?, 'audiobook', ?, ?, ?, ?)",
            (title, stored, hid, OLD_STAMP if trashed else None, OLD_STAMP))
    conn.commit()
    conn.close()
    return path


def _all_items(path):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return {r["title"]: dict(r) for r in conn.execute("SELECT * FROM items")}
    finally:
        conn.close()


def test_the_upgrade_turns_every_stored_date_into_its_year(v144):
    before = _all_items(v144)
    assert {t: r["publish_year"] for t, r in before.items()} == {t: v[0] for t, v in ROWS.items()}

    prepare_database(v144)

    after = _all_items(v144)
    # Compared with the type: 2016 == 2016.0, and "2016" would be text again.
    assert {t: (type(r["publish_year"]), r["publish_year"]) for t, r in after.items()} == {
        t: (type(v[3]), v[3]) for t, v in ROWS.items()}
    # Nothing else moved, updated_at included.
    for rows in (before, after):
        for row in rows.values():
            del row["publish_year"]
    for row in after.values():
        assert row.pop("piece_count") is None  # migration 153, after this one
    assert after == before


def test_a_second_start_changes_nothing(v144):
    prepare_database(v144)
    once = _all_items(v144)
    assert prepare_database(v144) == []
    replay = sqlite3.connect(str(v144))
    replay_entry(replay, ENTRY[2])
    replay.commit()
    replay.close()
    assert _all_items(v144) == once


@pytest.mark.parametrize("text,expected", LEADING_YEAR_SAMPLES)
def test_the_sql_and_the_python_rule_agree(text, expected):
    # No column type, so "2016" stays text here as a date does in the real
    # table, and the SQL has to decide every sample itself.
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE items (publish_year)")
    conn.execute("INSERT INTO items VALUES (?)", (text,))
    replay_entry(conn, ENTRY[2])
    got = conn.execute("SELECT publish_year FROM items").fetchone()[0]
    conn.close()
    assert got == (text if expected is None else expected)
    assert type(got) is (str if expected is None else int)


def _as_version_144():
    """The test database back at 144: 145 changes rows only, so its version row
    is all there is to take away."""
    with get_db() as db:
        db.execute("DELETE FROM schema_version WHERE version = 145")


@pytest.mark.asyncio
async def test_the_next_sync_finds_nothing_to_update():
    dates = {"li_live": "2016-12-13", "li_trash": "1999-01-02", "li_other": "2001-05-06"}
    libraries = {"lib_a": ["li_live", "li_trash"], "lib_b": ["li_other"]}
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        db.execute("INSERT INTO settings (key, value) VALUES ('abs_library_households', ?)",
                   (json.dumps({"lib_a": 1, "lib_b": 2}),))
        for abs_id, lib, hid in (("li_live", "lib_a", 1), ("li_trash", "lib_a", 1), ("li_other", "lib_b", 2)):
            _insert_item(db, title=abs_id, isbn=None, media_type="audiobook", abs_id=abs_id,
                         abs_library_id=lib, household_id=hid, publish_year=dates[abs_id],
                         updated_at=OLD_STAMP)
        trash_item(db, db.execute("SELECT id FROM items WHERE abs_id = 'li_trash'").fetchone()[0])
    _as_version_144()
    prepare_database()

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ABS}/api/libraries").mock(return_value=httpx.Response(200, json={
            "libraries": [{"id": lib, "name": lib, "mediaType": "book"} for lib in libraries]}))
        for lib, ids in libraries.items():
            router.get(f"{ABS}/api/libraries/{lib}/items").mock(return_value=httpx.Response(200, json={
                "results": [{"id": i, "media": {"metadata": {"title": i, "publishedYear": dates[i]},
                                                "numAudioFiles": 1}} for i in ids]}))
        router.get(url__regex=rf"{ABS}/api/items/.+/cover").mock(return_value=httpx.Response(404))
        stats = await sync(ABS, "token")

    assert (stats["unchanged"], stats["in_trash"]) == (2, 1), stats
    assert (stats["added"], stats["updated"], stats["errors"]) == (0, 0, 0), stats
    with household.household_scope(None), get_db() as db:
        assert dict(tuple(r) for r in db.execute(
            "SELECT abs_id, publish_year FROM items WHERE abs_id IS NOT NULL")) == {
                "li_live": 2016, "li_trash": 1999, "li_other": 2001}


def test_a_formerly_dated_item_sorts_between_its_neighbours(admin_client, db):
    shelf = _insert_location(db, name="Shelf")
    for title, year in (("Newer", 2020), ("Dated", "2016-12-13"), ("Older", 1984)):
        item = _insert_item(db, title=title, isbn=None, media_type="audiobook", publish_year=year)
        db.execute("INSERT INTO item_copies (item_id, copy_number, location_id, is_primary) "
                   "VALUES (?, 1, ?, 1)", (item, shelf))
    db.execute("COMMIT")

    def orders():
        found = []
        for sort in ("year_desc", "year_asc"):
            page = admin_client.get("/api/search", params={"sort": sort}).text
            found.append(sorted(("Newer", "Dated", "Older"), key=lambda t: page.index(t)))
        with get_db() as conn:
            titles = {r["id"]: r["title"] for r in conn.execute(
                "SELECT c.id, i.title FROM copies_live c JOIN items_live i ON i.id = c.item_id")}
            found.append([titles[c] for c in auto_order_copies(conn, shelf, "release")])
            conn.rollback()
        return found

    down, up = ["Newer", "Dated", "Older"], ["Older", "Dated", "Newer"]
    assert orders() != [down, up, up]  # the fault: a date sorts after every year
    with get_db() as conn:
        replay_entry(conn, ENTRY[2])
    assert orders() == [down, up, up]
