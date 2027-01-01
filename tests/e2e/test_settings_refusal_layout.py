"""E2E: the saved-credential refusal fits above the next control on a phone.

The message wraps to several lines at 320 px. Its box must grow with it, on the
Audiobookshelf, Komga, Kavita and RomM cards.
"""
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard

pytestmark = pytest.mark.e2e

_REFUSAL = "is only used with the saved address"

# The bottom of the message's text, which can be below the bottom of its box.
_TEXT_BOTTOM = """el => {
    const text = document.createRange();
    text.selectNodeContents(el);
    return text.getBoundingClientRect().bottom;
}"""


def _sign_in(page, base, credentials):
    page.goto(f"{base}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(lambda url: "/login" not in url, timeout=10_000)


def _open_integrations(page, base):
    page.goto(f"{base}/settings")
    page.wait_for_load_state("networkidle")
    page.get_by_test_id("tab-integrations").click()


def _assert_fits(message, following):
    """The text of `message` ends above `following`, the next thing on the card."""
    expect(message).to_be_visible()
    # Both reads need the same scroll position, so nothing may scroll between them.
    bottom, top = message.evaluate(_TEXT_BOTTOM), following.bounding_box()["y"]
    assert bottom <= top, f"the message ends {bottom - top} px inside the next control"


def test_the_refusal_does_not_overlap_the_next_control(browser, server_factory):
    server = server_factory()
    base = server["url"]
    credentials = _run_setup_wizard(browser, base)
    ctx = browser.new_context(viewport={"width": 320, "height": 640}, locale="en-US")
    page = attach_page_guard(ctx.new_page())
    _sign_in(page, base, credentials)

    _open_integrations(page, base)
    abs_card = page.locator('div[x-data="absSync"]')
    page.fill("#abs_url", "http://saved.invalid:13378")
    page.fill("#abs_token", "saved-token")
    with page.expect_navigation():
        abs_card.locator('form[action="/api/settings"] button[type=submit]').click()
    _open_integrations(page, base)
    page.fill("#abs_url", "http://other.invalid:13378")
    abs_card.get_by_role("button", name="Test", exact=True).click()
    _assert_fits(abs_card.locator("span").filter(has_text=_REFUSAL),
                 abs_card.locator("label").filter(has_text="Remove saved token"))

    for name, credential in (("komga", "#komga-api-key"), ("kavita", "#kavita-api-key"), ("romm", "#romm-token")):
        status = page.locator(f"#{name}-status")
        divider = page.locator(f"#{name}-panel .border-t").first
        page.fill(f"#{name}-url", "http://saved.invalid")
        page.fill(credential, "saved-credential")
        page.click(f"#{name}-save")
        expect(status).to_contain_text("settings saved")
        # The card then reloads the saved address over the field, and sets this
        # placeholder in the same step. An address typed before that is lost.
        expect(page.locator(credential)).to_have_attribute("placeholder", "Saved — leave blank to keep")
        page.fill(f"#{name}-url", "http://other.invalid")
        page.click(f"#{name}-test")
        expect(status).to_contain_text(_REFUSAL)
        _assert_fits(status, divider)
        page.click(f"#{name}-save")
        expect(status).to_contain_text("Nothing was saved")
        _assert_fits(status, divider)

    assert_page_clean(page)
    ctx.close()
