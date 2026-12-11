"""The not_found card's "Save anyway" and the duplicate card's "Another copy",
clicked in a real browser: both are htmx buttons whose request is assembled
from attributes (hx-vals, hx-include), which only a browser exercises."""

import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import insert_item
from tests.e2e.test_scan import _INJECT, _render_card, _watch_csp_violations

pytestmark = pytest.mark.e2e


def _query(live_server, sql, params=()):
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def test_save_anyway_files_the_code_tagged_unresolved(live_server, authed_page):
    csp = _watch_csp_violations(authed_page)
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")
    card = _render_card(status="not_found", isbn="9783849005351", media_type="book",
                        message="Not found — add manually below", preview_cover=None, locations=[])
    authed_page.evaluate(_INJECT, card)

    authed_page.get_by_test_id("save-unresolved").click()
    expect(authed_page.locator('#scan-results [data-scan-status="added"]')).to_have_count(1)
    rows = _query(live_server, "SELECT i.title, t.name FROM items i JOIN item_tags it ON it.item_id = i.id "
                               "JOIN tags t ON t.id = it.tag_id WHERE i.isbn = '9783849005351'")
    assert rows == [("9783849005351", "Unresolved")]
    assert csp == []


_INJECT_SHELF_FILL = """(html) => {
    const el = document.getElementById('shelf-fill-results');
    el.innerHTML = html;
    htmx.process(el);
}"""


def _location(live_server, name):
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        cur = conn.execute("INSERT INTO locations (name) VALUES (?)", (name,))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def test_save_anyway_on_scan_files_at_the_selected_location(live_server, authed_page):
    isbn = "9783849005368"
    loc = _location(live_server, "Scan Unresolved Shelf")
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")
    authed_page.select_option("#location", str(loc))
    card = _render_card(status="not_found", isbn=isbn, media_type="book",
                        message="Not found — add manually below", preview_cover=None, locations=[])
    authed_page.evaluate(_INJECT, card)

    authed_page.get_by_test_id("save-unresolved").click()
    expect(authed_page.locator('#scan-results [data-scan-status="added"]')).to_have_count(1)
    assert _query(live_server, "SELECT location_id FROM items WHERE isbn = ?", (isbn,)) == [(loc,)]


def test_save_anyway_on_shelf_fill_files_at_the_shelf(live_server, authed_page):
    isbn = "9783849005375"
    shelf = _location(live_server, "Shelf Fill Unresolved Shelf")
    authed_page.goto(f"{live_server['url']}/shelf-fill")
    authed_page.wait_for_load_state("networkidle")
    authed_page.select_option("#shelf-fill-location", str(shelf))
    card = _render_card(status="not_found", isbn=isbn, media_type="book",
                        message="Not found — add manually below", preview_cover=None, locations=[])
    authed_page.evaluate(_INJECT_SHELF_FILL, card)

    authed_page.get_by_test_id("save-unresolved").click()
    expect(authed_page.locator('#shelf-fill-results [data-scan-status="added"]')).to_have_count(1)
    assert _query(live_server, "SELECT location_id FROM items WHERE isbn = ?", (isbn,)) == [(shelf,)]


def test_another_copy_adds_a_second_copy(live_server, authed_page):
    item_id = insert_item(live_server["data_dir"], title="Feedback Duplicate", isbn="9783960935407")
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")
    card = _render_card(status="duplicate", isbn="9783960935407", title="Feedback Duplicate",
                        item_id=item_id, media_type="book", owned=True)
    authed_page.evaluate(_INJECT, card)

    authed_page.get_by_test_id("scan-add-copy").click()
    expect(authed_page.locator('#scan-results [data-scan-status="copy_added"]')).to_have_count(1)
    assert _query(live_server, "SELECT COUNT(*) FROM item_copies WHERE item_id = ?", (item_id,)) == [(2,)]
