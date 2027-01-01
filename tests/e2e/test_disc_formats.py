"""E2E: disc formats in the browser -- Browse filter, bulk bar, edit page.

Rows carry the `DiscFmt` title prefix and are removed at the end of each test:
a single stored format switches Browse's filter on for every later file (G34).
Assertions look only at those rows, never at a library total or an option count.
The filter-slot test boots its own server, since it needs a library with no
format in it.
"""
import re
import sqlite3
from contextlib import contextmanager

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
    keep_filters_open,
    open_bulk_actions,
)
from tests.e2e.test_browse_stale_filters import _chips

pytestmark = pytest.mark.e2e


def _db(data_dir):
    return sqlite3.connect(str(data_dir / "shelf.db"))


def _stored(data_dir, item_id):
    conn = _db(data_dir)
    try:
        return conn.execute("SELECT disc_format FROM items WHERE id = ?", (item_id,)).fetchone()[0]
    finally:
        conn.close()


@pytest.fixture
def own_rows(live_server):
    """Removes this file's rows when the test ends, however it ends."""
    yield
    conn = _db(live_server["data_dir"])
    try:
        # Off by default on a raw connection, and the cascade needs it (G149).
        conn.execute("PRAGMA foreign_keys=ON")
        orphans = set(conn.execute("PRAGMA foreign_key_check"))
        conn.execute("DELETE FROM items WHERE title LIKE 'DiscFmt %'")
        conn.commit()
        assert set(conn.execute("PRAGMA foreign_key_check")) <= orphans
    finally:
        conn.close()


@contextmanager
def _grid_swap(page):
    """Runs the action inside, then waits until its new grid is in and bound.

    The response alone is not enough: it can arrive while the old grid is still
    up, and that has no `.htmx-added` either (G189). So listen for the grid's
    own settle, from before the action. The result goes on an attribute,
    because the page's CSP rules out `wait_for_function`.
    """
    page.evaluate("""() => {
        const root = document.documentElement;
        delete root.dataset.gridSettled;
        const done = (event) => {
            if (event.detail.target?.id !== 'item-grid') return;
            document.removeEventListener('htmx:afterSettle', done);
            root.dataset.gridSettled = 'yes';
        };
        document.addEventListener('htmx:afterSettle', done);
    }""")
    yield
    expect(page.locator("html")).to_have_attribute("data-grid-settled", "yes", timeout=15_000)
    expect(page.locator(".htmx-added")).to_have_count(0)


def _filter(page, value):
    with _grid_swap(page):
        page.locator("#disc-format-filter").select_option(value)


