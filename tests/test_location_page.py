"""`/location/{id}`: what is in a place, where it is, and where to go from it.

The numbers are checked against Browse itself: each test follows the link the
page rendered and reads the total and the copies line there. Every write is
committed before the request, since the app reads on its own connection (G48).
"""

import html as html_mod
import re

import pytest

from app.database import get_db
from app.features import set_feature_enabled
from app.services import browse_counts, item_copies, item_write, location_page, locations
from tests.conftest import _insert_item


@pytest.fixture
def tree(db):
    """Attic / Rack / (Bin A, Bin B), and an Office beside the attic."""
    t = {"attic": locations.create_location(db, "Attic")}
    t["rack"] = locations.create_location(db, "Rack", parent_id=t["attic"])
    t["bin_a"] = locations.create_location(db, "Bin A", parent_id=t["rack"])
    t["bin_b"] = locations.create_location(db, "Bin B", parent_id=t["rack"])
    t["office"] = locations.create_location(db, "Office")

    def item(title, *places, **fields):
        item_id = _insert_item(db, title=title, isbn=None, **fields)
        for place in places:
            item_copies.add_copy(db, item_id, {"location_id": t[place]})
        return item_id

    t["on_rack"] = item("On Rack", "rack")
    t["two_bins"] = item("Two Bins", "bin_a", "bin_b")
    t["twice_here"] = item("Twice Here", "bin_a", "bin_a")
    t["private"] = item("Private One", "bin_a", visibility="private")
    t["seam_only"] = _insert_item(db, title="Seam Only", isbn=None, location_id=t["bin_b"])
    t["trashed"] = item("Trashed Item", "bin_a")
    assert item_write.trash_item(db, t["trashed"])
    t["lost_copy"] = item("Trashed Copy", "office", "bin_a")
    gone = db.execute("SELECT id FROM item_copies WHERE item_id = ? AND location_id = ?",
                      (t["lost_copy"], t["bin_a"])).fetchone()["id"]
    item_copies.trash_copy(db, gone)
    db.commit()
    assert not db.execute("SELECT 1 FROM item_copies WHERE item_id = ?",
                          (t["seam_only"],)).fetchone()
    return t


def _page(client, location_id):
    resp = client.get(f"/location/{location_id}")
    assert resp.status_code == 200
    return resp.text


def _link(html, testid):
    """(href, text) of one link, or None when the page has no such link."""
    tag = re.search(rf'<a\b[^>]*data-testid="{testid}"[^>]*>(.*?)</a>', html, re.S)
    if tag is None:
        return None
    href = re.search(r'href="([^"]*)"', tag.group(0)).group(1)
    return html_mod.unescape(href), html_mod.unescape(tag.group(1)).strip()


def _numbers(html, testid):
    """(items, copies) as the link spells them."""
    text = _link(html, testid)[1]
    found = re.fullmatch(r"(\d+) items?, (\d+) cop(?:y|ies)", text)
    assert found, text
    return int(found.group(1)), int(found.group(2))


def _browse(client, href):
    """(total, copies) on the Browse page a link opens. Browse prints no
    copies line when the two agree, so the copies are None then."""
    resp = client.get(href)
    assert resp.status_code == 200
    total = int(re.search(r'id="collection-count"[^>]*>\s*\((\d+)\)', resp.text).group(1))
    line = re.search(r'id="copies-here".*?</div>', resp.text, re.S).group(0)
    copies = re.search(r"(\d+) items?, (\d+) cop(?:y|ies) here", line)
    if copies is None:
        return total, None
    assert int(copies.group(1)) == total
    return total, int(copies.group(2))


def _children(html):
    """[(id, label, count)] in page order."""
    listed = re.search(r'<ul[^>]*data-testid="location-children".*?</ul>', html, re.S)
    if listed is None:
        return []
    out = []
    for row in re.findall(r"<li\b.*?</li>", listed.group(0), re.S):
        child = int(re.search(r'data-testid="location-child-(\d+)"', row).group(1))
        href, label = _link(row, f"location-child-{child}")
        assert href == f"/location/{child}"
        count = re.search(rf'data-testid="location-child-count-{child}">(\d+) items?<', row)
        out.append((child, label, int(count.group(1))))
    return out


def _path(html):
    """[(href, label)] of the ancestor links, top first."""
    nav = re.search(r'<nav[^>]*data-testid="location-path".*?</nav>', html, re.S)
    return re.findall(r'href="([^"]*)">([^<]*)</a>', nav.group(0)) if nav else []


