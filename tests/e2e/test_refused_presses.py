"""E2E: a press that Shelf refuses, or cannot finish, says so exactly once.

htmx swaps no 4xx or 5xx, so without the listener in static/js/app.js such a press
looks like a button that does nothing. The other half is as important: an answer
that words itself, and a request nobody pressed, must not get a second message.
A press that asks for something (a GET) also says when no reply came at all; for
the other verbs that is test_lost_reply.py.

Toasts are recorded from before the first page load (G82), and compared whole. The
refusals log console errors, so the tests end with `assert_page_clean` (G168). What
Scan and Shelf Fill say about a scan is in test_scan_failures.py.
"""
import json
import sqlite3
import time

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard, insert_item
from tests.e2e.test_component_load_guard import (
    _HC_BOOK, _clear_hardcover_token, _render_hc_results, _set_hardcover_token, _type_hc_query,
)

pytestmark = pytest.mark.e2e

GENERAL = "That did not work. Reload the page to see what is saved, then try again."
OWNER = ("This page is open for another person or library. Nothing was saved. "
         "Reload the page to go on as you are now.")
GENERAL_DE = ("Das hat nicht geklappt. Lade die Seite neu, um zu sehen, was gespeichert ist, "
              "und versuche es dann noch einmal.")
NO_REPLY = "No reply from Shelf. If you made a change, reload to check whether it was saved."

FAILURES = pytest.mark.parametrize("failure, said", [("500", GENERAL), ("cut", NO_REPLY)])

