"""The default location of a series: a book that joins the series gets it when
it has none (#342). The rule is `series_defaults.give_location`."""

import html
import json
import re
import sqlite3
from unittest.mock import patch
from urllib.parse import quote

import pytest
import respx

import app.database as database
from app import household
from app.database import MIGRATIONS, SCHEMA, _run_migrations, get_db
from app.routers.series import store_default_location
from app.services import (item_copies, item_write, locations, romm_records,
                          series_defaults, tags as tags_svc)
from app.services.archive import build_archive
from tests.conftest import (_create_user, _insert_foreign_location, _insert_item,
                            bootstrap_sql_before, replay_entry, signed_in)
from tests.test_archive import _wipe_library, _write_zip
from tests.test_catalogue_imports import _lt_file, _post_csv
from tests.test_features_gate import off
from tests.test_series_join import (ISBN, SAGA, _edit, _fetch_missing_series, _komga,
                                    _looked_up, _no_cover, _only_item, _sync_abs, _tags)
from tests.test_series_tags_archive import _import, _plan

OTHER = "Dune / Chronicles"


@pytest.fixture
def shelf(db):
    """The series with a default location, a tag, and a book in Trash that keeps
    both when the last live book leaves."""
    item_write.trash_item(db, _insert_item(db, title="Held", isbn=None, series_name=SAGA))
    shelf = locations.create_location(db, "Shelf 1")
    store_default_location(db, SAGA, shelf)
    series_defaults.add_tag(db, SAGA, "Fantasy")
    db.commit()
    return shelf


@pytest.fixture
def elsewhere(db, shelf):
    place = locations.create_location(db, "Box")
    db.commit()
    return place


def _where(item_id):
    """(the location of the item, the locations of its live copies)."""
    with get_db() as db:
        return (db.execute("SELECT location_id FROM items WHERE id = ?", (item_id,)).fetchone()[0],
                [r[0] for r in db.execute(
                    "SELECT location_id FROM item_copies WHERE item_id = ? AND deleted_at IS NULL "
                    "ORDER BY copy_number", (item_id,))])


def _default(name=SAGA):
    with get_db() as db:
        return series_defaults.default_location(db, name)


def _add(**fields):
    with get_db() as db:
        return item_write.insert_item(db, {"title": "Dune", "series_name": SAGA, **fields})


# --- who gets it ----------------------------------------------------------------

def test_a_new_book_gets_the_location_and_one_copy_there(shelf):
    assert _where(_add()) == (shelf, [shelf])
    assert _where(_add(series_name=" dune SAGA ")) == (shelf, [shelf])
    assert _where(_add(series_name="Dune")) == (None, [])


@pytest.mark.parametrize("chosen", [False, True])
def test_a_shelf_chosen_for_the_scan_wins(editor_client, shelf, elsewhere, chosen):
    with _looked_up(), _no_cover():
        editor_client.post("/api/scan", data={
            "isbn": ISBN, "media_type": "book", "mode": "add",
            "location_id": str(elsewhere) if chosen else ""})
    place = elsewhere if chosen else shelf
    assert _where(_only_item()) == (place, [place])


@pytest.mark.parametrize("fields", [
    {"owned": 0}, {"owned": 0, "wishlisted": True}, {"media_type": "ebook"},
    {"media_type": "digital_music"}, {"source": "audiobookshelf"}, {"source": "komga"},
    {"source": "kavita"}, {"source": "romm"}])
def test_a_wish_and_a_file_get_none_and_still_get_the_tags(shelf, fields):
    item = _add(**fields)
    assert _where(item) == (None, [])
    assert _tags(item) == ["Fantasy"]
    # Nor when a person puts it in the series.
    with get_db() as db:
        moved = item_write.insert_item(db, {"title": "Later", **fields})
        item_write.update_item_fields(db, moved, {"series_name": SAGA}, joins=series_defaults.BY_HAND)
    assert _where(moved) == (None, [])


