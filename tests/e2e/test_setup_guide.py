"""E2E: the feature guide ("Help me choose"), walked with the keyboard.

Each test boots its own server with the Standard profile and no items: the
session server has items and every feature on, so it can show neither the Home
card nor a marker on a feature that is off. The walk uses Tab, Space, the arrow
keys and Enter only, from the Home card to the Scan page, at three widths.
The change markers follow the checkbox in CSS alone, so they are read by
visibility, which is the only way to see that the class does its work.
"""
import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
)

pytestmark = pytest.mark.e2e

WIDTHS = [320, 390, 1280]

# Films, CDs and Connect Audiobookshelf, as the questions' own address.
ANSWERED = "/settings/guide?go=1&own=dvd&own=cd&want=abs&detail=everyday"


@pytest.fixture
def guide_session(server_factory, browser):
    """Return `open(width)`: a signed-in page on a fresh Standard server's Home."""
    server = server_factory()
    creds = _run_setup_wizard(browser, server["url"], profile="standard")
    contexts = []

    def open_page(width=1280):
        ctx = browser.new_context(viewport={"width": width, "height": 800})
        contexts.append(ctx)
        page = attach_page_guard(ctx.new_page())
        page.goto(f"{server['url']}/login")
        page.fill("input[name=username]", creds["username"])
        page.fill("input[name=password]", creds["password"])
        page.click("button[type=submit]")
        page.wait_for_url(f"{server['url']}/", timeout=10_000)
        return page, server["url"]

    try:
        yield open_page
    finally:
        for ctx in contexts:
            ctx.close()


def tab_to(page, selector, limit=150):
    """Press Tab until `selector` has focus; fail if it never does.

    Counting the presses keeps a control that cannot be reached by keyboard
    from passing as "found": the walk never focuses anything by script.
    """
    target = page.locator(selector).first
    for _ in range(limit):
        if target.evaluate("el => el === document.activeElement"):
            return
        page.keyboard.press("Tab")
    raise AssertionError(f"Tab never reached {selector} in {limit} presses")


def enter_and_navigate(page, selector):
    """Tab to `selector` and press Enter, waiting for the navigation it starts."""
    tab_to(page, selector)
    with page.expect_navigation():
        page.keyboard.press("Enter")


def toggle(page, testid):
    """Tab to a checkbox and flip it with Space (Enter would submit the form)."""
    tab_to(page, f'[data-testid="{testid}"]')
    page.keyboard.press("Space")


def ensure_ticked(page, testid):
    """Tab to a checkbox and make sure it is ticked, with Space only if it is not.

    The unanswered form starts from what the library already has on, so some
    boxes are ticked before anyone touches them.
    """
    selector = f'[data-testid="{testid}"]'
    tab_to(page, selector)
    if not page.locator(selector).is_checked():
        page.keyboard.press("Space")
    expect(page.locator(selector)).to_be_checked()


def assert_no_sideways_scroll(page):
    widths = page.evaluate(
        "[document.documentElement.scrollWidth, document.documentElement.clientWidth]"
    )
    assert widths[0] <= widths[1], f"page scrolls sideways: {widths} at {page.url}"


def marker(page, key):
    return page.locator(f'[data-testid="guide-change-{key}"]')


def box(page, key):
    return page.locator(f'[data-testid="guide-box-{key}"]')


def heading_geometry(page):
    """Where the preview heading sits against the sticky bar and the viewport."""
    return page.evaluate(
        """() => {
            const h = document.getElementById('guide-preview').getBoundingClientRect();
            const bar = document.querySelector('nav.sticky').getBoundingClientRect();
            return {top: h.top, bottom: h.bottom, barBottom: bar.bottom,
                    height: window.innerHeight};
        }"""
    )


def settle_heading(page):
    """Wait for the fragment scroll to stop, then return the heading geometry.

    Polled from Python: the CSP refuses `wait_for_function`.
    """
    previous = None
    for _ in range(40):
        now = heading_geometry(page)
        if now == previous:
            return now
        previous = now
        page.wait_for_timeout(50)
    return previous


def feature_states(page):
    """Every Features-card row's On/Off state, keyed by feature."""
    return page.evaluate(
        """() => Object.fromEntries([...document.querySelectorAll('[data-testid^="feature-row-"]')]
            .map(r => [r.dataset.testid, r.querySelector('[data-feature-state]').dataset.featureState]))"""
    )


