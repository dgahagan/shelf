"""`include_sublocations=1` widens Browse's Location filter to the places below.

The walk follows `parent_id`, never path text, so a sibling with a longer name
and another room's shelf with the same label stay out. Every case runs on both
Browse routes. Each write is committed before the request: the app reads on its
own connection, and would not see an open transaction.
"""

import re

import pytest

from app import household
from app.database import get_db
from app.services import browse_counts, browse_query, item_copies, item_write, locations
from tests.conftest import _insert_item
from tests.test_browse_parity import _opts
from tests.test_browse_stale_filters import _scriptless_form, _strip_noscript

ROUTES = pytest.mark.parametrize("route", ["/browse", "/api/search"])


def _ids(client, route, location, below=True, **extra):
    params = {"location_filter": str(location), **extra}
    if below:
        params["include_sublocations"] = "1"
    resp = client.get(route, params=params)
    assert resp.status_code == 200
    shown = {int(i) for i in re.findall(r'data-item-id="(\d+)"', resp.text)}
    total = re.search(r'id="collection-count"[^>]*>\s*\((\d+)\)', resp.text)
    # The total is a COUNT over the same rows, so an item matched twice shows here.
    assert int(total.group(1)) == len(shown)
    return shown


@pytest.fixture
def tree(db):
    """Garage / Rack / Bin 014, a root `Garage 2`, and a `Shelf 1` in two rooms."""
    t = {"garage": locations.create_location(db, "Garage")}
    t["rack"] = locations.create_location(db, "Rack", parent_id=t["garage"])
    t["bin"] = locations.create_location(db, "Bin 014", parent_id=t["rack"])
    t["garage_shelf"] = locations.create_location(db, "Shelf 1", parent_id=t["garage"])
    t["garage2"] = locations.create_location(db, "Garage 2")
    t["office"] = locations.create_location(db, "Office")
    t["office_shelf"] = locations.create_location(db, "Shelf 1", parent_id=t["office"])

    def item(title, *places):
        item_id = _insert_item(db, title=title, isbn=None)
        for place in places:
            item_copies.add_copy(db, item_id, {"location_id": t[place]})
        return item_id

    t["at_garage"] = item("At Garage", "garage")
    t["at_rack"] = item("At Rack", "rack")
    t["at_bin"] = item("At Bin", "bin")
    t["two_bins"] = item("Two Bins", "bin", "garage_shelf")
    t["second_copy"] = item("Second Copy Here", "office", "bin")
    t["seam_only"] = _insert_item(db, title="Seam Only", isbn=None, location_id=t["bin"])
    t["at_garage2"] = item("At Garage 2", "garage2")
    t["at_office_shelf"] = item("At Office Shelf", "office_shelf")
    t["unfiled"] = _insert_item(db, title="Unfiled", isbn=None)
    db.commit()
    assert not db.execute(
        "SELECT 1 FROM item_copies WHERE item_id = ?", (t["seam_only"],)
    ).fetchone()
    t["below_garage"] = {
        t[k] for k in ("at_garage", "at_rack", "at_bin", "two_bins", "second_copy", "seam_only")
    }
    return t


def _copy_at(db, item_id, location_id):
    return db.execute(
        "SELECT id, item_id, is_primary FROM item_copies WHERE item_id = ? AND location_id = ?",
        (item_id, location_id),
    ).fetchone()


@ROUTES
def test_without_the_parameter_the_match_is_the_exact_node(admin_client, tree, route):
    assert _ids(admin_client, route, tree["garage"], below=False) == {tree["at_garage"]}
    # Any value but 1 is the same as leaving it out.
    assert _ids(admin_client, route, tree["garage"], below=False,
                include_sublocations="yes") == {tree["at_garage"]}


@ROUTES
def test_every_depth_below_is_found_and_nothing_beside_it(admin_client, tree, route):
    # Names the second-copy and seam-only items too, and neither `Garage 2`
    # nor the office's own `Shelf 1`.
    assert _ids(admin_client, route, tree["garage"]) == tree["below_garage"]
    # A parent's own contents are not below its child.
    assert _ids(admin_client, route, tree["rack"]) == tree["below_garage"] - {tree["at_garage"]}


