"""Recently added: use the real Home row behind a prefix-stripping proxy."""

import httpx
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    ADMIN_PASSWORD, ADMIN_USERNAME, _boot_server, _run_setup_wizard,
    assert_page_clean, attach_page_guard, insert_item,
)

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def recent_server(browser, upc_stub):
    prefix = "/ingress/test"
    with _boot_server({"SHELF_BASE_PATH": prefix}, clear_env=("SHELF_I18N",),
                      upc_stub_url=upc_stub["url"], mount=prefix, target="tests.e2e.prefix_app:app") as server:
        _run_setup_wizard(browser, server["url"])
        ids = [insert_item(server["data_dir"], title=f"Addition {n}", created_at="2026-04-01 12:00:00",
                           media_type="vinyl" if n == 24 else "book", wishlisted=n == 8) for n in range(25)]
        yield server["url"], [str(n) for n in ids[::-1]]
        assert httpx.get(server["origin"] + "/__report").json() == {"escaped": [], "not_found": []}


def _login(page, url):
    page.goto(url + "/login")
    page.fill("input[name=username]", ADMIN_USERNAME)
    page.fill("input[name=password]", ADMIN_PASSWORD)
    with page.expect_navigation(url=url + "/"):
        page.click("button[type=submit]")


def _row(page, ids):
    row = page.get_by_test_id("home-recent-items")
    cards = row.locator("li")
    expect(cards).to_have_count(len(ids))
    assert cards.evaluate_all("nodes => nodes.map(n => n.dataset.recentItem)") == ids
    assert row.evaluate("""el => el.scrollLeft === 0 && el.scrollWidth > el.clientWidth &&
        document.documentElement.scrollWidth <= innerWidth &&
        [...el.children].every(li => li.offsetTop === el.children[0].offsetTop)""")
    row.scroll_into_view_if_needed()
    return row


@pytest.mark.parametrize("width", [320, 1280])
def test_keyboard_reaches_both_ends_and_keeps_focus(recent_server, browser, width):
    url, ids = recent_server
    context = browser.new_context(locale="en-US", viewport={"width": width, "height": 900})
    try:
        page = attach_page_guard(context.new_page())
        _login(page, url)
        row = _row(page, ids[:24])
        shelf = page.get_by_role("region", name="Recently added")
        expect(row.locator("li").nth(16).get_by_text("Wishlist", exact=True)).to_have_count(1)
        for index, ratio in ((0, 1), (1, 1.5)):
            art = row.locator(".cover-card").nth(index).bounding_box()
            assert art and art["height"] == pytest.approx(art["width"] * ratio, abs=0.25, rel=0)
        previous = shelf.get_by_role("button", name="Previous")
        forward = shelf.get_by_role("button", name="Next")
        expect(previous).to_have_attribute("aria-disabled", "true")
        expect(forward).to_have_attribute("aria-disabled", "false")
        more = shelf.get_by_role("link", name="See more")
        more.focus()
        page.keyboard.press("Tab")
        expect(previous).to_be_focused()
        page.keyboard.press("Tab")
        expect(forward).to_be_focused()
        if width == 320:
            row.evaluate("el => { el.scrollLeft = 30; }")
            page.keyboard.press("Enter")
            expect(row.locator("li").nth(1)).to_be_in_viewport(ratio=1)
        for button, key in ((forward, "Enter"), (previous, "Space")):
            if button is previous:
                page.keyboard.press("Shift+Tab")
            expect(button).to_be_focused()
            for _ in range(24):
                if button.get_attribute("aria-disabled") == "true":
                    break
                page.keyboard.press(key)
            expect(button).to_have_attribute("aria-disabled", "true")
            expect(button).to_be_focused()
            if button is forward:
                expect(previous).to_have_attribute("aria-disabled", "false")
                expect(row.locator("li").last).to_be_in_viewport(ratio=1)
            else:
                assert row.evaluate("el => el.scrollLeft") == 0
        page.keyboard.press("Shift+Tab")
        expect(more).to_be_focused()
        with page.expect_navigation(url=url + "/browse?sort=newest"):
            page.keyboard.press("Enter")
        expect(page.locator('select[name="sort"]')).to_have_value("newest")
        assert_page_clean(page)
    finally:
        context.close()


