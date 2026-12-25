"""E2E coverage for the notice a write raises when the server never answers.

A request whose XHR fires `error` or `timeout` raises one error toast when its
verb is not GET, or when a person pressed for a GET (a filter, the cover picker:
tests/e2e/test_refused_presses.py), and none for any other GET. The listeners sit on the XHR, added at
`htmx:beforeSend`, so a sender another swap removed still reports. Toasts are counted by a
`MutationObserver` installed before the first navigation and filtered on the
exact sentence (G82): a toast removes itself after 3 s, so the DOM cannot say
how many were raised. The observer callback is asynchronous, so a synthetic
dispatch is followed by `await Promise.resolve()` before the count is read.

A lost reply is logged by htmx with `console.error`, so these tests end with
`assert_page_clean`, never `assert_page_quiet` (G168). Server per test via
`server_factory`, so the queue starts empty (G34).
"""
import json
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_clean,
    attach_page_guard,
    insert_item,
)

pytestmark = pytest.mark.e2e

_EN = "No reply from Shelf. If you made a change, reload to check whether it was saved."
_IT = (
    "Nessuna risposta da Shelf. Se hai fatto modifiche, ricarica la pagina "
    "per verificare se sono state salvate."
)

_WATCH = """
window.__lostReplyAppends = 0;
window.__lostReplyClasses = [];
new MutationObserver(function (muts) {
    muts.forEach(function (m) {
        if (!m.target || m.target.id !== 'toast-container') return;
        for (var i = 0; i < m.addedNodes.length; i++) {
            if (m.addedNodes[i].textContent === %s) {
                window.__lostReplyAppends++;
                window.__lostReplyClasses.push(m.addedNodes[i].className);
            }
        }
    });
}).observe(document, { childList: true, subtree: true });
"""


def _open(browser, server, credentials, text, locale="en-US"):
    """New context, observer installed before the first navigation, signed in."""
    ctx = browser.new_context(locale=locale)
    page = attach_page_guard(ctx.new_page())
    page.add_init_script(_WATCH % json.dumps(text))
    page.goto(f"{server['url']}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{server['url']}/", timeout=10_000)
    return ctx, page


def _appends(page):
    return page.evaluate("() => window.__lostReplyAppends || 0")


def _classes(page):
    return page.evaluate("() => window.__lostReplyClasses || []")


def _assert_one_error_toast(page):
    """Every toast with the sentence counts, whatever its class; one is an error."""
    classes = _classes(page)
    assert len(classes) == _appends(page) == 1, classes
    assert "bg-shelf-error" in classes[0].split(), classes


def _wait_for_appends(page, want, timeout_ms=5_000):
    """Poll from Python (G21) until the recorder holds `want` appends."""
    waited = 0
    while _appends(page) < want:
        if waited >= timeout_ms:
            raise AssertionError(f"timed out waiting for {want} toast(s); saw {_appends(page)}")
        page.wait_for_timeout(50)
        waited += 50


def _seed_queue(server):
    ids = [
        insert_item(server["data_dir"], title=title, media_type="book",
                    isbn=f"97800005{n:05d}", owned=1)
        for n, title in enumerate(("Alpha", "Bravo", "Charlie"))
    ]
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        user = conn.execute("SELECT MIN(id) FROM users").fetchone()[0]
        for place, item_id in enumerate(ids, start=1):
            conn.execute(
                "INSERT INTO user_up_next (user_id, item_id, position) VALUES (?, ?, ?)",
                (user, item_id, place))
        conn.commit()
    finally:
        conn.close()
    return ids


def _lose_a_move(page, button, charlie):
    """Press a move button whose reply is dropped after the server committed."""
    def drop_reply_after_commit(route):
        route.fetch()
        route.abort("failed")

    page.route(f"**/api/up-next/{charlie}/move", drop_reply_after_commit)
    with page.expect_event("requestfailed", predicate=lambda r: r.method == "POST"):
        button.click()


def test_a_lost_write_raises_one_toast_and_frees_the_button(server_factory, browser):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    _alpha, _bravo, charlie = _seed_queue(server)
    ctx, page = _open(browser, server, credentials, _EN)
    try:
        page.goto(f"{server['url']}/up-next")
        page.wait_for_load_state("networkidle")
        button = page.get_by_test_id(f"up-next-up-{charlie}")
        _lose_a_move(page, button, charlie)
        _wait_for_appends(page, 1)
        page.wait_for_timeout(300)
        _assert_one_error_toast(page)
        expect(button).not_to_have_attribute("aria-busy", "true")
        assert_page_clean(page)
    finally:
        ctx.close()


