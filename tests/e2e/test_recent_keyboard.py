"""Home's Recently added row: Tab enters the books the reader can already see."""

from contextlib import contextmanager

import httpx
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    ADMIN_PASSWORD, ADMIN_USERNAME, _boot_server, _run_setup_wizard,
    assert_page_clean, attach_page_guard, insert_item,
)

pytestmark = pytest.mark.e2e

PREFIX = "/ingress/test"
NARROW = {"width": 320, "height": 900}
WIDE = {"width": 1280, "height": 900}


def _recent_server(browser, upc_stub, count):
    from app.config import SECRET_ENV_VARS

    # Give each collection its own server; neither changes the other's books.
    with _boot_server(
        {"SHELF_BASE_PATH": PREFIX}, upc_stub_url=upc_stub["url"],
        clear_env=(*SECRET_ENV_VARS.values(), "FORWARDED_ALLOW_IPS", "SHELF_I18N"),
        mount=PREFIX, target="tests.e2e.prefix_app:app",
    ) as server:
        _run_setup_wizard(browser, server["url"])
        ids = [insert_item(server["data_dir"], title=f"Addition {n}", created_at=f"2026-04-{n:02d}")
               for n in range(1, count + 1)]
        yield server["url"], [f"{PREFIX}/item/{item}" for item in ids[::-1][:24]]
        assert httpx.get(server["origin"] + "/__report").json() == {"escaped": [], "not_found": []}


@pytest.fixture(scope="module")
def short_recent_server(browser, upc_stub):
    yield from _recent_server(browser, upc_stub, 2)


@pytest.fixture(scope="module")
def long_recent_server(browser, upc_stub):
    yield from _recent_server(browser, upc_stub, 25)


def _check_books(row, paths):
    books = row.get_by_role("link")
    expect(books).to_have_count(len(paths))
    for index, path in enumerate(paths):
        expect(books.nth(index)).to_have_attribute("href", path)
    assert row.evaluate("el => document.documentElement.scrollWidth <= innerWidth && el.scrollLeft === 0")


def _at_start(row, previous, forward):
    expect(previous).to_be_visible()
    expect(forward).to_be_visible()
    expect(previous).to_have_attribute("aria-disabled", "true")
    expect(forward).to_have_attribute("aria-disabled", "false")
    assert row.evaluate("el => el.scrollWidth > el.clientWidth && el.scrollLeft === 0")
    expect(row.get_by_role("link").first).to_be_in_viewport(ratio=1)


@contextmanager
def _home(browser, server, viewport=NARROW):
    url, paths = server
    context = browser.new_context(locale="en-US", viewport=viewport)
    try:
        page = attach_page_guard(context.new_page())
        page.goto(url + "/login")
        page.get_by_label("Username", exact=True).fill(ADMIN_USERNAME)
        page.get_by_label("Password", exact=True).fill(ADMIN_PASSWORD)
        with page.expect_navigation(url=url + "/"):
            page.get_by_role("button", name="Sign In", exact=True).click()

        shelf = page.get_by_role("region", name="Recently added", exact=True)
        row = shelf.get_by_role("list", name="Recently added", exact=True)
        more = shelf.get_by_role("link", name="See more", exact=True)
        previous = shelf.get_by_role("button", name="Previous", exact=True)
        forward = shelf.get_by_role("button", name="Next", exact=True)
        page.evaluate("() => document.fonts.ready")
        shelf.scroll_into_view_if_needed()
        _check_books(row, paths)
        _at_start(row, previous, forward)
        expect(more).to_have_attribute("href", PREFIX + "/browse?sort=newest")
        requests = []
        page.on("request", lambda request: requests.append((request.method, request.url)))

        more.focus()
        expect(more).to_be_focused()
        page.keyboard.press("Tab")
        expect(previous).to_be_focused()
        page.keyboard.press("Tab")
        expect(forward).to_be_focused()
        yield page, shelf, row, more, previous, forward
        expect(page).to_have_url(url + "/")
        assert_page_clean(page)
        assert requests == []
    finally:
        context.close()