@ROUTES
def test_it_combines_with_another_filter(admin_client, tree, route):
    assert _ids(admin_client, route, tree["garage"], q="Two Bins") == {tree["two_bins"]}


@ROUTES
def test_alone_or_with_none_it_changes_nothing(admin_client, tree, route):
    everything = {tree["at_garage2"], tree["at_office_shelf"], tree["unfiled"]} | tree["below_garage"]
    assert _ids(admin_client, route, "") == everything
    assert _ids(admin_client, route, "none") == {tree["unfiled"]}


@ROUTES
def test_moving_a_place_moves_its_contents(admin_client, db, tree, route):
    # Taken out of the bin first, so it stays in the garage.
    item_copies.relocate_copy(db, _copy_at(db, tree["at_bin"], tree["bin"]), tree["garage"])
    locations.update_location(db, tree["rack"], "Rack", parent_id=tree["office"])
    db.commit()
    assert _ids(admin_client, route, tree["garage"]) == {
        tree["at_garage"], tree["at_bin"], tree["two_bins"],
    }
    assert _ids(admin_client, route, tree["office"]) == {
        tree["at_office_shelf"], tree["second_copy"], tree["at_rack"],
        tree["two_bins"], tree["seam_only"],
    }


@ROUTES
def test_a_trashed_copy_or_item_does_not_match(admin_client, db, tree, route):
    item_copies.trash_copy(db, _copy_at(db, tree["second_copy"], tree["bin"])["id"])
    assert item_write.trash_item(db, tree["at_rack"])
    db.commit()
    assert _ids(admin_client, route, tree["garage"]) == (
        tree["below_garage"] - {tree["second_copy"], tree["at_rack"]}
    )


@ROUTES
def test_a_private_item_does_not_match_for_a_viewer(viewer_client, db, tree, route):
    item_write.update_item_fields(db, tree["at_bin"], {"visibility": "private"})
    db.commit()
    assert _ids(viewer_client, route, tree["garage"]) == tree["below_garage"] - {tree["at_bin"]}


@ROUTES
def test_another_librarys_location_gives_nothing(two_households, db, route):
    client, own, foreign = two_households["client"], two_households["h2"], two_households["h1"]
    # A damaged tree: this library's location sits under the foreign one, so
    # an unscoped walk from the foreign id would reach this library's item.
    db.execute("UPDATE locations SET parent_id = ? WHERE id = ?",
               (foreign["location"], own["location"]))
    db.commit()
    assert _ids(client, route, own["location"]) == {own["item"]}
    assert _ids(client, route, foreign["location"]) == set()


@ROUTES
def test_a_deleted_location_gives_an_empty_grid(admin_client, db, tree, route):
    locations.delete_location(db, tree["garage_shelf"])
    db.commit()
    assert _ids(admin_client, route, tree["garage_shelf"]) == set()
    html = admin_client.get(
        route, params={"location_filter": tree["garage_shelf"], "include_sublocations": "1"}
    ).text
    assert "Location no longer exists" in html


@ROUTES
def test_a_parent_cycle_ends(admin_client, db, tree, route):
    # No route can write this; a restored file can hold it.
    db.execute("UPDATE locations SET parent_id = ? WHERE id = ?", (tree["bin"], tree["garage"]))
    db.commit()
    for place in ("garage", "rack", "bin"):
        assert _ids(admin_client, route, tree[place]) == tree["below_garage"]


# --- The numbers: one per location, All Locations, and the copies here. ---


def _counts(location="", below=False, user=None, hid=1, **extra):
    """(the grid's total, `filter_counts`), read on a connection of its own."""
    query = {"location_filter": str(location), **extra}
    if below:
        query["include_sublocations"] = "1"
    values = browse_query.read_values(query)
    with household.household_scope(hid), household.user_scope(user), get_db() as db:
        db.execute("BEGIN")
        total = browse_query.page(db, values, page=1, per_page=50).total
        return total, browse_counts.filter_counts(db, values, total)


def _items_and_copies(location, below=False, **extra):
    total, counts = _counts(location, below, **extra)
    return total, counts["copies_here"]