def test_a_lost_read_is_quiet_and_the_recorder_is_alive(server_factory, browser):
    """A lost search raises nothing; a synthetic lost write on the same page
    does, so the 0 was not a dead recorder."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    insert_item(server["data_dir"], title="Quiet Book", media_type="book",
                isbn="9780000600001", owned=1)
    ctx, page = _open(browser, server, credentials, _EN)
    try:
        page.goto(f"{server['url']}/browse")
        page.wait_for_load_state("networkidle")
        page.route("**/api/search**", lambda route: route.abort("failed"))
        search = page.locator("[data-testid='search-input']:visible")
        with page.expect_event("requestfailed", predicate=lambda r: "/api/search" in r.url):
            search.press_sequentially("quiet")
        page.wait_for_timeout(500)
        assert _appends(page) == 0

        count = page.evaluate("""async () => {
            const xhr = new EventTarget();
            document.body.dispatchEvent(new CustomEvent('htmx:beforeSend',
                {detail: {requestConfig: {verb: 'post'}, xhr}}));
            xhr.dispatchEvent(new Event('error'));
            await Promise.resolve();
            return window.__lostReplyAppends;
        }""")
        assert count == 1
        assert_page_clean(page)
    finally:
        ctx.close()


def test_a_burst_raises_one_toast_per_window(server_factory, browser):
    """The window is the life of the toast that is up: 3 s from the last fire
    that renewed it, whichever event or verb that was. Each fire is a request:
    htmx:beforeSend with its own XHR, then `error` or `timeout` on that XHR.
    `page.clock` moves the toast's timers, so the edges are exact."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    ctx, page = _open(browser, server, credentials, _EN)
    try:
        page.clock.install()
        page.goto(f"{server['url']}/browse")
        page.wait_for_load_state("networkidle")
        # A number is seconds.
        page.clock.pause_at(page.evaluate("Date.now()") / 1000 + 5)

        def fire(after_ms, event, detail):
            """Move the clock, lose a request, and return the appends so far."""
            if after_ms:
                page.clock.run_for(after_ms)
            return page.evaluate("""async ([event, detail]) => {
                const xhr = new EventTarget();
                document.body.dispatchEvent(new CustomEvent('htmx:beforeSend',
                    {detail: detail && Object.assign({xhr}, detail)}));
                xhr.dispatchEvent(new Event(event));
                await Promise.resolve();
                return window.__lostReplyAppends;
            }""", [event, detail])

        def verb(name):
            return {"requestConfig": {"verb": name}}

        assert fire(0, "error", verb("post")) == 1
        assert fire(10, "error", verb("delete")) == 1
        # A timeout inside the window of an error.
        assert fire(90, "timeout", verb("put")) == 1
        # The last moment of that toast, and then of the one this renewed.
        assert fire(2999, "error", verb("post")) == 1
        assert fire(2999, "error", verb("post")) == 1
        # The toast has gone, so the repeat raises a new one.
        assert fire(3000, "timeout", verb("put")) == 2
        # An error inside the window of a timeout.
        assert fire(100, "error", verb("post")) == 2
        # Nothing is up for any of these, and none of them raises a toast.
        assert fire(4000, "timeout", verb("get")) == 2
        assert fire(4000, "error", verb("GET")) == 2
        assert fire(4000, "error", {}) == 2
        assert fire(4000, "timeout", None) == 2

        # A GET that a person pressed for speaks, whichever way it was lost.
        def pressed_get(how):
            return page.evaluate("""async (how) => {
                const xhr = new EventTarget(), elt = document.body;
                document.body.dispatchEvent(new CustomEvent('htmx:beforeSend', {detail: {xhr, requestConfig: {
                    verb: 'get', elt, triggeringEvent: {type: 'change', target: elt}}}}));
                xhr.dispatchEvent(new Event(how));
                await Promise.resolve();
                return window.__lostReplyAppends;
            }""", how)
        assert pressed_get("timeout") == 3
        assert pressed_get("error") == 3
        assert_page_clean(page)
    finally:
        ctx.close()


def _add_a_copy_and_lose_the_reply(page, server, item, edit_id):
    """Press Add copy, hold its POST after the server committed it, optionally
    open Edit on a copy (which replaces the form that sent it), then drop the
    reply."""
    held = []
    path = f"**/api/items/{item}/copies"

    def hold(route):
        if route.request.method == "POST":
            held.append((route, route.fetch()))
        else:
            route.continue_()

    page.route(path, hold)
    with page.expect_request(lambda r: r.method == "POST"):
        page.get_by_test_id("add-copy").click()
    expect(page.get_by_test_id("add-copy")).to_be_disabled()
    if edit_id is not None:
        with page.expect_response(lambda r: r.url.endswith("/edit")):
            page.get_by_test_id(f"edit-copy-{edit_id}").click()
        expect(page.get_by_test_id("save-copy")).to_be_visible()
        expect(page.get_by_test_id("add-copy")).to_have_count(0)
    waited = 0
    while not held:
        assert waited < 4000, "the Add copy POST never reached the route"
        page.wait_for_timeout(50)
        waited += 50
    with page.expect_event("requestfailed", predicate=lambda r: r.method == "POST"):
        held[0][0].abort("failed")


@pytest.mark.parametrize("with_edit", [True, False], ids=["sender_replaced_by_edit", "sender_kept"])
def test_a_lost_add_copy_raises_one_toast_even_when_edit_replaced_its_form(
        server_factory, browser, with_edit):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    book = insert_item(server["data_dir"], title="River", media_type="book", owned=1)
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        copy = conn.execute(
            "INSERT INTO item_copies (item_id, copy_number, is_primary, notes) "
            "VALUES (?, 1, 1, 'First copy')", (book,)).lastrowid
        conn.commit()
    finally:
        conn.close()
    ctx, page = _open(browser, server, credentials, _EN)
    try:
        page.goto(f"{server['url']}/item/{book}")
        page.wait_for_load_state("networkidle")
        _add_a_copy_and_lose_the_reply(page, server, book, copy if with_edit else None)
        _wait_for_appends(page, 1)
        page.wait_for_timeout(300)
        _assert_one_error_toast(page)
        assert_page_clean(page)
    finally:
        ctx.close()


def test_the_notice_is_translated_for_an_italian_user(server_factory, browser):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    _alpha, _bravo, charlie = _seed_queue(server)
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        conn.execute("UPDATE users SET language = 'it'")
        conn.commit()
    finally:
        conn.close()
    ctx, page = _open(browser, server, credentials, _IT)
    try:
        page.goto(f"{server['url']}/up-next")
        page.wait_for_load_state("networkidle")
        _lose_a_move(page, page.get_by_test_id(f"up-next-up-{charlie}"), charlie)
        _wait_for_appends(page, 1)
        page.wait_for_timeout(300)
        _assert_one_error_toast(page)
        assert_page_clean(page)
    finally:
        ctx.close()
