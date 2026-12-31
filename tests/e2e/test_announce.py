"""E2E: what Shelf tells a screen reader (static/js/announce.js).

These tests read the live regions: which text arrived, in which region, and whether
that region was reachable (not inert) at that moment. No screen reader is used, so
they prove the markup and the text changes, not that a voice is heard.

A spoken text leaves its region after a while, so each arrival is recorded by an
observer that is there before the page is (G82). A test that something is NOT said
ends with a fixed wait: there is no event to wait for.
"""
import json

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, insert_item
from tests.e2e.test_scan_check import _check_card
from tests.e2e.test_scan_failures import PAGES
from tests.e2e.test_scan_queue import A, B, C, Held, _shown, _status
from tests.e2e.test_scan_queue import scan_at as scan_at, shelf_id as shelf_id, where as where
from tests.e2e.test_store_pwa import _login

pytestmark = pytest.mark.e2e

SCAN = PAGES["scan"]
QUIET = 900  # ms: longer than the wait after a load plus the wait before a text

_RECORD = """(() => {
    window.__heard = [];
    new MutationObserver((records) => {
        for (const r of records) {
            const region = r.target.nodeType === 1 && r.target.closest('[data-live]');
            if (!region) continue;
            const modal = document.querySelector('dialog:modal');
            for (const node of r.addedNodes) for (const line of node.querySelectorAll('p')) {
                window.__heard.push({
                    tone: region.getAttribute('aria-live'), text: line.textContent,
                    reachable: !modal || modal.contains(region),
                });
            }
        }
    }).observe(document, {childList: true, subtree: true});
})()"""


@pytest.fixture(autouse=True)
def _spoken(browser):
    """The other browser tests run with speech off (`dark_by_default`, conftest.py)."""
    browser.speaks = True
    yield
    browser.speaks = False


def _record(pg):
    pg.context.add_init_script(_RECORD)


def _heard(pg):
    return [(m["tone"], m["text"]) for m in pg.evaluate("window.__heard")]


def _wait_until_heard(pg, n):
    """Polled from here: the CSP refuses wait_for_function (G21)."""
    for _ in range(100):
        if len(_heard(pg)) >= n:
            break
        pg.wait_for_timeout(50)
    pg.wait_for_timeout(300)


def _hears(pg, *messages):
    """Exactly these messages since the last call, in this order, and no more."""
    _wait_until_heard(pg, len(messages))
    assert _heard(pg) == list(messages)
    assert all(m["reachable"] for m in pg.evaluate("window.__heard"))
    pg.evaluate("window.__heard = []")


def _hears_nothing(pg):
    pg.wait_for_timeout(QUIET)
    assert _heard(pg) == []


@pytest.fixture
def pg(authed_page, live_server):
    _record(authed_page)
    authed_page.goto(f"{live_server['url']}/account")
    authed_page.wait_for_load_state("networkidle")
    return authed_page


# --- Toasts ---

def test_an_error_interrupts_and_the_rest_waits(pg):
    regions = pg.locator("[data-live-regions] > div")
    assert [regions.nth(i).get_attribute("aria-live") for i in range(2)] == ["polite", "assertive"]
    for kind, tone in (("error", "assertive"), ("success", "polite"), ("warning", "polite"), ("info", "polite")):
        pg.evaluate("([m, k]) => { showToast(m, k); }", [f"A {kind}", kind])
        _hears(pg, (tone, f"A {kind}"))


def test_the_same_message_twice_is_said_twice(pg):
    for _ in range(2):
        pg.evaluate("() => { showToast('Saved', 'success'); }")
        _hears(pg, ("polite", "Saved"))


def test_two_messages_at_once_are_both_said(pg):
    pg.evaluate("() => { showToast('One', 'error'); showToast('Two', 'error'); }")
    _hears(pg, ("assertive", "One"), ("assertive", "Two"))


def test_a_burst_of_one_refusal_is_said_once_and_a_later_press_again(pg):
    refuse = """() => document.body.dispatchEvent(
        new CustomEvent('shelfRefused', {detail: {kind: 'body', limit_bytes: 10485760}}))"""
    said = ("assertive", "That is larger than the 10 MB limit")
    for _ in range(4):
        pg.evaluate(refuse)
    _hears(pg, said)
    pg.wait_for_timeout(1000)
    pg.evaluate(refuse)
    expect(pg.locator("#toast-container > div")).to_have_count(1)
    _hears(pg, said)


