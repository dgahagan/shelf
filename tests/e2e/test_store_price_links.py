"""E2E: the links from Store Mode to a shop's used prices.

"Offline" also cuts the server off, because `set_offline` does not stop the
service worker's own requests (G243). No test here lets a request reach eBay.
"""
import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard, assert_page_clean, attach_page_guard, insert_item,
)
from tests.e2e.test_sign_out import _cuttable
from tests.e2e.test_store_pwa import _login, _scan, _wait_for_sw_control

pytestmark = pytest.mark.e2e

FILM_UPC12 = "071234500017"
FILM_EAN = "0" + FILM_UPC12
OTHER_EAN = "5012345600017"
MISREAD = "5012345600018"
BOOK_ISBN = "9780999900413"
NO_TITLE_ISBN = "9780999900420"
SOLD = "https://www.ebay.com/sch/i.html?LH_Sold=1&LH_Complete=1&_nkw="


@pytest.fixture
def shop(server_factory, browser):
    """A server of this file's own, because the links are a setting of the server."""
    server = server_factory()
    admin = _run_setup_wizard(browser, server["url"])
    data = server["data_dir"]
    insert_item(data, title="Zfast & Zloud?", media_type="dvd", upc=FILM_EAN)
    insert_item(data, title="Zprice Book", isbn=BOOK_ISBN, owned=0, wishlisted=True)
    insert_item(data, title=f"Unknown — ISBN {NO_TITLE_ISBN}", isbn=NO_TITLE_ISBN, owned=0, wishlisted=True)
    return server, admin


def _open(server, ctx, admin):
    pg = _login(server, ctx, admin)
    pg.goto(f"{server['url']}/settings?tab=library#price_links_ebay_host")
    pg.locator("#price_links_ebay_host").select_option("ebay.com")
    with pg.expect_navigation(url=f"{server['url']}/settings"):
        pg.click("#price-links-save")
    pg.locator("#custom_link_name_1").fill("CeX")
    pg.locator("#custom_link_url_1").fill("https://shop.example/?q={barcode}")
    with pg.expect_navigation(url=f"{server['url']}/settings"):
        pg.click("#custom-links-save")
    pg.goto(f"{server['url']}/store")
    expect(pg.get_by_test_id("status-line")).to_contain_text("titles cached", timeout=10_000)
    return pg


def _expect_links(box, *links):
    """Exactly these (name, address) pairs, in order."""
    shown = box.locator("a")
    expect(shown).to_have_text([name for name, _ in links])
    for n, (_, url) in enumerate(links):
        expect(shown.nth(n)).to_have_attribute("href", url)


def _by_code(code):
    return ("eBay sold, by barcode", SOLD + code), ("CeX", f"https://shop.example/?q={code}")


def test_the_links_work_where_the_phone_cannot_reach_shelf(shop, browser):
    server, admin = shop
    with _cuttable(server) as (hop, cut):
        ctx = browser.new_context(locale="en-US", viewport={"width": 390, "height": 844})
        asked = []
        ctx.route(re.compile(r"^https://"), lambda route: (
            asked.append(route.request), route.fulfill(body="<title>sold</title>", content_type="text/html")))
        try:
            pg = _open(hop, ctx, admin)
            _wait_for_sw_control(pg)
            cut()
            pg.reload()
            expect(pg.get_by_test_id("status-line")).to_contain_text("titles cached", timeout=10_000)
            card, search = pg.get_by_test_id("price-links"), pg.get_by_test_id("title-price-links")
            expect(card).to_be_hidden()
            expect(search).to_be_hidden()

            by_barcode, cex = _by_code(FILM_UPC12)
            for code in (FILM_EAN, FILM_UPC12):
                _scan(pg, code)
                expect(pg.locator("#verdict-label")).to_have_text("OWNED")
                _expect_links(card, by_barcode,
                              ("eBay sold, by title", SOLD + "Zfast%20%26%20Zloud%3F"), cex)
            _scan(pg, OTHER_EAN)  # not in the library, so there is no title to search for
            _expect_links(card, *_by_code(OTHER_EAN))
            _scan(pg, BOOK_ISBN)
            by_barcode, cex = _by_code(BOOK_ISBN)
            _expect_links(card, by_barcode, ("eBay sold, by title", SOLD + "Zprice%20Book"), cex)
            _scan(pg, NO_TITLE_ISBN)
            _expect_links(card, *_by_code(NO_TITLE_ISBN))
            _scan(pg, MISREAD)
            expect(card).to_be_hidden()

            pg.get_by_test_id("title-search").fill(" heat blu-ray ")
            expect(pg.get_by_test_id("title-search-note")).to_contain_text("No title on this device matches")
            _expect_links(search, ("eBay sold, by title", SOLD + "heat%20blu-ray"))
            assert pg.evaluate("document.documentElement.scrollWidth") <= 390

            # Nothing leaves the page until a link is opened, in a tab of its own.
            assert asked == []
            with ctx.expect_page() as opened:
                search.locator("a").click()
            tab = attach_page_guard(opened.value)
            expect(tab).to_have_title("sold")
            assert [r.url for r in asked] == [SOLD + "heat%20blu-ray"]
            assert "referer" not in asked[0].all_headers()
            assert tab.evaluate("window.opener") is None
            expect(pg.get_by_test_id("title-search")).to_have_value(" heat blu-ray ")

            ctx.set_offline(True)
            expect(search).to_have_text(re.compile(r"These links need a connection\."))
            expect(search.locator("a")).to_have_count(0)
            ctx.set_offline(False)
            expect(search.locator("a")).to_have_count(1)
            assert_page_clean(pg)
        finally:
            ctx.close()