def _tab_to_book_in_sight(page, row, forward):
    # Pin the target BEFORE Tab: focus itself can scroll an unseen link into view.
    expect(forward).to_be_focused()
    index = row.evaluate("""el => {
        const bounds = el.getBoundingClientRect();
        return [...el.children].findIndex(card => {
            const box = card.getBoundingClientRect();
            return box.left >= bounds.left && box.right <= bounds.right;
        });
    }""")
    assert index > 0
    target = row.get_by_role("link").nth(index)
    expect(target).to_be_in_viewport(ratio=1)
    path = target.get_attribute("href")
    position = row.evaluate("el => el.scrollLeft")
    page.keyboard.press("Tab")
    expect(row.locator("a:focus")).to_have_attribute("href", path)
    assert row.evaluate("el => el.scrollLeft") == position
    return target


@pytest.mark.parametrize("viewport", [NARROW, WIDE], ids=["phone", "desktop"])
@pytest.mark.parametrize("direction", ["ltr", "rtl"])
def test_next_then_tab_enters_the_visible_page(long_recent_server, browser, viewport, direction):
    with _home(browser, long_recent_server, viewport) as (page, _, row, _, previous, forward):
        books = row.get_by_role("link")
        expect(books).to_have_count(24)
        row.evaluate("(el, dir) => { el.dir = dir; el.scrollLeft = 0; }", direction)
        page.keyboard.press("Enter")
        expect(previous).to_have_attribute("aria-disabled", "false")
        expect(forward).to_have_attribute("aria-disabled", "false")
        expect(books.first).not_to_be_in_viewport()
        current = _tab_to_book_in_sight(page, row, forward)
        expect(books.first).to_have_attribute("tabindex", "-1")
        expect(books.last).to_have_attribute("tabindex", "-1")

        # Scroll away without moving focus. Only after blur may this link drop out.
        row.evaluate("el => { el.scrollLeft = el.dir === 'rtl' ? -el.scrollWidth : el.scrollWidth; }")
        expect(forward).to_have_attribute("aria-disabled", "true")
        expect(current).not_to_be_in_viewport()
        expect(current).to_be_focused()
        expect(current).not_to_have_attribute("tabindex", "-1")
        expect(books.last).to_be_in_viewport(ratio=1)
        expect(books.last).not_to_have_attribute("tabindex", "-1")
        page.keyboard.press("Shift+Tab")
        expect(forward).to_be_focused()
        expect(current).to_have_attribute("tabindex", "-1")
        page.keyboard.press("Enter")
        _tab_to_book_in_sight(page, row, forward)

        # Resume at the start before the pending scroll event gets a turn.
        assert row.evaluate("""el => {
            el.scrollLeft = 0;
            document.dispatchEvent(new Event('visibilitychange'));
            return el.querySelector('a').tabIndex === 0;
        }""")
        _at_start(row, previous, forward)


def _advance(page, row, previous, forward):
    expect(forward).to_be_focused()
    page.keyboard.press("Enter")
    expect(previous).to_have_attribute("aria-disabled", "false")
    expect(forward).to_have_attribute("aria-disabled", "true")
    expect(forward).to_be_focused()
    expect(row.get_by_role("link").last).to_be_in_viewport(ratio=1)


