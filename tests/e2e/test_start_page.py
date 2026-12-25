"""E2E: the page the installed app opens on, chosen on the Account page.

The installed app opens `/start`, which the server sends on to the saved page.
With no network the worker sends the launch to Store, the one page that works
offline. The admin of `live_server` is shared by every E2E test, so each test
that saves a choice deletes its `start_page` row in a `finally`, as
`test_language.py` does for the language.
"""
import re
import sqlite3
import time

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, assert_page_quiet, insert_item
from tests.e2e.test_sign_out import _SIZES, _cuttable, _signed_in, open_store

pytestmark = pytest.mark.e2e

_SAVE = "/api/account/start-page"
# One owned book with a valid ISBN, so Store has a list to keep (G156).
_ISBN = "9789070000103"


def _saved_choice(data_dir):
    """The admin's saved start page, or None."""
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        row = conn.execute("SELECT value FROM user_settings WHERE key = 'start_page'").fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def forget_choice(data_dir):
    """Delete the saved start page, so later tests meet the default."""
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        conn.execute("DELETE FROM user_settings WHERE key = 'start_page'")
        conn.commit()
    finally:
        conn.close()


def _poll(page, read, want, seconds=10):
    """Read from Python until `want` accepts it (G21); return the last read.

    Waits through the page, so its route handlers keep running meanwhile.
    """
    deadline = time.monotonic() + seconds
    value = read()
    while not want(value) and time.monotonic() < deadline:
        page.wait_for_timeout(100)
        value = read()
    return value


def choose(page, base, name):
    """Pick `name` on the Account page and wait for the save to be answered."""
    page.goto(f"{base}/account")
    select = page.get_by_test_id("account-start-page")
    expect(select).to_be_visible()
    with page.expect_response(lambda r: r.url.endswith(_SAVE)) as sent:
        select.select_option(name)
    assert sent.value.json()["ok"] is True
    return select


def _toasts(page):
    return page.locator("#toast-container")


@pytest.mark.parametrize("size", _SIZES)
def test_the_choice_is_saved_kept_and_opened(live_server, setup_admin, browser, size):
    base = live_server["url"]
    try:
        with _signed_in(browser, live_server, setup_admin, size) as page:
            page.goto(f"{base}/account")
            select = page.get_by_test_id("account-start-page")
            expect(select).to_be_visible()
            with page.expect_response(lambda r: r.url.endswith(_SAVE)) as sent:
                select.select_option("browse")
            assert sent.value.json() == {"ok": True, "message": "Start page saved"}
            expect(_toasts(page)).to_contain_text("Start page saved")
            assert _saved_choice(live_server["data_dir"]) == "browse"

            page.reload()
            expect(page.get_by_test_id("account-start-page")).to_have_value("browse")
            page.goto(f"{base}/start")
            page.wait_for_url(f"{base}/browse")
    finally:
        forget_choice(live_server["data_dir"])


@pytest.mark.parametrize("refusal", ["answered", "dropped"])
def test_a_refused_save_puts_the_old_choice_back(live_server, setup_admin, browser, refusal):
    base = live_server["url"]
    seen = []

    def _refuse(route):
        seen.append(route.request.url)
        if refusal == "dropped":
            route.abort()
        else:
            route.fulfill(json={"ok": False, "message": "That page is not available"})

    try:
        with _signed_in(browser, live_server, setup_admin, "desktop") as page:
            page.goto(f"{base}/account")
            select = page.get_by_test_id("account-start-page")
            expect(select).to_be_visible()
            before = select.input_value()
            assert before != "browse"
            page.route(f"**{_SAVE}", _refuse)
            select.select_option("browse")
            if refusal == "dropped":
                expect(_toasts(page)).to_contain_text("Could not save the start page")
            else:
                expect(_toasts(page)).to_contain_text("That page is not available")
            expect(select).to_have_value(before)
            assert len(seen) == 1
            assert _saved_choice(live_server["data_dir"]) is None
    finally:
        forget_choice(live_server["data_dir"])


