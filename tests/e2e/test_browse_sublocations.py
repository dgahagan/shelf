"""E2E: Browse's Include sublocations box and the copies line under it.

Each case boots its own server (G34) with a small place tree: Garage holds one
book with two copies, its Bin holds another, Office holds a third. Ticked,
Garage therefore shows 2 items and 3 copies; unticked, 1 item and 2 copies.
Requests are armed before the press that sends them (G83), swapped content is
waited out through `.htmx-added` (G189), and the chip is found through
`_chips`, never by page text (G231).
"""
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
    keep_filters_open,
)
from tests.e2e.test_browse_stale_filters import _change_sort, _chips, _open_filter_row
from tests.e2e.test_saved_searches import _link, _open_panel, _save
from tests.e2e.test_up_next import _hold, _wait_until

pytestmark = pytest.mark.e2e

DESKTOP = {"width": 1280, "height": 800}
MOBILE = {"width": 390, "height": 844}
VIEWPORTS = [pytest.param(DESKTOP, id="desktop"), pytest.param(MOBILE, id="phone")]
CHIP = "Including sublocations"


def _boot(server_factory, browser, viewport, *, flat=False, bin_books=0):
    """A fresh server, signed in. Returns (base, ctx, page, ids, server).

    `flat` leaves every place at the top, so Browse has no sublocation to
    offer. `bin_books` adds that many one-copy books to the Bin.
    """
    server = server_factory()
    base = server["url"]
    credentials = _run_setup_wizard(browser, base)
    ids = {}
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        conn.execute("PRAGMA foreign_keys=ON")

        def place(name, parent=None):
            ids[name] = conn.execute(
                "INSERT INTO locations (name, label, parent_id) VALUES (?, ?, ?)",
                (f"{parent} / {name}" if parent and not flat else name, name, None if flat else ids.get(parent)),
            ).lastrowid

        place("Garage")
        place("Bin", "Garage")
        place("Office")
        conn.commit()
    finally:
        conn.close()

    def copies(title, *places):
        item = insert_item(server["data_dir"], title=title)
        db = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
        try:
            for number, name in enumerate(places, 1):
                db.execute(
                    "INSERT INTO item_copies (item_id, copy_number, location_id) VALUES (?, ?, ?)",
                    (item, number, ids[name]),
                )
            db.commit()
        finally:
            db.close()
        return item

    ids["at_garage"] = copies("Garage Book", "Garage", "Garage")
    ids["at_bin"] = copies("Bin Book", "Bin")
    ids["at_office"] = copies("Office Book", "Office")
    for n in range(bin_books):
        copies(f"Bulk {n:03d}", "Bin")

    ctx = browser.new_context(viewport=viewport)
    pg = attach_page_guard(ctx.new_page())
    keep_filters_open(pg)
    pg.goto(f"{base}/login")
    pg.fill("input[name=username]", credentials["username"])
    pg.fill("input[name=password]", credentials["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{base}/", timeout=10_000)
    return base, ctx, pg, ids, server


def _finish(pg, ctx):
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()


def _is_search(response):
    return "/api/search" in response.url


def _settled(pg):
    expect(pg.locator(".htmx-added")).to_have_count(0)


def _box(pg):
    return pg.get_by_test_id("include-sublocations")


def _cards(pg):
    return pg.locator("[data-item-id]")


def _chip(pg):
    return _chips(pg).filter(has_text=CHIP)


def _choose(pg, value):
    with pg.expect_response(_is_search):
        pg.locator("#location-filter").select_option(str(value))


def _tick(pg, on=True):
    with pg.expect_response(_is_search):
        _box(pg).check() if on else _box(pg).uncheck()
    _settled(pg)


def _option(pg, location):
    return pg.locator(f'#location-filter option[value="{location}"]')


def _in_url(pg, present):
    pattern = re.compile(r"include_sublocations=1")
    if present:
        expect(pg).to_have_url(pattern)
    else:
        expect(pg).not_to_have_url(pattern)


def _is_wide(pg, ids):
    """The Garage reading with the box ticked: both books, the chip, the box."""
    expect(_box(pg)).to_be_checked()
    expect(_chip(pg)).to_have_count(1)
    expect(_cards(pg)).to_have_count(2)
    expect(pg.locator("#location-filter")).to_have_value(str(ids["Garage"]))


# 1 --------------------------------------------------------------------------


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_ticking_widens_the_grid_and_the_chip_unticks_it(server_factory, browser, viewport):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, viewport)
    pg.goto(f"{base}/browse")
    _open_filter_row(pg)
    expect(_cards(pg)).to_have_count(3)
    _choose(pg, ids["Garage"])
    expect(_cards(pg)).to_have_count(1)
    expect(_option(pg, ids["Garage"])).to_have_text(re.compile(r"\(1\)$"))
    expect(_chip(pg)).to_have_count(0)
    _settled(pg)

    _tick(pg)
    _is_wide(pg, ids)
    expect(_option(pg, ids["Garage"])).to_have_text(re.compile(r"\(2\)$"))
    _in_url(pg, True)
    text = _chip(pg).inner_text()
    assert CHIP in text

    _tick(pg, on=False)
    expect(_cards(pg)).to_have_count(1)
    expect(_chip(pg)).to_have_count(0)
    expect(_option(pg, ids["Garage"])).to_have_text(re.compile(r"\(1\)$"))
    _in_url(pg, False)

    _tick(pg)
    _is_wide(pg, ids)
    assert _chip(pg).inner_text() == text

    with pg.expect_response(_is_search):
        _chip(pg).locator("button").click()
    _settled(pg)
    expect(_box(pg)).not_to_be_checked()
    expect(_cards(pg)).to_have_count(1)
    expect(_chip(pg)).to_have_count(0)
    _in_url(pg, False)

    _tick(pg)
    _is_wide(pg, ids)
    assert _chip(pg).inner_text() == text
    _finish(pg, ctx)


