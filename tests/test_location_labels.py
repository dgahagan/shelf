"""`/location/{id}/labels`: QR labels for one place, or for all below it.

The drawing is checked here by its size and by what is passed to it; the codes
are decoded in the browser tests. Writes are committed before the request (G48).
"""

import html as html_mod
import re
from urllib.parse import parse_qs, urlsplit

import pytest

from app.database import set_setting
from app.features import set_feature_enabled
from app.services import copy_labels, location_labels, locations
from tests.test_label_sheet_layout import LayoutForm
from tests.test_labels_page import _href, _labels

ADDRESS = "https://shelf.example:8443"
STOCKS = ("avery5160", "averyl7160")


@pytest.fixture
def address(db):
    set_setting(db, "public_address", ADDRESS)
    db.commit()
    return ADDRESS


@pytest.fixture
def tree(db):
    """House / (Garage, attic / (Bin 2, Bin 1)), in that set order, and a Shed."""
    t = {"house": locations.create_location(db, "House")}
    t["attic"] = locations.create_location(db, "attic", parent_id=t["house"], sort_order=2)
    t["garage"] = locations.create_location(db, "Garage", parent_id=t["house"], sort_order=1)
    t["bin1"] = locations.create_location(db, "Bin 1", parent_id=t["attic"], sort_order=5)
    t["bin2"] = locations.create_location(db, "Bin 2", parent_id=t["attic"], sort_order=4)
    t["shed"] = locations.create_location(db, "Shed")
    db.commit()
    return t


@pytest.fixture
def drawn(monkeypatch):
    """Every address the page passes to the encoder."""
    real, seen = location_labels.qr_svg, []

    def spy(url):
        seen.append(url)
        return real(url)

    monkeypatch.setattr(location_labels, "qr_svg", spy)
    return seen


def _sheet(client, location_id, **params):
    resp = client.get(f"/location/{location_id}/labels", params=params)
    assert resp.status_code == 200
    return resp.text


def _ids(text):
    return [int(i) for i in _labels(text)]


def _has(text, testid):
    return f'data-testid="{testid}"' in text


def _count(text):
    """(labels in all, labels on this page) as the page says them."""
    line = re.search(r'data-testid="location-labels-count">(\d+) labels? in all, (\d+) on this page<', text)
    return int(line.group(1)), int(line.group(2))


def _many(db, n):
    root = locations.create_location(db, "Store")
    below = [locations.create_location(db, f"Box {i:03}", parent_id=root) for i in range(n)]
    db.commit()
    return root, below


# --- the code ------------------------------------------------------------------


def test_a_short_address_gives_a_37_module_box():
    svg = location_labels.qr_svg(f"{ADDRESS}/location/7")
    assert svg.startswith("<svg") and 'viewBox="0 0 37 37"' in svg
    assert "width=" not in svg.split(">")[0]  # the page's CSS sizes it


@pytest.mark.parametrize("length,fits", [(180, True), (181, False), (3000, False)],
                         ids=["fits", "modules-too-small", "past-capacity"])
def test_an_address_too_long_gives_no_code(length, fits):
    url = (ADDRESS + "/" + "a" * length)[:length]
    svg = location_labels.qr_svg(url)
    assert (svg is not None) is fits
    if fits:  # the next size up is 65 modules: under 0.33 mm each at 21 mm
        assert 'viewBox="0 0 61 61"' in svg


def test_the_code_holds_numbers_and_no_data(editor_client, db, address):
    name = """Box "><script>alert('x')</script>"""
    place = locations.create_location(db, name)
    db.commit()
    text = _sheet(editor_client, place)
    svg = re.search(r'data-qr[^>]*>(<svg.*?</svg>)', text, re.S).group(1)
    assert "shelf.example" not in svg and "script" not in svg and "alert" not in svg
    assert re.fullmatch(r'<svg viewBox="[\d ]+" class="segno"><path class="qrline" '
                        r'stroke="#000" d="[Mmh\d. -]+"/></svg>', svg)
    assert name not in text and "<script>alert" not in text
    assert 'aria-label="QR code for Box &#34;&gt;&lt;script&gt;' in text


def test_an_address_too_long_for_a_code_prints_as_text(editor_client, tree, address, monkeypatch):
    monkeypatch.setattr("app.config.BASE_PATH", "/" + "p" * 250)
    text = _sheet(editor_client, tree["shed"])
    assert _ids(text) == [tree["shed"]] and "data-qr" not in text
    assert "Address too long to print as a code" in text
    assert f"{ADDRESS}/{'p' * 250}/location/{tree['shed']}" in text