def test_two_quick_changes_end_on_the_second(live_server, setup_admin, browser):
    base = live_server["url"]
    held = []
    try:
        with _signed_in(browser, live_server, setup_admin, "desktop") as page:
            page.goto(f"{base}/account")
            select = page.get_by_test_id("account-start-page")
            expect(select).to_be_visible()
            # Hold the first reply; every later request goes straight through.
            page.route(f"**{_SAVE}", lambda route: held.append(route) if not held else route.continue_())
            select.select_option("browse")
            assert len(_poll(page, lambda: held, lambda h: h)) == 1
            select.select_option("scan")
            held[0].continue_()
            assert _poll(page, lambda: _saved_choice(live_server["data_dir"]), lambda v: v == "scan") == "scan"
            expect(select).to_have_value("scan")
            page.reload()
            expect(page.get_by_test_id("account-start-page")).to_have_value("scan")
    finally:
        forget_choice(live_server["data_dir"])


def test_a_pick_made_before_a_lost_reply_is_still_sent(live_server, setup_admin, browser):
    """The server saved Browse, but its answer never arrives. Store was picked
    meanwhile: it equals the last answered value, and must be sent anyway."""
    base = live_server["url"]
    held = []
    sent = []

    def _commit_then_hold(route):
        sent.append(route.request.url)
        if held:
            route.continue_()
            return
        route.fetch()
        held.append(route)

    try:
        with _signed_in(browser, live_server, setup_admin, "desktop") as page:
            page.goto(f"{base}/account")
            select = page.get_by_test_id("account-start-page")
            expect(select).to_have_value("store")
            page.route(f"**{_SAVE}", _commit_then_hold)
            select.select_option("browse")
            assert len(_poll(page, lambda: held, lambda h: h)) == 1
            assert _saved_choice(live_server["data_dir"]) == "browse"
            select.select_option("store")
            held[0].abort()

            assert _poll(page, lambda: _saved_choice(live_server["data_dir"]), lambda v: v == "store") == "store"
            expect(_toasts(page)).to_contain_text("Start page saved")
            expect(select).to_have_value("store")
            assert len(sent) == 2
            page.goto(f"{base}/start")
            page.wait_for_url(f"{base}/store")
    finally:
        forget_choice(live_server["data_dir"])


def test_the_installed_app_opens_offline_on_store(live_server, setup_admin, browser):
    insert_item(live_server["data_dir"], title="Start Page Offline Launch", isbn=_ISBN)
    try:
        with _cuttable(live_server) as (server, cut), _signed_in(browser, server, setup_admin, "desktop") as page:
            base = server["url"]
            choose(page, base, "browse")
            open_store(page, base)

            # The premise: online, the launch goes where the choice says.
            page.goto(f"{base}/start")
            page.wait_for_url(f"{base}/browse")
            assert_page_clean(page)
            assert_page_quiet(page)  # before the cut, which logs expected errors

            cut()
            page.context.set_offline(True)
            page.goto(f"{base}/start")
            page.wait_for_url(f"{base}/store")
            expect(page.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)
            page.reload()
            assert page.url == f"{base}/store"
            expect(page.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)
    finally:
        forget_choice(live_server["data_dir"])


def test_a_signed_out_launch_reaches_the_choice_after_a_wrong_password(
    live_server, setup_admin, authed_page, page
):
    base = live_server["url"]
    try:
        choose(authed_page, base, "browse")
        page.goto(f"{base}/start")
        page.wait_for_url(lambda url: "/login" in url)
        page.fill("input[name=username]", setup_admin["username"])
        page.fill("input[name=password]", setup_admin["password"] + "-wrong")
        page.click("button[type=submit]")
        expect(page.get_by_text("Invalid username or password")).to_be_visible()
        assert "/login" in page.url
        # The form that answered the wrong password still remembers the launch.
        expect(page.locator("input[name=next][value=start]")).to_have_count(1)

        page.fill("input[name=username]", setup_admin["username"])  # the form comes back empty
        page.fill("input[name=password]", setup_admin["password"])
        page.click("button[type=submit]")
        page.wait_for_url(f"{base}/browse", timeout=10_000)
    finally:
        forget_choice(live_server["data_dir"])
