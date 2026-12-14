"""Browse-only sizing on real native routes, cookies, HTMX and range input.

There is no owner/session restore protocol. Synthetic page events below prove
no sizing request is made; native Back/Forward is not a BFCache eligibility claim.
"""

from contextlib import contextmanager
from math import floor
import sqlite3
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    ADMIN_PASSWORD, ADMIN_USERNAME, _boot_server, _run_setup_wizard,
    assert_page_clean, attach_page_guard, insert_item,
)


pytestmark = pytest.mark.e2e
PERCENTAGES = (50, 60, 70, 80, 90, 100, 120, 140, 160, 180, 200)
VIEWER_PASSWORD = "synthetic-size-password"
# Independent baseline: exact 984276695a5e6daa56461fd1e2c538ff71e961ec,
# static/css/input.css .cover-grid: auto-fill/minmax(160px, 1fr), gap 1.25rem.
# item_card.html's block wrappers stretch the artwork to each equal grid track.
NATIVE_MIN_CARD_PX = 160
NATIVE_GAP_REM = 1.25
GEOMETRY_TOLERANCE_PX = 0.25  # Allow subpixel track distribution, not whole pixels.


def _login(page, server, username=ADMIN_USERNAME, password=ADMIN_PASSWORD):
    page.goto(server["url"] + "/login")
    page.fill("input[name=username]", username)
    page.fill("input[name=password]", password)
    page.click("button[type=submit]")
    page.wait_for_url(server["url"] + "/")


@contextmanager
def _page(browser, server, **options):
    context = browser.new_context(locale="en-US", service_workers="block", **options)
    page = attach_page_guard(context.new_page())
    try:
        _login(page, server)
        page.goto(server["url"] + "/browse")
        assert page.locator("html").get_attribute("data-cover-size-mount") == urlsplit(server["url"]).path
        yield page
        assert_page_clean(page)
    finally:
        context.close()


@pytest.fixture(scope="module", params=["", "/ingress/test"])
def sizing_server(request, upc_stub, browser):
    from app.config import MEDIA_TYPES

    mount = request.param
    with _boot_server(
        {"SHELF_BASE_PATH": mount}, clear_env=("SHELF_I18N",), upc_stub_url=upc_stub["url"],
        target="tests.e2e.prefix_app:app" if mount else "app.main:app", mount=mount,
    ) as server:
        _run_setup_wizard(browser, server["url"])
        for index, media_type in enumerate(MEDIA_TYPES):
            insert_item(server["data_dir"], title=f"Sizing {media_type}", media_type=media_type,
                        isbn=f"97866100{index:05d}", wishlisted=index % 2 == 0)
        # Enough rows to exercise a real native load-more sentinel as well.
        for index in range(65):
            insert_item(server["data_dir"], title=f"Sizing page {index:02d}", isbn=f"97866200{index:05d}")
        with _page(browser, server) as page:
            token = page.evaluate("window.csrfToken()")
            response = page.request.post(server["url"] + "/api/users", form={
                "username": "size-viewer", "password": VIEWER_PASSWORD, "role": "viewer",
            }, headers={"X-CSRF-Token": token})
            assert response.ok and response.json()["ok"] is True
        yield server


def _choose(page, percentage):
    slider = page.get_by_role("slider", name="Cover size", exact=True)
    expect(slider).to_be_enabled()
    slider.press("Home")
    for _ in range(PERCENTAGES.index(percentage)):
        slider.press("ArrowRight")
    expect(slider).to_have_value(str(PERCENTAGES.index(percentage)))
    expect(slider).to_have_attribute("aria-valuetext", f"{percentage}%")
    expect(page.locator("[data-cover-size-output]")).to_have_text(f"{percentage}%")


def _key(page):
    return page.evaluate("""() => 'shelf.coverSize.v2:' + encodeURIComponent(
        document.documentElement.dataset.coverSizeMount) + ':u:' + document.documentElement.dataset.coverSizeAccount""")


def _data(server):
    with sqlite3.connect(server["data_dir"] / "shelf.db") as db:
        return {name: tuple(db.execute(f"SELECT * FROM {name} ORDER BY rowid")) for name in (
            "items", "item_copies", "user_item_state", "settings", "lists", "list_items", "household_members",
        )}


