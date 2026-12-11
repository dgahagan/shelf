"""E2E coverage for the yearly reading goal: Stats card, Home row, the item page.

Server per test via `server_factory` (test_wrapup.py's shape), so every count
starts at zero (G34). The card's forms swap `#reading-goal` through htmx, so a
step that acts inside a fresh swap waits for `.htmx-added` to clear first
(G189), and a click that sends a request arms `expect_response` first (G83).
Cleanliness is `assert_page_quiet` on the guard's own recorders (G168, G224).
"""
from datetime import date

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
)

pytestmark = pytest.mark.e2e

_VIEWPORTS = {
    "desktop": {"viewport": {"width": 1280, "height": 800}},
    "mobile": {
        "viewport": {"width": 390, "height": 844},
        "is_mobile": True,
        "has_touch": True,
    },
}
_CONTEXTS = [
    pytest.param(_VIEWPORTS["desktop"], "desktop", id="desktop"),
    pytest.param(_VIEWPORTS["mobile"], "mobile", id="mobile"),
]
_GOAL_URL = "/api/stats/reading-goal"


def _login(browser, server, credentials, context_kwargs=None):
    ctx = browser.new_context(**(context_kwargs or {}))
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{server['url']}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{server['url']}/", timeout=10_000)
    return ctx, page


def _progress(count, goal):
    return f"{count} of {goal} books in {date.today().year}"


def _bound(page):
    """Wait until htmx has bound what it just swapped in (G189)."""
    expect(page.locator(".htmx-added")).to_have_count(0)


def _is_goal_post(r):
    return r.url.split("?")[0].endswith(_GOAL_URL) and r.request.method == "POST"


def _press(locator, label):
    locator.tap() if label == "mobile" else locator.click()


def _focused_id(page):
    return page.evaluate("() => document.activeElement && document.activeElement.id")


def _set_goal(page, value, label):
    """Type a goal and submit it: Enter on desktop, a tap on mobile."""
    field = page.locator("#reading-goal-input")
    field.fill(str(value))
    with page.expect_response(_is_goal_post) as resp:
        if label == "mobile":
            page.locator("#reading-goal-save").tap()
        else:
            field.press("Enter")
    assert resp.value.status == 200
    expect(page.locator("#reading-goal")).to_be_visible()
    _bound(page)


def _home_text(page, server):
    page.goto(f"{server['url']}/")
    page.wait_for_load_state("networkidle")
    return page.get_by_test_id("home-reading-goal-progress")


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_goal_set_then_a_finished_book_moves_it(server_factory, browser, context_kwargs, label):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    item_id = insert_item(
        server["data_dir"], title=f"Goal Book {label}", media_type="book",
        isbn={"desktop": "9780000300011", "mobile": "9780000300028"}[label],
        authors="Goal Author", owned=1,
    )
    ctx, page = _login(browser, server, credentials, context_kwargs)
    try:
        page.goto(f"{server['url']}/stats")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_test_id("reading-goal")).to_contain_text("Set how many books")
        _set_goal(page, 2, label)
        expect(page.get_by_test_id("reading-goal-progress")).to_have_text(_progress(0, 2))

        expect(_home_text(page, server)).to_have_text(_progress(0, 2))

        page.goto(f"{server['url']}/item/{item_id}")
        page.wait_for_load_state("networkidle")
        section = page.locator("#reading-status-section")
        read_btn = section.locator('button[hx-vals=\'{"status":"read"}\']')
        with page.expect_response(
            lambda r: "/reading-status" in r.url and r.request.method == "POST"
        ) as resp:
            _press(read_btn, label)
        assert resp.value.status == 200
        expect(section).to_contain_text("Finished:")
        _bound(page)

        expect(_home_text(page, server)).to_have_text(_progress(1, 2))
        page.goto(f"{server['url']}/stats")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_test_id("reading-goal-progress")).to_have_text(_progress(1, 2))

        # "Read again" opens a second read; the finished one still counts once.
        page.goto(f"{server['url']}/item/{item_id}")
        page.wait_for_load_state("networkidle")
        again = section.locator('button[hx-vals=\'{"status":"reading"}\']')
        expect(again).to_contain_text("Read again")
        with page.expect_response(
            lambda r: "/reading-status" in r.url and r.request.method == "POST"
        ) as resp:
            _press(again, label)
        assert resp.value.status == 200
        expect(again).not_to_contain_text("Read again")
        _bound(page)

        expect(_home_text(page, server)).to_have_text(_progress(1, 2))
        page.goto(f"{server['url']}/stats")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_test_id("reading-goal-progress")).to_have_text(_progress(1, 2))
        assert_page_quiet(page)
    finally:
        ctx.close()


