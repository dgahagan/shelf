"""E2E: every Copy button copies, over plain HTTP and with the clipboard refused.

Chromium has no `navigator.clipboard` on a plain HTTP page unless the host is
localhost, so one browser here maps another host name to this machine.
"""
import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _boot_server,
    _run_setup_wizard,
    assert_page_clean,
    attach_page_guard,
    dark_by_default,
)

pytestmark = pytest.mark.e2e

HOST = "shelf.test"

_REFUSE_CLIPBOARD = """
    navigator.clipboard.writeText = () => Promise.reject(new DOMException('no', 'NotAllowedError'));
"""
# A copy that waits until the test calls finishCopy().
_HOLD_CLIPBOARD = """
    navigator.clipboard.writeText = () => new Promise(done => { window.finishCopy = done; });
"""
_REFUSE_BOTH = _REFUSE_CLIPBOARD + """
    Document.prototype.execCommand = () => false;
"""


@pytest.fixture(scope="module")
def copy_server(browser, upc_stub):
    with _boot_server({}, upc_stub_url=upc_stub["url"]) as server:
        yield server, _run_setup_wizard(browser, server["url"])


@pytest.fixture(scope="module")
def http_browser(playwright_instance):
    chromium = playwright_instance.chromium.launch(
        headless=True, args=[f"--host-resolver-rules=MAP {HOST} 127.0.0.1"])
    yield dark_by_default(chromium)
    chromium.close()


