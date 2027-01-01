"""E2E tests: browse page — empty state, grid/list, search, filters."""
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_clean,
    attach_page_guard,
    insert_item,
    keep_filters_open,
)

pytestmark = pytest.mark.e2e


def test_browse_empty_state(isolated_sort_session):
    """A library with no items says so and links to Scan; the first item
    replaces the message."""
    server, pg = isolated_sort_session
    empty = pg.locator("#item-grid [data-testid='empty-state']")
    cards = pg.locator("#item-grid [data-testid='item-grid'] [data-item-id]")

    pg.goto(f"{server['url']}/browse")
    expect(empty.get_by_text("No items found")).to_be_visible()
    expect(empty.get_by_role("link")).to_be_visible()
    expect(empty.get_by_role("link")).to_have_attribute("href", "/scan")
    expect(cards).to_have_count(0)

    insert_item(server["data_dir"], title="First Item Of All", media_type="book",
                isbn="9780009995017")
    pg.reload()
    expect(cards.filter(has_text="First Item Of All")).to_be_visible()
    expect(cards).to_have_count(1)
    expect(empty).to_have_count(0)


def test_browse_shows_items(live_server, authed_page):
    """Items seeded into the DB appear on the browse page with a non-empty grid."""
    insert_item(live_server["data_dir"], title="Dune", media_type="book", isbn="9780441013593")
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text("Dune")
    # Verify the item grid is populated (catches silent CSP / JS breakage)
    grid = authed_page.locator("[data-testid='item-grid'], table tbody")
    assert grid.count() > 0, "Item grid not rendered — possible JS framework error"


@pytest.mark.firefox
def test_browse_search(live_server, authed_page):
    """A search keeps the matching book and drops the other one."""
    insert_item(live_server["data_dir"], title="Searchprobe Lantern", media_type="book", isbn="9780009995024")
    insert_item(live_server["data_dir"], title="Searchprobe Compass", media_type="book", isbn="9780009995031")
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    results = authed_page.locator("#item-grid [data-item-id]")
    lantern = results.filter(has_text="Searchprobe Lantern")
    compass = results.filter(has_text="Searchprobe Compass")
    expect(lantern).to_be_visible()
    expect(compass).to_be_visible()

    # Two search inputs exist (mobile hidden, desktop visible) — use the visible one
    search = authed_page.locator("input[name=q]:visible").first
    with authed_page.expect_response(lambda r: "/api/search" in r.url and "q=Lantern" in r.url):
        search.fill("Lantern")

    expect(lantern).to_be_visible()
    expect(compass).to_have_count(0)


def test_browse_grid_list_toggle(live_server, authed_page):
    """The view buttons switch between cards and a table, each with the item in it."""
    insert_item(live_server["data_dir"], title="Viewprobe Sextant", media_type="book", isbn="9780009995048")
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    cards = authed_page.locator("#item-grid [data-testid='item-grid']")
    table = authed_page.locator("#item-grid table")
    card = cards.locator("[data-item-id]").filter(has_text="Viewprobe Sextant")
    row = table.locator("tr[data-item-id]").filter(has_text="Viewprobe Sextant")
    expect(card).to_be_visible()
    expect(table).to_have_count(0)

    with authed_page.expect_response(lambda r: "/api/search" in r.url):
        authed_page.locator("[data-testid='view-list']").click()
    expect(row).to_be_visible()
    expect(cards).to_have_count(0)

    with authed_page.expect_response(lambda r: "/api/search" in r.url):
        authed_page.locator("[data-testid='view-grid']").click()
    expect(card).to_be_visible()
    expect(table).to_have_count(0)


@pytest.mark.firefox
def test_browse_filters_restored_on_return(live_server, authed_page):
    """Issue #8: leaving Browse and coming back via a bare /browse link must
    repopulate the filter controls AND re-apply them to the results."""
    insert_item(live_server["data_dir"], title="Restorable Novel", media_type="book", isbn="9780009990014")
    insert_item(live_server["data_dir"], title="Restorable Disc", media_type="dvd", isbn="9780009990021")

    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    authed_page.locator("select#type-filter").select_option("dvd")
    expect(authed_page.locator("#item-grid")).not_to_contain_text("Restorable Novel")
    # The URL gaining the filter is the observable signal that updateUrl() ran
    # and mirrored the querystring into sessionStorage. Waiting on it (rather
    # than on the swap alone) keeps the test off htmx's settle timing.
    expect(authed_page).to_have_url(re.compile(r"media_type_filter=dvd"))

    # Leave Browse, then return via a bare /browse URL (no query params).
    authed_page.goto(f"{live_server['url']}/series")
    authed_page.wait_for_load_state("networkidle")
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")

    # Control repopulated...
    expect(authed_page.locator("select#type-filter")).to_have_value("dvd")
    # ...and actually applied to the results.
    expect(authed_page.locator("#item-grid")).to_contain_text("Restorable Disc")
    expect(authed_page.locator("#item-grid")).not_to_contain_text("Restorable Novel")


