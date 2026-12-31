"""E2E: a Music form that loads a new page shows it is busy until the page arrives.

A POST form goes another way than the search: csrf.js cancels its submit, asks
/api/page-check, and sends the form itself. Those tests press a real button.

The listener lives in static/js/app.js ("Busy state for a form that loads a new
page"). The in-flight state is checked with a synthetic submit event: the
listener handles it like a real one, and a synthetic submit does not navigate,
so nothing has to be held. A real search then checks the round trip.
"""
import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import insert_item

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


def _usable(page, btn):
    expect(btn).to_be_enabled()
    expect(btn).not_to_have_attribute("aria-busy", "true")
    expect(page.locator("#htmx-indicator")).to_have_css("opacity", "0")


def test_escape_makes_a_stopped_search_usable_again(live_server, authed_page):
    """Stopping a load brings no new page, so nothing else would enable the button."""
    btn = _open(authed_page, live_server)
    authed_page.evaluate(_SUBMIT)
    expect(btn).to_be_disabled()
    authed_page.keyboard.press("Escape")
    _usable(authed_page, btn)


def test_a_load_that_never_ends_is_usable_after_a_minute(live_server, authed_page):
    authed_page.clock.install()
    btn = _open(authed_page, live_server)
    authed_page.evaluate(_SUBMIT)
    expect(btn).to_be_disabled()
    authed_page.clock.fast_forward(50_000)
    expect(btn).to_be_disabled()
    authed_page.clock.fast_forward(15_000)
    _usable(authed_page, btn)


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


@pytest.fixture
def match_form(live_server, authed_page):
    """A music item's own search, a POST form, and the POSTs the page sends."""
    item = insert_item(live_server["data_dir"], title="Busy press record", media_type="cd")
    sent = []
    authed_page.on("request", lambda r: r.method == "POST" and sent.append(r.url.split("/api/")[-1]))
    authed_page.goto(f"{live_server['url']}/music/item/{item}")
    authed_page.get_by_text("Match MusicBrainz release", exact=True).click()
    return authed_page.get_by_role("button", name="Search MusicBrainz"), sent, f"music/items/{item}/match"


def test_a_post_form_is_busy_until_it_leaves_and_goes_out_once(authed_page, match_form):
    btn, sent, path = match_form
    checks = []
    authed_page.route("**/api/page-check", lambda route: checks.append(route))
    # Playwright cannot ask a page that is on its way out, so the page says it itself.
    btn.evaluate("""btn => addEventListener('pagehide', () =>
        sessionStorage.setItem('left', `${btn.disabled} ${btn.getAttribute('aria-busy')}`))""")
    with authed_page.expect_request("**/api/page-check"):
        btn.click()
    expect(btn).to_be_disabled()
    expect(btn).to_have_attribute("aria-busy", "true")
    expect(authed_page.locator("#htmx-indicator")).to_have_css("opacity", "1")
    btn.evaluate("btn => btn.click()")
    with authed_page.expect_navigation():
        checks[0].continue_()
    assert authed_page.evaluate("sessionStorage.getItem('left')") == "true true"
    assert [s.split("?")[0] for s in sent] == ["page-check", path]
    expect(authed_page.get_by_role("button", name="Search MusicBrainz")).to_be_enabled()


def test_a_post_form_that_stays_on_the_page_is_usable_again(live_server, authed_page, match_form):
    btn, sent, _ = match_form
    # Signed out in another tab: the question is answered with the sign-in page.
    authed_page.context.clear_cookies()
    btn.click()
    expect(authed_page.locator("#toast-container")).to_contain_text("You are signed out")
    _usable(authed_page, btn)
    assert sent == ["page-check"]
