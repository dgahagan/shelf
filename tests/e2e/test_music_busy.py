"""E2E: a Music form that loads a new page shows it is busy until the page arrives.

The listener lives in static/js/app.js ("Busy state for a form that loads a new
page"). The in-flight state is checked with a synthetic submit event: the
listener handles it like a real one, and a synthetic submit does not navigate,
so nothing has to be held. A real search then checks the round trip.
"""
import re

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

_SUBMIT = """() => {
    const form = document.querySelector('form[data-busy-submit][action$="/music"]');
    const btn = form.querySelector('button[type=submit]');
    form.dispatchEvent(new SubmitEvent('submit', {bubbles: true, cancelable: true, submitter: btn}));
}"""


def _open(pg, live_server):
    pg.goto(f"{live_server['url']}/music")
    pg.wait_for_load_state("networkidle")
    return pg.get_by_role("button", name="Search MusicBrainz")


def test_a_submitted_search_marks_its_button_busy_and_starts_the_bar(live_server, authed_page):
    btn = _open(authed_page, live_server)
    authed_page.evaluate(_SUBMIT)
    expect(btn).to_be_disabled()
    expect(btn).to_have_attribute("aria-busy", "true")
    expect(authed_page.locator("#htmx-indicator")).to_have_css("opacity", "1")


def test_a_page_restored_by_back_is_usable_again(live_server, authed_page):
    btn = _open(authed_page, live_server)
    authed_page.evaluate(_SUBMIT)
    expect(btn).to_be_disabled()
    # What the browser fires when Back restores this page from its back-forward cache.
    authed_page.evaluate(
        "window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
    expect(btn).to_be_enabled()
    expect(btn).not_to_have_attribute("aria-busy", "true")
    expect(authed_page.locator("#htmx-indicator")).to_have_css("opacity", "0")


def test_a_cancelled_submit_marks_nothing(live_server, authed_page):
    btn = _open(authed_page, live_server)
    authed_page.evaluate("document.addEventListener('submit', e => e.preventDefault())")
    authed_page.evaluate(_SUBMIT)
    authed_page.wait_for_timeout(200)
    expect(btn).to_be_enabled()
    expect(btn).not_to_have_attribute("aria-busy", "true")


def test_a_real_search_arrives_with_a_usable_button(live_server, authed_page):
    btn = _open(authed_page, live_server)
    authed_page.get_by_label("Release title").fill("Copper Orchard Hours")
    btn.click()
    authed_page.wait_for_url(re.compile(r".*/music\?q=Copper.*"))
    fresh = authed_page.get_by_role("button", name="Search MusicBrainz")
    expect(fresh).to_be_enabled()
    expect(fresh).not_to_have_attribute("aria-busy", "true")
