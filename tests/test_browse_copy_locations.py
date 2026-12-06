"""Browse finds an item by every place one of its copies sits.

An item with a second copy on another shelf used to be invisible under that
shelf's Location filter, uncounted beside it, and listed under the primary
copy's location only: Browse read the `items.location_id` seam, which names
the primary copy alone.
"""

import re

from app.services import item_copies
from tests.conftest import _insert_item, _insert_location


def _seed(db):
    loc_a = _insert_location(db, "Shelf A")
    loc_b = _insert_location(db, "Shelf B")
    item = _insert_item(db, title="Twice Owned", isbn="9780000010025", location_id=loc_a)
    # As scan_copy does: the copy already on Shelf A first, then the new one.
    if not db.execute("SELECT 1 FROM item_copies WHERE item_id = ?", (item,)).fetchone():
        item_copies.add_copy(db, item, {"location_id": loc_a})
    item_copies.add_copy(db, item, {"location_id": loc_b})
    only_a = _insert_item(db, title="Only On A", isbn="9780000010032", location_id=loc_a)
    unlocated = _insert_item(db, title="Never Filed", isbn="9780000010049")
    db.commit()
    return {"a": loc_a, "b": loc_b, "item": item, "only_a": only_a, "unlocated": unlocated}


def _ids(html):
    return {int(i) for i in re.findall(r'data-item-id="(\d+)"', html)}


def test_secondary_copy_location_finds_the_item(admin_client, db):
    s = _seed(db)
    for route in ("/browse", "/api/search"):
        got = _ids(admin_client.get(f"{route}?location_filter={s['b']}").text)
        assert s["item"] in got, route
        assert s["only_a"] not in got, route


def test_primary_location_still_finds_the_item(admin_client, db):
    s = _seed(db)
    got = _ids(admin_client.get(f"/api/search?location_filter={s['a']}").text)
    assert {s["item"], s["only_a"]} <= got


def test_item_with_any_located_copy_is_not_unlocated(admin_client, db):
    s = _seed(db)
    got = _ids(admin_client.get("/api/search?location_filter=none").text)
    assert s["unlocated"] in got
    assert s["item"] not in got and s["only_a"] not in got


def test_location_counts_count_items_by_copy(admin_client, db):
    s = _seed(db)
    html = admin_client.get("/browse").text
    assert re.search(rf'<option value="{s["b"]}"[^>]*>\s*Shelf B \(1\)', html), html
    assert re.search(rf'<option value="{s["a"]}"[^>]*>\s*Shelf A \(2\)', html)


def test_trashed_copy_no_longer_places_the_item(admin_client, db):
    s = _seed(db)
    copy_b = db.execute(
        "SELECT id FROM item_copies WHERE item_id = ? AND location_id = ?",
        (s["item"], s["b"]),
    ).fetchone()["id"]
    item_copies.trash_copy(db, copy_b)
    db.commit()
    got = _ids(admin_client.get(f"/api/search?location_filter={s['b']}").text)
    assert s["item"] not in got


def test_list_view_names_every_copy_location(admin_client, db):
    s = _seed(db)
    # The grid fragment carries both views (the client picks one); read the row.
    html = admin_client.get(f"/api/search?location_filter={s['b']}").text
    html = html[html.index("<tr"):]
    row = html[html.index(f'data-item-id="{s["item"]}"'):]
    row = row[: row.index("</tr>")]
    assert re.search(r'data-col="location"[^>]*>\s*Shelf A, Shelf B\s*<', row), row
