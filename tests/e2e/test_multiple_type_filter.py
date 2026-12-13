from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    ADMIN_PASSWORD, ADMIN_USERNAME, _boot_server, _run_setup_wizard,
    assert_page_clean, attach_page_guard, insert_item,
)

pytestmark = pytest.mark.e2e


@pytest.fixture(params=["", "/ingress/test"])
def server(request, browser, upc_stub):
    prefix = request.param
    with _boot_server({"SHELF_BASE_PATH": prefix}, clear_env=("SHELF_I18N",),
                      upc_stub_url=upc_stub["url"], mount=prefix,
                      target="tests.e2e.prefix_app:app" if prefix else "app.main:app") as running:
        _run_setup_wizard(browser, running["url"])
        running["ids"] = {kind: insert_item(running["data_dir"], title="Multi " + kind, media_type=kind, language="eng")
                          for kind in ("book", "dvd", "cd")}
        yield running
        if prefix:
            assert httpx.get(running["origin"] + "/__report").json() == {"escaped": [], "not_found": []}


def login(page, server):
    page.goto(server["url"] + "/login")
    page.fill("input[name=username]", ADMIN_USERNAME)
    page.fill("input[name=password]", ADMIN_PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(server["url"] + "/")


def open_types(page, width):
    if width < 640:
        page.get_by_text("Filters", exact=True).click()
    page.get_by_text("Select multiple types", exact=True).click()


def selected(page):
    return page.locator('#multi-type-filter option:checked').evaluate_all('(nodes) => nodes.map(n => n.value)')


@pytest.mark.parametrize("width", [390, 1280])
def test_oob_types_chips_view_sort_keyboard_reload_and_restore(server, browser, width):
    ctx = browser.new_context(locale="en-US", viewport={"width": width, "height": 844})
    try:
        page = attach_page_guard(ctx.new_page())
        login(page, server)
        page.goto(server["url"] + "/browse?q=Multi&language=eng")
        open_types(page, width)
        with page.expect_response(lambda r: "/api/search?" in r.url):
            page.locator('#multi-type-filter').select_option(["book", "dvd"])
        expect(page.locator('a[data-item-id]')).to_have_count(2)
        assert selected(page) == ["book", "dvd"]
        expect(page.locator('#type-filter')).to_have_value("")
        assert parse_qs(urlsplit(page.url).query)["media_types_filter"] == ["book,dvd"]
        expect(page.locator('[x-text="pill.label"]').filter(has_text="Types:")).to_contain_text("DVD")
        # A second change exercises the OOB replacement's newly processed trigger.
        with page.expect_response(lambda r: "/api/search?" in r.url):
            page.locator('#multi-type-filter').select_option(["dvd", "cd"])
        expect(page.locator(f'a[data-item-id="{server["ids"]["book"]}"]')).to_have_count(0)
        with page.expect_response(lambda r: "/api/search?" in r.url):
            page.locator('[name="sort"]').select_option("title_desc")
        with page.expect_response(lambda r: "/api/search?" in r.url and "media_types_filter=" in r.url):
            page.get_by_test_id("view-list").click()
        expect(page.locator('tr[data-item-id]')).to_have_count(2)
        assert set(selected(page)) == {"dvd", "cd"}
        page.goto(server["url"] + "/")
        with page.expect_response(lambda r: "/api/search?" in r.url and "media_types_filter=" in r.url):
            page.goto(server["url"] + "/browse")
        expect(page.locator('tr[data-item-id]')).to_have_count(2)
        assert set(selected(page)) == {"dvd", "cd"}
        page.reload()
        if width < 640:
            page.get_by_text("Filters", exact=True).click()
        chip = page.locator('[x-text="pill.label"]').filter(has_text="Types:")
        with page.expect_response(lambda r: "/api/search?" in r.url):
            chip.locator('..').get_by_role('button').click()
        expect(page.locator('tr[data-item-id]')).to_have_count(3)
        assert 'media_types_filter' not in page.url
        assert parse_qs(urlsplit(page.url).query)["language"] == ["en"]
        with page.expect_response(lambda r: "/api/search?" in r.url):
            page.locator('#type-filter').select_option("book")
        expect(page.locator('tr[data-item-id]')).to_have_count(1)
        assert selected(page) == []
        page.locator('#type-filter').focus()
        page.keyboard.press("Escape")
        with page.expect_response(lambda r: "/api/search?" in r.url):
            page.keyboard.press("x")
        expect(page.locator('tr[data-item-id]')).to_have_count(3)
        assert "media_type" not in page.url
        assert page.evaluate('document.documentElement.scrollWidth <= document.documentElement.clientWidth')
        assert_page_clean(page)
    finally:
        ctx.close()


def test_native_form_without_javascript_preserves_other_filters_and_history(server, browser):
    ctx = browser.new_context(locale="en-US", java_script_enabled=False)
    try:
        page = attach_page_guard(ctx.new_page())
        login(page, server)
        page.goto(server["url"] + "/browse?q=Multi&language=eng&sort=title_desc&media_type_filter=book")
        expect(page.locator('[data-nojs-item-id]')).to_have_count(1)
        page.locator('#nojs-type-filter').select_option(["book", "dvd"])
        page.get_by_role("button", name="Apply filters", exact=True).click()
        page.wait_for_url(lambda u: len(parse_qs(urlsplit(u).query).get("media_types_filter", [])) == 2)
        expect(page.locator('[data-nojs-item-id]')).to_have_count(2)
        qs = parse_qs(urlsplit(page.url).query)
        assert qs["q"] == ["Multi"] and qs["language"] == ["en"] and qs["sort"] == ["title_desc"]
        assert "media_type_filter" not in qs
        page.go_back()
        expect(page.locator('[data-nojs-item-id]')).to_have_count(1)
        assert_page_clean(page)
    finally:
        ctx.close()


def test_pagination_and_saved_sort_keep_the_selected_union(server, browser):
    for index in range(65):
        insert_item(server["data_dir"], title=f"Paged multi {index:02d}", media_type="book" if index % 2 else "dvd")
    ctx = browser.new_context(locale="en-US")
    try:
        page = attach_page_guard(ctx.new_page())
        login(page, server)
        page.evaluate("localStorage.setItem('shelf-sort', 'title_asc')")
        with page.expect_response(lambda r: "/api/search?" in r.url and "media_types_filter=" in r.url):
            page.goto(server["url"] + "/browse?q=Paged&media_types_filter=book,dvd")
        expect(page.locator('a[data-item-id]')).to_have_count(60)
        with page.expect_response(lambda r: "/api/search?" in r.url and "page=2" in r.url):
            page.locator('#load-more').scroll_into_view_if_needed()
        expect(page.locator('a[data-item-id]')).to_have_count(65)
        assert parse_qs(urlsplit(page.url).query)["media_types_filter"] == ["book,dvd"]
        assert_page_clean(page)
    finally:
        ctx.close()