# 2 --------------------------------------------------------------------------


def test_ticked_before_a_location_widens_only_once_one_is_chosen(server_factory, browser):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP)
    pg.goto(f"{base}/browse")
    expect(_cards(pg)).to_have_count(3)
    expect(_option(pg, ids["Garage"])).to_have_text(re.compile(r"\(1\)$"))

    _tick(pg)
    expect(_cards(pg)).to_have_count(3)
    expect(_option(pg, ids["Garage"])).to_have_text(re.compile(r"\(2\)$"))
    expect(pg.locator("#location-filter")).to_have_value("")

    _choose(pg, ids["Garage"])
    _settled(pg)
    _is_wide(pg, ids)
    expect(pg.locator("#copies-here")).to_have_text("2 items, 3 copies here")
    _finish(pg, ctx)


_SEEN_HINT = "() => localStorage.setItem('shelf-shortcuts-seen', '1')"
_COUNT_TOASTS = """() => {
    window.__toasts = [];
    new MutationObserver((records) => {
        for (const r of records) {
            if (r.target.id !== 'toast-container') continue;
            for (const n of r.addedNodes) window.__toasts.push(n.textContent);
        }
    }).observe(document, {childList: true, subtree: true});
}"""


def _watch_aborts(ctx, pg):
    """Hide the shortcut hint, count toasts, and record failed search requests.

    Call before the page under test loads.
    """
    ctx.add_init_script(f"({_SEEN_HINT})()")
    ctx.add_init_script(f"({_COUNT_TOASTS})()")
    failed = []
    pg.on("requestfailed", lambda r: failed.append(r.url) if _is_search(r) else None)
    return failed


def _finish_aborted(pg, ctx):
    """No console error (app.js drops htmx's for an abort), no toast, no control stuck busy."""
    assert pg.evaluate("window.__toasts") == []
    expect(pg.locator("[aria-busy='true']")).to_have_count(0)
    expect(pg.locator("[data-busy-owned]")).to_have_count(0)
    _finish(pg, ctx)


def _first_held(pg):
    held = []
    _hold(pg, "**/api/search?*", "GET", held, only_first=True)
    return held


def _agree(pg, failed, ids, *, location, type_value=""):
    """The grid, address, chip and controls all name the last choice."""
    _settled(pg)
    expect(pg.locator("#location-filter")).to_have_value(str(ids[location]))
    expect(pg.locator('select[name="media_type_filter"]')).to_have_value(type_value)
    expect(pg).to_have_url(re.compile(rf"location_filter={ids[location]}"))
    if type_value:
        expect(pg).to_have_url(re.compile(rf"media_type_filter={type_value}"))
    expect(_chips(pg)).to_have_count(2 if type_value else 1)
    assert len(failed) == 1, failed