def test_a_spoken_text_does_not_stay(pg):
    pg.evaluate("() => { showToast('Gone soon', 'info'); }")
    _hears(pg, ("polite", "Gone soon"))
    expect(pg.locator("[data-live] p")).to_have_count(0, timeout=10_000)


# --- An open dialog ---

def test_a_message_while_a_dialog_is_open_is_inside_it(pg):
    pg.locator("#page-launcher-trigger").click()
    expect(pg.locator("#page-launcher")).to_be_visible()
    pg.evaluate("() => { showToast('Over the dialog', 'error'); }")
    _hears(pg, ("assertive", "Over the dialog"))
    expect(pg.locator("#page-launcher [data-live]")).to_have_count(2)

    pg.keyboard.press("Escape")
    expect(pg.locator("body > [data-live-regions]")).to_have_count(1)
    # The move says nothing again.
    _hears_nothing(pg)
    pg.evaluate("() => { showToast('After it', 'error'); }")
    _hears(pg, ("assertive", "After it"))


def test_the_regions_come_back_when_their_dialog_is_removed(pg):
    pg.locator("#page-launcher-trigger").click()
    expect(pg.locator("#page-launcher [data-live]")).to_have_count(2)
    pg.evaluate("() => { document.getElementById('page-launcher').remove(); showToast('Still here', 'info'); }")
    _hears(pg, ("polite", "Still here"))


def test_the_refusal_in_the_update_dialog_is_said(live_server, authed_page):
    """Its place is hidden while empty, so a role on it would often stay silent."""
    pg = authed_page
    _record(pg)
    item = insert_item(live_server["data_dir"], title="Announce Dialog Book",
                       reading_status="want_to_read", page_count=200)
    pg.goto(f"{live_server['url']}/item/{item}")
    expect(pg.locator(".htmx-added")).to_have_count(0)
    vals = json.dumps({"status": "reading"}, separators=(",", ":"))
    with pg.expect_response(lambda r: r.request.method == "POST"):
        pg.locator(f"#reading-status-section button[hx-vals='{vals}']").click()
    pg.goto(f"{live_server['url']}/")
    pg.locator(f"[data-item-id='{item}']").first.click()
    expect(pg.get_by_test_id("journal-update-dialog")).to_be_visible()
    for _ in range(2):  # the same refusal again is said again
        pg.evaluate("window.__heard = []")
        pg.get_by_test_id("journal-update-save").click()
        error = pg.get_by_test_id("journal-update-error")
        expect(error).not_to_be_empty()
        _hears(pg, ("assertive", " ".join(error.inner_text().split())))


# --- Messages on the page ---

def test_a_message_on_the_page_is_said_each_time(pg):
    section = pg.get_by_test_id("account-section-password")
    fields = section.locator("input[type=password]")
    fields.nth(1).fill("short")
    _hears(pg, ("polite", "Must be at least 8 characters"))
    fields.nth(0).fill("not-the-password")
    fields.nth(1).fill("a-new-password-1")
    fields.nth(2).fill("a-new-password-1")
    pg.wait_for_timeout(300)
    pg.evaluate("window.__heard = []")
    for _ in range(2):
        with pg.expect_response("**/api/account/password"):
            section.get_by_role("button", name="Change Password").click()
        _hears(pg, ("assertive", "Current password is incorrect"))


def test_a_result_in_several_parts_is_said_once_and_whole(live_server, authed_page):
    pg = authed_page
    _record(pg)
    pg.goto(f"{live_server['url']}/settings")
    pg.wait_for_load_state("networkidle")
    pg.evaluate("""() => {
        const at = document.querySelector('[data-testid="csv-import-result"]').closest('[x-data]');
        Alpine.$data(at).importResult = {ok: true, format: 'libib', imported: 4, skipped: 1,
            restored: 2, errors: ['Row 3: bad']};
    }""")
    _wait_until_heard(pg, 1)
    [(tone, text)] = _heard(pg)
    assert tone == "polite"
    assert "Imported: 4, Skipped: 1" in text and "Restored: 2" in text and "Errors: 1" in text