# Records the toasts, and counts the htmx requests in flight. The count listens on the
# XHR: htmx:afterRequest is sent on the sender, which a swap can detach, and `loadend`
# comes after `load`, `error`, `timeout` and `abort`, so app.js has had its turn.
_WATCH = """
window.__toasts = [];
window.__pending = 0;
document.addEventListener('htmx:beforeSend', function (evt) {
    const xhr = evt.detail && evt.detail.xhr;
    if (!xhr) return;
    window.__pending += 1;
    xhr.addEventListener('loadend', function () { window.__pending -= 1; }, { once: true });
});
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


def _reached(page, script, done):
    """Poll `script` for up to 10 s until `done(value)`. False if that never came."""
    deadline = time.monotonic() + 10
    while not done(page.evaluate(script)):
        if time.monotonic() > deadline:
            return False
        page.wait_for_timeout(50)  # not time.sleep: a held route must run (G246)
    return True


def _settled(page):
    """Two frames after htmx has handled every answer: a second toast would be up."""
    assert _reached(page, "window.__pending || 0", lambda n: n == 0), "an htmx request was still out after 10 s"
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")


def _toasts(page):
    _settled(page)
    return page.evaluate("window.__toasts")


def _expect_toasts(page, expected):
    """Wait until as many toasts have come, then compare them all: one more fails too.
    A test that expects none asserts `_toasts(page) == []`."""
    _reached(page, "window.__toasts.length", lambda n: n >= len(expected))
    assert _toasts(page) == expected


def _trash(server, item):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        conn.execute("UPDATE items SET deleted_at = '2026-01-01 00:00:00' WHERE id = ?", (item,))
        conn.commit()
    finally:
        conn.close()


def _answer(page, **answer):
    page.route("**/api/refused-press*", lambda route: route.fulfill(**answer))


def _fail(page, pattern, failure):
    """Every request to `pattern` ends in a 500 or gets no reply."""
    if failure == "cut":
        page.route(pattern, lambda route: route.abort("failed"))
    else:
        page.route(pattern, lambda route: route.fulfill(status=500, body=""))


def _failed(page, part, failure):
    """Wait for one of those requests to end that way."""
    if failure == "cut":
        return page.expect_event("requestfailed", predicate=lambda r: part in r.url)
    return page.expect_response(lambda r: part in r.url and r.status == 500)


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
    _expect_toasts(page, [["Item not found", "bg-shelf-error"]])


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
    _expect_toasts(page, [["Not found", "bg-shelf-error"]])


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
    _expect_toasts(page, [["Not found", "bg-shelf-error"]])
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
    _expect_toasts(page, [[said, "bg-shelf-error"]])


def test_the_general_sentence_is_translated(go):
    page = go("/account", locale="de-DE")
    _answer(page, status=500, body="")
    _press(page)
    _expect_toasts(page, [[GENERAL_DE, "bg-shelf-error"]])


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
    _expect_toasts(page, [["Item not found", "bg-shelf-error"]])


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
    _expect_toasts(page, [["Item not found", "bg-shelf-error"]])


# --- when it stays quiet ----------------------------------------------------------

def test_an_answer_that_words_itself_gets_no_second_message(go):
    page = go("/account")
    _answer(page, status=404, content_type=_HTML, body="The body", headers={
        "HX-Trigger": json.dumps({"showToast": {"message": "The header", "type": "error"}})})
    _press(page)
    _expect_toasts(page, [["The header", "bg-shelf-error"]])


def test_an_answer_that_leads_away_gets_no_message(go):
    page = go("/account")
    # Stay on the page, so that a toast would be seen: Scan refuses it the same way.
    page.evaluate("document.body.addEventListener('htmx:beforeOnLoad', e => e.preventDefault())")
    _answer(page, status=401, content_type=_HTML, body="Said elsewhere", headers={"HX-Redirect": "/account"})
    _press(page)
    assert _toasts(page) == []


def test_a_cover_check_while_signed_out_leads_to_the_sign_in_page(live_server, go):
    """Only Scan and Shelf Fill stop it, because of the codes that are typed there."""
    page = go("/account")
    _answer(page, status=401, content_type=_HTML, body="", headers={"HX-Redirect": "/login?from=cover"})
    with page.expect_request("**/login?from=cover"):
        page.evaluate(_PLANT, ['<div data-cover-pending hx-get="/api/refused-press" hx-trigger="load">x</div>'])


def test_a_page_of_another_owner_says_the_sentence_once(go):
    """The 409 with HX-Refresh. The page stays, with no help from the test; what the real
    server refuses is in test_page_owner.py."""
    page = go("/account")
    page.evaluate("window.__samePage = true")
    _answer(page, status=409, content_type=_HTML, body="Said elsewhere", headers={"HX-Refresh": "true"})
    _press(page)
    _expect_toasts(page, [[OWNER, "bg-shelf-error"]])
    assert page.evaluate("window.__samePage") is True


@FAILURES
@pytest.mark.parametrize("attrs, act", [
    pytest.param('hx-get="{}" hx-trigger="load"', None, id="load"),
    pytest.param('hx-get="{}" hx-trigger="every 200ms"', None, id="poll"),
    pytest.param('hx-get="{}" hx-trigger="revealed"', None, id="revealed"),
    pytest.param('hx-get="{}" hx-trigger="something-happened from:body"',
                 "htmx.trigger(document.body, 'something-happened')", id="event"),
])
def test_a_request_nobody_pressed_stays_quiet(go, attrs, act, failure, said):
    page = go("/account")
    _fail(page, "**/api/refused-press*", failure)
    with _failed(page, "/api/refused-press", failure):
        page.evaluate(_PLANT, [f"<div {attrs.format('/api/refused-press')}>x</div>"])
        if act:
            page.evaluate(act)
    assert _toasts(page) == []


def test_a_post_that_nobody_pressed_stays_quiet_when_it_is_refused(go):
    page = go("/account")
    _answer(page, status=500, content_type=_HTML, body="No")
    with page.expect_response("**/api/refused-press*"):
        page.evaluate(_PLANT, ['<div hx-post="/api/refused-press" hx-trigger="load delay:50ms">x</div>'])
    assert _toasts(page) == []


@FAILURES
def test_a_count_that_listens_to_its_form_stays_quiet(go, failure, said):
    """The number of labels: the control that changed is not the one that asks."""
    page = go("/account")
    _fail(page, "**/api/refused-press*", failure)
    page.evaluate(_PLANT, ['<form><select id="press" name="q"><option>a<option>b</select>'
                           '<p hx-get="/api/refused-press" hx-trigger="change from:closest form">1</p></form>'])
    with _failed(page, "/api/refused-press", failure):
        page.locator("#press").select_option("b")
    assert _toasts(page) == []


@FAILURES
def test_a_search_while_typing_stays_quiet(go, failure, said):
    page = go("/browse")
    page.wait_for_load_state("networkidle")
    _fail(page, "**/api/search*", failure)
    box = page.locator("[data-testid='search-input']:visible")
    with _failed(page, "/api/search", failure):
        box.press_sequentially("ab")
    # Leaving the field sends `change` too.
    page.keyboard.press("Tab")
    expect(box).not_to_be_focused()
    assert _toasts(page) == []


def test_the_bell_says_it_in_its_own_panel_only(go):
    page = go("/account")
    page.route("**/api/notices/open", lambda route: route.fulfill(status=500, body=""))
    with page.expect_response("**/api/notices/open"):
        page.get_by_test_id("notice-bell-button").click()
    assert _toasts(page) == []


# --- a press that only asks for something -----------------------------------------


STATUS = "select[name=reading_status]"
FILTERS = "button[aria-controls=filter-panel]"


@FAILURES
def test_a_browse_filter_that_fails_says_so_and_keeps_its_value(live_server, go, failure, said):
    insert_item(live_server["data_dir"], title="Filter Failure Book", reading_status="read")
    page = go("/browse")
    page.wait_for_load_state("networkidle")
    page.locator(FILTERS).click()
    _fail(page, "**/api/search*", failure)
    with _failed(page, "/api/search", failure):
        page.locator(STATUS).first.select_option("read")
    _expect_toasts(page, [[said, "bg-shelf-error"]])
    expect(page.locator(STATUS).first).to_have_value("read")


@FAILURES
@pytest.mark.parametrize("press", ["list view", "clear", "search chip"])
def test_a_browse_button_that_fails_says_so(live_server, go, press, failure, said):
    """These searches belong to no control, so htmx names no event for them."""
    insert_item(live_server["data_dir"], title="Button Failure Book", reading_status="read")
    page = go("/browse?q=Button&reading_status=read")
    page.wait_for_load_state("networkidle")
    _fail(page, "**/api/search*", failure)
    button = {"list view": page.get_by_test_id("view-toggle").get_by_role("button").nth(1),
              "clear": page.get_by_role("button", name="Clear all"),
              "search chip": page.locator('[data-remove-filter="q"]')}[press]
    with _failed(page, "/api/search", failure):
        button.click()
    _expect_toasts(page, [[said, "bg-shelf-error"]])


@pytest.mark.parametrize("answer, said", [
    (lambda route: route.fulfill(status=500, body="Internal Server Error"), GENERAL),
    (lambda route: route.abort("failed"), NO_REPLY),
    (lambda route: route.fulfill(status=429, body="Rate limit exceeded", headers={"Retry-After": "13"}),
     "Too many requests — try again in 13 s"),
    (lambda route: route.fulfill(json={"ok": False}), GENERAL)], ids=["500", "cut", "429", "no reason"])
def test_a_discover_card_that_fails_says_why(live_server, go, answer, said):
    page = go("/discover")
    _set_hardcover_token(page, live_server["url"], "e2e-fake-hardcover-token")
    try:
        page.route("**/api/hardcover/search*", lambda route: route.fulfill(
            content_type="text/html", body=_render_hc_results(query="probe", results=[_HC_BOOK], user={"role": "admin"})))
        page.route("**/api/hardcover/add-to-shelf", answer)
        page.goto(f"{live_server['url']}/discover")
        page.wait_for_load_state("networkidle")
        _type_hc_query(page, "probe")
        card = page.locator('#hc-results [x-data="hcResultCard"]')
        button = card.get_by_role("button", name="Add to Wishlist")
        button.click()
        expect(card.locator("span.text-shelf-error")).to_have_text(said)
        expect(button).to_be_enabled()
    finally:
        _clear_hardcover_token(page, live_server["url"])


@FAILURES
def test_the_cover_picker_that_fails_says_so(live_server, go, failure, said):
    item = insert_item(live_server["data_dir"], title="Picker Failure Book")
    page = go(f"/item/{item}")
    _fail(page, "**/cover-search*", failure)
    with _failed(page, "/cover-search", failure):
        page.locator('button[hx-get$="/cover-search"]').first.click()
    _expect_toasts(page, [[said, "bg-shelf-error"]])


def test_a_filter_changed_again_before_its_answer_stays_quiet(live_server, go):
    """The newer request takes the place of the older one, which is no failure."""
    insert_item(live_server["data_dir"], title="Quick Filter Book", reading_status="read")
    page = go("/browse")
    page.wait_for_load_state("networkidle")
    page.locator(FILTERS).click()
    held = []

    def hold_the_first(route):
        if held:
            route.continue_()
        else:
            held.append(route)

    page.route("**/api/search*", hold_the_first)
    status = page.locator(STATUS).first
    with page.expect_event("requestfailed", predicate=lambda r: "/api/search" in r.url) as replaced:
        with page.expect_request(lambda r: "/api/search" in r.url):
            status.select_option("read")
        with page.expect_response(lambda r: "/api/search" in r.url and r.ok):
            status.select_option("reading")
    assert len(held) == 1 and replaced.value.url == held[0].request.url
    assert _toasts(page) == []


# --- the same message again -------------------------------------------------------


def test_equal_failures_renew_one_message_and_another_text_gets_its_own(go):
    """`page.clock` moves the toast's 8 s, so the edges are exact. While it stands
    still no frame comes, so the recorder is read directly (G236). Not through `_toasts`
    or `_settled`: the made-up XHR sends no `loadend`, so the count of requests in
    flight never gets back to 0."""
    page = go("/account")
    page.clock.install()
    page.reload()
    page.wait_for_load_state("networkidle")
    page.clock.pause_at(page.evaluate("Date.now()") / 1000 + 5)

    def fire(after_ms, body):
        """Move the clock, refuse a press, and return every toast so far and those up."""
        if after_ms:
            page.clock.run_for(after_ms)
        return page.evaluate("""async (body) => {
            const xhr = Object.assign(new EventTarget(), {
                status: body ? 400 : 500, responseText: body, getResponseHeader: () => null});
            document.body.dispatchEvent(new CustomEvent('htmx:beforeSend', {detail: {xhr, requestConfig: {
                verb: 'post', triggeringEvent: new Event('click')}}}));
            xhr.dispatchEvent(new Event('load'));
            await Promise.resolve();
            return [window.__toasts.map(t => t[0]),
                    [...document.querySelectorAll('#toast-container > *')].map(e => e.textContent)];
        }""", body)

    one = [GENERAL]
    for after in (0, 900, 900, 900):  # four presses within 8 s
        assert fire(after, "") == [one, one]
    # 7.9 s after the last, which is 10.6 s after the first, it is still the same one.
    assert fire(7900, "") == [one, one]
    # Another text stands beside it, and is renewed in its turn.
    assert fire(100, "Said by Shelf") == [[GENERAL, "Said by Shelf"]] * 2
    assert fire(100, "Said by Shelf") == [[GENERAL, "Said by Shelf"]] * 2
    # Back to the first words: that message is still up, so it is renewed (A, B, A).
    assert fire(100, "") == [[GENERAL, "Said by Shelf"]] * 2
    # The other one was not, so it goes first.
    assert fire(7950, "") == [[GENERAL, "Said by Shelf"], [GENERAL]]
    # Once it has gone, the same failure is a new message.
    toasts, up = fire(9000, "Said by Shelf")
    assert toasts == [GENERAL, "Said by Shelf", "Said by Shelf"] and up == ["Said by Shelf"]


def test_four_presses_on_a_button_that_fails_leave_one_message(go):
    page = go("/account")
    _answer(page, status=500, body="")
    page.evaluate(_PLANT, ['<button type="button" id="press" hx-post="/api/refused-press" hx-swap="none">Press</button>'])
    for _ in range(4):
        with page.expect_response("**/api/refused-press*"):
            page.locator("#press").click()
    _expect_toasts(page, [[GENERAL, "bg-shelf-error"]])


def test_a_series_card_over_the_request_limit_says_how_long_to_wait(live_server, go):
    insert_item(live_server["data_dir"], title="Limit Vol 1", isbn=None, series_name="Limit Saga", series_position=1)
    page = go("/discover")
    _set_hardcover_token(page, live_server["url"], "e2e-fake-hardcover-token")
    said = "Too many requests — try again in 13 s"
    try:
        limit = {"status": 429, "body": "Rate limit exceeded", "headers": {"Retry-After": "13"}}
        for path in ("*/fetch-description", "*/description", "check?*"):
            page.route(f"**/api/series/{path}", lambda route: route.fulfill(**limit))
        page.goto(f"{live_server['url']}/series/Limit Saga")
        page.wait_for_load_state("networkidle")
        page.get_by_test_id("fetch-synopsis").click()
        _expect_toasts(page, [[said, "bg-shelf-error"]])
        page.get_by_role("button", name="Check completeness").click()
        expect(page.locator('p[data-announce="error"]', has_text=said)).to_be_visible()
        page.get_by_test_id("edit-synopsis").click()
        page.get_by_test_id("synopsis-input").fill("Typed with care")
        page.get_by_test_id("save-synopsis").click()
        expect(page.get_by_text(said, exact=True)).to_have_count(3)
        expect(page.get_by_test_id("synopsis-input")).to_have_value("Typed with care")
    finally:
        _clear_hardcover_token(page, live_server["url"])


# --- Retry ISBN: the page reloads for a cover, and only for a cover ------------

def _retry(page, trigger):
    """Press Retry ISBN and answer with the header the server would send."""
    page.route("**/retry-cover", lambda route: route.fulfill(
        json={"ok": True}, headers={"HX-Trigger": json.dumps(trigger)}))
    page.evaluate("window.__same = true")
    page.get_by_role("button", name="Retry ISBN").click()


# One server serves the whole file, and it takes an ISBN once.
@pytest.mark.parametrize("width, isbn", [(390, "9781987000108"), (1280, "9781987000122")])
def test_retry_isbn_without_a_cover_says_so_and_keeps_the_page(live_server, go, width, isbn):
    item = insert_item(live_server["data_dir"], title="Coverless", isbn=isbn)
    page = go(f"/item/{item}", viewport={"width": width, "height": 844})
    _retry(page, {"showToast": {"message": "No cover found", "type": "warning"}})

    _expect_toasts(page, [["No cover found", "bg-shelf-warning"]])
    assert page.evaluate("window.__same") is True, "the page was loaded again"
    expect(page.get_by_role("button", name="Retry ISBN")).to_be_visible()


def test_retry_isbn_with_a_cover_loads_the_page_again_and_says_so(live_server, go):
    item = insert_item(live_server["data_dir"], title="Covered now", isbn="9781987000115")
    page = go(f"/item/{item}")
    with page.expect_navigation():
        _retry(page, {"shelfReloadWithToast": {
            "target": "body", "message": "Cover updated", "type": "success"}})

    _expect_toasts(page, [["Cover updated", "bg-shelf-success"]])