def test_browse_clear_all_filters_drops_restore(live_server, authed_page):
    """'Clear all' must also drop the stored querystring, so a later return to
    /browse does not resurrect the filters."""
    insert_item(live_server["data_dir"], title="Clearable Novel", media_type="book", isbn="9780009990038")
    insert_item(live_server["data_dir"], title="Clearable Disc", media_type="dvd", isbn="9780009990045")

    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    authed_page.locator("select#type-filter").select_option("dvd")
    expect(authed_page).to_have_url(re.compile(r"media_type_filter=dvd"))
    authed_page.get_by_role("button", name="Clear all", exact=True).click()
    expect(authed_page).not_to_have_url(re.compile(r"media_type_filter=dvd"))

    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("select#type-filter")).to_have_value("")
    expect(authed_page.locator("#item-grid")).to_contain_text("Clearable Novel")


def test_browse_search_survives_other_filter_change_on_narrow_viewport(live_server, authed_page):
    """Issue #8 defect 3: Browse had a mobile and a desktop search box, both
    name='q'. Every OTHER control's hx-include matched both, sending
    'q=typed&q=', and the last, empty one won: changing any other filter on a
    narrow viewport silently wiped the search. There is one box now."""
    insert_item(live_server["data_dir"], title="Narrow Foundation", media_type="book", isbn="9780009990052")
    insert_item(live_server["data_dir"], title="Narrow Neuromancer", media_type="book", isbn="9780009990069")

    authed_page.set_viewport_size({"width": 480, "height": 900})
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")

    search = authed_page.locator("input[name=q]:visible").first
    with authed_page.expect_response(lambda r: "/api/search" in r.url):
        search.fill("Narrow Foundation")

    grid = authed_page.locator("#item-grid")
    expect(grid).to_contain_text("Narrow Foundation")
    expect(grid).not_to_contain_text("Narrow Neuromancer")

    # Now change a different filter — its hx-include picks up the search box.
    # On a narrow viewport the filter panel is collapsed behind a toggle.
    authed_page.get_by_role("button", name="Filters").click()
    authed_page.locator("select#type-filter").select_option("book")
    authed_page.wait_for_load_state("networkidle")

    expect(grid).to_contain_text("Narrow Foundation")
    expect(grid).not_to_contain_text("Narrow Neuromancer")


def _seed_two_pages(live_server, prefix, start):
    """75 items — more than the 60/page default, so page 2 exists."""
    for i in range(75):
        insert_item(live_server["data_dir"], title=f"{prefix} {i:03d}",
                    media_type="book", isbn=f"{start + i}")


def _scroll_to_bottom(page):
    for _ in range(6):
        page.mouse.wheel(0, 20000)
        page.wait_for_timeout(400)


@pytest.mark.firefox
def test_infinite_scroll_appends_rows_in_list_view(live_server, authed_page):
    """Issue #7: list view must append ROWS, never cover cards.

    Also guards the wiring itself: both branches of item_grid.html sit inside
    <template x-if>, whose content Alpine clones in at runtime. htmx does not
    observe DOM mutations, so without browse.js's MutationObserver calling
    htmx.process(), hx-trigger="revealed" is never registered and nothing
    loads at all.
    """
    _seed_two_pages(live_server, "ListScroll", 9787710000001)
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    authed_page.locator("[data-testid='view-list']").click()
    authed_page.wait_for_timeout(800)

    rows = authed_page.locator("table tbody tr[data-item-id]")
    before = rows.count()
    _scroll_to_bottom(authed_page)

    assert rows.count() > before, "list view did not append more rows"
    assert authed_page.locator("a[data-item-id] .cover-card").count() == 0, \
        "list view appended cover cards instead of rows (#7)"
    # Rows swapped into the sentinel <tr> instead of <tbody> would nest.
    assert authed_page.evaluate("document.querySelectorAll('tr tr').length") == 0, \
        "rows were swapped inside a <tr> — wrong sentinel swap target"


def test_infinite_scroll_appends_cards_in_grid_view(live_server, authed_page):
    """Grid view keeps appending cover cards."""
    _seed_two_pages(live_server, "GridScroll", 9787720000008)
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    authed_page.locator("[data-testid='view-grid']").click()
    authed_page.wait_for_timeout(800)

    cards = authed_page.locator("a[data-item-id]")
    before = cards.count()
    _scroll_to_bottom(authed_page)
    assert cards.count() > before, "grid view did not append more cards"


def test_search_with_a_plus_sign_keeps_scrolling(server_factory, browser):
    """A search for `C++` must reach page two as `C++`, not as `C  ` (G164).

    The request is read from the sentinel's own fetch; the test builds no URL.
    Own server (G34): every matching book here is this test's, and no other
    file's rows can match.
    """
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    for i in range(75):
        insert_item(server["data_dir"], title=f"C++ volume {i:03d}",
                    media_type="book", isbn=f"{9787730000001 + i}")
    ctx = browser.new_context()
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{server['url']}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{server['url']}/", timeout=10_000)
    page.goto(f"{server['url']}/browse")
    page.wait_for_load_state("networkidle")

    # The visible search box; the other one is hidden at this width.
    search = page.locator("input[name=q]:visible").first
    with page.expect_response(lambda r: "/api/search" in r.url and "page=" not in r.url):
        search.press_sequentially("C++")
    cards = page.locator("a[data-item-id]")
    expect(cards.first).to_be_visible()
    assert cards.count() < 75, "page one already holds every match"

    with page.expect_request(lambda r: "/api/search" in r.url and "page=2" in r.url) as req:
        _scroll_to_bottom(page)
    assert parse_qs(urlsplit(req.value.url).query)["q"] == ["C++"]
    # Retries: the request is seen before its cards are on the page.
    expect(cards).to_have_count(75)
    assert_page_clean(page)
    ctx.close()


