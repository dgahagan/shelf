"""E2E: the Browse "Surprise me" button opens one random item from the filters.

Each case boots its own server (G34) and seeds titles unique to this file
(G253). A pick that ignored the filters is caught by odds, so the opening case
repeats it three times. The toast is recorded with a MutationObserver installed
before the first navigation (G82), never by reading `#toast-container`.
"""
import re
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
)

pytestmark = pytest.mark.e2e

DESKTOP = {"width": 1280, "height": 800}
MOBILE = {"width": 390, "height": 844}
VIEWPORTS = [pytest.param(DESKTOP, id="desktop"), pytest.param(MOBILE, id="phone")]

ONLY = "Randpick Only"
NO_MATCH = "No item matches these filters."

TOAST_OBSERVER = """
(() => {
    window.__toasts = [];
    const watch = () => new MutationObserver((records) => {
        for (const r of records) for (const n of r.addedNodes) {
            const text = n.textContent || '';
            if (text.includes(%r)) window.__toasts.push(text);
        }
    }).observe(document, {childList: true, subtree: true});
    watch();
})();
""" % NO_MATCH


def _boot(server_factory, browser, viewport, *, touch=False):
    """A fresh server with one book and five DVDs; return (server, ctx, page, base)."""
    server = server_factory()
    base = server["url"]
    credentials = _run_setup_wizard(browser, base)
    insert_item(server["data_dir"], title=ONLY, media_type="book")
    for n in range(1, 6):
        insert_item(server["data_dir"], title=f"Randpick Disc {n}", media_type="dvd")
    ctx = browser.new_context(viewport=viewport, is_mobile=touch, has_touch=touch)
    ctx.add_init_script(TOAST_OBSERVER)
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{base}/login")
    pg.fill("input[name=username]", credentials["username"])
    pg.fill("input[name=password]", credentials["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{base}/", timeout=10_000)
    return server, ctx, pg, base


def _button(pg):
    return pg.get_by_test_id("browse-random")


def _query(pg):
    return parse_qs(urlparse(pg.url).query)


def _is_search(response):
    return "/api/search" in response.url


def _toasts(pg):
    return pg.evaluate("() => window.__toasts.length")


def _wait_for(predicate, pg, what, tries=40):
    for _ in range(tries):
        if predicate():
            return
        pg.wait_for_timeout(100)
    raise AssertionError(f"timed out waiting for {what}")


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_opens_the_one_match_and_back_keeps_the_filters(server_factory, browser, viewport):
    _, ctx, pg, base = _boot(server_factory, browser, viewport, touch=viewport is MOBILE)
    for _ in range(3):
        pg.goto(f"{base}/browse?q=Randpick&media_type_filter=book&sort=newest")
        expect(_button(pg)).to_be_visible()
        expect(pg.locator("#item-grid")).to_contain_text(ONLY)
        with pg.expect_navigation(url=re.compile(r"/item/\d+")):
            _button(pg).click()
        assert "/item/" in pg.url
        expect(pg.locator("h1")).to_contain_text(ONLY)
        pg.go_back()
        pg.wait_for_url(re.compile(r"/browse\?"))
        query = _query(pg)
        assert query.get("q") == ["Randpick"]
        assert query.get("media_type_filter") == ["book"]
        assert query.get("sort") == ["newest"]
        expect(pg.locator("#item-grid")).to_contain_text(ONLY)
        expect(pg.locator("#item-grid")).not_to_contain_text("Randpick Disc")
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()


def test_no_match_raises_the_toast_each_time(server_factory, browser):
    _, ctx, pg, base = _boot(server_factory, browser, DESKTOP)
    pg.goto(f"{base}/browse?q=Randpick-none&sort=newest")
    expect(_button(pg)).to_be_visible()
    before = pg.url
    for count in (1, 2):
        _button(pg).focus()
        with pg.expect_response(lambda r: "/api/browse/random" in r.url) as seen:
            pg.keyboard.press("Enter")
        assert seen.value.status == 204
        _wait_for(lambda c=count: _toasts(pg) >= c, pg, f"toast #{count}")
        # A 204 swaps nothing, so the busy listener hands focus back.
        _wait_for(lambda: pg.evaluate("() => document.activeElement.id") == "browse-random",
                  pg, "focus back on the button")
        assert pg.url == before
        # The busy listener released the button.
        expect(_button(pg)).to_be_enabled()
    assert _toasts(pg) == 2
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()


def test_click_inside_the_search_debounce_keeps_the_typed_query(server_factory, browser):
    _, ctx, pg, base = _boot(server_factory, browser, DESKTOP)
    pg.goto(f"{base}/browse?sort=newest")
    expect(_button(pg)).to_be_visible()
    box = pg.locator('input[name="q"]:visible')
    box.press_sequentially(ONLY)
    with pg.expect_navigation(url=re.compile(r"/item/\d+")):
        _button(pg).click()
    expect(pg.locator("h1")).to_contain_text(ONLY)
    pg.go_back()
    pg.wait_for_url(re.compile(r"/browse\?"))
    query = _query(pg)
    assert query.get("q") == [ONLY]
    assert query.get("sort") == ["newest"]
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()


def test_mobile_search_box_feeds_the_pick(server_factory, browser):
    _, ctx, pg, base = _boot(server_factory, browser, MOBILE, touch=True)
    pg.goto(f"{base}/browse?sort=newest")
    expect(_button(pg)).to_be_visible()
    box = pg.locator('input[name="q"]:visible')
    with pg.expect_response(_is_search):
        box.press_sequentially(ONLY)
    expect(pg.locator("#item-grid")).not_to_contain_text("Randpick Disc")
    with pg.expect_navigation(url=re.compile(r"/item/\d+")):
        _button(pg).click()
    expect(pg.locator("h1")).to_contain_text(ONLY)
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()


ROW_BUTTONS = """
() => {
    const random = document.getElementById('browse-random');
    const row = random.parentElement;
    const out = [];
    for (const b of row.querySelectorAll('button')) {
        if (b.closest('#saved-searches-panel') || b.closest('[data-testid="column-menu"]')) continue;
        const r = b.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) continue;
        const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        out.push({text: (b.textContent || '').trim(), title: b.title || '', id: b.id,
                  ok: !!hit && (hit === b || b.contains(hit))});
    }
    return out;
}
"""


def _measure(pg, width, expect_columns):
    pg.set_viewport_size({"width": width, "height": 800})
    expect(_button(pg)).to_be_visible()
    if expect_columns:
        expect(pg.get_by_test_id("column-picker")).to_be_visible()
    pg.wait_for_timeout(100)
    assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth"), (
        f"horizontal overflow at {width}px"
    )
    buttons = pg.evaluate(ROW_BUTTONS)
    texts = [b["text"] for b in buttons]
    assert "Surprise me" in texts
    assert "Saved searches" in texts
    if expect_columns:
        assert "Columns" in texts
    covered = [b["text"] or b["title"] or b["id"] for b in buttons if not b["ok"]]
    assert not covered, f"covered at {width}px: {covered}"


def test_width_sweep_desktop_no_overflow_nothing_covered(server_factory, browser):
    _, ctx, pg, base = _boot(server_factory, browser, DESKTOP)
    for view in ("grid", "list"):
        pg.goto(f"{base}/browse?sort=newest")
        pg.get_by_test_id(f"view-{view}").click()
        for width in (320, 360, 390, 640, 680, 768, 820, 1024, 1080, 1280, 1340):
            _measure(pg, width, expect_columns=view == "list")
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()


def test_width_sweep_touch_no_overflow_nothing_covered(server_factory, browser):
    _, ctx, pg, base = _boot(server_factory, browser, MOBILE, touch=True)
    for view in ("grid", "list"):
        pg.goto(f"{base}/browse?sort=newest")
        pg.get_by_test_id(f"view-{view}").click()
        for width in (320, 390, 640, 680, 768, 820, 1024, 1080, 1280, 1340):
            _measure(pg, width, expect_columns=view == "list")
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()