def test_an_old_message_shown_again_with_its_surroundings_is_not_news(pg):
    pg.evaluate("""() => document.querySelector('main').insertAdjacentHTML('beforeend',
        '<div id="tab"><p data-announce="error">Refused</p></div>')""")
    _hears(pg, ("assertive", "Refused"))
    for display in ("none", "block"):
        pg.evaluate("d => { document.getElementById('tab').style.display = d; }", display)
    _hears_nothing(pg)


@pytest.mark.parametrize("path", ["/", "/account", "/browse", "/scan", "/shelf-fill", "/settings", "/store"])
def test_a_page_load_says_nothing(live_server, authed_page, path):
    # Browse says its shortcut hint once, 1.5 s after the first visit: not what is asked here.
    authed_page.context.add_init_script("localStorage.setItem('shelf-shortcuts-seen', '1')")
    _record(authed_page)
    authed_page.goto(live_server["url"] + path)
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("[data-live]")).to_have_count(2)
    _hears_nothing(authed_page)


def test_a_toast_kept_for_after_a_reload_is_said_there(pg):
    with pg.expect_navigation():
        pg.evaluate("""() => { document.body.dispatchEvent(new CustomEvent('shelfReloadWithToast',
            {detail: {message: 'Moved to Trash', type: 'success'}})); }""")
    _hears(pg, ("polite", "Moved to Trash"))


def test_a_new_display_name_is_said_after_the_reload_and_not_before(pg):
    name = pg.locator("input[x-model='displayName']")
    name.fill(name.input_value())
    with pg.expect_navigation():
        pg.get_by_test_id("account-section-profile").get_by_role("button", name="Save").click()
    _hears(pg, ("polite", "Display name updated"))
    expect(pg.get_by_test_id("account-name-result")).to_have_count(0)


def test_the_sign_in_refusal_is_an_alert(live_server, page):
    page.goto(f"{live_server['url']}/login")
    expect(page.get_by_role("alert")).to_have_count(0)
    page.fill("input[name=username]", "nobody")
    page.fill("input[name=password]", "wrong-password")
    with page.expect_navigation():
        page.click("button[type=submit]")
    expect(page.get_by_role("alert")).to_contain_text("Invalid")


# --- Scan ---

def _type(pg, code):
    pg.focus(SCAN["field"])
    pg.keyboard.type(code)
    pg.keyboard.press("Enter")


@pytest.fixture
def scan(live_server, authed_page):
    _record(authed_page)
    held = Held(authed_page, SCAN)
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")
    return authed_page, held


def _lent(code):
    return {"content_type": "text/html", "body": (
        '<div class="scan-result" data-scan-status="checked_out"><p data-scan-title>Book %s</p>'
        '<p data-scan-detail>To Ann</p><span data-scan-badge>lent</span></div>' % code)}


def test_scans_in_quick_succession_are_short(scan):
    pg, held = scan
    for code in (A, B, C):
        _type(pg, code)
    held.wait(1)
    _status(pg, "2 scans waiting")
    held.answer(**_lent(A))
    held.wait(2)
    held.answer(**_lent(B))
    held.wait(3)
    held.answer(**_lent(C))
    _shown(pg, SCAN, C)
    # The last one has nobody behind it, so it says who has the book.
    _hears(pg, ("polite", f"Lent: Book {A}"), ("polite", f"Lent: Book {B}"),
           ("polite", f"Lent: Book {C} — To Ann"))


def test_a_scan_that_shelf_refuses_interrupts(scan):
    pg, held = scan
    _type(pg, A)
    held.wait(1)
    held.answer(content_type="text/html", body=(
        '<div class="scan-result" data-scan-status="error"><p data-scan-error>Not a barcode</p></div>'))
    _hears(pg, ("assertive", "Not a barcode"))


def test_scans_that_were_not_sent_are_said_with_what_to_do(scan):
    pg, held = scan
    for code in (A, B):
        _type(pg, code)
    held.wait(1)
    held.answer(status=401, headers={"HX-Redirect": "/login"}, body="")
    _status(pg, "2 scans not sent")
    _wait_until_heard(pg, 3)
    assert _heard(pg) == [
        ("assertive", "You are signed out. Sign in and try again."),
        ("polite", "2 scans not sent"),
        ("polite", "You are signed out. Sign in, then open this page again and choose Send again. "
                   "Your scans are kept."),
    ]


