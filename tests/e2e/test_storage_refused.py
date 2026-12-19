"""E2E: Scan and Shelf Fill start, and take a scan, when the browser refuses storage.

Two refusals: storage switched off (`window.localStorage` is null) and writes
refused (a full store). A getter that throws is not tested: a browser that does so
also blocks cookies, so nobody can sign in, and Alpine itself does not load.

Each page must load with no page error, and its pickers must still change. The
scan's reply is stubbed: only the page's own handling is under test.
"""
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard
from tests.e2e.test_scan_failures import CODE, shelf_id as shelf_id

pytestmark = pytest.mark.e2e

_OFF = """
Object.defineProperty(window, 'localStorage', { configurable: true, value: null });
"""

_NO_WRITES = """
Storage.prototype.setItem = function () {
    throw new DOMException('The quota has been exceeded.', 'QuotaExceededError');
};
Storage.prototype.removeItem = function () {
    throw new DOMException('The quota has been exceeded.', 'QuotaExceededError');
};
"""

_CARD = '<div class="scan-result" data-testid="stub-card">Stub scan</div>'


@pytest.fixture(params=["off", "writes"])
def refusing(request, live_server, browser, setup_admin):
    """A signed-in page whose storage is refused."""
    ctx = browser.new_context()
    pg = attach_page_guard(ctx.new_page())
    # Sign in first: the refusal would otherwise break the login page's own scripts.
    pg.goto(f"{live_server['url']}/login")
    pg.fill("input[name=username]", setup_admin["username"])
    pg.fill("input[name=password]", setup_admin["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    ctx.add_init_script(_OFF if request.param == "off" else _NO_WRITES)
    try:
        yield pg
        assert_page_clean(pg)
    finally:
        ctx.close()


def _stub(pg, api):
    pg.route(f"**{api}", lambda route: route.fulfill(
        status=200, content_type="text/html", body=_CARD))


def test_scan_starts_scans_and_changes_its_pickers(live_server, refusing, shelf_id):
    pg = refusing
    _stub(pg, "/api/scan")
    pg.goto(f"{live_server['url']}/scan")
    pg.wait_for_load_state("networkidle")
    expect(pg.locator("#isbn-input")).to_be_visible()

    pg.fill("#isbn-input", CODE)
    pg.press("#isbn-input", "Enter")
    expect(pg.locator("[data-testid=stub-card]")).to_have_count(1)

    pg.select_option("#media-type", "book")
    pg.select_option("#location", str(shelf_id))
    expect(pg.locator("#media-type")).to_have_value("book")
    expect(pg.locator("#location")).to_have_value(str(shelf_id))
    pg.get_by_role("button", name="Inventory", exact=True).click()
    expect(pg.locator("#scan-mode")).to_have_value("inventory")


def test_shelf_fill_starts_scans_and_changes_its_pickers(live_server, refusing, shelf_id):
    pg = refusing
    _stub(pg, "/api/shelf-fill/scan")
    pg.goto(f"{live_server['url']}/shelf-fill")
    pg.wait_for_load_state("networkidle")
    pg.select_option("#shelf-fill-location", str(shelf_id))
    pg.select_option("#shelf-fill-media-type", "book")
    expect(pg.locator("#shelf-fill-location")).to_have_value(str(shelf_id))
    expect(pg.locator("#shelf-fill-media-type")).to_have_value("book")

    pg.fill("#shelf-fill-barcode", CODE)
    pg.press("#shelf-fill-barcode", "Enter")
    expect(pg.locator("[data-testid=stub-card]")).to_have_count(1)