def _metrics(page):
    return page.locator("[data-browse-cover-size]").evaluate("""grid => {
        const card = grid.querySelector('.cover-card'), box = card.getBoundingClientRect();
        const style = getComputedStyle(grid), gridBox = grid.getBoundingClientRect();
        return {columns: style.gridTemplateColumns, display: style.display,
            tracks: style.gridTemplateColumns.split(' ').map(value => parseFloat(value)),
            contentWidth: gridBox.width - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)
                - parseFloat(style.borderLeftWidth) - parseFloat(style.borderRightWidth),
            rootRem: parseFloat(getComputedStyle(document.documentElement).fontSize),
            gap: parseFloat(style.columnGap),
            cardWidths: Array.from(grid.querySelectorAll('.cover-card'), card => card.getBoundingClientRect().width),
            width: box.width, ratio: box.width / box.height,
            font: getComputedStyle(card.querySelector('p')).fontSize,
            transform: getComputedStyle(card).transform,
            overflow: document.documentElement.scrollWidth > window.innerWidth};
    }""")


def _assert_geometry(page, percentage):
    metrics = _metrics(page)
    width, gap = metrics["contentWidth"], NATIVE_GAP_REM * metrics["rootRem"]
    assert width > 0 and gap > 0
    # Expectations use only the measured container/rem and source-pinned native
    # constants plus the requested scale, never observed tracks or a 100% sample.
    minimum = min(width, NATIVE_MIN_CARD_PX * percentage / 100)
    columns = max(1, floor((width + gap) / (minimum + gap)))
    card_width = (width - (columns - 1) * gap) / columns
    detail = f"{percentage}%: content={width}, gap={gap}, minimum={minimum}"
    assert metrics["display"] == "grid", detail
    assert len(metrics["tracks"]) == columns, f"grid column count: {detail}; observed={metrics['columns']}"
    assert metrics["gap"] == pytest.approx(gap, abs=GEOMETRY_TOLERANCE_PX, rel=0), detail
    assert metrics["tracks"] == pytest.approx([card_width] * columns, abs=GEOMETRY_TOLERANCE_PX, rel=0), detail
    assert metrics["cardWidths"], detail
    assert metrics["cardWidths"] == pytest.approx(
        [card_width] * len(metrics["cardWidths"]), abs=GEOMETRY_TOLERANCE_PX, rel=0,
    ), f"artwork widths: {detail}"
    assert metrics["width"] == pytest.approx(card_width, abs=GEOMETRY_TOLERANCE_PX, rel=0), detail
    return metrics


@pytest.mark.parametrize("width,touch", [(320, False), (375, True), (1366, False)])
def test_all_positions_reflow_only_grid_and_preserve_native_default(sizing_server, browser, width, touch):
    with _page(browser, sizing_server, viewport={"width": width, "height": 900}, has_touch=touch) as page:
        expect(page.locator(".cover-card").first).to_be_visible()
        baseline, data = _assert_geometry(page, 100), _data(sizing_server)
        requests = []
        page.on("request", lambda request: requests.append((request.method, request.url)))
        if touch:
            slider = page.get_by_role("slider", name="Cover size", exact=True)
            expect(slider).to_be_enabled()
            slider.scroll_into_view_if_needed()
            box = slider.bounding_box()
            assert box is not None
            touched = []
            for percentage, x in ((50, box["x"] + 1), (200, box["x"] + box["width"] - 1)):
                # Native touchscreen input on the actual range, not JS events
                # or keyboard input masquerading as touch-enabled coverage.
                page.touchscreen.tap(x, box["y"] + box["height"] / 2)
                expect(slider).to_have_value(str(PERCENTAGES.index(percentage)))
                expect(slider).to_have_attribute("aria-valuetext", f"{percentage}%")
                expect(page.locator("[data-cover-size-output]")).to_have_text(f"{percentage}%")
                touched.append(_assert_geometry(page, percentage))
            assert len(touched[0]["tracks"]) > len(touched[1]["tracks"])
            assert touched[0]["width"] < touched[1]["width"]
        positions = {}
        for percentage in PERCENTAGES:
            _choose(page, percentage)
            metrics = positions[percentage] = _assert_geometry(page, percentage)
            assert not metrics["overflow"] and metrics["transform"] == "none"
            assert metrics["font"] == baseline["font"]
            assert abs(metrics["ratio"] - baseline["ratio"]) < 0.01
            if percentage == 100:
                assert metrics == baseline
        if width == 1366:
            # Adjacent slider positions need not change the integer track count.
            assert len(positions[50]["tracks"]) > len(positions[100]["tracks"]) > len(positions[200]["tracks"])
            assert positions[50]["width"] < positions[100]["width"] < positions[200]["width"]
        assert requests == [], "Sizing itself must not fetch catalogue, preferences or providers"
        assert _data(sizing_server) == data
        page.reload()
        expect(page.locator("[data-cover-size-output]")).to_have_text("200%")
        _assert_geometry(page, 200)