# --- a wish that is bought --------------------------------------------------------

def test_a_wish_gets_the_location_when_it_is_bought(shelf):
    one, two, three = (_add(owned=0, wishlisted=True) for _ in range(3))
    outside = _add(owned=0, wishlisted=True, series_name="Dune")
    with get_db() as db:
        item_write.update_item_fields(db, one, {"owned": 1})
        item_write.update_items_fields(db, [two, three, outside], {"owned": 1})
        item_write.update_item_fields(db, outside, {"title": "Again"})
    assert [_where(i) for i in (one, two, three)] == [(shelf, [shelf])] * 3
    assert _where(outside) == (None, [])


@pytest.mark.parametrize("chosen", [False, True])
def test_scanning_a_wish_you_bought(editor_client, shelf, elsewhere, chosen):
    item = _add(owned=0, wishlisted=True, isbn=ISBN)
    page = editor_client.post("/api/scan", data={
        "isbn": ISBN, "media_type": "book", "mode": "add",
        "location_id": str(elsewhere) if chosen else ""}).text
    assert "Now owned" in page
    # The card names a location that nobody chose.
    assert ("Location: Shelf 1, the default location of its series" in page) is (not chosen)
    place = elsewhere if chosen else shelf
    assert _where(item) == (place, [place])


def test_the_location_saved_with_the_wish_wins(shelf, elsewhere):
    item = _add(owned=0, wishlisted=True, location_id=elsewhere)
    with get_db() as db:
        item_write.update_item_fields(db, item, {"owned": 1})
    assert _where(item) == (elsewhere, [elsewhere])


def test_buying_a_wish_and_clearing_its_shelf_means_no_shelf(shelf, elsewhere):
    item = _add(owned=0, wishlisted=True, location_id=elsewhere)
    with get_db() as db:
        item_write.update_item_fields(db, item, {"owned": 1, "location_id": None})
    assert _where(item) == (None, [])


@pytest.mark.parametrize("fields", [
    {"media_type": "ebook"}, {"media_type": "digital_music"}, {"source": "audiobookshelf"},
    {"source": "komga"}, {"source": "kavita"}, {"source": "romm"}])
def test_a_wished_file_gets_none_when_it_is_bought(shelf, fields):
    item = _add(owned=0, wishlisted=True, **fields)
    with get_db() as db:
        item_write.update_item_fields(db, item, {"owned": 1})
    assert _where(item) == (None, [])


@pytest.mark.parametrize("joins", [series_defaults.SYNC, series_defaults.NOT_A_JOIN])
def test_a_sync_and_an_archive_buy_nothing(shelf, joins):
    item = _add(owned=0, wishlisted=True)
    with get_db() as db:
        item_write.update_item_fields(db, item, {"owned": 1}, joins=joins)
    assert _where(item) == (None, [])


def test_a_wish_out_of_trash_that_is_bought_gets_it(shelf):
    item = _add(owned=0, wishlisted=True, isbn=ISBN)
    with get_db() as db:
        item_write.trash_item(db, item)
        assert item_write.insert_item(db, title="Dune", isbn=ISBN) == item
    assert _where(item) == (shelf, [shelf])


def test_a_copy_that_comes_back_is_as_it_was(db, shelf):
    item = _insert_item(db, title="Lent for good", isbn=None)
    copy = item_copies.add_copy(db, item, {})
    item_copies.depart_copy(db, copy, on="2026-01-01", reason="sold", note=None)
    item_write.update_item_fields(db, item, {"owned": 0, "series_name": SAGA})
    assert item_copies.return_copy(db, copy)["became_owned"]
    db.commit()
    assert _where(item) == (None, [None])


def test_a_book_bought_while_it_joins_gets_it(shelf):
    item = _add(owned=0, series_name=None)
    with get_db() as db:
        item_write.update_item_fields(db, item, {"owned": 1, "series_name": SAGA})
    assert _where(item) == (shelf, [shelf])


