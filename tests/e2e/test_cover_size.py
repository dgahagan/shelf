"""Browse-only sizing on real native routes, cookies, HTMX and range input.

Injected PageTransitionEvent cases exercise the restore branch; only the actual
Back/Forward journey is browser history evidence, not proof of BFCache use.
"""

from contextlib import contextmanager
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    ADMIN_PASSWORD, ADMIN_USERNAME, _boot_server, _run_setup_wizard,
    assert_page_clean, attach_page_guard, insert_item,
)


pytestmark = pytest.mark.e2e
PERCENTAGES = (50, 60, 70, 80, 90, 100, 120, 140, 160, 180, 200)
ENDPOINT = "/api/ui/cover-size-owner"
VIEWER_PASSWORD = "synthetic-size-password"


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
        return {columns: getComputedStyle(grid).gridTemplateColumns,
            width: box.width, ratio: box.width / box.height,
            font: getComputedStyle(card.querySelector('p')).fontSize,
            transform: getComputedStyle(card).transform,
            overflow: document.documentElement.scrollWidth > window.innerWidth};
    }""")


@pytest.mark.parametrize("width,touch", [(320, False), (375, True), (1366, False)])
def test_all_positions_reflow_only_grid_and_preserve_native_default(sizing_server, browser, width, touch):
    with _page(browser, sizing_server, viewport={"width": width, "height": 900}, has_touch=touch) as page:
        expect(page.locator(".cover-card").first).to_be_visible()
        baseline, data = _metrics(page), _data(sizing_server)
        requests = []
        page.on("request", lambda request: requests.append((request.method, request.url)))
        for percentage in PERCENTAGES:
            _choose(page, percentage)
            metrics = _metrics(page)
            assert not metrics["overflow"] and metrics["transform"] == "none"
            assert metrics["font"] == baseline["font"]
            assert abs(metrics["ratio"] - baseline["ratio"]) < 0.01
            if percentage == 100:
                assert metrics == baseline
        assert requests == [], "Sizing itself must not fetch catalogue, preferences or providers"
        assert _data(sizing_server) == data
        page.reload()
        expect(page.locator("[data-cover-size-output]")).to_have_text("200%")


def test_real_htmx_filter_list_selection_and_load_more_keep_size(sizing_server, browser):
    with _page(browser, sizing_server) as page:
        _choose(page, 140)
        data = _data(sizing_server)
        with page.expect_response(lambda response: "/api/search" in response.url):
            page.locator("select#type-filter").select_option("book")
        expect(page.locator("[data-cover-size-output]")).to_have_text("140%")
        for _ in range(4):
            page.mouse.wheel(0, 100_000)
        expect(page.locator("a[data-item-id]")).to_have_count(66)
        page.get_by_role("button", name="Select", exact=True).click()
        page.get_by_role("button", name="Select All", exact=True).click()
        expect(page.locator("[x-text='selectedLabel']")).to_have_text("66 selected")
        with page.expect_response(lambda response: "/api/search" in response.url):
            page.get_by_test_id("view-list").click()
        expect(page.get_by_role("slider", name="Cover size", exact=True)).to_be_hidden()
        with page.expect_response(lambda response: "/api/search" in response.url):
            page.get_by_test_id("view-grid").click()
        expect(page.locator("[data-cover-size-output]")).to_have_text("140%")
        assert page.locator("[data-cover-size-control]").count() == 1
        assert _data(sizing_server) == data


def test_print_ignores_screen_scale_and_home_remains_unmodified(sizing_server, browser):
    with _page(browser, sizing_server) as page:
        page.emulate_media(media="print")
        baseline = _metrics(page)
        page.emulate_media(media="screen")
        _choose(page, 200)
        page.emulate_media(media="print")
        assert _metrics(page) == baseline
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


def test_cross_tab_storage_and_actual_back_forward_history(sizing_server, browser):
    with _page(browser, sizing_server) as page:
        _choose(page, 200)
        other = attach_page_guard(page.context.new_page())
        try:
            other.goto(sizing_server["url"] + "/browse")
            expect(other.locator("[data-cover-size-output]")).to_have_text("200%")
            _choose(other, 60)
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


@pytest.mark.parametrize("failure", ["held", "503"])
def test_restore_reply_and_retry_never_save_pending_page_only_edits(sizing_server, browser, failure):
    with _page(browser, sizing_server) as page:
        _choose(page, 200)
        key, held = _key(page), []
        url = sizing_server["url"] + ENDPOINT
        if failure == "held":
            page.route(url, lambda route: held.append(route))
        else:
            page.route(url, lambda route: route.fulfill(status=503, content_type="application/json", body='{"ok":false}'))
        with page.expect_request(url):
            page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
        if failure == "503":
            expect(page.locator("[data-cover-size-retry]")).to_be_visible()
        else:
            expect(page.locator("[data-cover-size-control]")).to_have_attribute("data-cover-size-persistence", "checking")
        _choose(page, 140)
        assert page.evaluate("key => localStorage.getItem(key)", key) == "200"
        with page.expect_response(url):
            if failure == "held":
                held[0].fulfill(response=held[0].fetch())
            else:
                page.unroute(url)
                page.get_by_role("button", name="Retry saving", exact=True).click()
        expect(page.locator("[data-cover-size-control]")).to_have_attribute("data-cover-size-persistence", "ready")
        expect(page.locator("[data-cover-size-output]")).to_have_text("140%")
        assert page.evaluate("key => localStorage.getItem(key)", key) == "200"
        page.get_by_role("slider", name="Cover size", exact=True).press("ArrowRight")
        assert page.evaluate("key => localStorage.getItem(key)", key) == "160"


def test_changed_account_cannot_rebind_or_save_from_old_tab(sizing_server, browser):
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
            with page.expect_response(sizing_server["url"] + ENDPOINT):
                page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
            expect(page.locator("[data-cover-size-control]")).to_have_attribute("data-cover-size-persistence", "page-only")
            _choose(page, 140)
            assert page.evaluate("keys => keys.map(key => localStorage.getItem(key))", [original_key, other_key]) == ["200", "60"]
            assert_page_clean(other)
        finally:
            other.close()


@pytest.mark.parametrize("failure", ["read", "write"])
def test_storage_refusal_keeps_native_input_and_truthful_status(sizing_server, browser, failure):
    with _page(browser, sizing_server) as page:
        page.context.add_init_script("""(() => {
            const original = Storage.prototype.METHOD;
            Storage.prototype.METHOD = function(key, ...args) {
                if (key.startsWith('shelf.coverSize.v2:')) throw new DOMException('Synthetic refusal', 'SecurityError');
                return original.call(this, key, ...args);
            };
        })()""".replace("METHOD", "getItem" if failure == "read" else "setItem"))
        page.reload()
        _choose(page, 140)
        expected = "Saved for this account" if failure == "read" else "Browser storage is unavailable"
        expect(page.locator("[data-cover-size-status]")).to_contain_text(expected)
