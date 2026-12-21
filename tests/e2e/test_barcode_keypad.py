"""The typed-barcode fields open the number pad, with a phone-only toggle.

Scan and Shelf Fill share one per-device choice (`shelf_keypad`). Seeding is
idempotent (G253): the serial run gives every file one server, so the item and
its copy are looked up before they are inserted.
"""
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_quiet, attach_page_guard, insert_item

pytestmark = pytest.mark.e2e

MOBILE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
DESKTOP = {"viewport": {"width": 1280, "height": 800}}

ISBN13 = "9780804429573"
ISBN10 = "080442957X"
COPY_CODE = "SHF-KEYPAD-0001"


def _login(browser, live_server, setup_admin, **ctx_kwargs):
    ctx = browser.new_context(**ctx_kwargs)
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{live_server['url']}/login")
    pg.fill("input[name=username]", setup_admin["username"])
    pg.fill("input[name=password]", setup_admin["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    return ctx, pg


def _seed_held_item(data_dir):
    """An owned book with ISBN-13 `ISBN13` and one copy coded `COPY_CODE`."""
    from app.services.item_copies import insert_copy

    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        row = conn.execute("SELECT id FROM items WHERE isbn = ?", (ISBN13,)).fetchone()
    finally:
        conn.close()
    item_id = row[0] if row else insert_item(
        data_dir, title="Keypad Lookup Book", media_type="book", isbn=ISBN13)
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        if not conn.execute("SELECT 1 FROM item_copies WHERE copy_barcode = ?", (COPY_CODE,)).fetchone():
            insert_copy(conn, {"item_id": item_id, "copy_number": 1, "is_primary": 1,
                               "copy_barcode": COPY_CODE})
            conn.commit()
    finally:
        conn.close()
    return item_id


def _field_mode(pg, field_id):
    return pg.locator(f"#{field_id}").get_attribute("inputmode")


def test_mobile_toggle_switches_persists_and_is_shared(live_server, browser, setup_admin):
    ctx, pg = _login(browser, live_server, setup_admin, **MOBILE)
    try:
        base = live_server["url"]
        pg.goto(f"{base}/scan")
        field = pg.locator("#isbn-input")
        toggle = pg.locator("[data-testid=keypad-toggle]")
        expect(field).to_have_attribute("inputmode", "numeric")
        expect(toggle).to_be_visible()
        expect(toggle).to_have_attribute("aria-pressed", "false")
        expect(toggle).to_have_text("Full keyboard")

        toggle.tap()
        expect(field).to_have_attribute("inputmode", "text")
        expect(toggle).to_have_attribute("aria-pressed", "true")
        expect(toggle).to_have_text("Number pad")
        expect(field).to_be_focused()

        pg.reload()
        expect(pg.locator("#isbn-input")).to_have_attribute("inputmode", "text")
        expect(pg.locator("[data-testid=keypad-toggle]")).to_have_text("Number pad")

        pg.goto(f"{base}/shelf-fill")
        sf_field = pg.locator("#shelf-fill-barcode")
        sf_toggle = pg.locator("[data-testid=keypad-toggle]")
        expect(sf_field).to_have_attribute("inputmode", "text")
        expect(sf_toggle).to_have_attribute("aria-pressed", "true")
        sf_toggle.tap()
        expect(sf_field).to_have_attribute("inputmode", "numeric")
        expect(sf_toggle).to_have_text("Full keyboard")

        pg.goto(f"{base}/scan")
        expect(pg.locator("#isbn-input")).to_have_attribute("inputmode", "numeric")
        assert_page_quiet(pg)
    finally:
        ctx.close()


def test_mobile_lookup_by_typed_isbn10_and_copy_code_leaves_field_empty_and_focused(
    live_server, browser, setup_admin
):
    _seed_held_item(live_server["data_dir"])
    ctx, pg = _login(browser, live_server, setup_admin, **MOBILE)
    ctx.add_init_script("localStorage.setItem('shelf_scan_mode', 'lookup');")
    try:
        pg.goto(f"{live_server['url']}/scan")
        field = pg.locator("#isbn-input")
        toggle = pg.locator("[data-testid=keypad-toggle]")
        toggle.tap()
        expect(field).to_have_attribute("inputmode", "text")

        for typed in (ISBN10, COPY_CODE):
            before = pg.locator("#scan-results .scan-result").count()
            field.fill(typed)
            field.press("Enter")
            expect(pg.locator("#scan-results .scan-result")).to_have_count(before + 1, timeout=10_000)
            first = pg.locator("#scan-results .scan-result").first
            expect(first).to_have_attribute("data-scan-status", "found")
            expect(first).to_contain_text("Keypad Lookup Book")
            expect(field).to_have_value("")
            expect(field).to_be_focused()
        assert_page_quiet(pg)
    finally:
        ctx.close()


@pytest.mark.parametrize("path", ["/scan", "/shelf-fill"])
def test_desktop_hides_the_toggle(live_server, browser, setup_admin, path):
    ctx, pg = _login(browser, live_server, setup_admin, **DESKTOP)
    try:
        pg.goto(f"{live_server['url']}{path}")
        expect(pg.locator("[data-testid=keypad-toggle]")).to_be_hidden()
        assert_page_quiet(pg)
    finally:
        ctx.close()
