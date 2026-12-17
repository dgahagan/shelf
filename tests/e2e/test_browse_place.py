"""E2E: Browse loads one batch per scroll, and Back or reload returns to the place.

The server is this file's own and holds exactly 300 books, so every count here
is the test's to assert (G34).
"""
import contextlib
import sqlite3
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _boot_server, _run_setup_wizard, assert_page_clean, assert_page_quiet,
    attach_page_guard, insert_item,
)
from tests.e2e.test_sign_out import _SIZES, _poll, _sign_in

pytestmark = pytest.mark.e2e

_SEEDED = 300
_BATCH = 60
_TAG = "Shelved"

_ROWS = "#item-grid [data-item-id]"
_VIEWS = ("grid", "list")


@pytest.fixture(scope="module")
def server(browser, upc_stub):
    with _boot_server(upc_stub_url=upc_stub["url"]) as running:
        running["admin"] = _run_setup_wizard(browser, running["url"])
        # Newest first is the reverse of title order, so the two sorts differ.
        ids = [insert_item(running["data_dir"], title=f"Run {n:03d}",
                           created_at=f"2025-01-01 {n // 60:02d}:{n % 60:02d}:00")
               for n in range(_SEEDED)]
        with contextlib.closing(sqlite3.connect(running["data_dir"] / "shelf.db")) as conn:
            tag = conn.execute("INSERT INTO tags (name, household_id) VALUES (?, 1)", (_TAG,)).lastrowid
            conn.executemany("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)",
                             [(item, tag) for item in ids])
            conn.commit()
        yield running


@contextlib.contextmanager
def _reader(browser, server, size):
    ctx = browser.new_context(locale="en-US", **_SIZES[size])
    page = attach_page_guard(ctx.new_page())
    try:
        _sign_in(page, server, server["admin"])
        yield page
        assert_page_clean(page)
        assert_page_quiet(page)
    finally:
        ctx.close()


def _open(page, server, view="grid", query=""):
    page.goto(f"{server['url']}/browse{query}")
    if view == "list":
        page.get_by_test_id("view-list").click()
    # A painted row, not only an attached one (G42).
    expect(page.locator("#item-grid " + ("tr" if view == "list" else "a") + "[data-item-id]").first).to_be_visible()
    expect(page.locator(".htmx-added")).to_have_count(0)
    assert _count(page) == _BATCH


def _count(page):
    return page.locator(_ROWS).count()


def _scroll_y(page):
    return page.evaluate("() => window.scrollY")


def _scroll_to_end(page):
    """Scroll to the end once; return where that scroll ended."""
    return page.evaluate(
        "() => { window.scrollTo(0, document.documentElement.scrollHeight); return window.scrollY; }")


def _next_batch(page):
    want = _count(page) + _BATCH
    ended = _scroll_to_end(page)
    assert _poll(page, lambda: _count(page), lambda n: n >= want) == want
    expect(page.locator(".htmx-added")).to_have_count(0)
    return ended


def _to_middle(page, batches=1):
    """Load further batches, then stop 700 px past the last loading point."""
    for _ in range(batches):
        _next_batch(page)
    page.evaluate("() => window.scrollBy(0, 700)")
    page.wait_for_timeout(500)
    place = _count(page), _scroll_y(page)
    assert place[0] == _BATCH * (batches + 1)
    assert place[1] > 0
    return place


def _top_row(page):
    """The first row wholly on screen, as (item id, its offset in the window)."""
    return page.evaluate("""(rows) => {
        const el = [...document.querySelectorAll(rows)].find(e => e.getBoundingClientRect().top >= 0);
        return [el.dataset.itemId, Math.round(el.getBoundingClientRect().top)];
    }""", _ROWS)


def _open_item(page):
    """Open an item that is on screen, from the page itself: a Playwright click may scroll."""
    page.evaluate("""(rows) => [...document.querySelectorAll(rows)]
        .find(e => e.getBoundingClientRect().top >= 0).click()""", _ROWS)
    page.wait_for_url("**/item/*")
    page.wait_for_load_state("load")


def _back(page):
    page.go_back()
    page.wait_for_url(lambda url: urlsplit(url).path == "/browse")


def _assert_place(page, before):
    """The page reaches `before` (count, scrollY) and stays there."""
    def _there(p):
        return p[0] == before[0] and abs(p[1] - before[1]) <= 2

    def _read():
        return _count(page), _scroll_y(page)

    _poll(page, _read, _there)
    page.wait_for_timeout(700)
    after = _read()
    assert _there(after), f"(items, scrollY): {before} before, {after} after"


