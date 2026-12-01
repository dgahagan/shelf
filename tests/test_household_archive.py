"""The portable archive inside one household (Households 1a, T7).

Export reads only the active household (Trash included); import stamps the
active household on everything it creates, and a name another household owns
is refused before the first write (triage codex-R7).
"""

import json
import shutil
import zipfile

import pytest

from app import household
from app.database import get_db
from app.services import archive as archive_svc


def _seed(conn, hid, tag, loc, bor, series, isbn, *, trashed_isbn=None):
    """One household's worth of every exported kind, all names distinct."""
    loc_id = conn.execute(
        "INSERT INTO locations (name, household_id) VALUES (?, ?) RETURNING id", (loc, hid)
    ).fetchone()[0]
    item = conn.execute(
        "INSERT INTO items (title, isbn, series_name, location_id, household_id) "
        "VALUES (?, ?, ?, ?, ?) RETURNING id",
        (f"Book of {hid}", isbn, series, loc_id, hid),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO item_copies (item_id, copy_number, is_primary, location_id) VALUES (?, 1, 1, ?)",
        (item, loc_id),
    )
    tag_id = conn.execute(
        "INSERT INTO tags (name, household_id) VALUES (?, ?) RETURNING id", (tag, hid)
    ).fetchone()[0]
    conn.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item, tag_id))
    bor_id = conn.execute(
        "INSERT INTO borrowers (name, household_id) VALUES (?, ?) RETURNING id", (bor, hid)
    ).fetchone()[0]
    conn.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (item, bor_id))
    conn.execute("INSERT INTO reading_log (item_id, status, notes) VALUES (?, 'reading', ?)",
                 (item, f"note-{hid}"))
    conn.execute("INSERT INTO series_meta (name, household_id) VALUES (?, ?)", (series, hid))
    conn.execute(
        "INSERT INTO valuation_history (total_value, priced_count, household_id) VALUES (?, 1, ?)",
        (1000 + hid, hid),
    )
    if trashed_isbn:
        gone = conn.execute(
            "INSERT INTO items (title, isbn, household_id, deleted_at) "
            "VALUES (?, ?, ?, datetime('now')) RETURNING id",
            (f"Trashed of {hid}", trashed_isbn, hid),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO item_copies (item_id, copy_number, is_primary) VALUES (?, 1, 0)", (gone,)
        )
    return item


@pytest.fixture
def two():
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _seed(conn, 1, "TagOne", "ShelfOne", "BorOne", "SeriesOne", "9789000500015",
              trashed_isbn="9789000500022")
        _seed(conn, 2, "TagTwo", "ShelfTwo", "BorTwo", "SeriesTwo", "9789000500039")


def _export(hid, dest):
    with household.household_scope(hid), get_db() as conn:
        path = archive_svc.build_archive(conn)
    shutil.copy(path, dest)
    with zipfile.ZipFile(dest) as zf:
        return json.loads(zf.read("library.json"))


def _dump(hid):
    """Every row of household `hid` across the archive's tables, physically."""
    out = {}
    with household.household_scope(None), get_db() as conn:
        for table in ("items", "locations", "tags", "borrowers", "series_meta", "valuation_history"):
            out[table] = [tuple(r) for r in conn.execute(
                f"SELECT * FROM {table} WHERE household_id = ? ORDER BY rowid", (hid,))]
        out["children"] = [tuple(r) for r in conn.execute(
            "SELECT 'c', c.* FROM item_copies c JOIN items i ON i.id = c.item_id WHERE i.household_id = ? "
            "ORDER BY c.id", (hid,))]
    return out


def test_an_export_carries_only_its_household(two, tmp_path):
    lib = json.dumps(_export(2, tmp_path / "a.zip"))
    for marker in ("Book of 1", "TagOne", "ShelfOne", "BorOne", "SeriesOne", "note-1",
                   "1001", "Trashed of 1"):
        assert marker not in lib, marker
    for marker in ("Book of 2", "TagTwo", "ShelfTwo", "BorTwo", "SeriesTwo", "note-2", "1002"):
        assert marker in lib, marker