def _title(html):
    return html_mod.unescape(
        re.search(r'data-testid="location-title">([^<]*)</h1>', html).group(1))


# --- the numbers ---------------------------------------------------------------

@pytest.fixture(params=["viewer_client", "editor_client", "admin_client"])
def reader(request):
    return request.param, request.getfixturevalue(request.param)


def test_every_number_is_the_one_its_browse_link_shows(reader, tree):
    who, client = reader
    # A viewer misses the private item and its one copy.
    hidden = int(who == "viewer_client")
    expected = {
        "attic": ((0, 0), (5 - hidden, 6 - hidden)),
        "rack": ((1, 1), (5 - hidden, 6 - hidden)),
        "bin_a": ((3 - hidden, 4 - hidden), None),
        "bin_b": ((2, 1), None),
        "office": ((1, 1), None),
    }
    for place, (here, below) in expected.items():
        page = _page(client, tree[place])
        for testid, numbers in (("location-here", here), ("location-below", below)):
            if numbers is None:
                assert _link(page, testid) is None, place
                continue
            href = _link(page, testid)[0]
            assert f"location_filter={tree[place]}" in href
            assert ("include_sublocations=1" in href) is (testid == "location-below")
            total, copies = _browse(client, href)
            assert _numbers(page, testid) == numbers, (place, testid)
            assert total == numbers[0], (place, testid)
            # Equal numbers: Browse leaves its line out, the page shows both.
            assert copies == (None if numbers[0] == numbers[1] else numbers[1]), (place, testid)


def test_every_childs_number_is_the_total_below_it(reader, tree):
    _, client = reader
    seen = {}
    for place in ("attic", "rack"):
        for child, _label, count in _children(_page(client, tree[place])):
            seen[child] = count
            assert _browse(client, f"/browse?location_filter={child}&include_sublocations=1")[0] == count
    assert set(seen) == {tree["rack"], tree["bin_a"], tree["bin_b"]}
    assert all(seen.values())


def test_an_empty_child_shows_zero(admin_client, db, tree):
    empty = locations.create_location(db, "Empty", parent_id=tree["office"])
    db.commit()
    assert _children(_page(admin_client, tree["office"])) == [(empty, "Empty", 0)]


def test_one_snapshot(admin_client, db, tree, monkeypatch):
    """A copy added between two of the page's reads is on the next page (G228)."""
    real = browse_counts.copies_at
    calls = []

    def add_then_count(*args):
        if not calls:
            calls.append(1)
            with get_db() as writer:
                item_id = item_write.insert_item(
                    writer, {"title": "Late", "media_type": "book", "source": "test"})
                item_copies.add_copy(writer, item_id, {"location_id": tree["rack"]})
        return real(*args)

    monkeypatch.setattr(browse_counts, "copies_at", add_then_count)
    first = _page(admin_client, tree["rack"])
    assert calls
    assert (_numbers(first, "location-here"), _numbers(first, "location-below")) == ((1, 1), (5, 6))
    second = _page(admin_client, tree["rack"])
    assert (_numbers(second, "location-here"), _numbers(second, "location-below")) == ((2, 2), (6, 7))


def test_the_overview_refuses_a_connection_with_no_transaction(db, tree):
    with pytest.raises(ValueError):
        location_page.overview(db, tree["rack"])


# --- which ids answer ----------------------------------------------------------


def test_unknown_deleted_and_zero_ids_answer_alike(admin_client, db, tree):
    gone = locations.create_location(db, "Gone")
    db.commit()
    assert admin_client.get(f"/location/{gone}").status_code == 200
    locations.delete_location(db, gone)
    db.commit()
    answers = {(r.status_code, r.text) for r in
               (admin_client.get(f"/location/{i}") for i in (gone, 999999, 0, -1))}
    assert answers == {(404, "Location not found")}


def test_another_librarys_id_answers_as_a_missing_one(two_households):
    client = two_households["client"]
    assert client.get(f"/location/{two_households['h2']['location']}").status_code == 200
    foreign = client.get(f"/location/{two_households['h1']['location']}")
    missing = client.get("/location/999999")
    assert (foreign.status_code, foreign.text) == (missing.status_code, missing.text) == (
        404, "Location not found")