@pytest.mark.parametrize("focused", ["Next", "Previous", "first-book", "enabled-Next", "enabled-Previous"])
def test_keyboard_focus_when_short_row_fits_and_overflows_again(short_recent_server, browser, focused):
    _, paths = short_recent_server
    with _home(browser, short_recent_server) as (page, shelf, row, more, previous, forward):
        books = row.get_by_role("link")
        expect(books).to_have_count(2)
        first = books.first
        expect(books.last).to_have_attribute("tabindex", "-1")
        if focused == "first-book":
            page.keyboard.press("Tab")
            expect(first).to_be_focused()
        elif focused == "enabled-Next":
            expect(forward).to_have_attribute("aria-disabled", "false")
        else:
            _advance(page, row, previous, forward)
            if focused in ("Previous", "enabled-Previous"):
                page.keyboard.press("Shift+Tab")
                expect(previous).to_be_focused()
                expect(previous).to_have_attribute("aria-disabled", "false")
            if focused == "Previous":
                page.keyboard.press("Space")
                _at_start(row, previous, forward)
                expect(previous).to_be_focused()

        page.set_viewport_size(WIDE)
        expect(shelf.get_by_role("button")).to_have_count(0)
        expect(shelf.get_by_role("group", include_hidden=True)).to_have_count(1)
        expect(shelf.get_by_role("group", include_hidden=True)).to_be_hidden()
        expect(first if focused == "first-book" else more).to_be_focused()
        assert row.evaluate("el => el.scrollWidth === el.clientWidth")
        _check_books(row, paths)
        shelf.scroll_into_view_if_needed()
        expect(more).to_be_visible()
        expect(first).to_be_in_viewport(ratio=1)
        expect(books.last).to_be_in_viewport(ratio=1)
        expect(row.locator('a[tabindex="-1"]')).to_have_count(0)
        if focused == "first-book":
            expect(first).to_be_focused()
            page.keyboard.press("Shift+Tab")
        expect(more).to_be_focused()
        page.keyboard.press("Tab")
        expect(first).to_be_focused()

        page.set_viewport_size(NARROW)
        expect(previous).to_be_visible()
        expect(first).to_be_focused()
        shelf.scroll_into_view_if_needed()
        _check_books(row, paths)
        _at_start(row, previous, forward)
        expect(books.last).to_have_attribute("tabindex", "-1")
        page.keyboard.press("Shift+Tab")
        _advance(page, row, previous, forward)
        _tab_to_book_in_sight(page, row, forward)


@pytest.mark.parametrize("layout", ["partway", "wider-than-row"])
def test_tab_still_reaches_a_book_when_none_is_wholly_visible(short_recent_server, browser, layout):
    with _home(browser, short_recent_server) as (page, _, row, _, previous, forward):
        books = row.get_by_role("link")
        if layout == "partway":
            row.evaluate("el => { el.scrollLeft = (el.scrollWidth - el.clientWidth) * 0.75; }")
            expect(books.first).to_be_in_viewport()
            expect(books.first).not_to_be_in_viewport(ratio=1)
        else:
            row.evaluate("""el => {
                for (const card of el.children) {
                    card.style.maxWidth = 'none';
                    card.style.width = '125%';
                }
            }""")
            page.keyboard.press("Enter")
            assert row.evaluate("el => el.lastElementChild.offsetWidth > el.clientWidth")
        expect(previous).to_have_attribute("aria-disabled", "false")
        expect(forward).to_be_focused()
        expect(books.first).to_have_attribute("tabindex", "-1")
        expect(books.last).to_be_in_viewport()
        expect(books.last).not_to_be_in_viewport(ratio=1)
        page.keyboard.press("Tab")
        expect(books.last).to_be_focused()
        expect(books.last).not_to_have_attribute("tabindex", "-1")


def test_tab_skips_a_card_clipped_by_one_pixel(long_recent_server, browser):
    with _home(browser, long_recent_server, WIDE) as (page, _, row, _, previous, forward):
        clipped = row.get_by_role("link").nth(6)
        row.evaluate("""el => {
            const start = el.children[6].getBoundingClientRect().left;
            el.scrollLeft = start - el.getBoundingClientRect().left + 1;
        }""")
        expect(previous).to_have_attribute("aria-disabled", "false")
        expect(clipped).to_be_in_viewport()
        expect(clipped).not_to_be_in_viewport(ratio=1)
        expect(clipped).to_have_attribute("tabindex", "-1")
        _tab_to_book_in_sight(page, row, forward)
        expect(row.get_by_role("link").nth(7)).to_be_focused()
