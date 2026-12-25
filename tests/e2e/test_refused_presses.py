"""E2E: a press that Shelf refuses, or cannot finish, says so exactly once.

htmx swaps no 4xx or 5xx, so without the listener in static/js/app.js such a press
looks like a button that does nothing. The other half is as important: an answer
that words itself, and a request nobody pressed, must not get a second message.

Toasts are recorded from before the first page load (G82), and compared whole. The
refusals log console errors, so the tests end with `assert_page_clean` (G168). What
Scan and Shelf Fill say about a scan is in test_scan_failures.py.
"""
import json
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard, insert_item

pytestmark = pytest.mark.e2e

GENERAL = "That did not work. Reload the page to see what is saved, then try again."
GENERAL_DE = ("Das hat nicht geklappt. Lade die Seite neu, um zu sehen, was gespeichert ist, "
              "und versuche es dann noch einmal.")

_WATCH = """
window.__toasts = [];
new MutationObserver(function (records) {
    records.forEach(function (r) {
        if (r.target.id !== 'toast-container') return;
        r.addedNodes.forEach(function (n) {
            window.__toasts.push([n.textContent, n.className.split(' ')[0]]);
        });
    });
}).observe(document, { childList: true, subtree: true });
"""

# A control of the page under test, wired by htmx as a template's would be.
_PLANT = """([html]) => {
    const box = document.createElement('div');
    box.id = 'planted';
    box.innerHTML = html;
    document.querySelector('main').prepend(box);
    htmx.process(box);
}"""


@pytest.fixture
def go(live_server, browser, setup_admin):
    """go(path, locale=...) -> a signed-in page there, with the recorder running."""
    contexts = []

    def open_(path, **kwargs):
        ctx = browser.new_context(**kwargs)
        contexts.append(ctx)
        ctx.add_init_script(_WATCH)
        # The first visit's own hint is a toast too.
        ctx.add_init_script("localStorage.setItem('shelf-shortcuts-seen', '1')")
        page = attach_page_guard(ctx.new_page())
        page.goto(f"{live_server['url']}/login")
        page.fill("input[name=username]", setup_admin["username"])
        page.fill("input[name=password]", setup_admin["password"])
        page.click("button[type=submit]")
        page.wait_for_url(f"{live_server['url']}/", timeout=10_000)
        page.goto(live_server["url"] + path)
        return page

    yield open_
    for ctx in contexts:
        for page in ctx.pages:
            assert_page_clean(page)
        ctx.close()


def _settled(page):
    """Two frames after htmx has handled every answer: a second toast would be up."""
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")


def _toasts(page):
    _settled(page)
    return page.evaluate("window.__toasts")


def _trash(server, item):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        conn.execute("UPDATE items SET deleted_at = '2026-01-01 00:00:00' WHERE id = ?", (item,))
        conn.commit()
    finally:
        conn.close()


def _answer(page, **answer):
    page.route("**/api/refused-press*", lambda route: route.fulfill(**answer))


def _press(page, attrs='hx-post="/api/refused-press" hx-swap="none"'):
    page.evaluate(_PLANT, [f'<button type="button" id="press" {attrs}>Press</button>'])
    with page.expect_response("**/api/refused-press*"):
        page.locator("#press").click()


# --- real refusals ------------------------------------------------------------

def test_a_tag_on_an_item_that_is_gone(live_server, go):
    item = insert_item(live_server["data_dir"], title="Refused Tag Book")
    page = go(f"/item/{item}")
    _trash(live_server, item)
    form = page.locator("#item-tags form")
    form.locator("input[name=name]").fill("late")
    with page.expect_response(lambda r: r.url.endswith("/tags") and r.status == 404):
        form.locator("input[name=name]").press("Enter")
    assert _toasts(page) == [["Item not found", "bg-shelf-error"]]