def test_a_second_location_cancels_the_first_and_wins(server_factory, browser):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP)
    failed = _watch_aborts(ctx, pg)
    pg.goto(f"{base}/browse")
    expect(_cards(pg)).to_have_count(3)
    held = _first_held(pg)
    pg.locator("#location-filter").select_option(str(ids["Garage"]))
    _wait_until(pg, lambda: len(held) == 1, "the first Location request")
    pg.locator("#location-filter").select_option(str(ids["Office"]))
    _wait_until(pg, lambda: len(failed) == 1, "the first request to be cancelled")

    expect(_cards(pg)).to_have_count(1)
    expect(_cards(pg).first).to_have_attribute("data-item-id", str(ids["at_office"]))
    _agree(pg, failed, ids, location="Office")
    pg.unroute("**/api/search?*")
    _finish_aborted(pg, ctx)


def test_a_type_chosen_after_a_location_cancels_it_and_both_stand(server_factory, browser):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP)
    failed = _watch_aborts(ctx, pg)
    pg.goto(f"{base}/browse")
    expect(_cards(pg)).to_have_count(3)
    held = _first_held(pg)
    pg.locator("#location-filter").select_option(str(ids["Office"]))
    _wait_until(pg, lambda: len(held) == 1, "the Location request")
    pg.locator('select[name="media_type_filter"]').select_option("book")
    _wait_until(pg, lambda: len(failed) == 1, "the Location request to be cancelled")

    expect(_cards(pg)).to_have_count(1)
    _agree(pg, failed, ids, location="Office", type_value="book")
    pg.unroute("**/api/search?*")
    _finish_aborted(pg, ctx)


def test_typing_during_a_search_cancels_it_and_the_box_is_not_left_busy(server_factory, browser):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP)
    failed = _watch_aborts(ctx, pg)
    pg.goto(f"{base}/browse")
    expect(_cards(pg)).to_have_count(3)
    held = _first_held(pg)
    box = pg.locator('[data-testid="search-input"]:visible')
    box.press_sequentially("Bi")
    _wait_until(pg, lambda: len(held) == 1, "the first search")
    expect(box).to_have_attribute("aria-busy", "true")
    box.press_sequentially("n")
    _wait_until(pg, lambda: len(failed) == 1, "the first search to be cancelled")

    expect(_cards(pg)).to_have_count(1)
    expect(_cards(pg).first).to_have_attribute("data-item-id", str(ids["at_bin"]))
    expect(box).to_have_value("Bin")
    expect(pg).to_have_url(re.compile(r"q=Bin"))
    expect(box).not_to_have_attribute("aria-busy", "true")
    assert len(failed) == 1, failed
    pg.unroute("**/api/search?*")
    _finish_aborted(pg, ctx)


# 3 --------------------------------------------------------------------------


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_the_box_survives_a_sort_a_view_switch_a_reload_and_leaving(server_factory, browser, viewport):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, viewport)
    pg.goto(f"{base}/browse")
    _open_filter_row(pg)
    _choose(pg, ids["Garage"])
    _tick(pg)
    _is_wide(pg, ids)

    _change_sort(pg)
    _settled(pg)
    _is_wide(pg, ids)

    # Both views hold the same two books, so wait for each view's own reply.
    for view in ("list", "grid"):
        with pg.expect_response(lambda r: _is_search(r) and f"view={view}" in r.url) as reply:
            pg.get_by_test_id(f"view-{view}").click()
        assert f"location_filter={ids['Garage']}" in reply.value.url
        assert reply.value.url.count("include_sublocations=1") == 1
        _settled(pg)
        _is_wide(pg, ids)

    pg.reload()
    _open_filter_row(pg)
    _is_wide(pg, ids)

    pg.locator("a[data-item-id]").first.click()
    pg.wait_for_url(re.compile(r"/item/\d+"))
    pg.go_back()
    pg.wait_for_url(re.compile(r"/browse\?"))
    _open_filter_row(pg)
    _is_wide(pg, ids)

    # The tick above ran a swap, so the stored set holds it (G127).
    pg.goto(f"{base}/series")
    pg.goto(f"{base}/browse")
    _open_filter_row(pg)
    _is_wide(pg, ids)
    _in_url(pg, True)
    _finish(pg, ctx)


# 4 --------------------------------------------------------------------------