@pytest.mark.parametrize("width", WIDTHS)
def test_keyboard_walk_from_home_to_scan(guide_session, width):
    page, base = guide_session(width)

    # Home card -> the questions.
    expect(page.locator('[data-testid="home-guide-card"]')).to_be_visible()
    enter_and_navigate(page, '[data-testid="home-guide-card"] a')
    assert page.url == f"{base}/settings/guide"
    expect(page.locator("h1")).to_have_text("Help me choose")

    # Films, CDs and Connect Audiobookshelf, then one arrow press on the radios.
    ensure_ticked(page, "guide-own-dvd")
    ensure_ticked(page, "guide-own-cd")
    ensure_ticked(page, "guide-want-abs")
    tab_to(page, '[data-testid="guide-detail-simple"]')
    page.keyboard.press("ArrowDown")
    expect(page.locator('[data-testid="guide-detail-everyday"]')).to_be_checked()
    expect(page.locator('[data-testid="guide-own-dvd"]')).to_be_checked()
    expect(page.locator('[data-testid="guide-own-cd"]')).to_be_checked()
    expect(page.locator('[data-testid="guide-want-abs"]')).to_be_checked()

    enter_and_navigate(page, '[data-testid="guide-show"]')
    assert page.url.endswith("#guide-preview"), page.url
    for part in ("own=dvd", "own=cd", "want=abs", "detail=everyday"):
        assert re.search(rf"[?&]{part}(&|#)", page.url), (part, page.url)
    expect(page.locator('[data-testid="guide-preview"]')).to_be_visible()

    # The heading is in view and not under the sticky bar.
    geo = settle_heading(page)
    assert geo["top"] >= geo["barBottom"], geo
    assert 0 < geo["bottom"] <= geo["height"], geo
    assert_no_sideways_scroll(page)

    # Clearing a ticked box that is on now shows its marker.
    lending_marker = marker(page, "lending")
    expect(box(page, "lending")).to_be_checked()
    expect(lending_marker).to_be_hidden()
    toggle(page, "guide-box-lending")
    expect(box(page, "lending")).not_to_be_checked()
    expect(lending_marker).to_be_visible()
    expect(lending_marker).to_have_text("Now on")
    assert_no_sideways_scroll(page)

    # Save -> done page -> Scan.
    enter_and_navigate(page, '[data-testid="guide-save"]')
    expect(page.locator('[data-testid="guide-done"]')).to_be_visible()
    expect(page.locator("h1")).to_have_text("Your choice is saved")
    assert_no_sideways_scroll(page)
    enter_and_navigate(page, '[data-testid="guide-next-scan"]')
    assert page.url == f"{base}/scan"

    # Exactly the boxes left ticked were saved, under their own names.
    page.goto(f"{base}/settings?tab=features")
    expect(page.locator('[data-testid="feature-row-lending"]')).to_be_visible()
    states = feature_states(page)
    assert {k.removeprefix("feature-row-") for k, v in states.items() if v == "on"} == {
        "series", "stats", "journal", "store", "gifts", "music", "periodicals",
        "shelf_fill", "abs_sync",
    }

    assert_page_clean(page)
    assert_page_quiet(page)


def test_markers_show_by_visibility_both_ways(guide_session):
    page, base = guide_session()
    page.goto(f"{base}{ANSWERED}")

    # Ticked, feature off: "Now off" shows, and goes when the box is cleared.
    expect(box(page, "abs_sync")).to_be_checked()
    expect(marker(page, "abs_sync")).to_be_visible()
    expect(marker(page, "abs_sync")).to_have_text("Now off")
    toggle(page, "guide-box-abs_sync")
    expect(box(page, "abs_sync")).not_to_be_checked()
    expect(marker(page, "abs_sync")).to_be_hidden()
    toggle(page, "guide-box-abs_sync")
    expect(marker(page, "abs_sync")).to_be_visible()

    # Clear, feature on: "Now on" shows, and goes when the box is ticked.
    expect(box(page, "periodicals")).not_to_be_checked()
    expect(marker(page, "periodicals")).to_be_visible()
    expect(marker(page, "periodicals")).to_have_text("Now on")
    toggle(page, "guide-box-periodicals")
    expect(box(page, "periodicals")).to_be_checked()
    expect(marker(page, "periodicals")).to_be_hidden()
    toggle(page, "guide-box-periodicals")
    expect(marker(page, "periodicals")).to_be_visible()

    # A row that already matches the switch carries no marker on screen.
    expect(marker(page, "lending")).to_be_hidden()
    expect(marker(page, "share")).to_be_hidden()

    assert_page_clean(page)
    assert_page_quiet(page)


