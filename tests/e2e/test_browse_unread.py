"""E2E: Browse's Status filter offers Unread (#367).

One path through the page: the word follows the type, the chip and the address
name the choice, and a saved search and Surprise me keep to it. The phone runs
under a base path and in the light theme, the desktop at the root and in the dark.
"""
import re

import httpx
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _boot_server,
    _run_setup_wizard,
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
)
from tests.e2e.test_browse_stale_filters import _chips, _open_filter_row

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize("width, scheme, prefix", [
    pytest.param(1280, "dark", "", id="desktop-dark"),
    pytest.param(390, "light", "/ingress/test", id="phone-light-base-path"),
])
def test_find_what_i_have_not_read(browser, upc_stub, width, scheme, prefix):
    with _boot_server({"SHELF_BASE_PATH": prefix}, clear_env=("SHELF_I18N",),
                      upc_stub_url=upc_stub["url"], mount=prefix,
                      target="tests.e2e.prefix_app:app" if prefix else "app.main:app") as server:
        base = server["url"]
        credentials = _run_setup_wizard(browser, base)
        for title, fields in {
            "Unrpick Plain": {}, "Unrpick Wanted": {"reading_status": "want_to_read"},
            "Unrpick Done": {"reading_status": "read"},
            "Unrpick Film": {"media_type": "dvd"}, "Unrpick Album": {"media_type": "cd"},
        }.items():
            insert_item(server["data_dir"], title=title, **fields)
        ctx = browser.new_context(viewport={"width": width, "height": 844}, color_scheme=scheme)
        pg = attach_page_guard(ctx.new_page())
        pg.goto(f"{base}/login")
        pg.fill("input[name=username]", credentials["username"])
        pg.fill("input[name=password]", credentials["password"])
        pg.click("button[type=submit]")
        pg.wait_for_url(f"{base}/", timeout=10_000)

        pg.goto(f"{base}/browse")
        _open_filter_row(pg)
        status = pg.get_by_role("combobox", name="Status", exact=True)
        unread = status.locator("option[value='unread']")
        grid = pg.locator("#item-grid")

        def choose(control, value):
            with pg.expect_response(lambda r: "/api/search" in r.url):
                control.select_option(value)

        expect(unread).to_have_text("Not started (3)")
        choose(status, "unread")
        expect(_chips(pg)).to_have_text([re.compile("Status: Not started")])
        expect(grid).to_contain_text("Unrpick Film")
        expect(grid).to_contain_text("Unrpick Wanted")
        expect(grid).not_to_contain_text("Unrpick Album")
        expect(grid).not_to_contain_text("Unrpick Done")
        assert "reading_status=unread" in pg.url

        kind = pg.locator('select[name="media_type_filter"]')
        choose(kind, "dvd")
        expect(unread).to_have_text("Unwatched (1)")
        choose(kind, "book")
        expect(unread).to_have_text("Unread (2)")
        expect(status).to_have_value("unread")
        expect(_chips(pg).filter(has_text="Status: Unread")).to_be_visible()
        expect(pg.get_by_role("button", name="Remove filter: Status: Unread")).to_be_visible()
        assert pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0

        pg.get_by_test_id("saved-searches-button").click()
        pg.locator("#saved-search-name").fill("Next book")
        pg.get_by_test_id("saved-searches-save").click()
        saved = pg.locator('[data-testid^="saved-search-link-"]').filter(has_text="Next book")
        expect(saved).to_be_visible()
        expect(pg.locator(".htmx-added")).to_have_count(0)
        pg.evaluate("() => sessionStorage.clear()")
        pg.goto(f"{base}/browse")
        pg.get_by_test_id("saved-searches-button").click()
        saved.click()
        expect(_chips(pg).filter(has_text="Status: Unread")).to_be_visible()
        expect(grid).to_contain_text("Unrpick Plain")
        expect(grid).not_to_contain_text("Unrpick Done")

        with pg.expect_navigation(url=re.compile(r"/item/\d+")):
            pg.get_by_test_id("browse-random").click()
        expect(pg.locator("h1")).to_have_text(re.compile("Unrpick (Plain|Wanted)"))
        assert_page_quiet(pg)
        assert_page_clean(pg)
        ctx.close()
        if prefix:
            assert httpx.get(server["origin"] + "/__report").json() == {"escaped": [], "not_found": []}