@pytest.mark.parametrize("scanned, sent", [
    ("977123456700305", "9771234567003"),        # a magazine and its issue
    (FILM_UPC12 + "00111", FILM_UPC12),          # an American comic
    (OTHER_EAN + "51999", OTHER_EAN),
    (MISREAD + "51999", MISREAD + "51999"),      # no code in it, so nothing is cut off
    ("0999900412", BOOK_ISBN),
    ("0999900414", "0999900414"),                # not an ISBN-10
])
def test_a_shop_gets_the_code_it_lists(shop, browser, scanned, sent):
    server, admin = shop
    ctx = browser.new_context(locale="en-US", service_workers="block")
    try:
        pg = _open(server, ctx, admin)
        pg.route("**/api/store/queue", lambda route: route.fulfill(json={"results": []}))
        _scan(pg, scanned)
        row = pg.get_by_test_id("price-links")
        expect(row.locator("a").first).to_have_attribute("href", SOLD + sent)
        expect(row).to_contain_text("Look it up:")  # CeX is here, and need not be about prices
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_half_an_emoji_in_the_search_does_not_stop_the_page(shop, browser):
    server, admin = shop
    ctx = browser.new_context(locale="en-US", service_workers="block")
    try:
        pg = _open(server, ctx, admin)
        search = pg.get_by_test_id("title-search")
        for half in (r"\ud83d", r"\ude00\ude00"):
            search.evaluate(f"el => {{ el.value = 'heat {half}\\u{{1F600}}'; el.dispatchEvent(new Event('input')); }}")
            links = pg.get_by_role("group", name="Search your titles").locator("a")
            expect(links).to_have_attribute("href", SOLD + "heat%20%F0%9F%98%80")
        _scan(pg, FILM_EAN)
        expect(pg.locator("#verdict-title")).to_have_text("Zfast & Zloud?")
        expect(pg.get_by_role("group", name="Zfast & Zloud?").locator("a")).to_have_count(3)
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_the_script_runs_on_an_older_page_and_with_an_older_list(shop, browser):
    server, admin = shop
    ctx = browser.new_context(locale="en-US", service_workers="block")
    try:
        pg = _open(server, ctx, admin)
        # The list as an older store.js kept it, with the list on the server out of reach.
        pg.evaluate("""() => {
            const key = Object.keys(localStorage).find(k => k.startsWith('shelf-store-data'));
            const data = JSON.parse(localStorage.getItem(key));
            delete data.price_links;
            localStorage.setItem(key, JSON.stringify(data));
        }""")
        pg.route("**/api/store/data", lambda route: route.fulfill(status=500))
        pg.reload()
        expect(pg.get_by_test_id("status-line")).to_contain_text("titles cached", timeout=10_000)
        _scan(pg, FILM_EAN)
        expect(pg.locator("#verdict-label")).to_have_text("OWNED")
        expect(pg.get_by_test_id("price-links")).to_be_hidden()
        pg.unroute("**/api/store/data")

        def old_page(route):
            body, n = re.subn(r'<p id="(title-)?price-links".*?</p>', "", route.fetch().text(), flags=re.S)
            assert n == 2
            route.fulfill(body=body, content_type="text/html")

        pg.route("**/store", old_page)
        pg.reload()
        expect(pg.get_by_test_id("status-line")).to_contain_text("titles cached", timeout=10_000)
        assert pg.locator("[data-price-list]").count() == 0
        _scan(pg, FILM_EAN)
        expect(pg.locator("#verdict-label")).to_have_text("OWNED")
        pg.get_by_test_id("title-search").fill("zprice")
        expect(pg.locator("#title-results li")).to_have_count(1)
        assert_page_clean(pg)
    finally:
        ctx.close()