# --- what the codes hold -------------------------------------------------------


def test_the_code_is_the_public_address_and_the_locations_page(editor_client, tree, address, drawn):
    text = _sheet(editor_client, tree["attic"], below="1")
    assert drawn == [f"{ADDRESS}/location/{tree[p]}" for p in ("attic", "bin2", "bin1")]
    assert f'data-testid="location-labels-carried">{ADDRESS}<' in text


def test_the_code_holds_the_base_path(editor_client, tree, address, drawn, with_base_path):
    text = _sheet(editor_client, tree["shed"])
    assert drawn == [f"{ADDRESS}{with_base_path}/location/{tree['shed']}"]
    assert f'data-testid="location-labels-carried">{ADDRESS}{with_base_path}<' in text
    assert LayoutForm(text).attrs["action"] == f"{with_base_path}/location/{tree['shed']}/labels"
    assert _href_by(text, "labels-sheet-back") == f"{with_base_path}/location/{tree['shed']}"


def _href_by(text, testid):
    tag = re.search(rf'<a\b[^>]*data-testid="{testid}"[^>]*>', text).group(0)
    return html_mod.unescape(re.search(r'href="([^"]*)"', tag).group(1))


# --- which labels --------------------------------------------------------------


def test_one_location_gives_its_own_label(editor_client, tree, address):
    text = _sheet(editor_client, tree["attic"])
    assert _ids(text) == [tree["attic"]]
    assert _count(text) == (1, 1)
    assert 'class="label-name">attic<' in text
    assert 'class="label-path">House / attic<' in text


def test_a_top_level_location_prints_its_name_once(editor_client, tree, address):
    text = _sheet(editor_client, tree["shed"])
    assert 'class="label-name">Shed<' in text
    assert 'class="label-path"' not in text


def test_below_gives_the_subtree_in_tree_order(editor_client, tree, address):
    order = [tree[p] for p in ("house", "garage", "attic", "bin2", "bin1")]
    text = _sheet(editor_client, tree["house"], below="1")
    assert _ids(text) == order
    assert _count(text) == (5, 5)


@pytest.mark.parametrize("value", ["yes", "0", "", "11"])
def test_only_below_1_widens(editor_client, tree, address, value):
    text = _sheet(editor_client, tree["house"], below=value)
    assert _ids(text) == [tree["house"]]
    assert "below" not in LayoutForm(text).fields


def test_a_parent_cycle_prints_each_place_once(editor_client, db, tree, address):
    # No route can write this; a restored file can hold it.
    db.execute("UPDATE locations SET parent_id = ? WHERE id = ?", (tree["attic"], tree["house"]))
    db.commit()
    text = _sheet(editor_client, tree["attic"], below="1")
    assert _ids(text) == [tree[p] for p in ("attic", "house", "garage", "bin2", "bin1")]


def test_a_chain_deeper_than_the_recursion_limit(db):
    root = locations.create_location(db, "L")
    scope = db.execute("SELECT household_id FROM locations WHERE id = ?", (root,)).fetchone()[0]
    ids = [root]
    for n in range(1500):
        ids.append(db.execute(
            "INSERT INTO locations (name, label, parent_id, sort_order, household_id) "
            "VALUES (?, ?, ?, 0, ?)", (f"L{n}", f"L{n}", ids[-1], scope)).lastrowid)
    assert [row["id"] for row in locations.subtree(db, root)] == ids


def test_the_subtree_of_an_unknown_id_is_empty(db, tree):
    assert locations.subtree(db, 999999) == []


# --- the sheet -----------------------------------------------------------------