def _login_with_seeded_storage(browser, live_server, setup_admin, storage):
    """Log in through a fresh context with localStorage seeded before first
    paint. `authed_page` builds its context inside the fixture, so it cannot
    be used here: an `add_init_script` has to run before the very first
    navigation, and the page must still go through the real login flow or
    `/browse` just redirects to `/login`. Mirrors `authed_page`'s five-line
    login sequence, then navigates to /browse. Returns (ctx, page) — the
    caller owns closing the context, after an `assert_page_clean(page)` at the
    end of the test body.
    """
    ctx = browser.new_context()
    script = "\n".join(
        f"localStorage.setItem({json.dumps(k)}, {json.dumps(v)});"
        for k, v in storage.items()
    )
    ctx.add_init_script(script)
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{live_server['url']}/login")
    pg.fill("input[name=username]", setup_admin["username"])
    pg.fill("input[name=password]", setup_admin["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    # Login lands on Home since 0.37.1; every caller here is a Browse test, so
    # the helper still owes them a page on /browse.
    pg.goto(f"{live_server['url']}/browse")
    pg.wait_for_load_state("networkidle")
    return ctx, pg


def test_column_picker_only_in_list_view(live_server, authed_page):
    """The column picker is a list-view-only control."""
    insert_item(live_server["data_dir"], title="Picker Visibility Probe",
                media_type="book", isbn="9780009991011")
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")

    picker = authed_page.locator("[data-testid='column-picker']")
    expect(picker).to_be_hidden()

    authed_page.locator("[data-testid='view-list']").click()
    expect(picker).to_be_visible()


def test_hiding_a_column_persists_across_reload(live_server, authed_page):
    """Unticking a column in the picker hides it live and across a reload,
    and is recorded in the shelf-columns localStorage blob."""
    insert_item(live_server["data_dir"], title="Column Hide Probe",
                media_type="book", isbn="9780009991028", authors="Jane Doe")
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    authed_page.locator("[data-testid='view-list']").click()
    # G42: the list view lives inside <template x-if> — wait for a positive
    # painted state (a locked, always-on column) before asserting hidden.
    expect(authed_page.locator("td[data-col=title]").first).to_be_visible()

    authed_page.locator("[data-testid='column-picker']").click()
    expect(authed_page.locator("[data-testid='column-menu']")).to_be_visible()
    authed_page.locator("input[type=checkbox][data-col=author]").uncheck()

    expect(authed_page.locator("th[data-col=author]")).to_be_hidden()
    author_cells = authed_page.locator("td[data-col=author]")
    # to_be_hidden() passes on a locator that matches NOTHING, so a typo'd
    # selector would read as "hidden" and this pin would defend nothing (G31).
    assert author_cells.count() > 0
    for i in range(author_cells.count()):
        expect(author_cells.nth(i)).to_be_hidden()

    stored = authed_page.evaluate("JSON.parse(localStorage.getItem('shelf-columns'))")
    assert stored is not None and isinstance(stored, dict)
    assert stored.get("author") is False

    authed_page.reload()
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("td[data-col=title]").first).to_be_visible()
    expect(authed_page.locator("th[data-col=author]")).to_be_hidden()
    author_cells = authed_page.locator("td[data-col=author]")
    assert author_cells.count() > 0
    for i in range(author_cells.count()):
        expect(author_cells.nth(i)).to_be_hidden()


def test_reset_restores_defaults(live_server, authed_page):
    """Reset restores the registry's default-on set and drops the stored blob."""
    insert_item(live_server["data_dir"], title="Reset Defaults Probe",
                media_type="book", isbn="9780009991035")
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    authed_page.locator("[data-testid='view-list']").click()
    expect(authed_page.locator("td[data-col=title]").first).to_be_visible()

    authed_page.locator("[data-testid='column-picker']").click()
    expect(authed_page.locator("[data-testid='column-menu']")).to_be_visible()
    # Hide two default-on columns, enable a default-off one.
    authed_page.locator("input[type=checkbox][data-col=author]").uncheck()
    authed_page.locator("input[type=checkbox][data-col=location]").uncheck()
    authed_page.locator("input[type=checkbox][data-col=value]").check()

    expect(authed_page.locator("th[data-col=author]")).to_be_hidden()
    expect(authed_page.locator("th[data-col=location]")).to_be_hidden()
    expect(authed_page.locator("th[data-col=value]")).to_be_visible()

    authed_page.locator("[data-testid='columns-reset']").click()

    expect(authed_page.locator("th[data-col=author]")).to_be_visible()
    expect(authed_page.locator("th[data-col=location]")).to_be_visible()
    expect(authed_page.locator("th[data-col=value]")).to_be_hidden()

    stored = authed_page.evaluate("localStorage.getItem('shelf-columns')")
    assert stored is None


def test_stale_storage_is_ignored(live_server, browser, setup_admin):
    """A hand-edited/stale shelf-columns blob (unknown name, locked column
    turned off, a name missing entirely) must not break the page or win over
    a locked column — and a missing name falls back to its registry default."""
    insert_item(live_server["data_dir"], title="Stale Storage Probe",
                media_type="book", isbn="9780009991042")
    storage = {
        "shelf-columns": json.dumps({"bogus": True, "title": False, "author": False}),
        "shelf-view": "list",
    }
    ctx, pg = _login_with_seeded_storage(browser, live_server, setup_admin, storage)
    pg.wait_for_load_state("networkidle")

    # Locked column wins over the hand-edited blob.
    expect(pg.locator("td[data-col=title]").first).to_be_visible()
    # Explicitly turned off in the blob.
    expect(pg.locator("td[data-col=author]").first).to_be_hidden()
    # Not mentioned in the blob at all — falls back to its registry default (on).
    expect(pg.locator("td[data-col=media_type]").first).to_be_visible()

    assert_page_clean(pg)
    ctx.close()


def test_two_tabs_do_not_overwrite_each_others_columns(live_server, browser, setup_admin):
    """Two open Browse tabs are concurrent writers of one `shelf-columns` key.

    Both mount holding a complete snapshot. Tab A hides Author; tab B, whose
    in-memory copy predates that, enables Value. If B serialises its stale
    snapshot wholesale, Author comes back and A's choice is silently lost —
    the user only finds out on reload. Both changes must survive.
    """
    insert_item(live_server["data_dir"], title="Two Tab Probe",
                media_type="book", isbn="9780009991073", authors="Jane Doe")
    ctx, page_a = _login_with_seeded_storage(
        browser, live_server, setup_admin, {"shelf-view": "list"}
    )
    page_a.wait_for_load_state("networkidle")
    expect(page_a.locator("td[data-col=title]").first).to_be_visible()

    # Tab B mounts from the same defaults, BEFORE A changes anything — this is
    # what makes its snapshot stale a moment later.
    page_b = attach_page_guard(ctx.new_page())
    page_b.goto(f"{live_server['url']}/browse")
    page_b.wait_for_load_state("networkidle")
    expect(page_b.locator("td[data-col=title]").first).to_be_visible()

    # A hides a default-on column.
    page_a.locator("[data-testid='column-picker']").click()
    expect(page_a.locator("[data-testid='column-menu']")).to_be_visible()
    page_a.locator("input[type=checkbox][data-col=author]").uncheck()
    expect(page_a.locator("th[data-col=author]")).to_be_hidden()

    # B enables a default-off column, still holding its pre-A snapshot.
    page_b.locator("[data-testid='column-picker']").click()
    expect(page_b.locator("[data-testid='column-menu']")).to_be_visible()
    page_b.locator("input[type=checkbox][data-col=value]").check()
    expect(page_b.locator("th[data-col=value]")).to_be_visible()

    stored = page_b.evaluate("JSON.parse(localStorage.getItem('shelf-columns'))")
    assert stored.get("author") is False, \
        "tab B's write resurrected the column tab A hid (lost update)"
    assert stored.get("value") is True, "tab B's own change was not persisted"

    # The reload is the point: it is where a user would discover the loss.
    page_a.reload()
    page_a.wait_for_load_state("networkidle")
    expect(page_a.locator("td[data-col=title]").first).to_be_visible()
    author_cells = page_a.locator("td[data-col=author]")
    # to_be_hidden() passes on a locator matching nothing (G31).
    assert author_cells.count() > 0
    for i in range(author_cells.count()):
        expect(author_cells.nth(i)).to_be_hidden()
    expect(page_a.locator("th[data-col=value]")).to_be_visible()

    assert_page_clean(page_a)
    assert_page_clean(page_b)
    ctx.close()


def test_locked_columns_are_not_in_the_picker(live_server, authed_page):
    """select, cover and title are always-on and never offered in the menu."""
    insert_item(live_server["data_dir"], title="Locked Columns Probe",
                media_type="book", isbn="9780009991059")
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    authed_page.locator("[data-testid='view-list']").click()
    expect(authed_page.locator("td[data-col=title]").first).to_be_visible()

    authed_page.locator("[data-testid='column-picker']").click()
    menu = authed_page.locator("[data-testid='column-menu']")
    expect(menu).to_be_visible()

    for name in ("select", "cover", "title"):
        expect(menu.locator(f"input[type=checkbox][data-col={name}]")).to_have_count(0)


def test_infinite_scroll_appends_rows_with_custom_columns(live_server, browser, setup_admin):
    """Same regression as test_infinite_scroll_appends_rows_in_list_view, but
    with a non-default column set (value on, author off) seeded into storage
    before load — the one thing the unit suite cannot see: the MutationObserver
    -> htmx.process() path plus Alpine re-evaluating x-show on rows swapped in
    after mount."""
    _seed_two_pages(live_server, "CustomColScroll", 9787730000005)
    storage = {
        "shelf-columns": json.dumps({"value": True, "author": False}),
        "shelf-view": "list",
    }
    ctx, pg = _login_with_seeded_storage(browser, live_server, setup_admin, storage)
    pg.wait_for_load_state("networkidle")
    expect(pg.locator("td[data-col=title]").first).to_be_visible()
    pg.wait_for_timeout(800)

    rows = pg.locator("table tbody tr[data-item-id]")
    before = rows.count()
    _scroll_to_bottom(pg)

    assert rows.count() > before, "list view did not append more rows"
    assert pg.locator("a[data-item-id] .cover-card").count() == 0, \
        "list view appended cover cards instead of rows (#7)"
    assert pg.evaluate("document.querySelectorAll('tr tr').length") == 0, \
        "rows were swapped inside a <tr> — wrong sentinel swap target"

    # The custom column set must apply to rows appended after mount too.
    author_cells = pg.locator("td[data-col=author]")
    after_count = author_cells.count()
    assert after_count > 0
    for i in range(after_count):
        expect(author_cells.nth(i)).to_be_hidden()

    assert_page_clean(pg)
    ctx.close()


def test_browse_has_no_pageerrors_in_either_view(live_server, authed_page):
    """Grid view, then list view with every pickable column switched on —
    zero uncaught page errors in either state."""
    insert_item(live_server["data_dir"], title="No Page Errors Probe",
                media_type="book", isbn="9780009991066")
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("a[data-item-id]").first).to_be_visible()

    authed_page.locator("[data-testid='view-list']").click()
    expect(authed_page.locator("td[data-col=title]").first).to_be_visible()

    authed_page.locator("[data-testid='column-picker']").click()
    menu = authed_page.locator("[data-testid='column-menu']")
    expect(menu).to_be_visible()
    checkboxes = menu.locator("input[type=checkbox][data-col]")
    col_names = [checkboxes.nth(i).get_attribute("data-col") for i in range(checkboxes.count())]
    for i in range(len(col_names)):
        cb = checkboxes.nth(i)
        if not cb.is_checked():
            cb.check()

    for name in col_names:
        expect(authed_page.locator(f"td[data-col={name}]").first).to_be_visible()