def test_a_renamed_and_moved_box_keeps_its_address(admin_client, db, tree):
    before = _page(admin_client, tree["bin_a"])
    assert _path(before) == [(f"/location/{tree['attic']}", "Attic"),
                             (f"/location/{tree['rack']}", "Rack")]
    assert _title(before) == "Bin A"
    # One book is taken out of the box first: it stays on the rack.
    copy = db.execute(
        "SELECT id, item_id, is_primary FROM item_copies WHERE item_id = ? AND location_id = ?",
        (tree["two_bins"], tree["bin_a"])).fetchone()
    item_copies.relocate_copy(db, copy, tree["rack"])
    locations.update_location(db, tree["bin_a"], "Winter box", parent_id=tree["office"])
    db.commit()
    after = _page(admin_client, tree["bin_a"])
    assert _path(after) == [(f"/location/{tree['office']}", "Office")]
    assert _title(after) == "Winter box"
    assert _numbers(after, "location-here") == (2, 3)
    assert _numbers(_page(admin_client, tree["rack"]), "location-here") == (2, 2)


# --- the tree ------------------------------------------------------------------


def test_children_appear_in_their_set_order(admin_client, db, tree):
    for label, order in (("zebra", 1), ("Apple", 1), ("Last", 2), ("First", 0)):
        locations.create_location(db, label, parent_id=tree["office"], sort_order=order)
    db.commit()
    labels = [label for _, label, _ in _children(_page(admin_client, tree["office"]))]
    assert labels == ["First", "Apple", "zebra", "Last"]


def _incomplete(html):
    return 'data-testid="location-path-incomplete"' in html


def test_a_parent_cycle_still_gives_a_page(admin_client, db, tree):
    # No route can write this; a restored file can hold it.
    db.execute("UPDATE locations SET parent_id = ? WHERE id = ?", (tree["rack"], tree["attic"]))
    db.commit()
    page = _page(admin_client, tree["rack"])
    assert _incomplete(page)
    assert [href for href, _ in _path(page)] == [f"/location/{tree['attic']}"]
    assert sorted(c for c, _, _ in _children(page)) == sorted(
        [tree["attic"], tree["bin_a"], tree["bin_b"]])
    assert _numbers(page, "location-below") == (5, 6)


def test_a_location_that_is_its_own_parent(admin_client, db, tree):
    db.execute("UPDATE locations SET parent_id = id WHERE id IN (?, ?)",
               (tree["rack"], tree["office"]))
    db.commit()
    page = _page(admin_client, tree["rack"])
    assert _incomplete(page) and _path(page) == []
    assert [c for c, _, _ in _children(page)] == [tree["bin_a"], tree["bin_b"]]
    # With nothing else inside, it has no sublocations at all.
    alone = _page(admin_client, tree["office"])
    assert _children(alone) == [] and _link(alone, "location-below") is None


def test_a_missing_parent(admin_client, db, tree):
    db.execute("PRAGMA foreign_keys = OFF")
    db.execute("UPDATE locations SET parent_id = 999999 WHERE id = ?", (tree["attic"],))
    db.commit()
    db.execute("PRAGMA foreign_keys = ON")
    page = _page(admin_client, tree["rack"])
    assert _incomplete(page)
    assert [label for _, label in _path(page)] == ["Attic"]
    assert len(_children(page)) == 2


def test_a_chain_past_the_limit(admin_client, db):
    chain = [locations.create_location(db, "Level 0")]
    for n in range(1, 40):
        chain.append(locations.create_location(db, f"Level {n}", parent_id=chain[-1]))
    db.commit()
    page = _page(admin_client, chain[-1])
    assert _incomplete(page)
    assert len(_path(page)) == locations.MAX_ANCESTORS - 1
    assert _title(page) == "Level 39"
    top = _page(admin_client, chain[0])
    assert not _incomplete(top)
    assert [c for c, _, _ in _children(top)] == [chain[1]]


# --- the actions ---------------------------------------------------------------

ACTIONS = ("browse", "arrange", "shelf-fill", "audit", "edit")


def _actions(html):
    return {a: _link(html, f"location-{a}")[0] for a in ACTIONS if _link(html, f"location-{a}")}