def _open(browser, base, credentials, script=None):
    ctx = browser.new_context()
    if script:
        ctx.add_init_script(script)
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{base}/login")
    pg.fill("input[name=username]", credentials["username"])
    pg.fill("input[name=password]", credentials["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{base}/", timeout=10_000)
    return ctx, pg


# Each of these makes something to copy and returns
# (button, text to copy, label after a copy, label before one).

def _account_invite(pg, base):
    pg.goto(f"{base}/library/sharing")
    pg.wait_for_load_state("networkidle")
    pg.get_by_test_id("sharing-invite-create").click()
    link = pg.get_by_test_id("sharing-invite-link")
    expect(link).to_have_value(re.compile(re.escape(f"{base}/join/") + ".+"))
    return pg.get_by_test_id("sharing-copy-link"), link.input_value(), "Copied", "Copy link"


def _owner_invite(pg, base):
    pg.goto(f"{base}/settings")
    pg.get_by_test_id("tab-users").click()
    names = pg.get_by_test_id("libraries-row")
    expect(names.first).to_be_visible()
    pg.get_by_test_id("libraries-name").fill(f"Copy Library {names.count()}")
    pg.get_by_test_id("libraries-create").click()
    link = pg.get_by_test_id("libraries-invite-link")
    expect(link).to_have_value(re.compile(re.escape(f"{base}/join/") + ".+"))
    return pg.get_by_test_id("libraries-copy-link"), link.input_value(), "Copied", "Copy link"


def _share_link(pg, base):
    pg.goto(f"{base}/settings")
    assert pg.evaluate("""async () => (await fetch(shelfUrl('/api/share'), {method: 'POST',
        headers: {'X-CSRF-Token': window.csrfToken()}, body: new URLSearchParams({scope: 'wishlist'})})).ok""")
    pg.reload()
    pg.get_by_test_id("tab-data").click()
    button = pg.locator("button[data-token]").first
    link = f"{base}/share/{button.get_attribute('data-token')}"
    return button, link, "Copied!", "Copy link"


def _api_token(pg, base):
    pg.goto(f"{base}/account")
    pg.get_by_test_id("api-token-name-input").fill("copy me")
    pg.get_by_test_id("api-token-create").click()
    token = pg.get_by_test_id("api-token-plaintext")
    expect(token).to_have_value(re.compile("^shelf_"))
    return pg.get_by_test_id("api-token-copy"), token.input_value(), "Copied", "Copy"


CONTROLS = [_account_invite, _owner_invite, _share_link, _api_token]


def _label(button):
    # A link button holds both its labels, and hides one (G51).
    spans = button.locator("span:visible")
    return spans if button.locator("span").count() else button


def _expect_copied(pg, button, text, copied):
    button.click()
    expect(_label(button)).to_have_text(copied)
    expect(button).to_be_focused()
    pg.evaluate("""() => {
        const field = document.createElement('textarea');
        field.id = 'paste-here';
        document.body.appendChild(field);
        field.focus();
    }""")
    pg.keyboard.press("Control+v")
    expect(pg.locator("#paste-here")).to_have_value(text)
    assert pg.locator("textarea").evaluate_all("els => els.filter(e => e.readOnly).length") == 0
    assert_page_clean(pg)


@pytest.mark.parametrize("control", CONTROLS, ids=lambda c: c.__name__.strip("_"))
def test_copy_works_over_plain_http(copy_server, http_browser, control):
    server, credentials = copy_server
    base = server["url"].replace("127.0.0.1", HOST)
    assert HOST in base
    ctx, pg = _open(http_browser, base, credentials)
    try:
        assert pg.evaluate("navigator.clipboard === undefined")
        button, text, copied, _ = control(pg, base)
        _expect_copied(pg, button, text, copied)
    finally:
        ctx.close()


@pytest.mark.parametrize("control", CONTROLS, ids=lambda c: c.__name__.strip("_"))
def test_copy_works_when_the_clipboard_refuses(copy_server, browser, control):
    server, credentials = copy_server
    ctx, pg = _open(browser, server["url"], credentials, _REFUSE_CLIPBOARD)
    try:
        button, text, copied, _ = control(pg, server["url"])
        _expect_copied(pg, button, text, copied)
    finally:
        ctx.close()


@pytest.mark.parametrize("control", CONTROLS, ids=lambda c: c.__name__.strip("_"))
def test_a_copy_that_cannot_work_leaves_the_text_to_copy_by_hand(copy_server, browser, control):
    server, credentials = copy_server
    ctx, pg = _open(browser, server["url"], credentials, _REFUSE_BOTH)
    prompts = []

    def on_dialog(dialog):
        prompts.append((dialog.type, dialog.message, dialog.default_value))
        dialog.dismiss()

    pg.on("dialog", on_dialog)
    try:
        button, text, _, before = control(pg, server["url"])
        button.click()
        if control is _api_token:
            token = pg.get_by_test_id("api-token-plaintext")
            expect(token).to_be_focused()
            assert token.evaluate("el => [el.selectionStart, el.selectionEnd]") == [0, len(text)]
            assert prompts == []
        else:
            for _ in range(100):
                if prompts:
                    break
                pg.wait_for_timeout(50)
            assert prompts == [("prompt", "Copy this link:", text)]
        pg.wait_for_timeout(200)
        expect(_label(button)).to_have_text(before)
        assert_page_clean(pg)
    finally:
        ctx.close()


def _stop_the_clock(pg):
    """Only `clock.run_for` moves the page's timers from here on."""
    pg.clock.install(time=0)
    pg.clock.pause_at(1000)


def _expect_label(pg, button, text):
    pg.clock.run_for(50)  # Alpine shows an element from a timer
    expect(_label(button)).to_have_text(text)


@pytest.mark.parametrize("control", CONTROLS, ids=lambda c: c.__name__.strip("_"))
def test_a_refused_copy_takes_back_the_copied_label(copy_server, browser, control):
    server, credentials = copy_server
    ctx, pg = _open(browser, server["url"], credentials, _REFUSE_CLIPBOARD)
    pg.on("dialog", lambda dialog: dialog.dismiss())
    try:
        button, _, copied, before = control(pg, server["url"])
        _stop_the_clock(pg)
        button.click()
        _expect_label(pg, button, copied)
        pg.evaluate("() => { Document.prototype.execCommand = () => false; }")
        button.click()
        _expect_label(pg, button, before)
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.parametrize("control", CONTROLS[:3], ids=lambda c: c.__name__.strip("_"))
def test_a_second_copy_keeps_its_label_for_its_own_time(copy_server, browser, control):
    server, credentials = copy_server
    ctx, pg = _open(browser, server["url"], credentials, _REFUSE_CLIPBOARD)
    try:
        button, _, copied, before = control(pg, server["url"])
        _stop_the_clock(pg)
        button.click()
        _expect_label(pg, button, copied)
        pg.clock.run_for(1000)
        button.click()
        _expect_label(pg, button, copied)
        pg.clock.run_for(1000)
        _expect_label(pg, button, copied)
        pg.clock.run_for(600)
        _expect_label(pg, button, before)
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.parametrize("control, name, create, shown", [
    (_owner_invite, "libraries-name", "libraries-create", "libraries-invite-link"),
    (_api_token, "api-token-name-input", "api-token-create", "api-token-plaintext"),
], ids=["owner_invite", "api_token"])
def test_a_late_copy_says_nothing_about_the_text_that_replaced_it(
        copy_server, browser, control, name, create, shown):
    server, credentials = copy_server
    ctx, pg = _open(browser, server["url"], credentials, _HOLD_CLIPBOARD)
    try:
        button, text, copied, before = control(pg, server["url"])
        button.click()
        pg.get_by_test_id(name).fill("Made during a copy")
        pg.get_by_test_id(create).click()
        expect(pg.get_by_test_id(shown)).to_have_value(re.compile("^(?!" + re.escape(text) + "$).+"))
        _stop_the_clock(pg)
        pg.evaluate("window.finishCopy()")
        _expect_label(pg, button, before)

        # The new text still copies, and says so.
        button.click()
        pg.evaluate("window.finishCopy()")
        _expect_label(pg, button, copied)
        assert_page_clean(pg)
    finally:
        ctx.close()