def test_the_edit_form_fills_an_empty_shelf_and_no_other(editor_client, db, shelf, elsewhere):
    bare = _insert_item(db, title="Bare", isbn=None)
    placed = _insert_item(db, title="Placed", isbn=None)
    item_write.update_item_fields(db, placed, {"location_id": elsewhere})
    db.commit()
    # The form posts its empty Location each time; that is no choice.
    _edit(editor_client, bare, SAGA, location_id="")
    _edit(editor_client, placed, SAGA, location_id=str(elsewhere))
    assert _where(bare) == (shelf, [shelf])
    assert _where(placed) == (elsewhere, [elsewhere])


def test_a_save_that_clears_the_shelf_means_it(editor_client, db, shelf, elsewhere):
    item = _insert_item(db, title="Placed", isbn=None)
    item_write.update_item_fields(db, item, {"location_id": elsewhere})
    db.commit()
    _edit(editor_client, item, SAGA, location_id="")
    assert _where(item) == (None, [None])
    # Taken off later, in the same series: no join.
    _edit(editor_client, item, SAGA, series_position="2")
    assert _where(item) == (None, [None])


def test_a_copy_with_a_location_counts_and_one_without_is_filled(db, shelf, elsewhere):
    second, bare = (_insert_item(db, title=t, isbn=None) for t in ("Second", "Bare"))
    item_copies.add_copy(db, second)
    item_copies.add_copy(db, second, {"location_id": elsewhere})
    item_copies.add_copy(db, bare)
    for item in (second, bare):
        item_write.update_item_fields(db, item, {"series_name": SAGA})
    db.commit()
    assert _where(second) == (None, [None, elsewhere])
    assert _where(bare) == (shelf, [shelf])


def test_an_item_with_a_location_and_no_copy_keeps_it(db, shelf, elsewhere):
    """A real state (G86): the location alone says the book has a place."""
    item = _insert_item(db, title="Old", isbn=None, location_id=elsewhere)
    item_write.update_item_fields(db, item, {"series_name": SAGA})
    db.commit()
    assert _where(item) == (elsewhere, [])


def test_bulk_set_series_moves_only_what_joins(admin_client, db, shelf, elsewhere):
    inside = _insert_item(db, title="In", isbn=None, series_name=SAGA)
    bare, placed, trashed = (_insert_item(db, title=t, isbn=None) for t in ("Bare", "Placed", "Trash"))
    item_write.update_item_fields(db, placed, {"location_id": elsewhere})
    item_write.trash_item(db, trashed)
    db.commit()
    assert admin_client.post("/api/items/bulk-update", json={
        "item_ids": [inside, bare, placed, trashed],
        "updates": {"series_name": SAGA}}).json()["ok"] is True
    assert [_where(i) for i in (inside, bare, placed, trashed)] == [
        (None, []), (shelf, [shelf]), (elsewhere, [elsewhere]), (None, [])]
    # A bulk write that names the location decides it.
    other = _add(series_name=None)
    admin_client.post("/api/items/bulk-update", json={
        "item_ids": [other], "updates": {"series_name": SAGA, "location_id": None}})
    assert _where(other) == (None, [])


def test_a_series_with_only_a_location_is_enough(db, shelf):
    with get_db() as conn:
        tag = tags_svc.tag_ids_for_names(conn, ["Fantasy"])[0]
        series_defaults.remove_tag(conn, SAGA, tag)
        item = item_write.insert_item(conn, title="Out")
        item_write.update_item_fields(conn, item, {"series_name": SAGA})
    assert _where(item) == (shelf, [shelf])


def test_with_series_turned_off_nobody_gets_it(db, shelf):
    off("series")
    assert _where(_add()) == (None, [])