def test_the_actions_each_role_sees(reader, tree):
    who, client = reader
    bin_a = tree["bin_a"]
    everyone = {"browse": f"/browse?location_filter={bin_a}",
                "arrange": f"/locations/{bin_a}/arrange"}
    member = {**everyone, "shelf-fill": f"/shelf-fill?location={bin_a}",
              "audit": f"/scan?mode=inventory&location={bin_a}"}
    expected = {"viewer_client": everyone, "editor_client": member,
                "admin_client": {**member, "edit": "/settings"}}[who]
    assert _actions(_page(client, bin_a)) == expected
    for href in expected.values():
        assert client.get(href, follow_redirects=False).status_code == 200, href
    # Each page this reader is not offered refuses them by itself.
    for action, href in {"shelf-fill": "/shelf-fill", "audit": "/scan", "edit": "/settings"}.items():
        if action not in expected:
            assert client.get(href, follow_redirects=False).status_code in (302, 303, 307, 403), href


def test_without_shelf_fill_its_action_goes_and_audit_stays(editor_client, db, tree):
    set_feature_enabled(db, "shelf_fill", False)
    db.commit()
    actions = _actions(_page(editor_client, tree["bin_a"]))
    assert set(actions) == {"browse", "arrange", "audit"}
    # The route refuses by itself, with a page that says so.
    refused = editor_client.get("/shelf-fill").text
    assert "is turned off on this Shelf" in refused and "shelf-fill-location" not in refused
    assert editor_client.get(actions["audit"], follow_redirects=False).status_code == 200


# --- Shelf Fill and Scan open at the location ----------------------------------

SEEDED = ("/shelf-fill?location=", "/scan?mode=inventory&location=")


def _seed(client, address):
    """The location the page's root is seeded with, or None."""
    resp = client.get(address, follow_redirects=False)
    assert resp.status_code == 200, address[:80]
    found = re.search(r'data-seed-location="([^"]*)"', resp.text)
    return found and found.group(1)


def test_shelf_fill_and_scan_open_at_the_location(editor_client, tree):
    for address in SEEDED:
        assert _seed(editor_client, f"{address}{tree['bin_a']}") == str(tree["bin_a"])


@pytest.mark.parametrize("value", ["999999", "abc", "", "zero-padded", "9" * 5000],
                         ids=["unknown", "text", "empty", "zero-padded", "5000-digits"])
def test_a_location_not_in_the_list_seeds_nothing(editor_client, tree, value):
    if value == "zero-padded":
        value = f"0{tree['bin_a']}"
    for address in SEEDED:
        assert _seed(editor_client, address + value) is None


def test_another_librarys_location_seeds_nothing(two_households):
    client = two_households["client"]
    for address in SEEDED:
        assert _seed(client, f"{address}{two_households['h2']['location']}")
        assert _seed(client, f"{address}{two_households['h1']['location']}") is None


# --- the way in ----------------------------------------------------------------


def test_the_pages_that_link_here(admin_client, db, tree):
    bin_a = tree["bin_a"]
    copy = db.execute("SELECT id FROM item_copies WHERE item_id = ? AND location_id = ?",
                      (tree["two_bins"], bin_a)).fetchone()["id"]
    target = (f"/location/{bin_a}", "Attic / Rack / Bin A")
    settings = admin_client.get("/settings").text
    assert _link(settings, f"location-link-{bin_a}") == target
    arrange = admin_client.get(f"/locations/{bin_a}/arrange").text
    assert _link(arrange, "arrange-location-link") == target
    locate = admin_client.get(f"/item/{tree['two_bins']}/copies/{copy}/locate").text
    assert _link(locate, "locate-location-link") == target
    # The other links there still open Browse.
    assert locate.count(f'href="/browse?location_filter={bin_a}"') == 2


def test_an_item_pages_location_still_opens_browse(admin_client, tree):
    page = admin_client.get(f"/item/{tree['two_bins']}").text
    assert "/browse?location_filter=" in page and 'href="/location/' not in page


# --- printing ------------------------------------------------------------------


def test_who_sees_print_label(reader, tree):
    who, client = reader
    rack = tree["rack"]
    one = _link(_page(client, rack), "location-print-label")
    below = _link(_page(client, rack), "location-print-labels-below")
    if who == "viewer_client":
        assert one is None and below is None
        return
    assert one == (f"/location/{rack}/labels", "Print label")
    assert below == (f"/location/{rack}/labels?below=1", "Print labels for everything below")
    for href, _ in (one, below):
        assert client.get(href, follow_redirects=False).status_code == 200


def test_printing_everything_below_needs_sublocations(editor_client, tree):
    page = _page(editor_client, tree["bin_a"])
    assert _link(page, "location-print-label")
    assert _link(page, "location-print-labels-below") is None
