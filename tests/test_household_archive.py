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


def test_a_top_level_name_another_household_owns_refuses_the_import(two, tmp_path):
    path = _hand_archive(tmp_path, _library(
        locations=[{"name": "ShelfOne", "sort_order": 0}],
        items=[{"id": 1, "title": "Newcomer", "isbn": "9789000500053", "media_type": "book"}],
    ))
    before = (_dump(1), _dump(2))
    with pytest.raises(archive_svc.ArchiveError):
        _import(2, path)
    assert (_dump(1), _dump(2)) == before


def test_an_item_reaching_a_foreign_name_fails_alone(two, tmp_path):
    path = _hand_archive(tmp_path, _library(items=[
        {"id": 1, "title": "Clashes", "isbn": "9789000500060", "media_type": "book",
         "tags": ["TagOne"]},
        {"id": 2, "title": "Clashes too", "isbn": "9789000500077", "media_type": "book",
         "location": "ShelfOne"},
        {"id": 3, "title": "Lands", "isbn": "9789000500084", "media_type": "book",
         "tags": ["Fresh"]},
    ]))
    before_one = _dump(1)
    result = _import(2, path)
    assert result["imported"] == 1, result
    assert any("Clashes" in e or "TagOne" in e for e in result["errors"])
    assert _dump(1) == before_one
    with household.household_scope(None), get_db() as conn:
        titles = {r[0] for r in conn.execute("SELECT title FROM items WHERE household_id = 2")}
    assert "Lands" in titles and "Clashes" not in titles and "Clashes too" not in titles


def test_a_deselected_section_does_not_block_the_selected_ones(two, tmp_path):
    """DR5: a foreign name in a section this apply will not write is no
    reason to refuse the valuation rows it will."""
    path = _hand_archive(tmp_path, _library(
        locations=[{"name": "ShelfOne", "sort_order": 0}],
        checkouts=[{"item_id": 1, "borrower": "BorOne"}],
        valuation_history=[{"total_value": 5.0, "priced_count": 1, "created_at": "2026-01-01 00:00:00"}],
    ))
    reader = archive_svc.read_archive(path)
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM valuation_history WHERE household_id = 2")
    with household.household_scope(2), get_db() as conn:
        plan = archive_svc.plan_archive(conn, reader)
        archive_svc.apply_plan(conn, reader, plan, selection={
            "include_creates": False, "include_updates": False, "checkouts": False,
            "reading_log": False, "valuation_history": True})
    with household.household_scope(None), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM valuation_history WHERE household_id = 2").fetchone()[0] == 1