def test_browse_url_state_preserved(live_server, authed_page):
    """A filter in the address sets its control and narrows the rows, and
    survives a reload and a new sort."""
    # "000" sorts first by title, so both rows would be on the first page.
    insert_item(live_server["data_dir"], title="000 Addressprobe Disc", media_type="dvd", isbn="9780009995055")
    insert_item(live_server["data_dir"], title="000 Addressprobe Novel", media_type="book", isbn="9780009995062")

    def expect_only_the_disc():
        expect(authed_page.locator("select#type-filter")).to_have_value("dvd")
        results = authed_page.locator("#item-grid [data-item-id]")
        expect(results.filter(has_text="000 Addressprobe Disc")).to_be_visible()
        expect(results.filter(has_text="000 Addressprobe Novel")).to_have_count(0)

    authed_page.goto(f"{live_server['url']}/browse?media_type_filter=dvd")
    authed_page.wait_for_load_state("networkidle")
    expect_only_the_disc()

    authed_page.reload()
    authed_page.wait_for_load_state("networkidle")
    expect_only_the_disc()

    with authed_page.expect_response(lambda r: "/api/search" in r.url and "sort=title_asc" in r.url):
        authed_page.locator("select[name=sort]").select_option("title_asc")
    expect(authed_page).to_have_url(re.compile(r"sort=title_asc"))
    expect(authed_page).to_have_url(re.compile(r"media_type_filter=dvd"))
    expect_only_the_disc()


