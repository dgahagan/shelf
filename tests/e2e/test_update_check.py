"""The check for a newer Shelf, walked in a browser: turn it on, ask, read the
answer, find it on Home, and hide it. Or ask once while it is off.

The switch belongs to the whole server, so every test boots its own. The local
stub answers for GitHub with version 999.0.0.
"""

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    ADMIN_PASSWORD, ADMIN_USERNAME, _run_setup_wizard, assert_page_clean, assert_page_quiet,
    attach_page_guard,
)

pytestmark = pytest.mark.e2e

NOTICE = re.compile(r"Shelf 999\.0\.0 is available\. You run \d+\.\d+\.\d+\.")
_FITS = "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
ANSWERED = "/settings/guide?go=1&own=book&detail=simple"


def _asked(stub, start=0):
    """How often the servers asked for the newest release since `start`."""
    return [path for path, _ in stub["requests"][start:]].count("/shelf-releases/latest")


def _sign_in(page, url):
    page.goto(f"{url}/login")
    page.fill("input[name=username]", ADMIN_USERNAME)
    page.fill("input[name=password]", ADMIN_PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(f"{url}/", timeout=10_000)


def _press(page, testid):
    with page.expect_navigation():
        page.get_by_test_id(testid).click()


def test_the_update_check_from_the_switch_to_the_dismissed_card(server_factory, browser, upc_stub):
    start = len(upc_stub["requests"])
    url = server_factory()["url"]
    _run_setup_wizard(browser, url)
    ctx = browser.new_context()
    page = attach_page_guard(ctx.new_page())
    _sign_in(page, url)

    page.goto(f"{url}/settings/version")
    expect(page.get_by_test_id("updates-box")).not_to_be_checked()
    expect(page.get_by_test_id("updates-check-now")).to_be_visible()
    page.get_by_test_id("updates-box").check()
    _press(page, "updates-save")
    expect(page.get_by_test_id("updates-box")).to_be_checked()
    expect(page.get_by_test_id("updates-state")).to_contain_text("Shelf has not asked yet.")
    assert _asked(upc_stub, start) == 0

    _press(page, "updates-check-now")
    assert page.url == f"{url}/settings/version#updates"
    notice = page.get_by_test_id("updates-notice")
    expect(notice).to_contain_text(NOTICE)
    expect(page.get_by_test_id("updates-state")).to_have_text(
        re.compile(r"^Last tried \d{4}-\d\d-\d\d \d\d:\d\d UTC\.$"))
    notes = page.get_by_test_id("updates-notes")
    expect(notes.get_by_role("heading", name="Added")).to_be_visible()
    expect(notes.get_by_role("listitem")).to_have_text(
        ["A test release. See the notes.", "A second item."])
    expect(notice.get_by_role("link", name="Version 999.0.0 on GitHub")).to_have_attribute(
        "href", "https://github.com/dgahagan/shelf/releases/tag/v999.0.0")
    expect(notice.get_by_role("link", name="How to update")).to_have_attribute(
        "href", "https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md")

    _press(page, "updates-check-now")
    expect(page.get_by_test_id("updates-wait")).to_contain_text("less than a minute ago")
    assert _asked(upc_stub, start) == 1

    page.goto(f"{url}/")
    card = page.get_by_test_id("home-update-card")
    expect(card).to_contain_text(NOTICE)
    with page.expect_navigation():
        card.get_by_role("link", name="What is new").click()
    expect(notice).to_be_in_viewport()

    page.goto(f"{url}/")
    _press(page, "home-update-dismiss")
    # The new Home first, so that an absent card is not the page still loading.
    expect(page.get_by_role("heading", name="Home", exact=True)).to_be_visible()
    expect(page.get_by_test_id("home-summary")).to_be_visible()
    expect(card).to_have_count(0)
    page.goto(f"{url}/settings/version")
    expect(notice).to_contain_text(NOTICE)
    assert _asked(upc_stub, start) == 1
    assert_page_quiet(page)
    assert_page_clean(page)
    ctx.close()


def test_the_tick_in_the_setup_wizard_and_every_page_on_a_phone(server_factory, browser):
    url = server_factory()["url"]
    ctx = browser.new_context(viewport={"width": 360, "height": 800}, is_mobile=True, has_touch=True)
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{url}/setup")
    box = page.get_by_test_id("updates-box")
    expect(box).not_to_be_checked()
    assert page.evaluate(_FITS)
    page.fill("input[name=username]", ADMIN_USERNAME)
    page.fill("input[name=password]", ADMIN_PASSWORD)
    page.fill("input[name=password_confirm]", ADMIN_PASSWORD)
    box.check()
    page.click("button[type=submit]")
    page.wait_for_url(f"{url}/", timeout=10_000)

    page.goto(f"{url}{ANSWERED}")
    expect(page.get_by_test_id("guide-updates").get_by_test_id("updates-box")).to_be_checked()
    assert page.evaluate(_FITS)

    page.goto(f"{url}/settings/version")
    expect(box).to_be_checked()
    _press(page, "updates-check-now")
    expect(page.get_by_test_id("updates-notice")).to_contain_text(NOTICE)
    assert page.evaluate(_FITS)

    page.goto(f"{url}/")
    expect(page.get_by_test_id("home-update-card")).to_contain_text(NOTICE)
    expect(page.get_by_test_id("home-update-dismiss")).to_be_in_viewport()
    assert page.evaluate(_FITS)
    assert_page_quiet(page)
    assert_page_clean(page)
    ctx.close()


def test_check_now_asks_once_while_the_daily_check_is_off(server_factory, browser, upc_stub):
    start = len(upc_stub["requests"])
    url = server_factory()["url"]
    _run_setup_wizard(browser, url)
    ctx = browser.new_context(viewport={"width": 360, "height": 800}, is_mobile=True, has_touch=True)
    page = attach_page_guard(ctx.new_page())
    _sign_in(page, url)

    page.goto(f"{url}/settings/version")
    box = page.get_by_test_id("updates-box")
    expect(box).not_to_be_checked()
    expect(page.get_by_test_id("updates-once")).to_be_visible()
    assert page.evaluate(_FITS)

    _press(page, "updates-check-now")
    assert page.url == f"{url}/settings/version#updates"
    expect(page.get_by_test_id("updates-notice")).to_contain_text(NOTICE)
    assert page.evaluate(_FITS)
    expect(page.get_by_test_id("updates-state")).to_have_text(re.compile(r"^Last tried "))
    expect(box).not_to_be_checked()

    _press(page, "updates-check-now")
    expect(page.get_by_test_id("updates-wait")).to_contain_text("less than a minute ago")

    page.goto(f"{url}/")
    # Home first, so that an absent card is not the page still loading.
    expect(page.get_by_role("heading", name="Home", exact=True)).to_be_visible()
    expect(page.get_by_test_id("home-summary")).to_be_visible()
    card = page.get_by_test_id("home-update-card")
    expect(card).to_have_count(0)

    page.goto(f"{url}/settings/version")
    box.check()
    _press(page, "updates-save")
    expect(box).to_be_checked()
    page.goto(f"{url}/")
    expect(card).to_contain_text(NOTICE)
    assert _asked(upc_stub, start) == 1
    assert_page_quiet(page)
    assert_page_clean(page)
    ctx.close()