@pytest.mark.refuses("openlibrary.org", "www.googleapis.com")
def test_removing_the_cover_of_an_item_that_is_gone(live_server, go):
    item = insert_item(live_server["data_dir"], title="Refused Cover Book", cover_path="covers/none.jpg")
    page = go(f"/item/{item}")
    page.on("dialog", lambda dialog: dialog.accept())
    page.locator('button[hx-get$="/cover-search"]').first.click()
    remove = page.locator('button[hx-post$="/cover-remove"]')
    expect(remove).to_be_visible()
    expect(page.locator(".htmx-added")).to_have_count(0)
    _trash(live_server, item)
    with page.expect_response(lambda r: r.url.endswith("/cover-remove") and r.status == 404):
        remove.click()
    assert _toasts(page) == [["Not found", "bg-shelf-error"]]


def test_dismissing_a_cover_that_is_gone(server_factory, browser):
    """A server of its own: the queue shows whatever has no cover."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    item = insert_item(server["data_dir"], title="Refused Dismiss Book")
    ctx = browser.new_context()
    ctx.add_init_script(_WATCH)
    ctx.add_init_script("localStorage.setItem('shelf-shortcuts-seen', '1')")
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{server['url']}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{server['url']}/", timeout=10_000)
    page.goto(f"{server['url']}/cover-review")
    dismiss = page.get_by_test_id("cover-review-dismiss")
    expect(dismiss).to_be_visible()
    _trash(server, item)
    with page.expect_response(lambda r: r.url.endswith("/dismiss") and r.status == 404):
        dismiss.click()
    assert _toasts(page) == [["Not found", "bg-shelf-error"]]
    assert_page_clean(page)
    ctx.close()


# --- the words ------------------------------------------------------------------

_JSON = "application/json"
_HTML = "text/html; charset=utf-8"


@pytest.mark.parametrize("status, kind, body, said", [
    pytest.param(500, "text/plain", "Internal Server Error", GENERAL, id="500"),
    pytest.param(500, _JSON, '{"message": "Traceback"}', GENERAL, id="500-json"),
    pytest.param(502, _HTML, "<html><h1>502 Bad Gateway</h1></html>", GENERAL, id="502-page"),
    pytest.param(403, "text/plain", "CSRF token missing", GENERAL, id="403"),
    pytest.param(404, _JSON, '{"detail": "Not Found"}', GENERAL, id="bare-404"),
    pytest.param(422, _JSON, '{"detail": [{"msg": "field required"}]}', GENERAL, id="422-list"),
    pytest.param(400, _HTML, "x" * 201, GENERAL, id="201-characters"),
    pytest.param(400, _HTML, "", GENERAL, id="empty"),
    pytest.param(400, _HTML, "<b>No</b>", GENERAL, id="markup"),
    pytest.param(400, _JSON, "null", GENERAL, id="json-null"),
    pytest.param(400, _JSON, "[1]", GENERAL, id="json-list"),
    pytest.param(400, _JSON, "not json", GENERAL, id="json-broken"),
    pytest.param(400, _HTML, "  " + "y" * 200 + "\n", "y" * 200, id="200-characters"),
    pytest.param(409, _JSON, '{"message": "Said by Shelf", "detail": "Second"}', "Said by Shelf", id="message"),
    pytest.param(409, _JSON, '{"detail": "Said by Shelf"}', "Said by Shelf", id="detail"),
])
def test_a_refused_press_gets_one_sentence(go, status, kind, body, said):
    page = go("/account")
    _answer(page, status=status, content_type=kind, body=body)
    _press(page)
    assert _toasts(page) == [[said, "bg-shelf-error"]]


def test_the_general_sentence_is_translated(go):
    page = go("/account", locale="de-DE")
    _answer(page, status=500, body="")
    _press(page)
    assert _toasts(page) == [[GENERAL_DE, "bg-shelf-error"]]


@pytest.mark.parametrize("markup", [
    '<form hx-post="/api/refused-press"><button id="press">Send</button></form>',
    '<input type="checkbox" id="press" name="on" hx-post="/api/refused-press" hx-trigger="change">',
    '<button type="button" id="press" hx-get="/api/refused-press" hx-target="#planted">Open</button>',
])
def test_a_form_a_box_that_saves_and_a_button_that_opens_count_as_presses(go, markup):
    page = go("/account")
    _answer(page, status=404, content_type=_HTML, body="Item not found")
    page.evaluate(_PLANT, [markup])
    with page.expect_response("**/api/refused-press*"):
        page.locator("#press").click()
    assert _toasts(page) == [["Item not found", "bg-shelf-error"]]


def test_a_sender_that_another_swap_removed_still_counts(go):
    page = go("/account")
    held = []
    page.route("**/api/refused-press*", lambda route: held.append(route))
    page.evaluate(_PLANT, ['<button type="button" id="press" hx-post="/api/refused-press">Press</button>'])
    with page.expect_request("**/api/refused-press*"):
        page.locator("#press").click()
    page.evaluate("document.getElementById('planted').remove()")
    with page.expect_response("**/api/refused-press*"):
        held[0].fulfill(status=404, content_type=_HTML, body="Item not found")
    assert _toasts(page) == [["Item not found", "bg-shelf-error"]]


# --- when it stays quiet ----------------------------------------------------------

def test_an_answer_that_words_itself_gets_no_second_message(go):
    page = go("/account")
    _answer(page, status=404, content_type=_HTML, body="The body", headers={
        "HX-Trigger": json.dumps({"showToast": {"message": "The header", "type": "error"}})})
    _press(page)
    assert _toasts(page) == [["The header", "bg-shelf-error"]]


@pytest.mark.parametrize("status, header", [(401, "HX-Redirect"), (409, "HX-Refresh")])
def test_an_answer_that_leads_away_gets_no_message(go, status, header):
    page = go("/account")
    # Stay on the page, so that a toast would be seen: Scan refuses both the same way.
    page.evaluate("document.body.addEventListener('htmx:beforeOnLoad', e => e.preventDefault())")
    _answer(page, status=status, content_type=_HTML, body="Said elsewhere",
            headers={header: "/account" if header == "HX-Redirect" else "true"})
    _press(page)
    assert _toasts(page) == []


@pytest.mark.parametrize("attrs, act", [
    pytest.param('hx-get="{}" hx-trigger="load"', None, id="load"),
    pytest.param('hx-post="{}" hx-trigger="load delay:50ms"', None, id="post-on-load"),
    pytest.param('hx-get="{}" hx-trigger="every 200ms"', None, id="poll"),
    pytest.param('hx-get="{}" hx-trigger="revealed"', None, id="revealed"),
    pytest.param('hx-get="{}" hx-trigger="something-happened from:body"',
                 "htmx.trigger(document.body, 'something-happened')", id="event"),
])
def test_a_request_nobody_pressed_stays_quiet(go, attrs, act):
    page = go("/account")
    _answer(page, status=500, content_type=_HTML, body="No")
    with page.expect_response("**/api/refused-press*"):
        page.evaluate(_PLANT, [f"<div {attrs.format('/api/refused-press')}>x</div>"])
        if act:
            page.evaluate(act)
    assert _toasts(page) == []


@pytest.mark.parametrize("markup, act", [
    ('<input id="press" name="q" hx-get="/api/refused-press" hx-trigger="keyup changed delay:50ms">',
     lambda box: box.press_sequentially("ab")),
    ('<select id="press" name="q" hx-get="/api/refused-press" hx-trigger="change"><option>a<option>b</select>',
     lambda box: box.select_option("b")),
])
def test_a_search_while_typing_and_a_filter_stay_quiet(go, markup, act):
    page = go("/account")
    _answer(page, status=500, content_type=_HTML, body="No")
    page.evaluate(_PLANT, [markup])
    with page.expect_response("**/api/refused-press*"):
        act(page.locator("#press"))
    assert _toasts(page) == []


def test_the_bell_says_it_in_its_own_panel_only(go):
    page = go("/account")
    page.route("**/api/notices/open", lambda route: route.fulfill(status=500, body=""))
    with page.expect_response("**/api/notices/open"):
        page.get_by_test_id("notice-bell-button").click()
    assert _toasts(page) == []