def _reset_browse_storage(page, base_url):
    """Clear remembered preferences from this page's own server origin before
    each scenario; a fresh context alone does not isolate the server's data."""
    page.goto(f"{base_url}/browse")
    page.evaluate("() => { localStorage.clear(); sessionStorage.clear(); }")


@pytest.fixture
def isolated_sort_session(server_factory, browser):
    """A signed-in page on a new, empty server, for a test that needs to know
    every row there is: the empty state, and the two-item sort."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    context = browser.new_context()
    page = attach_page_guard(context.new_page())
    try:
        page.goto(f"{server['url']}/login")
        page.fill("input[name=username]", credentials["username"])
        page.fill("input[name=password]", credentials["password"])
        page.click("button[type=submit]")
        page.wait_for_url(f"{server['url']}/", timeout=10_000)
        yield server, page
        assert_page_clean(page)
    finally:
        context.close()


@pytest.mark.firefox
def test_browse_sort_restored_in_new_session(isolated_sort_session):
    """Issue #13: the sort-only restore path (no stored filter querystring —
    e.g. a brand new tab, since sessionStorage is per-tab) set the select's
    value but fired the request with htmx.trigger, which is unreliable at init
    time. The dropdown showed the saved sort while the rows stayed in the
    server's default newest-first order. Both must now agree."""
    live_server, authed_page = isolated_sort_session
    # The default newest sort intentionally has no tie-break for rows inserted
    # in the same second. Rather than assuming one undefined order, observe the
    # probe pair and choose the alphabetical sort that reverses it. The test
    # then remains meaningful whichever tie order SQLite happened to return.
    insert_item(live_server["data_dir"], title="Zza Sortprobe Alpha", media_type="book", isbn="9780009990113")
    insert_item(live_server["data_dir"], title="Zzb Sortprobe Beta", media_type="book", isbn="9780009990120")

    _reset_browse_storage(authed_page, live_server["url"])
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")

    grid = authed_page.locator("#item-grid")
    expect(authed_page.locator("select[name=sort]")).to_have_value("newest")
    assert "sort=" not in authed_page.url
    default_text = grid.inner_text()
    default_alpha_first = default_text.index("Zza Sortprobe Alpha") < default_text.index("Zzb Sortprobe Beta")

    sort_value = "title_desc" if default_alpha_first else "title_asc"
    first_title = "Zzb Sortprobe Beta" if sort_value == "title_desc" else "Zza Sortprobe Alpha"
    second_title = "Zza Sortprobe Alpha" if sort_value == "title_desc" else "Zzb Sortprobe Beta"

    authed_page.locator("select[name=sort]").select_option(sort_value)
    expect(authed_page).to_have_url(re.compile(rf"sort={sort_value}"))
    text = grid.inner_text()
    assert text.index(first_title) < text.index(second_title)

    # Simulate a new tab: sessionStorage (the filter querystring) is per-tab and
    # starts empty, while localStorage (the sort preference) persists. This is
    # the branch restoreFilters() declines and restoreSort() must handle.
    authed_page.evaluate("() => sessionStorage.removeItem('shelf-browse-qs')")
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")

    # Control repopulated...
    expect(authed_page.locator("select[name=sort]")).to_have_value(sort_value)
    # ...and, the actual regression, applied to the rows.
    expect(authed_page).to_have_url(re.compile(rf"sort={sort_value}"))
    text = authed_page.locator("#item-grid").inner_text()
    assert text.index(first_title) < text.index(second_title), (
        f"sort control shows {sort_value} but rows came back in the server's default order"
    )