def test_keyboard_focus_after_save_and_clear(server_factory, browser):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    ctx, page = _login(browser, server, credentials, _VIEWPORTS["desktop"])
    try:
        page.goto(f"{server['url']}/stats")
        page.wait_for_load_state("networkidle")

        # Enter in the field: focus stays on the field.
        field = page.locator("#reading-goal-input")
        field.focus()
        field.fill("3")
        with page.expect_response(_is_goal_post):
            page.keyboard.press("Enter")
        expect(page.get_by_test_id("reading-goal-progress")).to_have_text(_progress(0, 3))
        _bound(page)
        assert _focused_id(page) == "reading-goal-input"

        # Space on the button: focus stays on the button.
        page.locator("#reading-goal-input").fill("4")
        page.locator("#reading-goal-save").focus()
        with page.expect_response(_is_goal_post):
            page.keyboard.press("Space")
        expect(page.get_by_test_id("reading-goal-progress")).to_have_text(_progress(0, 4))
        _bound(page)
        assert _focused_id(page) == "reading-goal-save"

        # Clear removes its own button, so focus lands on the field.
        page.locator("#reading-goal-clear").focus()
        with page.expect_response(_is_goal_post):
            page.keyboard.press("Enter")
        expect(page.get_by_test_id("reading-goal-clear")).to_have_count(0)
        _bound(page)
        assert _focused_id(page) == "reading-goal-input"
        assert_page_quiet(page)
    finally:
        ctx.close()


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_server_refusal_shows_the_error_and_keeps_the_typed_value(
    server_factory, browser, context_kwargs, label
):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    ctx, page = _login(browser, server, credentials, context_kwargs)
    try:
        page.goto(f"{server['url']}/stats")
        page.wait_for_load_state("networkidle")
        # Past native validation: the server's own refusal is what is under test.
        page.evaluate(
            "() => document.querySelector('[data-testid=reading-goal-form]')"
            ".setAttribute('novalidate', '')"
        )
        field = page.locator("#reading-goal-input")
        field.fill("10000")
        with page.expect_response(_is_goal_post) as resp:
            _press(page.locator("#reading-goal-save"), label)
        assert resp.value.status == 200
        error = page.get_by_test_id("reading-goal-error")
        expect(error).to_contain_text("1 to 9999")
        expect(page.locator("#reading-goal-input")).to_have_value("10000")
        expect(page.locator("#reading-goal-input")).to_have_attribute("aria-invalid", "true")
        assert_page_quiet(page)
    finally:
        ctx.close()


_WIDTHS = (320, 390, 640, 768, 1024)

_GEOMETRY = """
() => {
  const vw = document.documentElement.clientWidth;
  const out = {scroll: document.documentElement.scrollWidth, vw: vw, outside: []};
  for (const sel of ['#reading-goal-input', '#reading-goal-save', '#reading-goal-clear',
                     '[data-testid=reading-goal]', '[data-testid=home-reading-goal]']) {
    const el = document.querySelector(sel);
    if (!el) continue;
    const r = el.getBoundingClientRect();
    if (r.left < -0.5 || r.right > vw + 0.5) out.outside.push(sel + ' ' + r.left + '..' + r.right);
  }
  return out;
}
"""


def _assert_fits(page, where, width):
    geo = page.evaluate(_GEOMETRY)
    assert geo["scroll"] <= geo["vw"] + 1, f"{where} @ {width}: scrollWidth {geo['scroll']} > {geo['vw']}"
    assert not geo["outside"], f"{where} @ {width}: outside the viewport: {geo['outside']}"


def test_card_fits_at_narrow_widths(server_factory, browser):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    ctx, page = _login(browser, server, credentials, _VIEWPORTS["desktop"])
    try:
        def sweep(where):
            for width in _WIDTHS:
                page.set_viewport_size({"width": width, "height": 800})
                _assert_fits(page, where, width)

        page.goto(f"{server['url']}/stats")
        page.wait_for_load_state("networkidle")
        sweep("stats, no goal")

        _set_goal(page, 9999, "desktop")
        expect(page.get_by_test_id("reading-goal-progress")).to_have_text(_progress(0, 9999))
        sweep("stats, goal 9999")

        page.evaluate(
            "() => document.querySelector('[data-testid=reading-goal-form]')"
            ".setAttribute('novalidate', '')"
        )
        page.locator("#reading-goal-input").fill("10000")
        with page.expect_response(_is_goal_post):
            page.locator("#reading-goal-save").click()
        expect(page.get_by_test_id("reading-goal-error")).to_be_visible()
        _bound(page)
        sweep("stats, error")

        page.goto(f"{server['url']}/")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_test_id("home-reading-goal-progress")).to_have_text(_progress(0, 9999))
        sweep("home, goal 9999")
        assert_page_quiet(page)
    finally:
        ctx.close()