def test_load_more_keeps_the_wide_set(server_factory, browser):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP, bin_books=65)
    pg.goto(f"{base}/browse?location_filter={ids['Garage']}&include_sublocations=1&sort=title")
    expect(_cards(pg)).to_have_count(60)

    def _reached():
        pg.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        return _cards(pg).count() == 67

    _wait_until(pg, _reached, "every item to load", timeout_ms=15_000)
    # 65 in the Bin plus the two books Garage and its Bin already held.
    expect(_cards(pg)).to_have_count(67)
    expect(pg.locator("#collection-count")).to_have_text("(67)")
    _finish(pg, ctx)


# 5 --------------------------------------------------------------------------


def test_a_saved_search_keeps_the_box(server_factory, browser):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP)
    pg.goto(f"{base}/browse")
    _choose(pg, ids["Garage"])
    _tick(pg)
    _is_wide(pg, ids)
    _save(pg, "Garage and below")
    # Close the panel as a reader would: open, it hangs over the filter pills,
    # and where depends on how the title row wraps (G248).
    pg.get_by_test_id("saved-searches-button").click()
    expect(pg.get_by_test_id("saved-searches-panel")).to_be_hidden()

    pg.get_by_role("button", name="Clear all", exact=True).click()
    expect(_cards(pg)).to_have_count(3)
    _settled(pg)
    expect(_box(pg)).not_to_be_checked()

    _open_panel(pg)
    _link(pg, "Garage and below").click()
    pg.wait_for_url(re.compile(r"include_sublocations=1"))
    _is_wide(pg, ids)
    _finish(pg, ctx)


# 6 --------------------------------------------------------------------------


def test_clear_all_unticks_the_box_and_it_can_be_ticked_again(server_factory, browser):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP)
    pg.goto(f"{base}/browse")
    _choose(pg, ids["Garage"])
    _tick(pg)
    _is_wide(pg, ids)

    with pg.expect_response(_is_search):
        pg.get_by_role("button", name="Clear all", exact=True).click()
    _settled(pg)
    expect(_box(pg)).not_to_be_checked()
    expect(_chips(pg)).to_have_count(0)
    expect(_cards(pg)).to_have_count(3)
    expect(pg.locator("#copies-here")).to_have_text("")
    _in_url(pg, False)

    _tick(pg)
    expect(_box(pg)).to_be_checked()
    expect(_chips(pg)).to_have_count(1)
    expect(_chip(pg)).to_have_count(1)
    expect(_cards(pg)).to_have_count(3)
    _in_url(pg, True)
    _finish(pg, ctx)


def test_clear_all_pressed_while_a_search_is_out_still_clears(server_factory, browser):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP)
    pg.goto(f"{base}/browse")
    _choose(pg, ids["Garage"])
    _tick(pg)
    _is_wide(pg, ids)

    held = []
    _hold(pg, "**/api/search?*", "GET", held, only_first=True)
    pg.locator('select[name="media_type_filter"]').select_option("book")
    _wait_until(pg, lambda: len(held) == 1, "the Type request")
    pg.get_by_role("button", name="Clear all", exact=True).click()
    for route, response in held:
        route.fulfill(response=response)
    held.clear()

    expect(_cards(pg)).to_have_count(3)
    expect(_chips(pg)).to_have_count(0)
    _settled(pg)
    expect(_box(pg)).not_to_be_checked()
    expect(pg.locator("#location-filter")).to_have_value("")
    expect(pg.locator('select[name="media_type_filter"]')).to_have_value("")
    expect(pg).to_have_url(re.compile(r"/browse$"))
    assert not pg.evaluate("sessionStorage.getItem('shelf-browse-qs')")
    pg.unroute("**/api/search?*")
    _finish(pg, ctx)