def test_browse_sort_restore_keeps_list_view(live_server, authed_page):
    """The restored-sort request must carry `view`, or the server renders grid
    cards that get swapped into the list table (the issue #7 failure mode)."""
    insert_item(live_server["data_dir"], title="Zzc Listprobe Alpha", media_type="book", isbn="9780009990137")
    insert_item(live_server["data_dir"], title="Zzd Listprobe Beta", media_type="book", isbn="9780009990144")

    _reset_browse_storage(authed_page, live_server["url"])
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")
    authed_page.locator("[data-testid='view-list']").click()
    expect(authed_page.locator("#item-grid table")).to_have_count(1)
    # title_desc, not title_asc: ascending happens to match the server's default
    # row order here, so it could not tell a restored sort from a stale one.
    authed_page.locator("select[name=sort]").select_option("title_desc")
    expect(authed_page).to_have_url(re.compile(r"sort=title_desc"))

    authed_page.evaluate("() => sessionStorage.removeItem('shelf-browse-qs')")
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")

    # Still a list, not grid cards stuffed into a table...
    expect(authed_page.locator("#item-grid table")).to_have_count(1)
    # ...and the sort survived alongside the view.
    text = authed_page.locator("#item-grid").inner_text()
    assert text.index("Zzd Listprobe Beta") < text.index("Zzc Listprobe Alpha")


@pytest.mark.parametrize("width", [768, 1062, 1280])
def test_browse_view_toggle_not_clipped(live_server, authed_page, width):
    """Issue #14: the view toggle is a flex item with overflow-hidden (for its
    rounded corners). Without shrink-0 it was squeezed below its content width
    and the List button was clipped at every desktop width."""
    authed_page.set_viewport_size({"width": width, "height": 800})
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")

    metrics = authed_page.evaluate(
        """() => {
            const t = document.querySelector('[data-testid=view-toggle]');
            const l = document.querySelector('[data-testid=view-list]');
            const tb = t.getBoundingClientRect(), lb = l.getBoundingClientRect();
            return {scrollW: t.scrollWidth, clientW: t.clientWidth,
                    listRight: lb.right, toggleRight: tb.right};
        }"""
    )
    assert metrics["scrollW"] <= metrics["clientW"], (
        f"view toggle squeezed at {width}px: content {metrics['scrollW']}px "
        f"in {metrics['clientW']}px box"
    )
    assert metrics["listRight"] <= metrics["toggleRight"] + 0.5, (
        f"List view button clipped at {width}px"
    )


@pytest.mark.firefox
def test_browse_language_filter_narrows_and_composes(live_server, authed_page):
    """T10: the language filter narrows the row set and composes with the
    media-type filter — including after the OOB swap replaces the selects."""
    insert_item(live_server["data_dir"], title="Sprachprobe Deutsch",
                media_type="book", isbn="9780007770014", language="de")
    insert_item(live_server["data_dir"], title="Sprachprobe Deutsch Disc",
                media_type="dvd", isbn="9780007770021", language="de")
    insert_item(live_server["data_dir"], title="Sprachprobe English",
                media_type="book", isbn="9780000777003", language="en")
    keep_filters_open(authed_page)
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")

    # Select renders (library now contains languages) and narrows to German
    lang_el = authed_page.locator("select#language-filter")
    expect(lang_el).to_be_visible()
    lang_el.select_option("de")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text("Sprachprobe Deutsch")
    expect(authed_page.locator("body")).not_to_contain_text("Sprachprobe English")

    # Compose with media type ON THE SWAPPED SELECT (exercises the OOB
    # fragment's hx-include carrying [name='language'] — R1)
    type_el = authed_page.locator("select#type-filter")
    type_el.select_option("book")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text("Sprachprobe Deutsch")
    expect(authed_page.locator("body")).not_to_contain_text("Sprachprobe Deutsch Disc")
    expect(authed_page.locator("body")).not_to_contain_text("Sprachprobe English")

