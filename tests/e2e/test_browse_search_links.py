"""The custom links under a Browse search follow what is typed (#334)."""

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import insert_item

pytestmark = pytest.mark.e2e


@pytest.fixture
def browse(live_server, authed_page):
    """Browse with one link saved through the card, and the card emptied again after."""
    insert_item(live_server["data_dir"], title="Linkprobe", media_type="book", isbn="9780009980138")

    def save(name, address):
        authed_page.goto(f"{live_server['url']}/settings?section=library")
        authed_page.locator("#custom_link_name_1").fill(name)
        authed_page.locator("#custom_link_url_1").fill(address)
        with authed_page.expect_navigation():   # a saved card reloads the page
            authed_page.locator("#custom-links-save").click()
        expect(authed_page.locator("#custom_link_name_1")).to_have_value(name)

    save("City Library", "https://library.example/search?q={query}")
    authed_page.goto(f"{live_server['url']}/browse")
    yield authed_page
    save("", "")
    authed_page.evaluate("() => sessionStorage.removeItem('shelf-browse-qs')")


def _search(page, text):
    box = page.locator("[data-testid=search-input]:visible")
    with page.expect_response(lambda r: "/api/search" in r.url):
        box.click()
        box.press("ControlOrMeta+a")
        box.press_sequentially(text) if text else box.press("Delete")


def test_the_line_follows_the_search(browse):
    line = browse.get_by_test_id("search-links")
    expect(browse.locator("#item-grid")).to_contain_text("Linkprobe")
    expect(line).to_have_count(0)
    _search(browse, "linkprobe")
    expect(line).to_contain_text("Look up \u201clinkprobe\u201d:")
    _search(browse, "zz & nothing")   # no result, and still there
    link = line.get_by_role("link", name="City Library")
    expect(link).to_have_attribute("href", "https://library.example/search?q=zz%20%26%20nothing")
    expect(link).to_have_attribute("target", "_blank")
    _search(browse, "")
    expect(line).to_have_count(0)