def test_real_htmx_filter_list_selection_and_load_more_keep_size(sizing_server, browser):
    with _page(browser, sizing_server) as page:
        _choose(page, 140)
        _assert_geometry(page, 140)
        data = _data(sizing_server)
        page.locator("[data-browse-cover-size]").evaluate("grid => grid.setAttribute('data-geometry-before-filter', '')")
        with page.expect_response(lambda response: "/api/search" in response.url):
            page.locator("select#type-filter").select_option("book")
        # A response/unchanged label alone cannot establish that HTMX swapped.
        expect(page.locator("[data-geometry-before-filter]")).to_have_count(0)
        expect(page.locator("[data-browse-cover-size]")).to_be_visible()
        expect(page.locator("[data-cover-size-output]")).to_have_text("140%")
        filtered = _assert_geometry(page, 140)
        for _ in range(4):
            page.mouse.wheel(0, 100_000)
        expect(page.locator("a[data-item-id]")).to_have_count(66)
        expect(page.locator("#load-more")).to_have_count(0)
        loaded = _assert_geometry(page, 140)
        assert len(loaded["cardWidths"]) == 66 > len(filtered["cardWidths"])
        page.get_by_role("button", name="Select", exact=True).click()
        page.get_by_role("button", name="Select All", exact=True).click()
        expect(page.locator("[x-text='selectedLabel']")).to_have_text("66 selected")
        with page.expect_response(lambda response: "/api/search" in response.url):
            page.get_by_test_id("view-list").click()
        expect(page.get_by_role("slider", name="Cover size", exact=True)).to_be_hidden()
        expect(page.locator("[data-browse-cover-size]")).to_have_count(0)
        covers = page.locator("td[data-col='cover'] > :first-child")
        expect(covers.first).to_be_visible()
        # Exact984 item_row.html uses w-8/h-12 (2rem/3rem), not grid
        # density or a guessed table-column width that ignores cell padding.
        list_geometry = covers.evaluate_all("""covers => ({
            rem: parseFloat(getComputedStyle(document.documentElement).fontSize),
            sizes: covers.map(cover => {
                const box = cover.getBoundingClientRect();
                return [box.width, box.height];
            })
        })""")
        assert list_geometry["sizes"]
        for size in list_geometry["sizes"]:
            assert size == pytest.approx([2 * list_geometry["rem"], 3 * list_geometry["rem"]], abs=GEOMETRY_TOLERANCE_PX, rel=0)
        with page.expect_response(lambda response: "/api/search" in response.url):
            page.get_by_test_id("view-grid").click()
        expect(covers).to_have_count(0)
        expect(page.locator("[data-browse-cover-size]")).to_be_visible()
        expect(page.locator("[data-cover-size-output]")).to_have_text("140%")
        _assert_geometry(page, 140)
        assert page.locator("[data-cover-size-control]").count() == 1
        assert _data(sizing_server) == data


def test_print_ignores_screen_scale_and_home_remains_unmodified(sizing_server, browser):
    with _page(browser, sizing_server) as page:
        page.emulate_media(media="print")
        baseline = _assert_geometry(page, 100)
        page.emulate_media(media="screen")
        _choose(page, 200)
        page.emulate_media(media="print")
        assert _assert_geometry(page, 100) == baseline
        expect(page.locator("[data-cover-size-control]")).to_be_hidden()
        page.emulate_media(media="screen")
        page.goto(sizing_server["url"] + "/")
        assert page.locator("[data-cover-size-control]").count() == 0
        assert page.locator("html").get_attribute("data-cover-size-account") is None


