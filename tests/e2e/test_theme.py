"""E2E: the page follows the device until the user picks a theme on /account.

The suite's device is dark (`dark_by_default` in conftest.py), so a test that
means a light one says so. The admin of `live_server` is shared by every E2E
test: each test that saves a choice deletes its row in a `finally`.
"""
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import ADMIN_USERNAME, assert_page_clean, attach_page_guard, insert_item
from tests.e2e.test_scan_failures import (  # noqa: F401 — scan_at and shelf_id are fixtures
    PAGES,
    SIGNED_OUT,
    _on_scan,
    scan_at,
    shelf_id,
)
from tests.e2e.test_sign_out import _cuttable, _sign_in, open_store

pytestmark = pytest.mark.e2e

LIGHT = "rgb(248, 250, 252)"
DARK = "rgb(15, 17, 23)"
_SAVE = "**/api/account/theme"


_ADMIN = "user_id = (SELECT id FROM users WHERE username = ?)"


def forget_choice(data_dir):
    """Delete the admin's choice, and nobody else's: other files have users too."""
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        conn.execute(f"DELETE FROM user_settings WHERE key = 'theme' AND {_ADMIN}", (ADMIN_USERNAME,))
        conn.commit()
    finally:
        conn.close()


def _saved_choice(data_dir):
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        row = conn.execute(f"SELECT value FROM user_settings WHERE key = 'theme' AND {_ADMIN}",
                           (ADMIN_USERNAME,)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _pick(page, base, name):
    """Pick a theme on the Account page and wait for its reload."""
    page.goto(f"{base}/account")
    with page.expect_navigation():
        page.get_by_test_id("account-theme").select_option(name)
    expect(page.locator("html")).to_have_class(name)


def _bar_colour(page):
    """The theme-color the browser would take now."""
    return page.evaluate("""() => [...document.querySelectorAll('meta[name="theme-color"]')]
        .filter(m => !m.media || matchMedia(m.media).matches).map(m => m.content)""")


def test_automatic_follows_the_device_and_a_pick_wins(live_server, authed_page):
    page = authed_page
    body = page.locator("body")
    try:
        page.emulate_media(color_scheme="light")
        page.goto(f"{live_server['url']}/account")
        expect(body).to_have_css("background-color", LIGHT)
        page.emulate_media(color_scheme="dark")
        expect(body).to_have_css("background-color", DARK)

        # saveTheme() reloads on success.
        with page.expect_navigation():
            page.get_by_test_id("account-theme").select_option("light")
        expect(page.locator("html")).to_have_class("light")
        expect(body).to_have_css("background-color", LIGHT)
        expect(page.get_by_test_id("account-theme")).to_have_value("light")

        with page.expect_navigation():
            page.get_by_test_id("account-theme").select_option("dark")
        page.emulate_media(color_scheme="light")
        expect(body).to_have_css("background-color", DARK)
    finally:
        forget_choice(live_server["data_dir"])


def test_an_open_page_follows_the_device_with_no_reload(live_server, authed_page):
    page = authed_page
    page.goto(f"{live_server['url']}/stats")
    expect(page.locator("html")).to_have_class("auto")
    page.evaluate("window.__stillHere = true")
    for scheme, colour, bar in (("dark", DARK, "#0f1117"), ("light", LIGHT, "#f8fafc"), ("dark", DARK, "#0f1117")):
        page.emulate_media(color_scheme=scheme)
        expect(page.locator("body")).to_have_css("background-color", colour)
        assert _bar_colour(page) == [bar]
    assert page.evaluate("window.__stillHere") is True


@pytest.mark.parametrize("choice, device, colour", [
    ("dark", "light", DARK), ("light", "dark", LIGHT), (None, "light", LIGHT), (None, "dark", DARK)])
def test_the_first_paint_has_the_theme_without_a_script(live_server, browser, setup_admin, choice, device, colour):
    """The server writes the class and the stylesheet does the rest, so a page
    never starts in one theme and turns to the other."""
    base = live_server["url"]
    ctx = browser.new_context(color_scheme=device)
    page = attach_page_guard(ctx.new_page())
    try:
        page.goto(f"{base}/login")
        expect(page.locator("body")).to_have_css("background-color", LIGHT if device == "light" else DARK)
        _sign_in(page, live_server, setup_admin)
        if choice:
            _pick(page, base, choice)
        still = browser.new_context(color_scheme=device, java_script_enabled=False,
                                    storage_state=ctx.storage_state())
        try:
            plain = attach_page_guard(still.new_page())
            for path in ("/", "/browse", "/store"):
                plain.goto(base + path)
                expect(plain.locator("html")).to_have_class(choice or "auto")
                expect(plain.locator("body")).to_have_css("background-color", colour)
            assert_page_clean(plain)
        finally:
            still.close()
        assert_page_clean(page)
    finally:
        ctx.close()
        forget_choice(live_server["data_dir"])


@pytest.mark.parametrize("name", sorted(PAGES))
def test_the_camera_result_stays_light_on_dark(scan_at, name):  # noqa: F811
    pg = scan_at(PAGES[name])
    pg.emulate_media(color_scheme="light")
    pg.context.clear_cookies()
    _on_scan(pg, PAGES[name])
    overlay = pg.locator('[x-show="scanPaused"]')
    title = overlay.get_by_test_id("overlay-title")
    expect(title).to_have_text(SIGNED_OUT)
    expect(title).to_have_css("color", "rgb(255, 255, 255)")
    expect(overlay.get_by_test_id("overlay-sign-in")).to_have_css("color", "rgb(255, 255, 255)")
    expect(overlay.locator("span.rounded-full")).to_have_css("color", "rgb(239, 68, 68)")
    # The page around it is in light.
    expect(pg.locator("body")).to_have_css("background-color", LIGHT)
    expect(pg.locator("body")).to_have_css("color", "rgb(30, 41, 59)")


def test_a_password_mismatch_has_a_red_edge_in_light(live_server, authed_page):
    page = authed_page
    page.emulate_media(color_scheme="light")
    page.goto(f"{live_server['url']}/account")
    current, new, confirm = (page.locator(f'input[x-model="{m}"]') for m in ("current", "newPw", "confirm"))
    plain = "rgb(124, 138, 160)"
    expect(confirm).to_have_css("border-top-color", plain)
    new.fill("password-one")
    confirm.fill("password-two")
    confirm.blur()
    expect(confirm).to_have_class(re.compile(r"\bborder-shelf-error\b"))
    expect(confirm).to_have_css("border-top-color", "rgb(153, 27, 27)")
    expect(current).to_have_css("border-top-color", plain)
    confirm.fill("password-one")
    confirm.blur()
    expect(confirm).to_have_css("border-top-color", plain)


def _until(page, ready):
    """Wait with the route handlers running (G246). `expect` will not do while a
    page load is held: it waits for that load first."""
    for _ in range(200):
        if ready():
            return
        page.wait_for_timeout(50)
    raise AssertionError("waited 10 seconds for nothing")


def test_a_refused_save_puts_the_old_theme_back(live_server, authed_page):
    page = authed_page
    page.goto(f"{live_server['url']}/account")
    select = page.get_by_test_id("account-theme")
    expect(select).to_have_value("")
    page.route(_SAVE, lambda route: route.fulfill(json={"ok": False, "message": "Not today"}))
    try:
        select.select_option("light")
        expect(page.locator("#toast-container")).to_contain_text("Not today")
        expect(select).to_have_value("")
        expect(select).to_be_enabled()
        expect(page.locator("html")).to_have_class("auto")
        assert _saved_choice(live_server["data_dir"]) is None
    finally:
        forget_choice(live_server["data_dir"])


@pytest.mark.parametrize("lost", ["reply", "null", "not json"])
def test_a_save_with_no_clear_answer_shows_what_the_server_holds(live_server, authed_page, lost):
    """The save ran and its answer was lost, or is not one of ours: the page is
    loaded again, so it cannot show the old theme over the saved one."""
    page = authed_page
    page.goto(f"{live_server['url']}/account")

    def answer(route):
        route.fetch()
        if lost == "reply":
            route.abort()
        else:
            route.fulfill(status=200, content_type="application/json", body="null" if lost == "null" else "<p>")

    page.route(_SAVE, answer)
    try:
        page.get_by_test_id("account-theme").select_option("light")
        expect(page.locator("html")).to_have_class("light")
        expect(page.get_by_test_id("account-theme")).to_have_value("light")
        assert_page_clean(page)
    finally:
        forget_choice(live_server["data_dir"])


def test_a_save_with_no_server_keeps_the_page(live_server, authed_page):
    """With nothing to load, a reload would show the browser's error page."""
    page = authed_page
    page.goto(f"{live_server['url']}/account")
    select = page.get_by_test_id("account-theme")
    page.route(_SAVE, lambda route: route.abort())
    page.route("**/account", lambda route: route.abort())
    try:
        select.select_option("light")
        expect(page.locator("#toast-container")).to_contain_text("could not confirm the change of theme")
        expect(select).to_have_value("")
        expect(select).to_be_enabled()
        expect(page.locator("html")).to_have_class("auto")
        assert_page_clean(page)
    finally:
        forget_choice(live_server["data_dir"])


def test_the_select_is_off_while_a_save_runs(live_server, authed_page):
    page = authed_page
    page.goto(f"{live_server['url']}/account")
    select = page.get_by_test_id("account-theme")
    saves = []
    page.route(_SAVE, lambda route: saves.append(route))
    try:
        select.select_option("light")
        _until(page, lambda: saves)
        expect(select).to_be_disabled()
        # A change that gets past the disabled select sends nothing either.
        select.evaluate("s => { s.value = 'dark'; s.dispatchEvent(new Event('change', { bubbles: true })); }")
        saves[0].fulfill(json={"ok": False, "message": "Not today"})
        expect(select).to_be_enabled()
        assert len(saves) == 1
    finally:
        forget_choice(live_server["data_dir"])


def test_a_second_pick_during_the_reload_wins(live_server, authed_page):
    """The reload of the first pick was rendered before the second one was saved.
    If it arrived, the page would show the first and the server hold the second."""
    page = authed_page
    page.goto(f"{live_server['url']}/account")
    select = page.get_by_test_id("account-theme")
    box = select.bounding_box()
    loads, saves = [], []
    page.route("**/account", lambda route: loads.append((route, route.fetch())), times=1)
    try:
        select.focus()
        page.keyboard.press("ArrowDown")
        _until(page, lambda: loads)
        page.route(_SAVE, lambda route: saves.append((route, route.fetch())), times=1)
        # Mouse and keys only: a locator would wait for the held page load.
        page.mouse.click(box["x"] + 40, box["y"] + 10)
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        _until(page, lambda: saves)
        assert _saved_choice(live_server["data_dir"]) == "dark"
        stopped = loads[0][0].request
        _until(page, lambda: stopped.failure)
        saves[0][0].fulfill(response=saves[0][1])
        expect(page.locator("html")).to_have_class("dark")
        expect(select).to_have_value("dark")
    finally:
        forget_choice(live_server["data_dir"])


def test_a_save_whose_reload_is_stopped_is_remembered(live_server, authed_page):
    """Saved, but the reload never came: the select works, and a refusal after
    that goes back to the saved theme and not to the one before it (G287)."""
    page = authed_page
    page.goto(f"{live_server['url']}/account")
    select = page.get_by_test_id("account-theme")
    # A 204 cancels the page load, as the browser's Stop button does.
    page.route("**/account", lambda route: route.fulfill(status=204), times=1)
    try:
        with page.expect_response(lambda r: r.url.endswith("/account") and r.status == 204):
            select.select_option("light")
        expect(select).to_be_enabled()
        assert _saved_choice(live_server["data_dir"]) == "light"
        expect(page.locator("html")).to_have_class("auto")

        page.route(_SAVE, lambda route: route.fulfill(json={"ok": False, "message": "Not today"}))
        select.select_option("dark")
        expect(page.locator("#toast-container")).to_contain_text("Not today")
        expect(select).to_have_value("light")
        expect(select).to_be_enabled()
    finally:
        forget_choice(live_server["data_dir"])


def test_store_mode_keeps_the_choice_offline(live_server, setup_admin, browser):
    """Light is picked before Store is first opened, so the worker's one copy of
    the page has it. The server is cut off as well (G243)."""
    insert_item(live_server["data_dir"], title="Theme Offline Book", isbn="9780000086068")
    ctx = browser.new_context()
    page = attach_page_guard(ctx.new_page())
    try:
        with _cuttable(live_server) as (server, cut):
            _sign_in(page, server, setup_admin)
            _pick(page, server["url"], "light")
            open_store(page, server["url"])
            assert_page_clean(page)

            cut()
            ctx.set_offline(True)
            page.reload()
            expect(page.get_by_test_id("status-line")).to_contain_text(
                re.compile(r"\d titles? cached"), timeout=10_000)
            expect(page.locator("html")).to_have_class("light")
            expect(page.locator("body")).to_have_css("background-color", LIGHT)
            assert _bar_colour(page) == ["#f8fafc"]
            assert_page_clean(page)
    finally:
        ctx.close()
        # The server is every file's, and holds an ISBN once (G126).
        conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("DELETE FROM items WHERE isbn = '9780000086068'")
            conn.commit()
        finally:
            conn.close()
        forget_choice(live_server["data_dir"])


@pytest.mark.parametrize("choice, device, scheme", [
    ("dark", "light", "dark"), ("light", "dark", "light"), (None, "light", "light"), (None, "dark", "dark")])
def test_the_browsers_own_controls_have_the_theme(live_server, authed_page, choice, device, scheme):
    """The icon of a date field, an open list and a tick box. A printed page is light."""
    page = authed_page
    item = insert_item(live_server["data_dir"], title="Scheme Book", isbn=None)
    page.emulate_media(color_scheme=device)
    try:
        if choice:
            _pick(page, live_server["url"], choice)
        page.goto(f"{live_server['url']}/item/{item}/edit")
        field = page.locator("#date_finished")
        expect(field).to_have_css("color-scheme", scheme)
        page.emulate_media(media="print", color_scheme=device)
        expect(field).to_have_css("color-scheme", "light")
    finally:
        page.emulate_media(media="screen", color_scheme="dark")
        forget_choice(live_server["data_dir"])
