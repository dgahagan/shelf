"""E2E: the page follows the device until the user picks a theme on /account."""
import sqlite3

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

LIGHT = "rgb(248, 250, 252)"
DARK = "rgb(15, 17, 23)"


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
        # The session's admin is shared by every E2E test.
        conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
        try:
            conn.execute("UPDATE users SET theme = NULL")
            conn.commit()
        finally:
            conn.close()