def _option_numbers(client, route, below, **extra):
    """{option value: the number it shows}; an option with no number is 0."""
    params = {**extra, **({"include_sublocations": "1"} if below else {})}
    html = client.get(route, params=params).text
    select = re.search(r'<select[^>]*\bname="location_filter".*?</select>', html, re.S).group(0)
    return {
        value: int((re.search(r"\((\d+)\)\s*$", text) or [0, 0])[1])
        for value, text in re.findall(r'<option value="([^"]*)"[^>]*>(.*?)</option>', select, re.S)
    }


@pytest.fixture
def mixed_tree(db, tree):
    """`tree` with two DVDs in it, so a type filter drops some rows."""
    for key in ("at_rack", "two_bins"):
        item_write.update_item_fields(db, tree[key], {"media_type": "dvd"})
    db.commit()
    return tree


NARROWED = pytest.mark.parametrize("extra", [
    {}, {"media_type_filter": "dvd"}, {"q": "Bin"}, {"media_type_filter": "dvd", "q": "Bin"},
], ids=["all", "type", "search", "type+search"])
BELOW = pytest.mark.parametrize("below", [False, True], ids=["exact", "below"])


@ROUTES
@BELOW
@NARROWED
def test_the_number_beside_a_location_is_what_choosing_it_gives(
        admin_client, mixed_tree, route, below, extra):
    numbers = _option_numbers(admin_client, route, below, **extra)
    for place in ("garage", "rack", "bin", "garage_shelf", "garage2", "office", "office_shelf"):
        chosen = _ids(admin_client, route, mixed_tree[place], below=below, **extra)
        assert numbers[str(mixed_tree[place])] == len(chosen), place
    assert any(numbers[str(mixed_tree[p])] for p in ("garage_shelf", "bin"))


def test_an_item_in_two_bins_counts_once_for_the_room(db):
    room = locations.create_location(db, "Room")
    bins = [locations.create_location(db, f"Bin {n}", parent_id=room) for n in (1, 2)]
    item = _insert_item(db, title="Twice", isbn=None)
    for place in bins:
        item_copies.add_copy(db, item, {"location_id": place})
    _insert_item(db, title="Nowhere", isbn=None)
    db.commit()
    off, on = _counts()[1], _counts(below=True)[1]
    assert off["location_counts"] == {bins[0]: 1, bins[1]: 1}
    assert on["location_counts"] == {room: 1, bins[0]: 1, bins[1]: 1}
    assert off["no_location_count"] == on["no_location_count"] == 1


@BELOW
def test_all_locations_is_the_total_after_clearing_the_location(mixed_tree, below):
    extra = {"media_type_filter": "dvd"}
    cleared, counts = _counts("", below, **extra)
    assert cleared == 2 and counts["all_locations_count"] == cleared
    for place in (mixed_tree["bin"], "none", "999999"):
        chosen, counts = _counts(place, below, **extra)
        assert chosen < cleared
        assert counts["all_locations_count"] == cleared


def test_copies_here_counts_the_copies_at_the_place(db):
    room = locations.create_location(db, "Room")
    box = locations.create_location(db, "Box", parent_id=room)
    away = locations.create_location(db, "Away")
    item = _insert_item(db, title="Pair", isbn=None)
    for place in (box, box, away):
        item_copies.add_copy(db, item, {"location_id": place})
    db.commit()
    assert _items_and_copies(box) == (1, 2)
    assert _items_and_copies(f"0{box}") == (1, 2)
    assert _items_and_copies(room) == (0, 0)
    assert _items_and_copies(room, below=True) == (1, 2)
    assert _items_and_copies(away) == (1, 1)
    # The other filters narrow both numbers.
    assert _items_and_copies(box, q="No such title") == (0, 0)

    item_copies.trash_copy(db, _copy_at(db, item, box)["id"])
    db.commit()
    assert _items_and_copies(box) == (1, 1)
    assert _items_and_copies(room, below=True) == (1, 1)


def test_a_copy_below_is_not_here_with_the_checkbox_off(db, tree):
    item_copies.add_copy(db, tree["at_garage"], {"location_id": tree["bin"]})
    db.commit()
    assert _items_and_copies(tree["garage"]) == (1, 1)
    assert _items_and_copies(tree["garage"], below=True, q="At Garage") == (1, 2)


