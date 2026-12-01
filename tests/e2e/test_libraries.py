"""The library switcher in a real browser (Households 2a, T6).

A second library is seeded straight into the live server's database through
`scoped_connect` (G175), with the session's admin as a member of it and one
book in each library. At desktop and phone width: the account menu lists the
other library, its switch lands on `/`, and Browse then shows only that
library's rows. The 40-character library name must not push the trigger out
of the viewport.

`assert_page_clean` sees only uncaught page errors (G168), so console errors
(CSP violations arrive as console errors), and 5xx responses are collected
here. Cleanup deletes the children before the library: a raw connection has
foreign keys off, so nothing cascades (G149).
"""

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, scoped_connect

pytestmark = pytest.mark.e2e

LONG_NAME = "The Extremely Long Name Of Our Lake House"[:40]
H1_TITLE = "Libraries E2E Home Book"
H2_TITLE = "Libraries E2E Lake Book"

VIEWPORTS = [
    pytest.param({"width": 1280, "height": 800}, id="desktop"),
    pytest.param({"width": 390, "height": 844}, id="mobile"),
]


@pytest.fixture
def second_library(live_server, setup_admin):
    db_path = live_server["data_dir"] / "shelf.db"
    conn = scoped_connect(db_path, household_id=1)
    try:
        lib = conn.execute("INSERT INTO households (name) VALUES (?) RETURNING id", (LONG_NAME,)).fetchone()[0]
        admin_id = conn.execute("SELECT id FROM users WHERE username = ?",
                                (setup_admin["username"],)).fetchone()[0]
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, 'member')",
                     (lib, admin_id))
        h1_item = conn.execute(
            "INSERT INTO items (title, media_type, source, household_id) VALUES (?, 'book', 'test', 1) RETURNING id",
            (H1_TITLE,)).fetchone()[0]
        h2_item = conn.execute(
            "INSERT INTO items (title, media_type, source, household_id) VALUES (?, 'book', 'test', ?) RETURNING id",
            (H2_TITLE, lib)).fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    yield lib
    conn = scoped_connect(db_path, household_id=1)
    try:
        conn.execute("DELETE FROM item_copies WHERE item_id IN (?, ?)", (h1_item, h2_item))
        conn.execute("DELETE FROM items WHERE id IN (?, ?)", (h1_item, h2_item))
        conn.execute("DELETE FROM household_members WHERE household_id = ?", (lib,))
        conn.execute("DELETE FROM households WHERE id = ?", (lib,))
        conn.commit()
    finally:
        conn.close()


def _login(browser, base, creds, viewport):
    ctx = browser.new_context(viewport=viewport)
    page = attach_page_guard(ctx.new_page())
    console_errors, server_errors = [], []
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    page.on("response", lambda r: server_errors.append((r.url, r.status)) if r.status >= 500 else None)
    page.goto(f"{base}/login")
    page.fill("input[name=username]", creds["username"])
    page.fill("input[name=password]", creds["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/", timeout=10_000)
    return ctx, page, console_errors, server_errors


def _trigger_fits(page):
    box = page.get_by_test_id("account-menu-button").bounding_box()
    width = page.viewport_size["width"]
    return box is not None and box["x"] >= 0 and box["x"] + box["width"] <= width


def _switch_from_the_menu(page, base, library_id):
    page.get_by_test_id("account-menu-button").click()
    button = page.locator(f'[data-testid="account-menu-switch"][data-library-id="{library_id}"]')
    expect(button).to_be_visible()
    with page.expect_navigation():
        button.click()
    assert page.url == f"{base}/"


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_switching_library_from_the_account_menu(live_server, browser, setup_admin, second_library, viewport):
    base = live_server["url"]
    ctx, page, console_errors, server_errors = _login(browser, base, setup_admin, viewport)
    try:
        page.goto(f"{base}/browse")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_text(H1_TITLE).first).to_be_visible()
        expect(page.get_by_text(H2_TITLE)).to_have_count(0)
        assert _trigger_fits(page)

        # The menu lists the other library by name.
        page.get_by_test_id("account-menu-button").click()
        switcher = page.get_by_test_id("account-menu-switcher")
        expect(switcher).to_be_visible()
        expect(switcher).to_contain_text(LONG_NAME)
        expect(page.get_by_test_id("account-menu-libraries")).to_be_visible()
        page.keyboard.press("Escape")

        _switch_from_the_menu(page, base, second_library)
        assert _trigger_fits(page)
        if viewport["width"] >= 640:
            expect(page.get_by_test_id("account-menu-library")).to_have_text(LONG_NAME)

        page.goto(f"{base}/browse")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_text(H2_TITLE).first).to_be_visible()
        expect(page.get_by_text(H1_TITLE)).to_have_count(0)

        # The Libraries page marks the active one; switch back from the menu.
        page.goto(f"{base}/libraries")
        active = page.locator(f'[data-testid="library-row"][data-library-id="{second_library}"]')
        expect(active.get_by_test_id("library-active")).to_be_visible()
        _switch_from_the_menu(page, base, 1)
        page.goto(f"{base}/browse")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_text(H1_TITLE).first).to_be_visible()

        assert console_errors == []
        assert server_errors == []
        assert_page_clean(page)
    finally:
        ctx.close()