def test_back_restores_answers_and_reload_repeats_the_preview(guide_session):
    page, base = guide_session()
    page.goto(f"{base}/settings/guide")
    page.locator('[data-testid="guide-own-dvd"]').check()
    page.locator('[data-testid="guide-own-cd"]').check()
    with page.expect_navigation():
        page.locator('[data-testid="guide-show"]').click()
    first_url = page.url
    first_book = page.locator('[data-testid="guide-own-book"]').is_checked()
    first_lend = page.locator('[data-testid="guide-want-lend"]').is_checked()
    first_changes = page.locator('[data-testid="guide-change-count"]').inner_text()
    first_boxes = page.locator('[data-testid^="guide-box-"]').evaluate_all(
        "els => els.map(e => [e.dataset.testid, e.checked])"
    )
    assert first_boxes, "the preview showed no rows"

    # Change an answer and ask again, then go Back to the first answers.
    # Flip them, whatever the form started with.
    for testid in ("guide-own-book", "guide-want-lend"):
        field = page.locator(f'[data-testid="{testid}"]')
        field.set_checked(not field.is_checked())
    with page.expect_navigation():
        page.locator('[data-testid="guide-show"]').click()
    assert page.url != first_url
    with page.expect_navigation():
        page.go_back()
    assert page.url == first_url
    expect(page.locator('[data-testid="guide-own-dvd"]')).to_be_checked()
    expect(page.locator('[data-testid="guide-own-cd"]')).to_be_checked()
    expect(page.locator('[data-testid="guide-own-book"]')).to_be_checked(checked=first_book)
    expect(page.locator('[data-testid="guide-want-lend"]')).to_be_checked(checked=first_lend)
    expect(page.locator('[data-testid="guide-change-count"]')).to_have_text(first_changes)

    # A reload shows the same preview, not the unanswered form.
    with page.expect_navigation():
        page.reload()
    expect(page.locator('[data-testid="guide-preview"]')).to_be_visible()
    expect(page.locator('[data-testid="guide-own-dvd"]')).to_be_checked()
    assert page.locator('[data-testid^="guide-box-"]').evaluate_all(
        "els => els.map(e => [e.dataset.testid, e.checked])"
    ) == first_boxes

    assert_page_clean(page)
    assert_page_quiet(page)


def test_connect_link_lands_on_its_field_focused(guide_session):
    page, base = guide_session()
    page.goto(f"{base}{ANSWERED}")
    with page.expect_navigation():
        page.locator('[data-testid="guide-save"]').click()
    expect(page.locator('[data-testid="guide-done"]')).to_be_visible()

    link = '[data-testid="guide-next-connect"] a[href*="#abs_url"]'
    expect(page.locator(link)).to_have_count(1)
    enter_and_navigate(page, link)
    assert page.url.endswith("/settings?tab=integrations#abs_url"), page.url
    expect(page.locator("#abs_url")).to_be_visible()
    expect(page.locator("#abs_url")).to_be_focused()

    assert_page_clean(page)
    assert_page_quiet(page)


def test_back_to_settings_changes_no_switch(guide_session):
    page, base = guide_session()
    page.goto(f"{base}/settings?tab=features")
    before = feature_states(page)
    assert before, "the Features card listed no rows"

    with page.expect_navigation():
        page.locator('[data-testid="features-guide-link"]').click()
    page.goto(f"{base}{ANSWERED}")
    # Flip several boxes, then leave without saving.
    for key in ("lending", "abs_sync", "periodicals"):
        box(page, key).click()
    with page.expect_navigation():
        page.get_by_role("link", name="Back to Settings").click()
    assert page.url.endswith("/settings?tab=features"), page.url
    expect(page.locator('[data-testid^="feature-row-"]').first).to_be_visible()
    assert feature_states(page) == before

    assert_page_clean(page)
    assert_page_quiet(page)