def test_an_item_with_only_a_seam_has_no_copy_here(db, tree):
    assert _items_and_copies(tree["bin"], q="Seam Only") == (1, 0)
    assert _items_and_copies(tree["garage"], below=True, q="Seam Only") == (1, 0)


def test_a_private_items_copies_are_not_counted_for_a_viewer(db, tree, admin_user, viewer_user):
    item_write.update_item_fields(db, tree["at_bin"], {"visibility": "private"})
    db.commit()
    total, counts = _counts(tree["bin"], user=admin_user["id"])
    assert (total, counts["copies_here"]) == (4, 3)
    total, counts = _counts(tree["bin"], user=viewer_user["id"])
    assert (total, counts["copies_here"]) == (3, 2)


@BELOW
def test_copies_here_is_none_without_a_real_location(db, tree, below):
    locations.delete_location(db, tree["garage_shelf"])
    db.commit()
    for place in ("", "none", tree["garage_shelf"], "abc"):
        assert _counts(place, below)[1]["copies_here"] is None, place


def test_the_checkbox_keys(db):
    room = locations.create_location(db, "Room")
    db.commit()
    off = _counts()[1]
    assert off["has_sublocations"] is False and off["active_include_sublocations"] == ""
    locations.create_location(db, "Box", parent_id=room)
    db.commit()
    on = _counts(below=True)[1]
    assert on["has_sublocations"] is True and on["active_include_sublocations"] == "1"


def test_another_librarys_locations_are_not_counted(two_households, db):
    own, foreign = two_households["h2"], two_households["h1"]
    # Damaged both ways: each library's location sits under the other's.
    for child, parent in ((own, foreign), (foreign, own)):
        db.execute("UPDATE locations SET parent_id = ? WHERE id = ?",
                   (parent["location"], child["location"]))
    db.commit()
    counts = _counts(below=True, hid=own["library"])[1]
    assert counts["location_counts"] == {own["location"]: 1}


def test_a_parent_cycle_ends_the_counts(db, tree):
    db.execute("UPDATE locations SET parent_id = ? WHERE id = ?", (tree["bin"], tree["garage"]))
    db.commit()
    total, counts = _counts(tree["rack"], below=True)
    assert total == len(tree["below_garage"])
    for place in ("garage", "rack", "bin"):
        assert counts["location_counts"][tree[place]] == total
    # Every copy in the ring: two for Two Bins, none for Seam Only.
    assert counts["copies_here"] == 6


# --- What the page shows: the checkbox, All Locations, and the copies line. ---


def _checkboxes(html):
    """Every `include_sublocations` checkbox tag outside the scriptless form."""
    return re.findall(r'<input type="checkbox" name="include_sublocations"[^>]*>', _strip_noscript(html))


def _copies_line(html):
    """The text of the one `#copies-here`, with its spacing evened out."""
    found = re.findall(r'<div id="copies-here"[^>]*>(.*?)</div>', html, re.S)
    assert len(found) == 1 and html.count(' id="copies-here"') == 1
    return " ".join(re.sub(r"<[^>]+>", " ", found[0]).split())


def test_the_checkbox_shows_when_a_location_has_a_parent(admin_client, db):
    room = locations.create_location(db, "Room")
    db.commit()
    assert _checkboxes(admin_client.get("/browse").text) == []
    locations.create_location(db, "Box", parent_id=room)
    db.commit()
    (box,) = _checkboxes(admin_client.get("/browse").text)
    assert not re.search(r"\bchecked\b", box)


def test_the_checkbox_shows_when_it_is_on_in_a_flat_library(admin_client, db):
    locations.create_location(db, "Room")
    db.commit()
    (box,) = _checkboxes(admin_client.get("/browse?include_sublocations=1").text)
    assert re.search(r"\bchecked\b", box)
    assert 'data-label="Including sublocations"' in box
    assert _checkboxes(admin_client.get("/browse?include_sublocations=yes").text) == []


def test_a_value_other_than_1_leaves_the_checkbox_unchecked(admin_client, tree):
    (box,) = _checkboxes(admin_client.get("/browse?include_sublocations=yes").text)
    assert not re.search(r"\bchecked\b", box)