@pytest.mark.parametrize("size", _SIZES)
@pytest.mark.parametrize("view", _VIEWS)
def test_one_scroll_to_the_end_loads_one_batch(server, browser, view, size):
    with _reader(browser, server, size) as page:
        _open(page, server, view)
        ended = _scroll_to_end(page)
        _poll(page, lambda: _count(page), lambda n: n > _BATCH)
        page.wait_for_timeout(1500)
        assert _count(page) == 2 * _BATCH
        assert abs(_scroll_y(page) - ended) <= 2

        _scroll_to_end(page)
        _poll(page, lambda: _count(page), lambda n: n > 2 * _BATCH)
        page.wait_for_timeout(1500)
        assert _count(page) == 3 * _BATCH


@pytest.mark.parametrize("size", _SIZES)
@pytest.mark.parametrize("view", _VIEWS)
def test_back_from_an_item_returns_to_the_middle(server, browser, view, size):
    with _reader(browser, server, size) as page:
        _open(page, server, view)
        before = _to_middle(page)
        _open_item(page)
        _back(page)
        _assert_place(page, before)


@pytest.mark.parametrize("size", _SIZES)
@pytest.mark.parametrize("view", _VIEWS)
def test_back_from_an_item_returns_to_the_end(server, browser, view, size):
    with _reader(browser, server, size) as page:
        _open(page, server, view)
        while _count(page) < _SEEDED:
            _next_batch(page)
        _scroll_to_end(page)
        page.wait_for_timeout(300)
        before = _count(page), _scroll_y(page)
        assert before[0] == _SEEDED
        _open_item(page)
        _back(page)
        _assert_place(page, before)


@pytest.mark.parametrize("size", _SIZES)
def test_reload_returns_to_the_middle(server, browser, size):
    with _reader(browser, server, size) as page:
        _open(page, server)
        before = _to_middle(page)
        page.reload()
        _assert_place(page, before)


@contextlib.contextmanager
def _held_restore(page, before):
    """Reload, and hold the first batch the restore asks for; yield its route."""
    held = []

    def _hold(route):
        if held:
            route.continue_()
        else:
            held.append(route)

    page.route(lambda url: "page" in parse_qs(urlsplit(url).query), _hold)
    page.reload()
    assert _poll(page, lambda: len(held), bool) == 1, "the restore asked for no batch"
    assert 0 < _scroll_y(page) < before[1]
    yield held[0]


@pytest.mark.parametrize("key", [None, "F5", "Control+r", "Alt+ArrowLeft"])
def test_a_reload_during_the_restore_keeps_the_place(server, browser, key):
    """The page is left while it waits for a batch, so its own offset is not the place.

    Headless Chromium does not act on the key itself, so the reload follows it.
    """
    with _reader(browser, server, "desktop") as page:
        _open(page, server)
        before = _to_middle(page)
        with _held_restore(page, before):
            if key:
                page.keyboard.press(key)
            page.reload()
            _assert_place(page, before)


def test_a_modifier_alone_lets_the_restore_finish(server, browser):
    with _reader(browser, server, "desktop") as page:
        _open(page, server)
        before = _to_middle(page)
        with _held_restore(page, before) as route:
            page.keyboard.press("Alt")
            route.continue_()
            _assert_place(page, before)


def test_a_scrolling_key_combination_ends_the_restore(server, browser):
    with _reader(browser, server, "desktop") as page:
        _open(page, server)
        before = _to_middle(page)
        with _held_restore(page, before) as route:
            page.keyboard.press("Control+Home")
            _poll(page, lambda: _scroll_y(page), lambda y: y == 0)
            route.continue_()
            _poll(page, lambda: _count(page), lambda n: n > _BATCH)
            page.wait_for_timeout(1000)
            assert _scroll_y(page) == 0


@pytest.mark.parametrize("size", _SIZES)
def test_the_readers_own_scroll_ends_the_restore(server, browser, size):
    with _reader(browser, server, size) as page:
        _open(page, server)
        # Two further batches, so a restore that went on would ask for another.
        before = _to_middle(page, batches=2)
        _open_item(page)

        held, asked = [], []

        def _hold(route):
            asked.append(route.request.url)
            if len(asked) == 1:
                held.append(route)
            else:
                route.continue_()

        page.route(lambda url: "page" in parse_qs(urlsplit(url).query), _hold)
        _back(page)
        assert _poll(page, lambda: len(held), bool) == 1, "the restore asked for no batch"
        # It has scrolled to the end of the first batch, and waits there.
        stopped = _scroll_y(page)
        assert 0 < stopped < before[1]

        if size == "mobile":
            page.evaluate("""() => {
                window.dispatchEvent(new Event('touchstart'));
                window.scrollBy(0, -600);
            }""")
        else:
            page.mouse.move(600, 400)
            page.mouse.wheel(0, -600)
        _poll(page, lambda: _scroll_y(page), lambda y: y <= stopped - 500)
        page.wait_for_timeout(300)
        put = _scroll_y(page)
        assert put <= stopped - 500

        held[0].continue_()
        _poll(page, lambda: _count(page), lambda n: n > _BATCH)
        page.wait_for_timeout(1500)
        assert abs(_scroll_y(page) - put) <= 2
        assert _count(page) == 2 * _BATCH
        assert len(asked) == 1, asked