def test_browse_language_filter_separates_the_chinese_scripts(live_server, authed_page):
    """Traditional and Simplified Chinese are two filter values: choosing
    Traditional lists only that title, and the chip reads its full name."""
    insert_item(live_server["data_dir"], title="Hant Probe Titel",
                media_type="book", isbn="9780007770038", language="zh-Hant")
    insert_item(live_server["data_dir"], title="Hans Probe Titel",
                media_type="book", isbn="9780007770045", language="zh-Hans")
    authed_page.set_viewport_size({"width": 1280, "height": 900})
    keep_filters_open(authed_page)
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.wait_for_load_state("networkidle")

    lang_el = authed_page.locator("select#language-filter")
    expect(lang_el).to_be_visible()
    with authed_page.expect_response(lambda r: "/api/search" in r.url):
        lang_el.select_option("zh-Hant")
    grid = authed_page.locator("#item-grid")
    expect(grid).to_contain_text("Hant Probe Titel")
    expect(grid).not_to_contain_text("Hans Probe Titel")
    chip = authed_page.locator("span.rounded-full", has_text="Chinese (Traditional)")
    expect(chip).to_be_visible()


def test_browse_old_language_code_survives_another_filter_change(live_server, authed_page):
    """A bookmarked ?language=gle selects "Irish", lists the books stored as
    either code, and is still the language after the Type filter changes."""
    for title, kind, isbn, code in [("Gael Probe Ga", "book", "9780007770052", "ga"),
                                    ("Gael Probe Gle", "book", "9780007770069", "gle"),
                                    ("Gael Probe Disc", "dvd", "9780007770076", "gle"),
                                    ("Gael Probe English", "book", "9780007770083", "en")]:
        insert_item(live_server["data_dir"], title=title, media_type=kind, isbn=isbn, language=code)
    authed_page.set_viewport_size({"width": 1280, "height": 900})
    authed_page.goto(f"{live_server['url']}/browse?language=gle")
    authed_page.wait_for_load_state("networkidle")

    chip = authed_page.locator("span.rounded-full", has_text="Irish")
    expect(chip).to_be_visible()
    grid = authed_page.locator("#item-grid")
    expect(grid).to_contain_text("Gael Probe Disc")

    with authed_page.expect_response(lambda r: "/api/search" in r.url):
        authed_page.locator("select#type-filter").select_option("book")
    expect(grid).not_to_contain_text("Gael Probe Disc")
    expect(grid).to_contain_text("Gael Probe Ga")
    expect(grid).to_contain_text("Gael Probe Gle")
    expect(grid).not_to_contain_text("Gael Probe English")
    expect(authed_page.locator("select#language-filter")).to_have_value("ga")
    expect(chip).to_be_visible()
    assert parse_qs(urlsplit(authed_page.url).query)["language"] == ["ga"]


@pytest.mark.parametrize("width", [320, 390])
def test_browse_language_filter_stays_in_viewport_at_mobile_width(live_server, authed_page, width):
    """G43: #language-filter has no declared width, so its longest option sets
    it. With zh-Hant selected its box must end inside the viewport."""
    insert_item(live_server["data_dir"], title=f"Hant Narrow {width}", media_type="book",
                isbn=f"97800077701{width % 100:02d}", language="zh-Hant")
    authed_page.set_viewport_size({"width": width, "height": 800})
    authed_page.goto(f"{live_server['url']}/browse?language=zh-Hant")
    authed_page.wait_for_load_state("networkidle")
    authed_page.get_by_role("button", name="Filters").click()
    lang_el = authed_page.locator("select#language-filter")
    expect(lang_el).to_be_visible()
    expect(lang_el).to_have_value("zh-Hant")
    right = authed_page.evaluate(
        "() => document.querySelector('#language-filter').getBoundingClientRect().right")
    assert right <= width, (right, width)