def test_an_export_still_carries_its_households_trash(two, tmp_path):
    lib = _export(1, tmp_path / "a.zip")
    trashed = [i for i in lib["items"] if i["title"] == "Trashed of 1"]
    assert len(trashed) == 1 and trashed[0]["deleted_at"]
    assert len(trashed[0]["copies"]) == 1


def _import(hid, path):
    reader = archive_svc.read_archive(path)
    with household.household_scope(hid), get_db() as conn:
        return archive_svc.merge_archive(conn, reader)


def test_an_archive_imports_into_the_importing_household(two, tmp_path):
    # An archive from a third household, which is then emptied, so its names
    # and identifiers are free when household 2 imports it.
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (3, 'Source')")
        _seed(conn, 3, "TagThree", "ShelfThree", "BorThree", "SeriesThree", "9789000500046")
    _export(3, tmp_path / "three.zip")
    with household.household_scope(None), get_db() as conn:
        for table in ("checkouts", "reading_log", "item_tags", "item_copies"):
            conn.execute(f"DELETE FROM {table}")
        for table in ("items", "locations", "tags", "borrowers", "series_meta", "valuation_history"):
            conn.execute(f"DELETE FROM {table} WHERE household_id = 3")
    before_one = _dump(1)

    result = _import(2, tmp_path / "three.zip")
    assert result["imported"] == 1, result

    assert _dump(1) == before_one
    with household.household_scope(None), get_db() as conn:
        for table in ("items", "locations", "tags", "borrowers", "series_meta"):
            rows = conn.execute(
                f"SELECT household_id FROM {table} WHERE name = ? OR name = ? OR name = ? "
                "OR name = ? OR name = ?" if table != "items" else
                "SELECT household_id FROM items WHERE title = 'Book of 3'",
                ("TagThree", "ShelfThree", "BorThree", "SeriesThree", "x") if table != "items" else (),
            ).fetchall()
            assert rows and {r[0] for r in rows} == {2}, table


def _hand_archive(tmp_path, library: dict):
    path = tmp_path / "hand.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps({
            "format": "shelf-archive", "version": archive_svc.FORMAT_VERSION,
            "app_version": None, "exported_at": "2026-11-30T00:00:00Z",
        }))
        zf.writestr("library.json", json.dumps(library))
    return path


def _library(**overrides):
    lib = {"items": [], "locations": [], "tags": [], "borrowers": [], "series": [],
           "reading_log": [], "checkouts": [], "valuation_history": []}
    lib.update(overrides)
    return lib


def _ids(hid, table, name):
    with household.household_scope(None), get_db() as conn:
        return [r[0] for r in conn.execute(
            f"SELECT id FROM {table} WHERE household_id = ? AND name = ? COLLATE NOCASE", (hid, name))]


def test_top_level_names_another_household_owns_import_as_its_own(two, tmp_path):
    """Households 1b: the name keys are per household, so an archive naming
    household 1's location, tag, borrower and series imports under scope 2."""
    path = _hand_archive(tmp_path, _library(
        locations=[{"name": "ShelfOne", "sort_order": 0}],
        tags=[{"name": "TagOne"}],
        borrowers=[{"name": "BorOne"}],
        series=[{"name": "SeriesOne"}],
        items=[{"id": 1, "title": "Newcomer", "isbn": "9789000501007", "media_type": "book"}],
    ))
    before_one = _dump(1)
    result = _import(2, path)
    assert result["errors"] == [] and result["imported"] == 1, result
    assert _dump(1) == before_one
    for table, name in (("locations", "ShelfOne"), ("tags", "TagOne"), ("borrowers", "BorOne")):
        assert len(_ids(1, table, name)) == 1 and len(_ids(2, table, name)) == 1, table
    with household.household_scope(None), get_db() as conn:
        got = conn.execute("SELECT household_id FROM series_meta WHERE name = 'SeriesOne' "
                           "ORDER BY household_id").fetchall()
    assert [r[0] for r in got] == [1, 2]


