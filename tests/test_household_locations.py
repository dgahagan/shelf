"""Locations behind the household scope (Households 1a, T8; design decisions 4, 14).

Reads go through `locations_live`; every UPDATE/DELETE carries the household
predicate, and the INSERT binds the connection's household. A household-1 id
handed to a household-2 request is simply unknown.
"""

import pytest

from app import household
from app.database import get_db
from app.services import item_copies, item_write
from app.services import locations as location_svc
from tests.conftest import _create_user, _insert_item


@pytest.fixture
def h2(db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.commit()
    return 2


def _loc(db, hid, name, parent_id=None):
    cur = db.execute(
        "INSERT INTO locations (name, label, parent_id, household_id) VALUES (?, ?, ?, ?)",
        (name, name, parent_id, hid),
    )
    return cur.lastrowid


@pytest.fixture
def two_locs(db, h2):
    one = _loc(db, 1, "Mine")
    two = _loc(db, 2, "Theirs")
    db.commit()
    return one, two


def _raw(loc_id):
    with household.household_scope(None), get_db() as conn:
        r = conn.execute("SELECT * FROM locations WHERE id = ?", (loc_id,)).fetchone()
    return tuple(r) if r else None


@pytest.fixture
def h2_client(client, h2):
    from app.auth import create_token

    user = _create_user("second", "password123", "Second", "admin")
    with get_db() as db:
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (user["id"],))
    client.cookies.set("access_token", create_token(
        user["id"], user["username"], user["role"], user["display_name"]))
    return client


# --- reads -------------------------------------------------------------------

def test_lists_and_tree_show_only_the_scoped_household(two_locs):
    one, two = two_locs
    with household.household_scope(2), get_db() as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM locations_live")] == [two]
        assert [n["id"] for n in location_svc.location_tree(conn)] == [two]
        assert location_svc.find_by_path(conn, "Mine") is None
        assert location_svc.find_by_path(conn, "Theirs") == two


def test_a_hierarchy_cte_stays_inside_the_household(db, h2):
    parent = _loc(db, 2, "Room")
    child = _loc(db, 2, "Room / Shelf", parent)
    other = _loc(db, 1, "Elsewhere")
    db.commit()
    with household.household_scope(2), get_db() as conn:
        with pytest.raises(location_svc.LocationNotFound):
            location_svc.update_location(conn, other, "X", parent_id=None)
        location_svc.update_location(conn, parent, "Room", parent_id=None)
        assert location_svc._row(conn, child)["id"] == child


def test_a_foreign_location_id_is_unknown_to_item_validation(two_locs):
    one, two = two_locs
    with household.household_scope(2), get_db() as conn:
        with pytest.raises(item_write.UnknownLocationError):
            item_write.validate_item_fields(conn, {"location_id": one})
        assert item_write.validate_item_fields(conn, {"location_id": two})["location_id"] == two


def test_the_picker_lists_only_this_households_locations(h2_client, two_locs):
    page = h2_client.get("/settings").text
    assert "Theirs" in page
    assert "Mine" not in page


def test_location_reorder_refuses_a_foreign_location(h2_client, two_locs):
    one, two = two_locs
    r = h2_client.post(f"/api/locations/{one}/order", json={"copy_ids": []})
    assert r.status_code == 404
    assert r.json()["ok"] is False
    assert h2_client.post(f"/api/locations/{two}/order", json={"copy_ids": []}).status_code == 200


_MISSING = 987654
_TOO_LONG = int("9" * 30)


@pytest.fixture
def h2_copy(db, two_locs):
    """An owned household-2 item with one copy at household 2's location."""
    one, two = two_locs
    item = _insert_item(db, title="Theirs", isbn="9789000400018", household_id=2)
    db.execute("UPDATE items SET owned = 1, location_id = ? WHERE id = ?", (two, item))
    copy = db.execute(
        "INSERT INTO item_copies (item_id, copy_number, is_primary, location_id) "
        "VALUES (?, 1, 1, ?)", (item, two)).lastrowid
    db.commit()
    return item, copy


def _copy_rows(item):
    with household.household_scope(None), get_db() as conn:
        copies = [tuple(r) for r in conn.execute(
            "SELECT * FROM item_copies WHERE item_id = ? ORDER BY id", (item,))]
        seam = conn.execute("SELECT location_id FROM items WHERE id = ?", (item,)).fetchone()[0]
    return copies, seam


@pytest.mark.parametrize("route", ["add", "edit", "another"])
def test_copy_routes_refuse_a_foreign_location(h2_client, two_locs, h2_copy, route):
    """The reply for another library's location is the reply for a missing one."""
    one, _ = two_locs
    item, copy = h2_copy
    url = {"add": f"/api/items/{item}/copies",
           "edit": f"/api/items/{item}/copies/{copy}",
           "another": f"/api/items/{item}/scan-copy"}[route]
    before = _copy_rows(item)

    replies = []
    for location in (one, _MISSING, _TOO_LONG):
        r = h2_client.post(url, data={"location_id": str(location), "code": "x"})
        assert _copy_rows(item) == before
        assert r.status_code < 500
        replies.append((r.status_code,
                        r.text.replace(f"Location {location} ", "Location N "),
                        r.headers.get("HX-Trigger", "").replace(f"Location {location} ", "Location N ")))

    # A number past what SQLite holds may be refused by the framework instead.
    assert replies[0] == replies[1]
    status, text, _toast = replies[0]
    if route == "another":
        assert "Could not add that copy." in text
    else:
        assert (status, text) == (400, "Location N not found")