def test_browse_filters_by_disc_format_and_clears(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    insert_item(data, title="DiscFmt Pack", media_type="dvd", disc_format="bluray,uhd")
    insert_item(data, title="DiscFmt Plain", media_type="dvd", disc_format="dvd")
    insert_item(data, title="DiscFmt Bluray", media_type="dvd", disc_format="bluray")

    keep_filters_open(page)
    page.goto(f"{live_server['url']}/browse")
    page.wait_for_load_state("networkidle")
    grid = page.locator("#item-grid")
    select = page.locator("#disc-format-filter")
    expect(select).to_be_visible()
    expect(select).to_have_value("")

    _filter(page, "uhd")
    expect(grid).to_contain_text("DiscFmt Pack")
    expect(grid).not_to_contain_text("DiscFmt Plain")
    expect(grid).not_to_contain_text("DiscFmt Bluray")
    # The option holds the same text as the chip, so scope to the chip (G231).
    chip = _chips(page).filter(has_text="Disc format: 4K UHD")
    expect(chip).to_have_count(1)
    expect(select).to_have_value("uhd")

    # Straight from one format to another, without clearing between.
    _filter(page, "bluray")
    expect(grid).to_contain_text("DiscFmt Pack")
    expect(grid).to_contain_text("DiscFmt Bluray")
    expect(grid).not_to_contain_text("DiscFmt Plain")
    expect(_chips(page).filter(has_text="Disc format: Blu-ray")).to_have_count(1)

    with _grid_swap(page):
        _chips(page).filter(has_text="Disc format: Blu-ray").locator("button").click()
    expect(_chips(page)).to_have_count(0)
    expect(page.locator("#disc-format-filter")).to_have_value("")
    expect(page.locator("#disc-format-filter option:checked")).to_contain_text("Any disc format")
    assert "disc_format" not in page.url
    assert_page_quiet(page)


def _pick_rows(page, *item_ids):
    page.locator("[data-testid='view-list']").click()
    for item_id in item_ids:
        expect(page.locator(f"tr[data-item-id='{item_id}']")).to_be_visible()
    # Not found by the English "Select": the label is translated.
    page.locator("button:has(span[x-text='selectModeLabel'])").click()
    for item_id in item_ids:
        page.locator(f"tr[data-item-id='{item_id}']").click()
    open_bulk_actions(page)
    expect(page.get_by_test_id("bulk-disc-format")).to_be_visible()


def test_bulk_sets_and_clears_the_disc_format_of_the_films_only(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    film = insert_item(data, title="DiscFmt Bulkfilm", media_type="dvd")
    book = insert_item(data, title="DiscFmt Bulkbook", media_type="book")

    page.goto(f"{live_server['url']}/browse?q=DiscFmt+Bulk")
    page.wait_for_load_state("networkidle")
    _pick_rows(page, film, book)
    page.locator("#bulk-disc-format-select").select_option(label="4K UHD + Blu-ray")
    with page.expect_response(lambda r: r.url.endswith("/api/items/bulk-update")):
        page.get_by_test_id("bulk-disc-format-apply").click()

    # The toast is stored before the reload and shown by the page that comes back.
    toast = page.locator("#toast-container")
    expect(toast).to_have_text("Updated 1 item", timeout=10_000)
    assert _stored(data, film) == "bluray,uhd"
    assert _stored(data, book) is None

    # Let the first toast go, or the second assertion would be satisfied by it.
    expect(toast).not_to_contain_text("Updated", timeout=15_000)
    # The book was left alone by the edit, and is still selected with the film.
    expect(page.get_by_text("2 selected", exact=True)).to_be_visible()
    with page.expect_response(lambda r: r.url.endswith("/api/items/bulk-update")):
        page.get_by_test_id("bulk-disc-format-clear").click()
    expect(toast).to_have_text("Updated 1 item", timeout=10_000)
    assert _stored(data, film) is None
    assert_page_quiet(page)


@pytest.mark.parametrize("locale", ["en", "de"])
@pytest.mark.parametrize("width", [320, 390])
def test_bulk_disc_format_group_stays_in_viewport(live_server, authed_page, own_rows, width, locale):
    """Measure element boxes, not only scrollWidth (G43): the bar is sticky, and the
    longest set is the one most likely to be cut."""
    item_id = insert_item(
        live_server["data_dir"], title=f"DiscFmt Geometry {width} {locale}", media_type="dvd"
    )
    page = authed_page
    if locale != "en":
        page.set_extra_http_headers({"Accept-Language": locale})
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(f"{live_server['url']}/browse?q=DiscFmt+Geometry+{width}+{locale}")
    page.wait_for_load_state("networkidle")
    _pick_rows(page, item_id)
    group = page.get_by_test_id("bulk-disc-format")
    expect(group).to_be_visible()
    page.locator("#bulk-disc-format-select").select_option(label="4K UHD + Blu-ray + DVD")
    label, text_w, box_w = page.evaluate(
        """() => {
            const s = document.getElementById('bulk-disc-format-select');
            const cs = getComputedStyle(s);
            const label = s.options[s.selectedIndex].text;
            const c = document.createElement('canvas').getContext('2d');
            c.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
            const box = s.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
            return [label, c.measureText(label).width, box];
        }"""
    )
    # 24px: the select's own dropdown arrow takes room inside the content box.
    assert text_w + 24 <= box_w, (label, text_w, box_w)
    rights = page.evaluate(
        """() => [...document.querySelectorAll(
            "[data-testid='bulk-disc-format'], [data-testid='bulk-disc-format'] *")]
            .map(e => [e.getAttribute('data-testid') || e.tagName, e.getBoundingClientRect().right,
                       window.innerWidth])"""
    )
    for name, right, inner in rights:
        assert right <= inner, (name, right, inner)


@pytest.mark.parametrize("width, height", [(320, 640), (390, 800), (844, 390)])
def test_bulk_bar_leaves_half_the_screen_and_reaches_its_last_control(
        live_server, authed_page, own_rows, width, height):
    """Each group added to the bar makes it taller, and at 320 px it once covered Done."""
    item_id = insert_item(
        live_server["data_dir"], title=f"DiscFmt Bar {width}", media_type="dvd")
    page = authed_page
    page.set_viewport_size({"width": width, "height": height})
    page.goto(f"{live_server['url']}/browse?q=DiscFmt+Bar+{width}")
    page.wait_for_load_state("networkidle")
    _pick_rows(page, item_id)
    bar = page.get_by_test_id("bulk-bar")
    delete = page.get_by_role("button", name="Delete Selected")
    expect(bar).to_be_visible()
    assert bar.bounding_box()["height"] <= height / 2 + 1
    delete.click(trial=True)
    # Playwright scrolls a button to an edge or the middle of the window, and the two
    # sticky bars cover those. A person scrolls it into the space between them, which
    # is needed when rows of earlier tests make the controls above it taller.
    done = page.get_by_role("button", name="Done", exact=True)
    for _ in range(2):  # the bulk bar can move with the first scroll
        done.evaluate("""b => {
            const top = document.querySelector('[data-top-bar]').getBoundingClientRect().bottom;
            const bottom = document.querySelector('[data-testid="bulk-bar"]').getBoundingClientRect().top;
            const box = b.getBoundingClientRect();
            window.scrollBy(0, box.top + box.height / 2 - (top + bottom) / 2);
        }""")
    done.click()
    expect(bar).to_be_hidden()
    assert_page_quiet(page)


def _boot_empty(server_factory, browser):
    server = server_factory()
    base = server["url"]
    credentials = _run_setup_wizard(browser, base)
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{base}/login")
    pg.fill("input[name=username]", credentials["username"])
    pg.fill("input[name=password]", credentials["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{base}/", timeout=10_000)
    return server, base, ctx, pg


def test_the_filter_leaves_with_the_last_format_and_returns_with_the_next(server_factory, browser):
    server, base, ctx, page = _boot_empty(server_factory, browser)
    data = server["data_dir"]
    insert_item(data, title="DiscFmt Unspecified", media_type="dvd")

    # No film has a format; the filter shows only because the address names one.
    keep_filters_open(page)
    page.goto(f"{base}/browse?disc_format=uhd")
    slot = page.locator("#disc-format-control")
    expect(page.locator("#disc-format-filter")).to_have_value("uhd")
    with _grid_swap(page):
        _chips(page).filter(has_text="Disc format").locator("button").click()
    expect(page.locator("#disc-format-filter")).to_have_count(0)
    expect(slot).to_have_count(1)  # the wrapper stays, so a later swap can fill it

    # A format recorded elsewhere appears on the next search of the open page.
    pack = insert_item(data, title="DiscFmt Pack", media_type="dvd", disc_format="bluray,uhd")
    with _grid_swap(page):
        page.locator('select[name="sort"]').select_option("title_asc")
    expect(page.locator("#disc-format-filter")).to_be_visible()
    _filter(page, "uhd")
    grid = page.locator("#item-grid")
    expect(grid).to_contain_text("DiscFmt Pack")
    expect(grid).not_to_contain_text("DiscFmt Unspecified")
    assert _stored(data, pack) == "bluray,uhd"
    assert_page_quiet(page)
    assert_page_clean(page)
    ctx.close()


def test_edit_page_shows_the_disc_format_for_a_film_only(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    film = insert_item(data, title="DiscFmt Editfilm", media_type="dvd")
    page.goto(f"{live_server['url']}/item/{film}/edit")
    page.wait_for_load_state("networkidle")
    nav = page.locator("[data-section-nav='media']")
    section = page.get_by_test_id("edit-section-media")
    select = page.get_by_test_id("disc-format-select")
    expect(nav).to_be_visible()
    expect(section).to_be_visible()
    expect(select).to_be_visible()

    # Nothing is stored, so a book has no use for the control.
    page.locator("#media_type").select_option("book")
    expect(select).to_be_hidden()
    expect(section).to_be_hidden()
    expect(nav).to_be_hidden()
    page.locator("#media_type").select_option("dvd")
    expect(select).to_be_visible()

    select.select_option(label="4K UHD + Blu-ray")
    page.get_by_test_id("save-btn").click()
    page.wait_for_url(re.compile(rf"/item/{film}$"))
    expect(page.get_by_test_id("disc-format")).to_contain_text("4K UHD + Blu-ray")
    assert _stored(data, film) == "bluray,uhd"
    assert_page_quiet(page)