def test_a_restore_is_no_join(editor_client, db, shelf):
    item = _insert_item(db, title="Dune", isbn=ISBN, series_name=SAGA)
    item_write.trash_item(db, item)
    db.commit()
    with _looked_up(), _no_cover():
        editor_client.post("/api/scan", data={"isbn": ISBN, "media_type": "book", "mode": "add"})
    assert _only_item() == item
    assert _where(item) == (None, [])


def test_another_librarys_default_reaches_no_book(db, shelf):
    theirs = _insert_foreign_location(db)
    db.commit()
    with household.household_scope(2), get_db() as conn:
        store_default_location(conn, SAGA, theirs)
    assert _where(_add()) == (shelf, [shelf])
    with household.household_scope(2), get_db() as conn:
        item = item_write.insert_item(conn, title="Theirs", series_name=SAGA)
    assert _where(item) == (theirs, [theirs])


# --- syncs and imports -------------------------------------------------------------

@respx.mock
def test_audiobookshelf_gives_the_tags_and_no_location(db, shelf):
    _sync_abs("Other #1")
    with get_db() as conn:
        item = conn.execute("SELECT id FROM items_live").fetchone()["id"]
        # As one that a person catalogued first and the sync adopted.
        conn.execute("UPDATE items SET source = 'manual' WHERE id = ?", (item,))
    _sync_abs(f"{SAGA} #1")
    assert _tags(_only_item()) == ["Fantasy"]
    assert _where(item) == (None, [])


@pytest.mark.parametrize("held", [None, "manual", "komga"])
def test_komga_gives_the_tags_and_no_location(db, shelf, held):
    if held == "manual":
        with get_db() as conn:
            item_write.insert_item(conn, title="Mine", isbn="9781974700523", media_type="manga")
    elif held == "komga":
        _komga(series_name="Other")
    item = _komga()
    assert _tags(item) == ["Fantasy"]
    assert _where(item) == (None, [])


def test_every_write_of_a_server_sync_says_so():
    """The source of the row hides a missing `joins=` on an insert, so ask the
    calls themselves."""
    seen = []
    with patch.object(series_defaults, "joined", lambda *a, **k: seen.append(a[3])):
        with get_db() as db:
            for _ in range(2):
                romm_records.persist_candidate(db, {
                    "romm_id": "1", "romm_platform_id": "1", "title": "Dune II",
                    "platform": "snes", "platform_name": "SNES"})
        for _ in range(2):
            _komga()
        with respx.mock:
            _sync_abs(f"{SAGA} #1")
            _sync_abs(f"{SAGA} #2")
    assert set(seen) == {series_defaults.SYNC} and len(seen) == 6


def test_fetch_missing_series_fills_an_empty_shelf(admin_client, db, shelf):
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
    item = _insert_item(db, title="Dune", isbn=ISBN)
    db.commit()
    _fetch_missing_series(admin_client)
    assert _where(item) == (shelf, [shelf])


def test_an_import_with_copy_details_makes_one_copy(admin_client, db, shelf):
    """LibraryThing's own columns describe the copy the series just placed."""
    answer = _post_csv(admin_client, _lt_file(
        {"title": "Dune", "series": f"{SAGA} (1)", "condition": "Worn"})).json()
    assert (answer["imported"], answer["errors"]) == (1, [])
    assert _where(_only_item()) == (shelf, [shelf])
    assert [r[0] for r in db.execute("SELECT condition FROM item_copies")] == ["Worn"]


# --- the series' own page --------------------------------------------------------------

def _url(name=SAGA):
    return f"/api/series/{quote(name, safe='')}/default-location"


def _selected(html):
    box = re.search(r'<select id="series-default-location".*?</select>', html, re.S)
    return box and re.findall(r'<option value="(\d*)" selected>', box.group(0))


def _said(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]["message"]


