"""The version page in a real browser: the way in, a phone, and the keyboard."""

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, assert_page_quiet, attach_page_guard

pytestmark = pytest.mark.e2e

RELEASES = "details[data-testid^='release-']"
_FITS = "document.documentElement.scrollWidth <= document.documentElement.clientWidth"


def _sign_in(page, url, credentials):
    page.goto(f"{url}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{url}/", timeout=10_000)


@pytest.fixture
def phone(live_server, browser, setup_admin):
    ctx = browser.new_context(
        viewport={"width": 360, "height": 800}, is_mobile=True, has_touch=True,
    )
    page = attach_page_guard(ctx.new_page())
    _sign_in(page, live_server["url"], setup_admin)
    yield page
    assert_page_clean(page)
    ctx.close()


def test_the_link_in_the_settings_heading_opens_the_page(authed_page, live_server):
    page = authed_page
    page.goto(f"{live_server['url']}/settings")
    link = page.get_by_test_id("settings-version").get_by_role("link")
    with page.expect_navigation():
        link.click()
    assert page.url == f"{live_server['url']}/settings/version"
    # The newest version is open, the older ones are closed.
    expect(page.locator(RELEASES)).to_have_count(5)
    expect(page.locator(f"{RELEASES}[open]")).to_have_count(1)
    expect(page.locator(RELEASES).first.locator("[lang=en]")).to_be_visible()
    expect(page.locator(RELEASES).nth(1).locator("[lang=en]")).to_be_hidden()
    assert_page_quiet(page)


def test_nothing_scrolls_sideways_on_a_phone(phone, live_server):
    phone.goto(f"{live_server['url']}/settings")
    expect(phone.get_by_test_id("settings-version")).to_be_visible()
    assert phone.evaluate(_FITS)

    phone.goto(f"{live_server['url']}/settings/version")
    releases = phone.locator(RELEASES)
    for i in range(1, releases.count()):
        releases.nth(i).locator("summary").tap()
    expect(phone.locator(f"{RELEASES}[open]")).to_have_count(5)
    assert phone.evaluate(_FITS)
    assert_page_quiet(phone)


def test_a_tap_opens_an_older_version(phone, live_server):
    phone.goto(f"{live_server['url']}/settings/version")
    older = phone.locator(RELEASES).nth(1)
    notes = older.locator("[lang=en]")
    expect(notes).to_be_hidden()
    summary = older.locator("summary")
    assert summary.bounding_box()["height"] >= 44
    summary.tap()
    expect(notes).to_be_visible()


def test_the_keyboard_reaches_and_opens_an_older_version(authed_page, live_server):
    page = authed_page
    page.goto(f"{live_server['url']}/settings/version")
    page.get_by_role("link", name="Back to Settings").focus()
    older = page.locator(RELEASES).nth(1)
    # The update check's box, its Save button and Check now, the newest version's
    # own summary and its link, then the older summary.
    for stop in (
        page.get_by_test_id("updates-box"),
        page.get_by_test_id("updates-save"),
        page.get_by_test_id("updates-check-now"),
        page.locator(RELEASES).first.locator("summary"),
        page.locator(RELEASES).first.get_by_role("link"),
        older.locator("summary"),
    ):
        page.keyboard.press("Tab")
        expect(stop).to_be_focused()
    page.keyboard.press("Enter")
    expect(older.locator("[lang=en]")).to_be_visible()