def test_a_search_reply_never_holds_the_checkbox(admin_client, tree):
    for query in ("", "?include_sublocations=1"):
        assert _checkboxes(admin_client.get(f"/api/search{query}").text) == []


def test_the_scriptless_form_keeps_it(admin_client, tree):
    hidden = '<input type="hidden" name="include_sublocations" value="1">'
    assert hidden in _scriptless_form(admin_client.get("/browse?include_sublocations=1").text)
    assert "include_sublocations" not in _scriptless_form(admin_client.get("/browse").text)


@ROUTES
def test_the_copies_line(admin_client, db, tree, route):
    def line(location, below=True, **extra):
        params = {"location_filter": str(location), **extra}
        if below:
            params["include_sublocations"] = "1"
        return _copies_line(admin_client.get(route, params=params).text)

    assert line(tree["garage"], q="Two Bins") == "1 item, 2 copies here"
    assert line(tree["garage"], q="Bin 014") == ""
    assert line(tree["bin"], q="Seam Only") == "1 item, 0 copies here"
    assert line(tree["garage"], q="No such title") == ""
    item_copies.add_copy(db, tree["at_garage"], {"location_id": tree["garage"]})
    item_copies.relocate_copy(db, _copy_at(db, tree["at_rack"], tree["rack"]), tree["garage"])
    locations.delete_location(db, tree["garage_shelf"])
    db.commit()
    assert line(tree["garage"], below=False) == "2 items, 3 copies here"
    for place in ("", "none", tree["garage_shelf"]):
        assert line(place) == "", place


def test_a_later_page_has_no_copies_line(admin_client, tree):
    params = {"location_filter": tree["garage"], "include_sublocations": "1", "per_page": 1}
    assert "copies-here" in admin_client.get("/api/search", params=params).text
    assert "copies-here" not in admin_client.get("/api/search", params={**params, "page": 2}).text


@BELOW
def test_both_routes_give_the_same_options(admin_client, tree, below):
    params = {"location_filter": tree["rack"], **({"include_sublocations": "1"} if below else {})}
    page, reply = (admin_client.get(r, params=params).text for r in ("/browse", "/api/search"))
    assert _opts(page, "location-filter") == _opts(reply, "location-filter")


@ROUTES
@BELOW
def test_all_locations_shows_the_total_after_clearing(admin_client, mixed_tree, route, below):
    cleared = len(_ids(admin_client, route, "", below, media_type_filter="dvd"))
    # `garage2` holds no DVD, so the grid's own total is 0.
    numbers = _option_numbers(admin_client, route, below, media_type_filter="dvd",
                              location_filter=str(mixed_tree["garage2"]))
    assert numbers[""] == cleared == 2


@ROUTES
def test_the_copies_line_is_in_the_snapshot(admin_client, db, route, monkeypatch):
    """A copy added between the count and the menus is in neither number (G228)."""
    room = locations.create_location(db, "Room")
    box = locations.create_location(db, "Box", parent_id=room)
    item = _insert_item(db, title="Snapshot", isbn=None)
    item_copies.add_copy(db, item, {"location_id": box})
    db.commit()
    real, calls = browse_query._row_select, []

    def add_then_select():
        if not calls:
            with get_db() as writer:
                item_copies.add_copy(writer, item, {"location_id": box})
        calls.append(1)
        return real()

    monkeypatch.setattr(browse_query, "_row_select", add_then_select)
    params = {"location_filter": room, "include_sublocations": "1"}
    assert _copies_line(admin_client.get(route, params=params).text) == ""
    assert calls
    assert _copies_line(admin_client.get(route, params=params).text) == "1 item, 2 copies here"


@ROUTES
def test_load_more_keeps_it(admin_client, tree, route, monkeypatch):
    monkeypatch.setattr("app.routers.pages.DEFAULT_PAGE_SIZE", 1)
    html = admin_client.get(route, params={
        "location_filter": tree["garage"], "include_sublocations": "1",
        **({"per_page": 1} if route == "/api/search" else {}),
    }).text
    urls = re.findall(r'id="load-more"[^>]*?hx-get="([^"]*)"', html)
    assert urls and all("include_sublocations=1" in u and "page=2" in u for u in urls)