@pytest.mark.parametrize("width, seen", [(320, 1), (375, 2), (390, 2), (430, 2)])
def test_next_moves_by_the_cards_in_sight(recent_server, browser, width, seen):
    """Two cards fit a 390 px phone, though the gap after the second does not."""
    url, ids = recent_server
    context = browser.new_context(locale="en-US", viewport={"width": width, "height": 900})
    try:
        page = attach_page_guard(context.new_page())
        _login(page, url)
        cards = _row(page, ids[:24]).locator("li")
        page.get_by_role("region", name="Recently added").get_by_role("button", name="Next").click()
        assert cards.evaluate_all("""nodes => {
            const row = nodes[0].parentElement.getBoundingClientRect();
            return nodes.findIndex(n => n.getBoundingClientRect().left >= row.left - 1);
        }""") == seen
        assert_page_clean(page)
    finally:
        context.close()


def test_touch_swipe_scrolls_the_row_and_updates_the_buttons(recent_server, browser):
    url, ids = recent_server
    context = browser.new_context(locale="en-US", has_touch=True, viewport={"width": 320, "height": 900})
    try:
        page = attach_page_guard(context.new_page())
        _login(page, url)
        row = _row(page, ids[:24])
        shelf = page.get_by_role("region", name="Recently added")
        previous = shelf.get_by_role("button", name="Previous")
        forward = shelf.get_by_role("button", name="Next")
        expect(previous).to_be_visible()
        expect(forward).to_be_visible()
        expect(previous).to_have_attribute("aria-disabled", "true")
        expect(forward).to_have_attribute("aria-disabled", "false")
        row.evaluate("el => el.addEventListener('scrollend', () => el.dataset.swiped = 'yes', {once: true})")
        box = row.bounding_box()
        touch = context.new_cdp_session(page)
        # Dispatch real touch input: script-created TouchEvents do not scroll.
        for n in range(7):
            touch.send("Input.dispatchTouchEvent", {
                "type": "touchMove" if n else "touchStart",
                "touchPoints": [{"x": box["x"] + box["width"] * (0.85 - n / 10), "y": box["y"] + 80}],
            })
        touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        expect(row).to_have_attribute("data-swiped", "yes")
        expect(previous).to_have_attribute("aria-disabled", "false")
        assert row.evaluate("el => el.scrollLeft > 1 && window.scrollX === 0")
        at_end = row.evaluate("el => el.scrollLeft >= el.scrollWidth - el.clientWidth - 1")
        expect(forward).to_have_attribute("aria-disabled", "true" if at_end else "false")
        expect(page).to_have_url(url + "/")
        assert_page_clean(page)
    finally:
        context.close()


@pytest.mark.parametrize("mode", ["no-script", "invalid-count", "wrong-link"])
def test_first_eight_and_see_more_survive_without_enhancement(recent_server, browser, mode):
    url, ids = recent_server
    context = browser.new_context(locale="en-US", java_script_enabled=mode != "no-script",
                                  viewport={"width": 320, "height": 900})
    try:
        page = attach_page_guard(context.new_page())
        _login(page, url)
        if mode != "no-script":
            def mismatch(route):
                response = route.fetch()
                body = response.text()
                if mode == "invalid-count":
                    body = body.replace('data-recent-total="24"', 'data-recent-total="23"')
                else:
                    body = body.replace(f'/item/{ids[8]}"', f'/item/{ids[0]}"')
                route.fulfill(response=response, body=body)

            page.route(url + "/", mismatch)
            page.goto(url + "/")
            batch = page.locator("template[data-recent-total]")
            expect(batch).to_have_attribute("data-recent-total", "23" if mode == "invalid-count" else "24")
            if mode == "wrong-link":
                assert batch.evaluate("el => el.content.querySelector('a').getAttribute('href')") == "/ingress/test/item/" + ids[0]
        row = _row(page, ids[:8])
        expect(page.locator("[data-recent-controls]")).to_be_hidden()
        expect(row.get_by_role("link")).to_have_count(8)
        with page.expect_navigation(url=url + "/browse?sort=newest"):
            page.get_by_role("region", name="Recently added").get_by_role("link", name="See more").click()
        expect(page).to_have_url(url + "/browse?sort=newest")
        assert_page_clean(page)
    finally:
        context.close()
