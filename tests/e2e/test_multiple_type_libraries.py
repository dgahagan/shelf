"""The real library switcher preserves multi-type reads at both URL mounts."""

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import ADMIN_USERNAME, assert_page_clean, attach_page_guard, scoped_connect, keep_filters_open
from tests.e2e.test_multiple_type_filter import login, open_types, selected
from tests.e2e.test_multiple_type_filter import server as server

pytestmark = pytest.mark.e2e


@pytest.fixture
def second_multi_library(server):
    conn = scoped_connect(server["data_dir"] / "shelf.db", household_id=1)
    try:
        library_id = conn.execute(
            "INSERT INTO households (name) VALUES ('Multi second library') RETURNING id",
        ).fetchone()[0]
        admin_id = conn.execute("SELECT id FROM users WHERE username = ?", (ADMIN_USERNAME,)).fetchone()[0]
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, 'member')",
                     (library_id, admin_id))
        ids = {}
        for kind in ("book", "dvd", "cd"):
            ids[kind] = conn.execute(
                "INSERT INTO items (title, media_type, source, household_id) VALUES (?, ?, 'test', ?) RETURNING id",
                ("Multi second " + kind, kind, library_id),
            ).fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    # This server is function-scoped and disposable, including all seeded rows.
    return {"id": library_id, "items": ids}


def _switch(page, base, library_id):
    page.get_by_test_id("account-menu-button").click()
    button = page.locator(f'[data-testid="account-menu-switch"][data-library-id="{library_id}"]')
    expect(button).to_be_visible()
    with page.expect_navigation():
        button.click()
    assert page.url == base + "/"


@pytest.mark.parametrize("width", [390, 1280])
def test_selected_types_and_oob_counts_follow_real_library_switching(server, second_multi_library, browser, width):
    ctx = browser.new_context(locale="en-US", viewport={"width": width, "height": 844})
    page = attach_page_guard(ctx.new_page())
    console_errors, server_errors = [], []
    page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
    page.on("response", lambda response: server_errors.append(response.status) if response.status >= 500 else None)
    try:
        keep_filters_open(page)
        login(page, server)
        for index, (library_id, own, foreign) in enumerate((
            (1, server["ids"], second_multi_library["items"]),
            (second_multi_library["id"], second_multi_library["items"], server["ids"]),
            (1, server["ids"], second_multi_library["items"]),
        )):
            if index:
                _switch(page, server["url"], library_id)
            page.goto(server["url"] + "/browse?q=Multi&media_types_filter=book,dvd")
            expect(page.locator('a[data-item-id]')).to_have_count(2)
            assert {int(value) for value in page.locator('a[data-item-id]').evaluate_all(
                '(nodes) => nodes.map(node => node.dataset.itemId)',
            )} == {own["book"], own["dvd"]}
            open_types(page)
            assert selected(page) == ["book", "dvd"]
            with page.expect_response(lambda response: "/api/search?" in response.url):
                page.locator("#multi-type-filter").select_option(["dvd", "cd"])
            expect(page.locator('a[data-item-id]')).to_have_count(2)
            assert {int(value) for value in page.locator('a[data-item-id]').evaluate_all(
                '(nodes) => nodes.map(node => node.dataset.itemId)',
            )} == {own["dvd"], own["cd"]}
            expect(page.locator("#collection-count")).to_have_text("(2)")
            for item_id in foreign.values():
                expect(page.locator(f'[data-item-id="{item_id}"]')).to_have_count(0)
            assert page.evaluate('document.documentElement.scrollWidth <= document.documentElement.clientWidth')
        assert console_errors == [] and server_errors == []
        assert_page_clean(page)
    finally:
        ctx.close()