def test_setting_changing_and_clearing_move_no_book(editor_client, db, shelf, elsewhere):
    name = "Foo / Bar"
    item = _insert_item(db, title="In", isbn=None, series_name=name)
    db.commit()
    html = editor_client.get(f"/series/{quote(name, safe='')}").text
    assert _selected(html) == [] and f'hx-post="{_url(name)}"' in html
    for place in (shelf, elsewhere):
        resp = editor_client.post(_url(name), data={"location_id": str(place)})
        assert (_said(resp), _selected(resp.text)) == ("Default location saved", [str(place)])
        assert (_default(name), _where(item)) == (place, (None, []))
    placed = _add(series_name=name)
    resp = editor_client.post(_url(name), data={"location_id": ""})
    assert (_said(resp), _selected(resp.text), _default(name)) == ("Default location cleared", [], None)
    assert _where(placed) == (elsewhere, [elsewhere])
    # Nothing is left to keep, so the row is gone.
    assert db.execute("SELECT 1 FROM series_meta WHERE name = ?", (name,)).fetchone() is None


def test_a_padded_row_of_the_series_is_folded_and_keeps_its_synopsis(editor_client, db, shelf):
    _insert_item(db, title="In", isbn=None, series_name="Arrakis")
    db.execute("INSERT INTO series_meta (name, description) VALUES (' arrakis ', 'Sand')")
    db.commit()
    editor_client.post(_url("Arrakis"), data={"location_id": str(shelf)})
    rows = db.execute("SELECT name, description, default_location_id FROM series_meta "
                      "WHERE TRIM(name) = 'arrakis' COLLATE NOCASE").fetchall()
    assert [tuple(r) for r in rows] == [("Arrakis", "Sand", shelf)]
    # Clearing the synopsis keeps the location.
    editor_client.post("/api/series/Arrakis/description", data={"description": ""})
    assert _default("Arrakis") == shelf


@pytest.mark.parametrize("value", ["999999", "x", "-1", "9" * 30, "theirs"])
def test_a_location_that_is_not_ours_is_refused(editor_client, db, shelf, value):
    _add()
    if value == "theirs":
        value = str(_insert_foreign_location(db))
        db.commit()
    resp = editor_client.post(_url(), data={"location_id": value})
    assert resp.status_code == 404
    assert _said(resp) == "Location not found"
    assert _default() == shelf


def test_who_may(client, db, shelf, elsewhere):
    _add()
    signed_in(client, _create_user("v", "password123", "V", "viewer"))
    assert client.post(_url(), data={"location_id": str(elsewhere)}).status_code == 403
    assert "series-default-location" not in client.get(f"/series/{quote(SAGA)}").text
    signed_in(client, _create_user("e", "password123", "E", "editor"))
    assert "series-default-location" in client.get(f"/series/{quote(SAGA)}").text
    assert client.post(_url("Nobody"), data={"location_id": str(elsewhere)}).status_code == 404
    off("series")
    assert client.post(_url(), data={"location_id": str(elsewhere)}).status_code == 403
    assert _default() == shelf


def test_a_library_without_locations_shows_no_select(editor_client, db):
    _insert_item(db, title="In", isbn=None, series_name=SAGA)
    db.commit()
    assert "series-default-location" not in editor_client.get(f"/series/{quote(SAGA)}").text


# --- what follows the name -------------------------------------------------------------

def _rename(client, name, new_name):
    body = client.post(f"/api/series/{quote(name, safe='')}/rename", data={"new_name": new_name}).json()
    assert body["ok"] is True, body


def test_a_rename_to_a_free_name_takes_it_along(editor_client, db, shelf):
    item = _insert_item(db, title="In", isbn=None, series_name=SAGA)
    db.commit()
    _rename(editor_client, SAGA, OTHER)
    assert (_default(), _default(OTHER), _where(item)) == (None, shelf, (None, []))