def test_no_javascript_retains_existing_browse_fallback(sizing_server, browser):
    with _page(browser, sizing_server, java_script_enabled=False) as page:
        expect(page.locator("[data-nojs-item-id]").first).to_be_visible()
        expect(page.locator("[data-cover-size-input]")).to_be_disabled()
        assert page.locator("[data-cover-size-input]").get_attribute("value") == "5"


def test_same_account_reload_and_actual_back_forward_history(sizing_server, browser):
    with _page(browser, sizing_server) as page:
        _choose(page, 200)
        other = attach_page_guard(page.context.new_page())
        try:
            other.goto(sizing_server["url"] + "/browse")
            expect(other.locator("[data-cover-size-output]")).to_have_text("200%")
            _choose(other, 60)
            page.reload()  # Each document reads its account's local value on load.
            expect(page.locator("[data-cover-size-output]")).to_have_text("60%")
            page.goto(sizing_server["url"] + "/")
            page.go_back()
            expect(page.locator("[data-cover-size-output]")).to_have_text("60%")
            _choose(page, 180)
            page.go_forward()
            page.go_back()
            expect(page.locator("[data-cover-size-output]")).to_have_text("180%")
            assert_page_clean(other)
        finally:
            other.close()


@pytest.mark.parametrize("persisted", [False, True])
def test_page_events_need_no_confirmation_and_slider_never_uses_network(sizing_server, browser, persisted):
    with _page(browser, sizing_server) as page:
        _choose(page, 200)
        key, requests = _key(page), []
        page.on("request", lambda request: requests.append((request.method, request.url)))
        page.evaluate("persisted => window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted}))", persisted)
        _choose(page, 140)
        assert page.evaluate("key => localStorage.getItem(key)", key) == "140"
        assert requests == []
        assert page.locator("[data-cover-size-status], [data-cover-size-retry]").count() == 0


def test_new_account_document_uses_an_independent_key_and_old_document_does_not_rebind(sizing_server, browser):
    with _page(browser, sizing_server) as page:
        _choose(page, 200)
        original_key = _key(page)
        other = attach_page_guard(page.context.new_page())
        try:
            other.goto(sizing_server["url"] + "/")
            other.evaluate("document.querySelector('form[action$=\"/logout\"]').submit()")
            other.wait_for_url(sizing_server["url"] + "/login")
            _login(other, sizing_server, "size-viewer", VIEWER_PASSWORD)
            other.goto(sizing_server["url"] + "/browse")
            _choose(other, 60)
            other_key = _key(other)
            assert original_key != other_key
            _choose(page, 140)
            assert page.evaluate("keys => keys.map(key => localStorage.getItem(key))", [original_key, other_key]) == ["140", "60"]
            page.reload()
            assert _key(page) == other_key
            expect(page.locator("[data-cover-size-output]")).to_have_text("60%")
            assert_page_clean(other)
        finally:
            other.close()


@pytest.mark.parametrize("failure", ["read", "write", "getter"])
def test_storage_refusal_is_silent_and_keeps_native_input_working(sizing_server, browser, failure):
    with _page(browser, sizing_server) as page:
        if failure == "getter":
            # Native Browse must not have a first-visit shortcut-hint timer
            # pending when this test refuses every localStorage getter.
            page.evaluate("localStorage.setItem('shelf-shortcuts-seen', '1')")
            page.reload()
            # The finite model also covers a refused first getter without
            # changing unrelated native Browse storage behaviour.
            page.evaluate("Object.defineProperty(window, 'localStorage', {get() {throw new DOMException('Synthetic refusal', 'SecurityError');}})")
        else:
            page.context.add_init_script("""(() => {
                const original = Storage.prototype.METHOD;
                Storage.prototype.METHOD = function(key, ...args) {
                    if (key.startsWith('shelf.coverSize.v2:')) throw new DOMException('Synthetic refusal', 'SecurityError');
                    return original.call(this, key, ...args);
                };
            })()""".replace("METHOD", "getItem" if failure == "read" else "setItem"))
            page.reload()
        _choose(page, 140)
        expect(page.locator("[data-cover-size-output]")).to_have_text("140%")
        expect(page.get_by_role("slider", name="Cover size", exact=True)).to_be_enabled()
        assert page.locator("[data-cover-size-status], [data-cover-size-retry]").count() == 0
