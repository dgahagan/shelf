"""The real continuation form explains start, retaining no-JS and print behavior."""

from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard
from tests.e2e.test_labels import _insert_location, _seed_copies

pytestmark = pytest.mark.e2e

HINT = "Start at label only affects the first sheet of the run. This continuation starts on a fresh sheet."


@pytest.mark.parametrize("size", [(1280, 800), (390, 844)], ids=["desktop", "phone"])
@pytest.mark.parametrize("javascript", [True, False], ids=["js", "no-js"])
def test_continuation_hint_keeps_start_for_previous_and_hides_in_print(server_factory, browser, size, javascript):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    location = _insert_location(server["data_dir"], "Continuation hint shelf")
    codes = [f"HINT-{n:06d}" for n in range(1, 302)]
    item = _seed_copies(server["data_dir"], "Continuation hint book", None, location, codes)
    _seed_copies(server["data_dir"], "Unselected book", None, location, ["HINT-OTHER"])
    login_context = browser.new_context()
    try:
        login = attach_page_guard(login_context.new_page())
        login.goto(server["url"] + "/login")
        login.fill("input[name=username]", credentials["username"])
        login.fill("input[name=password]", credentials["password"])
        login.click("button[type=submit]")
        login.wait_for_url(server["url"] + "/", timeout=10_000)
        state = login_context.storage_state()
        assert_page_clean(login)
    finally:
        login_context.close()
    context = browser.new_context(viewport={"width": size[0], "height": size[1]},
                                  java_script_enabled=javascript, storage_state=state)
    try:
        page = attach_page_guard(context.new_page())
        page.goto(f"{server['url']}/labels/sheet?item_id={item}&start=3")
        expect(page.get_by_test_id("labels-sheet-start-hint")).to_have_count(0)
        assert page.locator("[data-label-blank]").count() == 2
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.get_by_test_id("labels-sheet-next").click()
        hint = page.get_by_test_id("labels-sheet-start-hint")
        start = page.get_by_label("Start at label", exact=True)
        expect(hint).to_have_text(HINT)
        expect(hint).to_be_visible()
        expect(start).to_be_enabled()
        expect(start).to_have_value("3")
        expect(start).to_have_attribute("aria-describedby", "labels-sheet-start-hint")
        assert page.locator("[data-label]").evaluate_all("els => els.map(el => el.dataset.label)") == [codes[-1]]
        form = page.locator("#labels-sheet-layout")
        form.get_by_label("Label sheet", exact=True).select_option("averyl7160")
        start.fill("7")
        with page.expect_navigation(wait_until="domcontentloaded"):
            form.get_by_role("button", name="Update sheet", exact=True).click()
        assert parse_qs(urlsplit(page.url).query) == {
            "item_id": [str(item)], "offset": ["300"], "preset": ["averyl7160"], "start": ["7"],
        }
        expect(hint).to_have_text(HINT)
        expect(start).to_have_value("7")
        assert page.locator("[data-label-blank]").count() == 0
        assert page.locator("[data-label]").evaluate_all("els => els.map(el => el.dataset.label)") == [codes[-1]]
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.emulate_media(media="print")
        expect(hint).not_to_be_visible()
        expect(page.locator("[data-label]").first).to_be_visible()
        page.emulate_media(media="screen")
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.get_by_test_id("labels-sheet-prev").click()
        expect(hint).to_have_count(0)
        expect(start).to_have_value("7")
        assert page.locator("[data-label]").evaluate_all("els => els.map(el => el.dataset.label)") == codes[:300]
        assert page.locator("[data-label-blank]").count() == 6
        assert_page_clean(page)
    finally:
        context.close()