def test_an_ordinary_visit_starts_at_the_top(server, browser):
    """Two checks each prevent a restore here: the navigation type and the entry's id."""
    with _reader(browser, server, "desktop") as page:
        _open(page, server)
        _to_middle(page)
        address = page.url
        page.goto(f"{server['url']}/series")
        page.goto(address)
        expect(page.locator(_ROWS).first).to_be_visible()
        page.wait_for_timeout(1500)
        assert (_count(page), _scroll_y(page)) == (_BATCH, 0)


def test_blocked_storage_means_no_restore_and_no_error(server, browser):
    with _reader(browser, server, "desktop") as page:
        page.add_init_script("""(() => {
            const set = Storage.prototype.setItem;
            Storage.prototype.setItem = function (key, value) {
                if (key === 'shelf-browse-place') throw new DOMException('full', 'QuotaExceededError');
                return set.call(this, key, value);
            };
        })()""")
        _open(page, server)
        before = _to_middle(page)
        _open_item(page)
        _back(page)
        expect(page.locator(_ROWS).first).to_be_visible()
        page.wait_for_timeout(1500)
        assert page.evaluate("() => sessionStorage.getItem('shelf-browse-place')") is None
        assert abs(_scroll_y(page) - before[1]) > 2
        # Browse still pages.
        _next_batch(page)


def test_a_further_batch_keeps_a_named_newest_sort(server, browser):
    """Without it, Back applies the device's own sort and the offset shows another book."""
    with _reader(browser, server, "desktop") as page:
        page.goto(f"{server['url']}/browse")
        page.evaluate("() => localStorage.setItem('shelf-sort', 'title_asc')")
        _open(page, server, query="?sort=newest")
        expect(page.locator(_ROWS).first).to_contain_text("Run 299")
        before = _to_middle(page)
        row = _top_row(page)

        def _assert_same():
            assert parse_qs(urlsplit(page.url).query).get("sort") == ["newest"]
            _assert_place(page, before)
            assert _top_row(page) == row

        assert page.evaluate("() => sessionStorage.getItem('shelf-browse-qs')") == "sort=newest"
        _open_item(page)
        _back(page)
        _assert_same()
        page.reload()
        _assert_same()


def test_a_view_switch_keeps_a_named_newest_sort(server, browser):
    """The switch swaps the whole grid, not a further batch. Back must still find the same list."""
    with _reader(browser, server, "desktop") as page:
        page.goto(f"{server['url']}/browse")
        page.evaluate("() => localStorage.setItem('shelf-sort', 'title_asc')")
        _open(page, server, "list", query="?sort=newest")
        expect(page.locator(_ROWS).first).to_contain_text("Run 299")
        assert parse_qs(urlsplit(page.url).query).get("sort") == ["newest"]
        before = _to_middle(page)
        row = _top_row(page)
        _open_item(page)
        _back(page)
        assert parse_qs(urlsplit(page.url).query).get("sort") == ["newest"]
        _assert_place(page, before)
        assert _top_row(page) == row


def test_back_from_a_tags_own_browse_page(server, browser):
    """The tag leads to a second Browse page, which keeps a place of its own."""
    with _reader(browser, server, "desktop") as page:
        page.goto(f"{server['url']}/browse")
        page.evaluate("() => localStorage.setItem('shelf-columns', JSON.stringify({tags: true}))")
        _open(page, server, "list")
        before = _to_middle(page)
        row = _top_row(page)
        tag = page.locator(f"tr[data-item-id='{row[0]}'] td[data-col=tags] a")
        expect(tag).to_be_visible()
        tag.evaluate("el => el.click()")
        page.wait_for_url(f"**/browse?tag={_TAG}")
        expect(page.locator(_ROWS).first).to_be_visible()
        _back(page)
        page.wait_for_url(lambda url: "tag=" not in url)
        _assert_place(page, before)
        assert _top_row(page) == row