def test_an_item_reaching_household_1s_tag_and_copy_location_lands_in_household_2(two, tmp_path):
    path = _hand_archive(tmp_path, _library(items=[
        {"id": 1, "title": "Reaches", "isbn": "9789000501014", "media_type": "book",
         "tags": ["TagOne"], "location": "ShelfOne",
         "copies": [{"copy_number": 1, "is_primary": True, "location": "ShelfOne"}]},
    ]))
    before_one = _dump(1)
    result = _import(2, path)
    assert result["errors"] == [] and result["imported"] == 1, result
    assert _dump(1) == before_one
    own_shelf = _ids(2, "locations", "ShelfOne")
    own_tag = _ids(2, "tags", "TagOne")
    assert len(own_shelf) == 1 and len(own_tag) == 1
    with household.household_scope(None), get_db() as conn:
        item = conn.execute("SELECT id, location_id FROM items WHERE title = 'Reaches' AND household_id = 2").fetchone()
        assert item[1] == own_shelf[0]
        assert {r[0] for r in conn.execute("SELECT location_id FROM item_copies WHERE item_id = ?", (item[0],))} == {own_shelf[0]}
        assert [r[0] for r in conn.execute("SELECT tag_id FROM item_tags WHERE item_id = ?", (item[0],))] == own_tag


def test_a_loan_to_household_1s_borrower_name_uses_household_2s_own(two, tmp_path):
    path = _hand_archive(tmp_path, _library(
        items=[{"id": 1, "title": "Lent", "isbn": "9789000501021", "media_type": "book"}],
        checkouts=[{"item_id": 1, "borrower": "BorOne", "checked_out_at": "2026-01-01 00:00:00"}],
    ))
    before_one = _dump(1)
    result = _import(2, path)
    assert result["errors"] == [], result
    assert _dump(1) == before_one
    own = _ids(2, "borrowers", "BorOne")
    assert len(own) == 1
    with household.household_scope(None), get_db() as conn:
        got = conn.execute(
            "SELECT c.borrower_id FROM checkouts c JOIN items i ON i.id = c.item_id "
            "WHERE i.title = 'Lent' AND i.household_id = 2").fetchall()
    assert [r[0] for r in got] == own


def test_a_deselected_section_still_writes_nothing(two, tmp_path):
    """DR5, rewritten for 1b: with item work and loans switched off, the
    location and borrower names are never created, and only the selected
    valuation rows land."""
    path = _hand_archive(tmp_path, _library(
        locations=[{"name": "ShelfOne", "sort_order": 0}],
        checkouts=[{"item_id": 1, "borrower": "BorOne"}],
        valuation_history=[{"total_value": 5.0, "priced_count": 1, "created_at": "2026-01-01 00:00:00"}],
    ))
    reader = archive_svc.read_archive(path)
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM valuation_history WHERE household_id = 2")
    before = _dump(1), _dump(2)
    with household.household_scope(2), get_db() as conn:
        plan = archive_svc.plan_archive(conn, reader)
        archive_svc.apply_plan(conn, reader, plan, selection={
            "include_creates": False, "include_updates": False, "checkouts": False,
            "reading_log": False, "valuation_history": True})
    after = _dump(1), _dump(2)
    assert after[0] == before[0]
    assert {k: v for k, v in after[1].items() if k != "valuation_history"} == \
        {k: v for k, v in before[1].items() if k != "valuation_history"}
    assert _ids(2, "locations", "ShelfOne") == [] and _ids(2, "borrowers", "BorOne") == []
    with household.household_scope(None), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM valuation_history WHERE household_id = 2").fetchone()[0] == 1


def test_a_copy_barcode_household_1_uses_is_still_a_clash_naming_no_holder(two, tmp_path):
    """copy_barcode's key is still global (deferred), so the clash stays."""
    with household.household_scope(None), get_db() as conn:
        conn.execute("UPDATE item_copies SET copy_barcode = 'BC-ONE' WHERE item_id = "
                     "(SELECT id FROM items WHERE title = 'Book of 1')")
    path = _hand_archive(tmp_path, _library(items=[
        {"id": 1, "title": "Barcoded", "isbn": "9789000501038", "media_type": "book",
         "copies": [{"copy_number": 1, "is_primary": True, "copy_barcode": "BC-ONE"}]},
    ]))
    result = _import(2, path)
    assert result["imported"] == 1, result
    clash = [e for e in result["errors"] if "BC-ONE" in e]
    assert clash and "another library on this server" in clash[0]
    assert "Book of 1" not in clash[0]
