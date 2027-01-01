"""E2E: an active Browse filter that nothing matches keeps its control and chip.

Each case boots its own server (G34) and seeds one book, so a filter that
should match nothing cannot inherit a row from an earlier test. Lending is
turned off for the Lent out case only.
"""
import re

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

# (control name, value, chip text)
STALE = [
    ("media_type_filter", "dvd", "Type"),
    ("location_filter", "999", "no longer exists"),
    ("tag", "gone", "gone"),
    ("language", "fr", "French"),
    ("lent_out", "1", "Lent Out"),
]


def _boot(server_factory, browser, viewport, *, lending_off=False):
    server = server_factory()
    base = server["url"]
    credentials = _run_setup_wizard(browser, base)
    insert_item(server["data_dir"], title="Only Book", media_type="book")
    ctx = browser.new_context(viewport=viewport)
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{base}/login")
    pg.fill("input[name=username]", credentials["username"])
    pg.fill("input[name=password]", credentials["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{base}/", timeout=10_000)
    if lending_off:
        # Through the endpoint, so the server's flag cache is dropped.
        csrf = next(c["value"] for c in ctx.cookies() if c["name"] == "csrf_token")
        response = ctx.request.post(f"{base}/api/settings/features/lending",
                                    form={"enabled": "0"}, headers={"X-CSRF-Token": csrf})
        assert response.ok
    return base, ctx, pg


def _chips(pg):
    return pg.locator("span.rounded-full:has(button)")


def _open_filter_row(pg):
    """Most filters are folded behind their button (G127) until somebody opens them."""
    button = pg.locator("button[aria-controls=filter-panel]")
    expect(button).to_have_attribute("aria-expanded", re.compile("true|false"))
    if button.get_attribute("aria-expanded") == "false":
        button.click()


def _change_sort(pg, value="title_asc"):
    with pg.expect_response(lambda r: "/api/search" in r.url):
        pg.locator('select[name="sort"]').select_option(value)


def _finish(pg, ctx):
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()


@pytest.mark.parametrize("name, value, chip", STALE, ids=[s[0] for s in STALE])
def test_a_stale_filter_survives_a_sort_change_and_clears(server_factory, browser, name, value, chip):
    base, ctx, pg = _boot(server_factory, browser, DESKTOP, lending_off=(name == "lent_out"))
    pg.goto(f"{base}/browse?{name}={value}")
    control = pg.locator(f'select[name="{name}"]')
    expect(control).to_have_value(value)
    expect(_chips(pg)).to_have_count(1)
    expect(_chips(pg)).to_contain_text(chip)

    _change_sort(pg)
    expect(control).to_have_value(value)
    mine = _chips(pg).filter(has_text=chip)
    expect(mine).to_have_count(1)
    assert f"{name}={value}" in pg.url and "sort=title_asc" in pg.url

    mine.locator("button").click()
    expect(mine).to_have_count(0)
    expect(pg.locator("#item-grid")).to_contain_text("Only Book")
    assert f"{name}=" not in pg.url
    _finish(pg, ctx)


def test_a_stale_location_survives_a_sort_change_on_a_phone(server_factory, browser):
    base, ctx, pg = _boot(server_factory, browser, MOBILE)
    pg.goto(f"{base}/browse?location_filter=999")
    _open_filter_row(pg)
    control = pg.locator('select[name="location_filter"]')
    expect(control).to_be_visible()
    expect(control).to_have_value("999")
    _change_sort(pg)
    expect(control).to_have_value("999")
    expect(_chips(pg).filter(has_text="no longer exists")).to_have_count(1)
    assert "location_filter=999" in pg.url
    _finish(pg, ctx)


def test_a_stored_stale_location_is_kept_on_a_bare_visit(server_factory, browser):
    base, ctx, pg = _boot(server_factory, browser, DESKTOP)
    pg.goto(f"{base}/browse")
    library = pg.locator('[x-data="browsePage"]').get_attribute("data-household")
    pg.evaluate(
        "([lib]) => { sessionStorage.setItem('shelf-browse-qs', 'location_filter=999');"
        " sessionStorage.setItem('shelf-browse-lib', lib); }",
        [library],
    )
    pg.goto(f"{base}/browse")
    pg.wait_for_url("**/browse?location_filter=999")
    expect(pg.locator('select[name="location_filter"]')).to_have_value("999")
    expect(_chips(pg)).to_contain_text("no longer exists")
    _finish(pg, ctx)


def test_a_filter_stored_in_another_library_is_dropped(server_factory, browser):
    base, ctx, pg = _boot(server_factory, browser, DESKTOP)
    pg.goto(f"{base}/browse")
    pg.evaluate(
        "() => { sessionStorage.setItem('shelf-browse-qs', 'location_filter=999');"
        " sessionStorage.setItem('shelf-browse-lib', '987654'); }"
    )
    pg.goto(f"{base}/browse")
    expect(pg.locator("#item-grid")).to_contain_text("Only Book")
    expect(_chips(pg)).to_have_count(0)
    assert "location_filter" not in pg.url
    assert pg.evaluate("() => sessionStorage.getItem('shelf-browse-qs')") is None
    _finish(pg, ctx)


def test_a_stored_retired_multi_type_does_not_block_a_stale_location(server_factory, browser):
    base, ctx, pg = _boot(server_factory, browser, DESKTOP)
    pg.goto(f"{base}/browse")
    library = pg.locator('[x-data="browsePage"]').get_attribute("data-household")
    pg.evaluate(
        "([lib]) => { sessionStorage.setItem('shelf-browse-qs',"
        " 'location_filter=999&media_types_filter=retired,book');"
        " sessionStorage.setItem('shelf-browse-lib', lib); }",
        [library],
    )
    pg.goto(f"{base}/browse")
    pg.wait_for_url("**/browse?location_filter=999")
    expect(pg.locator('select[name="location_filter"]')).to_have_value("999")
    _finish(pg, ctx)


@pytest.mark.parametrize("viewport", [DESKTOP, MOBILE], ids=["desktop", "phone"])
def test_a_long_unknown_type_fits_and_keeps_its_clear_button(server_factory, browser, viewport):
    base, ctx, pg = _boot(server_factory, browser, viewport)
    pg.goto(f"{base}/browse?media_type_filter={'x' * 200}")
    _open_filter_row(pg)
    expect(pg.locator('select[name="media_type_filter"]')).to_be_visible()
    expect(_chips(pg)).to_be_visible()

    def fits():
        assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
        box = _chips(pg).first.locator("button").bounding_box()
        assert box and box["x"] + box["width"] <= viewport["width"]

    fits()
    _change_sort(pg)
    expect(_chips(pg).first).to_be_visible()
    fits()
    _finish(pg, ctx)