def test_a_held_control_reply_does_not_undo_a_search_no_control_owns(server_factory, browser):
    """The pin for `dropLateReplies`. Clear all searches by htmx.ajax, so it
    belongs to no control. The Type reply is released only after Clear all
    has answered, so it is a late reply and not an early one."""
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP)
    failed = _watch_aborts(ctx, pg)
    pg.goto(f"{base}/browse")
    _choose(pg, ids["Garage"])
    _settled(pg)
    failed.clear()
    held = _first_held(pg)
    pg.locator('select[name="media_type_filter"]').select_option("book")
    _wait_until(pg, lambda: len(held) == 1, "the Type request")
    pg.get_by_role("button", name="Clear all", exact=True).click()
    expect(_cards(pg)).to_have_count(3)
    expect(pg.locator("#location-filter")).to_have_value("")
    expect(pg.locator('select[name="media_type_filter"]')).to_have_value("")
    for route, response in held:
        try:
            route.fulfill(response=response)
        except Exception:
            pass  # htmx already cancelled it: the attribute did the work
    held.clear()
    pg.wait_for_timeout(500)
    _settled(pg)
    expect(_cards(pg)).to_have_count(3)
    expect(pg.locator("#location-filter")).to_have_value("")
    expect(pg.locator('select[name="media_type_filter"]')).to_have_value("")
    expect(_chips(pg)).to_have_count(0)
    expect(pg).to_have_url(re.compile(r"/browse$"))
    pg.unroute("**/api/search?*")
    _finish(pg, ctx)


# 7 --------------------------------------------------------------------------


def test_a_stored_value_in_a_flat_library_loads_a_page_with_the_box(server_factory, browser):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP, flat=True)
    pg.goto(f"{base}/browse")
    expect(_cards(pg)).to_have_count(3)
    expect(_box(pg)).to_have_count(0)
    household = pg.locator('[x-data="browsePage"]').get_attribute("data-household") or ""
    pg.evaluate(
        """(lib) => {
            sessionStorage.setItem('shelf-browse-qs', 'include_sublocations=1');
            sessionStorage.setItem('shelf-browse-lib', lib);
            window.__sameDocument = true;
        }""",
        household,
    )
    pg.goto(f"{base}/browse")
    pg.wait_for_url(re.compile(r"include_sublocations=1"))
    # The marker set on the old document is gone: this was a full page load.
    expect(_box(pg)).to_be_visible()
    expect(_box(pg)).to_be_checked()
    assert pg.evaluate("window.__sameDocument === undefined")
    expect(_chip(pg)).to_have_count(1)
    _finish(pg, ctx)


# 8 --------------------------------------------------------------------------


def test_the_box_keeps_focus_through_its_own_swap(server_factory, browser):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP)
    pg.goto(f"{base}/browse")
    _choose(pg, ids["Garage"])
    _settled(pg)
    _box(pg).focus()
    with pg.expect_response(_is_search):
        pg.keyboard.press("Space")
    expect(_cards(pg)).to_have_count(2)
    _settled(pg)
    expect(_box(pg)).to_be_checked()
    expect(_box(pg)).to_be_focused()
    _finish(pg, ctx)


# 9 --------------------------------------------------------------------------


def test_the_copies_line_comes_and_goes_with_the_location(server_factory, browser):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP)
    pg.goto(f"{base}/browse")
    expect(pg.locator("#copies-here")).to_have_text("")
    _choose(pg, ids["Garage"])
    expect(pg.locator("#copies-here")).to_have_text("1 item, 2 copies here")
    _settled(pg)

    _choose(pg, "")
    expect(_cards(pg)).to_have_count(3)
    expect(pg.locator("#copies-here")).to_have_text("")
    _settled(pg)

    _choose(pg, ids["Garage"])
    expect(pg.locator("#copies-here")).to_have_text("1 item, 2 copies here")
    _finish(pg, ctx)


# 10 -------------------------------------------------------------------------

WIDTHS = [320, 390, 639, 640, 767, 768, 1023, 1024, 1280, 1440]


def test_the_box_and_the_line_never_overflow_the_page(server_factory, browser):
    base, ctx, pg, ids, _ = _boot(server_factory, browser, DESKTOP)
    for width in WIDTHS:
        pg.set_viewport_size({"width": width, "height": 800})
        pg.goto(f"{base}/browse?location_filter={ids['Garage']}&include_sublocations=1")
        _open_filter_row(pg)
        # Painted, not merely attached, before anything is measured (G42).
        expect(_box(pg)).to_be_visible()
        expect(pg.locator("#copies-here")).to_have_text("2 items, 3 copies here")
        expect(pg.locator("#copies-here p")).to_be_visible()
        widths = pg.evaluate(
            "() => [document.documentElement.scrollWidth, window.innerWidth]"
        )
        assert widths[0] <= widths[1], f"{width}px: scrollWidth {widths[0]} > innerWidth {widths[1]}"
    _finish(pg, ctx)