@pytest.mark.parametrize("stock", STOCKS)
def test_the_rendered_links_reach_every_label_once(editor_client, db, address, stock):
    root, below = _many(db, 301)  # 302 labels with the room itself
    pages = [_sheet(editor_client, root, below="1", preset=stock, start="5")]
    while _has(pages[-1], "labels-sheet-next"):
        assert len(pages) < 5
        url = _href(pages[-1], "labels-sheet-next")
        query = parse_qs(urlsplit(url).query)
        assert (query["below"], query["preset"], query["start"]) == (["1"], [stock], ["5"])
        pages.append(editor_client.get(url).text)
    assert [len(_ids(p)) for p in pages] == [300, 2]
    assert sum((_ids(p) for p in pages), []) == [root, *below]
    # The count on each page is what all of them print together.
    assert [_count(p) for p in pages] == [(302, 300), (302, 2)]
    # The start position is for the first sheet only.
    assert [p.count("data-label-blank") for p in pages] == [4, 0]
    back = editor_client.get(_href(pages[-1], "labels-sheet-prev")).text
    assert _ids(back) == _ids(pages[0]) and not _has(back, "labels-sheet-prev")


def test_exactly_the_cap_has_no_next_page(editor_client, db, address):
    root, _ = _many(db, copy_labels.SHEET_CAP - 1)
    text = _sheet(editor_client, root, below="1")
    assert len(_ids(text)) == copy_labels.SHEET_CAP
    assert not _has(text, "labels-sheet-next")


def test_changing_the_stock_keeps_the_places(editor_client, tree, address):
    first = _sheet(editor_client, tree["house"], below="1")
    form = LayoutForm(first)
    assert form.attrs["action"] == f"/location/{tree['house']}/labels"
    assert form.fields == {"below": "1", "preset": "avery5160", "start": "1"}
    changed = editor_client.get(form.attrs["action"],
                                params={**form.fields, "preset": "averyl7160"}).text
    assert _ids(changed) == _ids(first) and len(_ids(first)) == 5
    assert "size: A4" in changed


# --- the address ---------------------------------------------------------------


@pytest.mark.parametrize("who", ["admin_client", "editor_client"])
def test_without_an_address_nothing_prints(request, tree, drawn, who):
    text = _sheet(request.getfixturevalue(who), tree["house"], below="1")
    assert _labels(text) == [] and drawn == []
    assert "data-print-page" not in text and "data-sheet" not in text
    empty = re.search(r'data-testid="labels-sheet-empty">(.*?)</p>', text, re.S).group(1)
    assert "Labels cannot be printed yet" in empty
    if who == "admin_client":
        assert 'href="/settings"' in empty and "Settings → Library → Public address" in empty
        assert "Ask a server admin" not in empty
    else:
        assert "Ask a server admin" in empty and "href" not in empty


@pytest.mark.parametrize("value,warned", [
    ("http://localhost:18888", True), ("https://127.0.0.1", True),
    ("http://192.168.0.10:18888", False), (ADDRESS, False),
])
def test_an_address_for_this_device_only_is_warned_about(editor_client, db, tree, value, warned):
    set_setting(db, "public_address", value)
    db.commit()
    text = _sheet(editor_client, tree["shed"])
    assert f'data-testid="location-labels-carried">{value}<' in text
    assert "Check that it is right before you print" in text
    assert _has(text, "location-labels-this-device") is warned
    assert "data-print-page" in text and _ids(text) == [tree["shed"]]


# --- who, and which ids --------------------------------------------------------


def test_a_viewer_is_refused(viewer_client, tree, address, drawn):
    resp = viewer_client.get(f"/location/{tree['shed']}/labels", follow_redirects=False)
    assert resp.status_code in (303, 403)
    assert _labels(resp.text) == [] and drawn == []


def test_unknown_and_deleted_ids_answer_alike(editor_client, db, tree, address):
    gone = tree["shed"]
    locations.delete_location(db, gone)
    db.commit()
    answers = {(r.status_code, r.text) for r in
               (editor_client.get(f"/location/{i}/labels") for i in (gone, 999999, 0, -1))}
    assert answers == {(404, "Location not found")}


def test_another_librarys_id_answers_as_a_missing_one(two_households):
    client = two_households["client"]
    assert client.get(f"/location/{two_households['h2']['location']}/labels").status_code == 200
    foreign = client.get(f"/location/{two_households['h1']['location']}/labels")
    assert (foreign.status_code, foreign.text) == (404, "Location not found")


def test_the_sheet_needs_no_collector_tools(editor_client, db, tree, address):
    labels_page = editor_client.get("/labels").text
    assert f'href="/location/{tree["bin1"]}/labels"' in labels_page
    set_feature_enabled(db, "collector", False)
    db.commit()
    assert 'data-testid="labels-assign"' not in editor_client.get("/labels").text
    assert _ids(_sheet(editor_client, tree["shed"])) == [tree["shed"]]