def test_the_default_left_behind_by_an_emptied_series_does_not_win(editor_client, db, shelf, elsewhere):
    item = _insert_item(db, title="In", isbn=None, series_name=SAGA)
    store_default_location(db, OTHER, elsewhere)
    db.commit()
    _rename(editor_client, SAGA, OTHER)
    assert (_default(OTHER), _where(item)) == (shelf, (None, []))


def test_a_merge_onto_a_series_with_a_default_is_a_join(editor_client, db, shelf, elsewhere):
    moved = _insert_item(db, title="In", isbn=None, series_name=SAGA)
    there = _insert_item(db, title="There", isbn=None, series_name=OTHER)
    store_default_location(db, OTHER, elsewhere)
    db.commit()
    _rename(editor_client, SAGA, OTHER)
    assert _default(OTHER) == elsewhere
    assert (_where(moved), _where(there)) == ((elsewhere, [elsewhere]), (None, []))
    # The target had no tag, so it takes over the source's, and no book gets it.
    with get_db() as conn:
        assert [t["name"] for t in series_defaults.tags_of(conn, OTHER)] == ["Fantasy"]
    assert _tags(moved) == []


def test_a_merge_onto_a_series_with_tags_only_brings_it_and_moves_no_book(editor_client, db, shelf):
    moved = _insert_item(db, title="In", isbn=None, series_name=SAGA)
    _insert_item(db, title="There", isbn=None, series_name=OTHER)
    series_defaults.add_tag(db, OTHER, "Signed")
    db.commit()
    _rename(editor_client, SAGA, OTHER)
    assert _default(OTHER) == shelf
    assert (_tags(moved), _where(moved)) == (["Signed"], (None, []))


def test_remove_all_drops_it(editor_client, db, shelf):
    _insert_item(db, title="In", isbn=None, series_name=SAGA)
    db.commit()
    assert editor_client.post(f"/api/series/{quote(SAGA)}/remove-all").json()["ok"] is True
    assert _default() is None


def test_deleting_the_location_clears_it_and_keeps_the_synopsis(admin_client, db, shelf):
    db.execute("UPDATE series_meta SET description = 'Sand'")
    db.commit()
    admin_client.post(f"/api/locations/{shelf}/delete", follow_redirects=False)
    assert db.execute("SELECT 1 FROM locations WHERE id = ?", (shelf,)).fetchone() is None
    assert tuple(db.execute("SELECT description, default_location_id FROM series_meta").fetchone()) == ("Sand", None)
    assert _where(_add()) == (None, [])


# --- the portable archive -----------------------------------------------------------------

def _node(name, parent=None, label=None):
    return {"name": name, "label": label or name, "parent": parent, "sort_order": 0}


def _archive(tmp_path, *series, nodes=(), items=()):
    return _write_zip(tmp_path / "a.zip", [], library=json.dumps(
        {"items": list(items), "series": list(series), "locations": list(nodes)}))


def test_a_round_trip_carries_it(admin_user, db, shelf):
    room = locations.create_location(db, "Room")
    nested = locations.create_location(db, "Shelf 1", parent_id=room)
    store_default_location(db, SAGA, nested)
    _insert_item(db, title="Dune", isbn=ISBN, series_name=SAGA)
    db.commit()
    path = build_archive(db)
    db.execute("UPDATE locations SET parent_id = NULL")  # its key refuses a set delete
    _wipe_library(db)
    for table in ("series_tags", "tags", "series_meta", "locations"):
        db.execute(f"DELETE FROM {table}")
    db.commit()
    for _ in range(2):
        assert _import(db, path)["errors"] == []
        name = db.execute("SELECT l.name FROM series_meta m JOIN locations l "
                          "ON l.id = m.default_location_id").fetchall()
        assert [r[0] for r in name] == ["Room / Shelf 1"]
        # The record brings its own location, and it had none.
        live = db.execute("SELECT id FROM items WHERE deleted_at IS NULL").fetchall()
        assert len(live) == 1 and _where(live[0][0]) == (None, [])