def test_creator_label_follows_the_type_filter(live_server, authed_page):
    """#119: with Type = Vinyl the list's creator column and the author sort
    option read "Artist"; back on All Types both read "Author" again. The sort
    option is swapped out of band as a bare <option>, never its <select> —
    browse.js binds the select's change listener once at load, so this also
    checks the listener survives the swaps."""
    insert_item(live_server["data_dir"], title="Creator Label Vinyl", media_type="vinyl", isbn="9780009991191")
    page = authed_page
    _reset_browse_storage(page, live_server["url"])
    page.goto(f"{live_server['url']}/browse")
    page.wait_for_load_state("networkidle")
    with page.expect_response(lambda r: "/api/search" in r.url):
        page.locator("[data-testid='view-list']").click()

    header = page.locator("th[data-col=author]")
    option = page.locator("select[name=sort] option[value=author]")
    expect(option).to_have_count(1)

    with page.expect_response(lambda r: "/api/search" in r.url):  # G83
        page.locator("select#type-filter").select_option("vinyl")
    expect(header).to_have_text("Artist")
    expect(option).to_have_text("Artist")

    with page.expect_response(lambda r: "/api/search" in r.url):
        page.locator("select[name=sort]").select_option("author")
    expect(page).to_have_url(re.compile(r"sort=author"))

    with page.expect_response(lambda r: "/api/search" in r.url):
        page.locator("select#type-filter").select_option("")
    expect(header).to_have_text("Author")
    expect(option).to_have_text("Author")
    expect(option).to_have_count(1)
    # The swapped option came back selected, so the control still names the
    # sort the rows are in rather than falling back to the first option.
    expect(page.locator("select[name=sort]")).to_have_value("author")

    # The select element was never replaced, so its persist listener still runs.
    with page.expect_response(lambda r: "/api/search" in r.url):
        page.locator("select[name=sort]").select_option("title_asc")
    assert page.evaluate("() => localStorage.getItem('shelf-sort')") == "title_asc"


def test_the_select_tip_takes_no_clicks(authed_page, live_server):
    """The tip hangs over the toolbar's next line, where a wrapped button can
    be. It must not take that button's click."""
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.get_by_role("button", name="Select", exact=True).hover()
    tip = authed_page.get_by_text("Tap items to select them for bulk actions")
    expect(tip).to_be_visible()
    box = tip.bounding_box()
    hit = authed_page.evaluate(
        "([x, y]) => document.elementFromPoint(x, y).textContent",
        [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2],
    )
    assert not hit.strip().startswith("Tap items to select them")


@pytest.mark.parametrize("width", [390, 1280])
def test_browse_filter_panel_is_folded_and_remembers_being_opened(live_server, authed_page, width):
    """Search stays on the page, with Type and Sort beside it from sm up; the
    rest is one press away. A folded panel still says how many filters are on."""
    page = authed_page
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(f"{live_server['url']}/browse?owned=1")
    button = page.locator("button[aria-controls='filter-panel']")
    owned = page.locator("#owned-filter")
    expect(button).to_have_attribute("aria-expanded", "false")
    expect(button).to_contain_text("1")
    expect(owned).to_be_hidden()
    expect(page.locator("[data-testid='search-input']")).to_be_visible()
    chip = page.locator("[data-remove-filter='owned']")
    expect(chip).to_be_visible()  # a filter that is on shows without the panel
    beside = page.locator("#type-filter, select[name='sort']")
    for control in beside.all():
        expect(control).to_be_visible(visible=width >= 640)
    button.click()
    expect(owned).to_be_visible()
    for control in beside.all():
        expect(control).to_be_visible()
    page.reload()
    expect(button).to_have_attribute("aria-expanded", "true")
    expect(owned).to_be_visible()
    button.click()
    page.reload()
    expect(button).to_have_attribute("aria-expanded", "false")
    expect(owned).to_be_hidden()
    with page.expect_response(lambda r: "/api/search" in r.url):
        chip.click()
    expect(chip).to_have_count(0)
    expect(owned).to_have_value("")


def test_the_type_control_keeps_its_width_after_a_filter(live_server, authed_page):
    """A search re-renders Type out of band: its copy carries the same classes."""
    insert_item(live_server["data_dir"], title="Steady Type", media_type="book", isbn="9780009991207")
    page = authed_page
    page.set_viewport_size({"width": 390, "height": 800})
    keep_filters_open(page)
    page.goto(f"{live_server['url']}/browse")
    types = page.locator("#type-filter")
    expect(types).to_be_visible()
    before = types.bounding_box()["width"]
    with page.expect_response(lambda r: "/api/search" in r.url):
        types.select_option("book")
    expect(page.locator("[data-remove-filter='media_type_filter']")).to_be_visible()
    assert abs(types.bounding_box()["width"] - before) < 1


def test_browse_sort_by_series(isolated_sort_session):
    """Picking Series orders the rows by series and volume, and the address, the
    chip and a reload keep it."""
    server, pg = isolated_sort_session
    # Added in an order that neither newest-first nor the titles give back.
    for title, name, position, label in (
        ("Seriesprobe A", None, None, None),
        ("Seriesprobe B", "Dune", 3.1, "3.10"),
        ("Seriesprobe C", "Dune", 3.9, None),
        ("Seriesprobe D", "Amber", 1, None),
    ):
        insert_item(server["data_dir"], title=title, series_name=name,
                    series_position=position, series_label=label)
    wanted = [re.compile(f"Seriesprobe {letter}") for letter in "DCBA"]
    cards = pg.locator("#item-grid [data-item-id]")
    select = pg.locator("select[name=sort]")
    chip = pg.get_by_text("Sort: Series", exact=True)

    pg.goto(f"{server['url']}/browse")
    expect(cards).to_have_count(4)
    with pg.expect_response(lambda r: "/api/search" in r.url and "sort=series" in r.url):
        select.select_option("series")
    for _ in range(2):
        expect(cards).to_have_text(wanted)
        expect(pg).to_have_url(re.compile(r"[?&]sort=series\b"))
        expect(chip).to_be_visible()
        expect(select).to_have_value("series")
        pg.reload()