def test_the_copy_funnel_refuses_a_location_outside_the_library(two_locs, h2_copy):
    one, two = two_locs
    item, copy = h2_copy
    before = _copy_rows(item)
    with household.household_scope(2), get_db() as conn:
        for bad in (one, _MISSING, _TOO_LONG):
            with pytest.raises(item_write.UnknownLocationError):
                item_copies.insert_copy(conn, {"item_id": item, "copy_number": 2, "location_id": bad})
            with pytest.raises(item_write.UnknownLocationError):
                item_copies.update_copy(conn, copy, {"location_id": bad})
    assert _copy_rows(item) == before


def test_own_and_no_location_still_file_a_copy(two_locs, h2_copy):
    _, two = two_locs
    item, _ = h2_copy
    with household.household_scope(2), get_db() as conn:
        for number, (given, stored) in enumerate([(two, two), (None, None), (0, None)], start=2):
            new = item_copies.insert_copy(
                conn, {"item_id": item, "copy_number": number, "location_id": given})
            assert conn.execute("SELECT location_id FROM item_copies WHERE id = ?",
                                (new,)).fetchone()[0] == stored
            item_copies.update_copy(conn, new, {"location_id": two})
            item_copies.update_copy(conn, new, {"location_id": given})
            assert conn.execute("SELECT location_id FROM item_copies WHERE id = ?",
                                (new,)).fetchone()[0] == stored


def test_zero_keeps_the_shelf_position_of_a_copy_with_no_location(h2_copy):
    """0 means no location, so saving it on an unplaced copy is not a move."""
    item, copy = h2_copy
    with household.household_scope(2), get_db() as conn:
        item_copies.update_copy(conn, copy, {"location_id": None, "position_order": 7})
        item_copies.update_copy(conn, copy, {"location_id": 0})
        assert conn.execute("SELECT position_order FROM item_copies WHERE id = ?",
                            (copy,)).fetchone()[0] == 7


def test_saving_a_copy_clears_a_foreign_location_already_stored(h2_client, db, two_locs, h2_copy):
    """The edit form cannot name the foreign location, so it posts a blank."""
    one, _ = two_locs
    item, copy = h2_copy
    db.execute("UPDATE item_copies SET location_id = ? WHERE id = ?", (one, copy))
    db.commit()
    r = h2_client.post(f"/api/items/{item}/copies/{copy}",
                       data={"location_id": "", "condition": "Good"})
    assert r.status_code == 200
    with household.household_scope(2), get_db() as conn:
        row = conn.execute("SELECT location_id, condition FROM item_copies WHERE id = ?",
                           (copy,)).fetchone()
    assert tuple(row) == (None, "Good")


def test_item_updates_refuse_a_foreign_location(two_locs, h2_copy):
    one, _ = two_locs
    item, _ = h2_copy
    with household.household_scope(2), get_db() as conn:
        with pytest.raises(item_write.UnknownLocationError):
            item_write.update_item_fields(conn, item, {"location_id": one})


# --- writes ------------------------------------------------------------------

def test_create_stamps_the_scoped_household(h2):
    with household.household_scope(2), get_db() as conn:
        new = location_svc.create_location(conn, "Garage")
    with household.household_scope(None), get_db() as conn:
        assert conn.execute("SELECT household_id FROM locations WHERE id = ?", (new,)).fetchone()[0] == 2


def test_rename_move_and_delete_never_touch_a_foreign_row(two_locs):
    one, two = two_locs
    before = _raw(one)
    with household.household_scope(2), get_db() as conn:
        with pytest.raises(location_svc.LocationNotFound):
            location_svc.update_location(conn, one, "Renamed")
        with pytest.raises(location_svc.LocationNotFound):
            location_svc.update_location(conn, two, "Theirs", parent_id=one)
        with pytest.raises(location_svc.LocationNotFound):
            location_svc.delete_location(conn, one)
        # the guard under the service guard: the statements themselves carry it
        conn.execute(
            "UPDATE locations SET name = 'X' WHERE id = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)", (one,))
        conn.execute(
            "DELETE FROM locations WHERE id = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)", (one,))
    assert _raw(one) == before


def test_routes_do_not_touch_a_foreign_row(h2_client, two_locs):
    one, two = two_locs
    before = _raw(one)
    h2_client.post(f"/api/locations/{one}/update", data={"name": "Hijack"})
    h2_client.post(f"/api/locations/{one}/delete")
    assert _raw(one) == before


def test_deleting_in_household_two_leaves_household_one_items_alone(db, h2):
    mine = _loc(db, 1, "Shared name A")
    theirs = _loc(db, 2, "Theirs")
    item = _insert_item(db, title="Mine", isbn="9789000400025", household_id=1)
    db.execute("UPDATE items SET location_id = ? WHERE id = ?", (mine, item))
    db.commit()
    with household.household_scope(2), get_db() as conn:
        location_svc.delete_location(conn, theirs)
        with pytest.raises(location_svc.LocationNotFound):
            location_svc.delete_location(conn, mine)
    assert _raw(theirs) is None
    assert _raw(mine) is not None
    with household.household_scope(None), get_db() as conn:
        assert conn.execute("SELECT location_id FROM items WHERE id = ?", (item,)).fetchone()[0] == mine


def test_a_name_held_by_another_household_is_the_duplicate_path(db, h2):
    _loc(db, 1, "Office")
    db.commit()
    # Households 1b: the name is unique per household, so household 2 makes
    # its own "Office"; the same name twice in one household is still a duplicate.
    with household.household_scope(2), get_db() as conn:
        location_svc.create_location(conn, "Office")
    with household.household_scope(2), get_db() as conn:
        with pytest.raises(location_svc.DuplicateLocation):
            location_svc.create_location(conn, "Office")