def test_the_answer_to_a_scan_card_is_said_once(scan):
    pg, held = scan
    pg.route("**/api/items/7/pick", lambda route: route.fulfill(**_lent(B)))
    _type(pg, A)
    held.wait(1)
    held.answer(content_type="text/html", body=(
        '<div class="scan-result" data-scan-status="legacy_ambiguous"><p data-scan-title>Which book is this?</p>'
        '<span data-scan-badge>choose</span><form hx-post="/api/items/7/pick" hx-target="closest .scan-result"'
        ' hx-swap="outerHTML"><button type="submit">Pick</button></form></div>'))
    _hears(pg, ("polite", "Choose: Which book is this?"))
    pg.get_by_role("button", name="Pick").click()
    _shown(pg, SCAN, B)
    _hears(pg, ("polite", f"Lent: Book {B} — To Ann"))


def test_the_camera_result_is_said(scan):
    """The overlay raises no toast."""
    pg, _ = scan
    pg.unroute("**" + SCAN["api"])
    replies = [_lent(A), {"status": 500, "body": ""}]
    pg.route("**" + SCAN["api"], lambda route: route.fulfill(**replies.pop(0)))
    fire = "code => Alpine.$data(document.querySelector('[x-data=\"scanPage\"]')).onScan(code)"
    pg.evaluate(fire, A)
    _hears(pg, ("polite", f"lent: Book {A}"))
    pg.evaluate("Alpine.$data(document.querySelector('[x-data=\"scanPage\"]')).scanPaused = false")
    # Shown again before its fade-out began, Alpine rejects a promise nobody catches.
    expect(pg.locator('[x-show="scanPaused"]')).to_be_hidden()
    pg.evaluate(fire, B)
    _hears(pg, ("assertive", "error: Scan failed"))


def test_a_check_card_says_that_a_source_did_not_answer(scan):
    pg, held = scan
    unanswered = {"content_type": "text/html", "body": _check_card(A, unanswered="Open Library")}
    notice = "Could not reach Open Library — check connectivity and try again."
    _type(pg, A)
    held.wait(1)
    held.answer(**unanswered)
    _hears(pg, ("polite", f"Check: Book {A} — Not added yet. {notice}"))

    pg.unroute("**" + SCAN["api"])
    pg.route("**" + SCAN["api"], lambda route: route.fulfill(**unanswered))
    pg.evaluate("code => Alpine.$data(document.querySelector('[x-data=\"scanPage\"]')).onScan(code)", A)
    _hears(pg, ("polite", f"check: Book {A}. {notice}"))


def test_shelf_fill_says_each_result_once(scan_at):
    """The card stands right under the field, so no toast says it."""
    fill = PAGES["shelf_fill"]
    pg = scan_at(fill)
    pg.evaluate(_RECORD)
    held = Held(pg, fill)
    for n, code in enumerate((A, B), start=1):
        pg.focus(fill["field"])
        pg.keyboard.type(code)
        pg.keyboard.press("Enter")
        held.wait(n)
        held.answer()
        _shown(pg, fill, code)
        _hears(pg, ("polite", f"Added: Book {code}"))


# --- Store Mode, which loads no app.js ---

def test_store_mode_says_the_verdict_each_time(live_server, browser, setup_admin):
    insert_item(live_server["data_dir"], title="Announce Store Book", isbn="9781700009517")
    ctx = browser.new_context()
    ctx.add_init_script(_RECORD)
    pg = _login(live_server, ctx, setup_admin)
    pg.goto(f"{live_server['url']}/store")
    expect(pg.get_by_test_id("status-line")).to_contain_text("cached", timeout=10_000)
    _hears_nothing(pg)
    for _ in range(2):  # the card stays as it is the second time
        pg.fill("#isbn-input", "9781700009517")
        pg.get_by_test_id("check-button").click()
        _wait_until_heard(pg, 1)
        [(tone, text)] = _heard(pg)
        assert tone == "polite" and text.startswith("OWNED. Announce Store Book")
        pg.evaluate("window.__heard = []")
    assert_page_clean(pg)
    ctx.close()


def test_setup_and_join_load_the_mechanism(server_factory, browser):
    server = server_factory()
    ctx = browser.new_context()
    ctx.add_init_script(_RECORD)
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{server['url']}/setup")
    _hears_nothing(pg)
    pg.fill("input[name=password]", "short")
    _hears(pg, ("polite", "Must be at least 8 characters"))
    assert_page_clean(pg)
    ctx.close()