def test_a_series_that_has_one_here_keeps_it(db, tmp_path, shelf):
    path = _archive(tmp_path, {"name": " DUNE saga ", "default_location": "Theirs"},
                    {"name": "New", "default_location": "shelf 1"}, nodes=[_node("Theirs")])
    _import(db, path)
    assert (_default(), _default("New")) == (shelf, shelf)


def test_the_preview_names_the_location_that_only_a_skipped_item_shares(db, tmp_path):
    """An item names the place, and is here already. The series still needs it."""
    _insert_item(db, title="Dune", isbn=ISBN)
    db.commit()
    record = {"id": 1, "title": "Dune", "isbn": ISBN, "media_type": "book", "location": "Room / Shelf 1"}
    path = _archive(tmp_path, {"name": SAGA, "default_location": "Room / Shelf 1"}, items=[record],
                    nodes=[_node("Room"), _node("Room / Shelf 1", "Room", "Shelf 1")])
    planned = _plan(db, path)
    _import(db, path)
    made = [r[0] for r in db.execute("SELECT name FROM locations ORDER BY name")]
    assert made == ["Room", "Room / Shelf 1"]
    assert _default() is not None
    assert sorted(planned["summary"]["would_create"]["locations"]) == made


@pytest.mark.parametrize("value", [None, 7, ["Box"], {"a": 1}, "", "  ", "Nowhere"])
def test_a_value_that_is_no_known_path_is_ignored(db, tmp_path, value):
    path = _archive(tmp_path, {"name": SAGA, "default_location": value}, {"name": "Old file"})
    _plan(db, path)
    assert _import(db, path)["errors"] == []
    assert _default() is None
    assert db.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 0


# --- the migration ----------------------------------------------------------------------------

def test_the_migration_alone_adds_the_column(tmp_path, db, monkeypatch):
    """From the bootstrap SQL as it stood before the entry (G98)."""
    entry = 152
    old = bootstrap_sql_before(entry - 1)
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version < entry:
            try:
                replay_entry(conn, sql)
            except sqlite3.OperationalError:
                pass
            conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)",
                         (version, description))
    conn.executescript(old)
    conn.execute("INSERT INTO series_meta (name, description, household_id) VALUES ('Dune', 'Sand', 1)")
    conn.commit()

    def keys(c):
        return [(r["from"], r["table"], r["to"], r["on_delete"])
                for r in c.execute("PRAGMA foreign_key_list(series_meta)")]

    assert "default_location_id" not in [r["name"] for r in conn.execute("PRAGMA table_info(series_meta)")]
    monkeypatch.setattr(database, "MIGRATION_TABLES", old)
    _run_migrations(conn)
    assert keys(conn) == keys(db) == [("default_location_id", "locations", "id", "SET NULL")]
    assert tuple(conn.execute("SELECT description, default_location_id FROM series_meta").fetchone()) == ("Sand", None)
    assert _run_migrations(conn) == []
    conn.close()


def test_the_question_before_a_location_is_deleted_names_its_series(admin_client, db, shelf, elsewhere):
    def question(location_id):
        page = admin_client.get("/settings").text
        return html.unescape(re.search(rf'/api/locations/{location_id}/delete"[^>]*?data-confirm="([^"]*)"', page)[1])

    # The series has only a book in Trash here, and no page names it.
    assert question(shelf) == "Delete location 'Shelf 1'?"
    _insert_item(db, title="Live", isbn=None, series_name=SAGA)
    db.commit()
    assert question(shelf) == f"Delete location 'Shelf 1'? It is the default location of the series '{SAGA}'."
    assert question(elsewhere) == "Delete location 'Box'?"
    _insert_item(db, title="Other", isbn=None, series_name=OTHER)
    store_default_location(db, OTHER, shelf)
    db.commit()
    assert question(shelf) == "Delete location 'Shelf 1'? It is the default location of 2 series."
