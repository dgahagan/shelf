"""Native sheet layout controls keep their exact selection with or without JS.

Every browser page uses the native error guard and real authenticated session.
"""

from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard
from tests.e2e.test_labels import _insert_location, _seed_copies

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize("size", [(1280, 800), (390, 844)], ids=["desktop", "phone"])
@pytest.mark.parametrize("javascript", [True, False], ids=["js", "no-js"])
def test_sheet_layout_native_form_preserves_item_and_print_geometry(live_server, browser, authed_page, size, javascript):
    data = live_server["data_dir"]
    suffix = f"{size[0]}-{int(javascript)}"
    codes = [f"LAY-{suffix}-A", f"LAY-{suffix}-B"]
    location = _insert_location(data, f"Layout {size[0]} {javascript}")
    item = _seed_copies(data, f"Layout book {size[0]} {javascript}", None, location,
                        codes)
    _seed_copies(data, f"Unselected book {size[0]} {javascript}", None, location, [f"OFF-{suffix}"])
    context = browser.new_context(viewport={"width": size[0], "height": size[1]},
                                  java_script_enabled=javascript,
                                  storage_state=authed_page.context.storage_state())
    try:
        page = attach_page_guard(context.new_page())
        page.goto(f"{live_server['url']}/labels/sheet?item_id={item}")
        form = page.locator("#labels-sheet-layout")
        expect(form).to_be_visible()
        form.get_by_label("Label sheet", exact=True).select_option("averyl7160")
        form.get_by_label("Start at label", exact=True).fill("5")
        with page.expect_navigation(wait_until="domcontentloaded"):
            form.get_by_role("button", name="Update sheet", exact=True).click()
        assert parse_qs(urlsplit(page.url).query) == {
            "item_id": [str(item)], "preset": ["averyl7160"], "start": ["5"],
        }
        assert page.locator("[data-label]").evaluate_all("els => els.map(el => el.dataset.label)") == codes
        assert page.locator("[data-label-blank]").count() == 4
        expect(page.get_by_label("Label sheet", exact=True)).to_have_value("averyl7160")
        expect(page.get_by_label("Start at label", exact=True)).to_have_value("5")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        width = page.locator(".label-sheet").first.evaluate("el => parseFloat(getComputedStyle(el).width)")
        assert abs(width - 210 * 96 / 25.4) < 0.5
        page.emulate_media(media="print")
        expect(form).not_to_be_visible()
        expect(page.locator("[data-label]").first).to_be_visible()
        assert_page_clean(page)
    finally:
        context.close()


def test_explicit_sheet_layout_is_not_replaced_by_remembered_defaults(live_server, authed_page):
    page = authed_page
    page.goto(f"{live_server['url']}/labels")
    page.evaluate("localStorage.setItem('shelf-label-preset', 'avery5160'); localStorage.setItem('shelf-label-start', '30')")
    page.goto(f"{live_server['url']}/labels/sheet?item_id=999999999&preset=averyl7160&start=4")
    preset = page.get_by_label("Label sheet", exact=True)
    start = page.get_by_label("Start at label", exact=True)
    expect(preset).to_have_value("averyl7160")
    expect(start).to_have_value("4")
    expect(start).to_have_attribute("max", "21")
    preset.select_option("avery5160")
    expect(start).to_have_attribute("max", "30")
    start.fill("30")
    preset.select_option("averyl7160")
    expect(start).to_have_value("21")
    assert_page_clean(page)
