"""E2E: jigsaw puzzles on a phone (#339): add by hand, scan, edit, filter."""
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import scoped_connect

pytestmark = pytest.mark.e2e

#: A sound barcode that the stand-in for UPC Item DB does not know.
UNKNOWN = "4005556123452"


def _puzzle(live_server, title):
    conn = scoped_connect(live_server["data_dir"] / "shelf.db")
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM items WHERE title = ?", (title,)).fetchone()
    finally:
        conn.close()


def _no_sideways_scroll(pg):
    assert pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0


def test_a_puzzle_from_the_scan_page_to_the_browse_filter(live_server, authed_page):
    pg, url = authed_page, live_server["url"]
    pg.set_viewport_size({"width": 390, "height": 844})

    # Add by hand: the brand and the pieces belong to this type alone.
    pg.goto(f"{url}/scan?add=manual")
    pg.wait_for_load_state("networkidle")
    form = pg.locator('[data-manual-host="panel"] form')
    pieces, brand = form.locator('[name="piece_count"]'), form.locator('[name="publisher"]')
    expect(brand).to_have_attribute("placeholder", "Publisher")
    expect(pieces).to_be_hidden()
    expect(pieces).to_be_disabled()
    form.locator('[name="media_type"]').select_option("puzzle")
    expect(brand).to_have_attribute("placeholder", "Brand")
    expect(form.locator('[name="authors"]')).to_have_attribute("placeholder", "Artist")
    form.locator('[name="title"]').fill("Phone Harbour")
    brand.fill("Trefl")
    pieces.fill("500")
    _no_sideways_scroll(pg)
    form.get_by_role("button", name="Add to Collection").click()
    expect(pg.locator("#scan-results [data-scan-status=added]")).to_contain_text("Phone Harbour")
    row = _puzzle(live_server, "Phone Harbour")
    assert (row["media_type"], row["publisher"], row["piece_count"]) == ("puzzle", "Trefl", 500)

    # Scan with the type picked: no name for the barcode, so the form opens with it.
    pg.goto(f"{url}/scan")
    pg.wait_for_load_state("networkidle")
    pg.locator("#media-type").select_option("puzzle")
    expect(pg.locator("#title-search-input")).to_be_hidden()
    pg.locator("#isbn-input").fill(UNKNOWN)
    pg.locator("#isbn-input").press("Enter")
    card = pg.locator("#scan-results [data-scan-status=not_found]")
    expect(card.locator('[name="isbn"]')).to_have_value(UNKNOWN)
    if not card.locator('[name="title"]').is_visible():
        card.get_by_role("button", name="Add manually").click()
    card.locator('[name="title"]').fill("Phone Windmill")
    card.locator('[name="piece_count"]').fill("1000")
    _no_sideways_scroll(pg)
    card.get_by_role("button", name="Add to Collection").click()
    expect(pg.locator("#scan-results [data-scan-status=added]")).to_contain_text("Phone Windmill")
    row = _puzzle(live_server, "Phone Windmill")
    assert (row["media_type"], row["upc"], row["piece_count"]) == ("puzzle", UNKNOWN, 1000)

    # Edit: the field is there for a puzzle and goes with the type.
    pg.goto(f"{url}/item/{row['id']}/edit")
    pg.wait_for_load_state("networkidle")
    edit = pg.locator('#piece_count')
    expect(edit).to_have_value("1000")
    _no_sideways_scroll(pg)
    edit.fill("2000")
    pg.locator('#item-edit-save').click()
    pg.wait_for_url(re.compile(rf"/item/{row['id']}(\?|$)"))
    expect(pg.get_by_test_id("piece-count")).to_contain_text("2000")
    expect(pg.get_by_role("button", name="Want to Do")).to_be_visible()

    # Browse: the filter finds the one of the two.
    pg.goto(f"{url}/browse")
    pg.wait_for_load_state("networkidle")
    control = pg.get_by_test_id("pieces-filter")
    if not control.is_visible():
        pg.get_by_role("button", name=re.compile("^Filters")).first.click()
    control.select_option("huge")
    grid = pg.locator("#item-grid")
    expect(grid).not_to_contain_text("Phone Harbour")
    expect(grid).to_contain_text("Phone Windmill")
    _no_sideways_scroll(pg)
