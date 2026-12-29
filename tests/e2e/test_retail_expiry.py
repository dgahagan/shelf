"""#351: only the browser may add a copy to the ordinary stale warning."""

from contextlib import closing
from functools import cache
from html import unescape
import json
import sqlite3
from time import time
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _boot_server, _run_setup_wizard, assert_page_quiet
from tests.e2e.test_retail_review import REVIEW, SEARCH_ISBN, _books, _open, _post, _scan

pytestmark = pytest.mark.e2e

SCAN_PATHS = ("/api/scan", "/api/shelf-fill/scan")
SOURCE = "Autumn catalogue edition"
SYNOPSIS = "The original catalogue synopsis"
FIELDS = {
    "title": ("Title", "  Hartland <i data-literal>Proof</i> & Co  "),
    "subtitle": ("Subtitle", " The headland revisited "),
    "authors": ("Authors", "Nia Penn; S. Holt"),
    "isbn": ("ISBN", "0-306-40615-2"),
    "publisher": ("Publisher", "Herring Quay Press"),
    "publish_year": ("Year", "1987"),
    "language": ("Language", "Cornish"),
    "series_name": ("Series", "Headlands and shoals"),
    "series_position": ("Series number", "173.50"),
    "description": ("Description", "  Dedication on flyleaf\n\nTwo marks & </textarea><b data-literal>notes</b>\n"),
}


@cache
def _clocked_app():
    """One throwaway server, one scan per signed-in page. UPC uses the local stub.

    The ISBN stub schedules the next request two hours later. _at takes a
    snapshot, so the edit is drawn on time. No receipt is replaced or re-signed
    and the check gets the real route's answer, including PyJWT expiry.
    """
    from app.main import app
    from app.routers import items_common
    from app.services import provider_result
    from tests.test_retail_expiry import _at

    second = 0

    async def lookup(isbn, hc_token, client, **kwargs):
        nonlocal second
        assert isbn == SEARCH_ISBN and kwargs["preview"]
        second += 7201
        book = {"title": SOURCE, "authors": "A. Author", "description": SYNOPSIS}
        return book, "openlibrary", {}, provider_result.found("openlibrary", book)

    items_common._lookup_metadata = lookup

    async def serve(scope, receive, send):
        nonlocal second
        path = scope.get("path")
        if path in SCAN_PATHS:
            second = int(time())  # each new page starts on its own login's clock
        if path in (*SCAN_PATHS, REVIEW, "/api/books/retail/confirm", "/api/shelf-fill/book-pick"):
            with _at(second):
                return await app(scope, receive, send)
        return await app(scope, receive, send)

    return serve


async def _app(scope, receive, send):
    await _clocked_app()(scope, receive, send)


@pytest.fixture(scope="module")
def live_server(upc_stub):
    with _boot_server(clear_env=("SHELF_I18N",), upc_stub_url=upc_stub["url"],
                      target="tests.e2e.test_retail_expiry:_app") as server:
        yield server


@pytest.fixture(scope="module")
def setup_admin(live_server, browser):
    return _run_setup_wizard(browser, live_server["url"])


@pytest.fixture(scope="module")
def library(live_server, setup_admin):
    with closing(sqlite3.connect(live_server["data_dir"] / "shelf.db")) as db:
        shelf = db.execute("INSERT INTO locations (name) VALUES ('Expiry shelf')").lastrowid
        db.commit()
        yield db, shelf


def _edit(page, server, shelf, where, code):
    if where == "scan":
        card = _scan(page, server, code)
    else:
        page.goto(f"{server['url']}/shelf-fill")
        expect(page.locator("#shelf-fill-location")).to_be_visible()
        with page.expect_response(lambda r: "/api/shelf-fill/summary?" in r.url and f"location_id={shelf}" in r.url):
            page.select_option("#shelf-fill-location", str(shelf))
        expect(page.locator("#shelf-fill-summary")).to_have_attribute("data-location-id", str(shelf))
        page.select_option("#shelf-fill-media-type", "book")
        if where == "session":
            _start_expiry_session(page, shelf)
        page.fill("#shelf-fill-barcode", code)
        _post(page, page.get_by_test_id("shelf-fill-submit"), "/api/shelf-fill/scan")
        card = page.locator("#shelf-fill-results .scan-result").first
        expect(card).to_have_attribute("data-scan-status", "not_found")
    ticket = json.loads(card.locator("[data-retail-open]").get_attribute("hx-vals"))["ticket"]
    dialog = _open(page, card)
    dialog.locator("[name=isbn]").fill(SEARCH_ISBN)
    _post(page, dialog.get_by_role("button", name="Look up ISBN"))
    edit = dialog.locator('[data-retail-step="edit"] > form[data-retail-editor]:has([name=step][value=check])')
    expect(edit.locator("[name=title]")).to_have_value(SOURCE)
    expect(edit.locator("[name=description]")).to_have_value(SYNOPSIS)
    expect(edit.locator("[name=ticket]")).to_have_value(ticket)
    expect(edit.locator(":scope > label[data-retail-text]")).to_have_count(len(FIELDS))
    expect(dialog.locator("[data-retail-copy], [data-retail-expired]")).to_have_count(0)
    expect(page.locator(".htmx-added")).to_have_count(0)
    return dialog, edit, ticket


def _watch_storage(page):
    # Observe even a setItem followed by immediate removal. Forward every call.
    return page.evaluate_handle("""() => {
        const snapshot = () => JSON.stringify([localStorage, sessionStorage, history.state, window.name]);
        const before = snapshot();
        let writes = 0;
        for (const [proto, key] of [[Storage.prototype, 'setItem'],
                [IDBObjectStore.prototype, 'put'], [IDBObjectStore.prototype, 'add']]) {
            const original = proto[key];
            proto[key] = function(...args) { writes++; return original.apply(this, args); };
        }
        return () => writes === 0 && snapshot() === before;
    }""")


def _submit(page, edit, ticket, code, *, eligible):
    from tests.test_retail_expiry import EXPIRED_HEADER, _warning_body

    for field, (_, value) in FIELDS.items():
        edit.locator(f"label[data-retail-text] > [name={field}]").fill(value)
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(REVIEW)) as answer:
        edit.get_by_role("button", name="Review changes").click()
    reply = answer.value
    assert reply.status == 200 and "no-store" in reply.headers["cache-control"]
    assert reply.header_values(EXPIRED_HEADER) == (["1"] if eligible else [])
    sent = parse_qs(reply.request.post_data)
    assert sent["ticket"] == [ticket] and sent["step"] == ["check"]
    assert "x-shelf-fill-session" not in reply.request.headers and "x-shelf-fill-key" not in reply.request.headers
    body = reply.text()
    _warning_body(body)
    text = unescape("\n".join([body, *reply.headers.values()]))
    for value in (ticket, SOURCE, SYNOPSIS, "A. Author", SEARCH_ISBN, code, "Expiry shelf"):
        assert value not in text
    for field, (_, value) in FIELDS.items():
        assert sent[field][0].replace("\r\n", "\n") == value
        for line in value.splitlines():
            if line.strip():
                assert line.strip() not in text


def _copy_only(dialog, ticket):
    stale = dialog.locator('[data-retail-panel] > div[data-retail-step="stale"]')
    warning = stale.locator(":scope > p[data-retail-focus]")
    expect(warning).to_contain_text("Scan the book again.")
    expect(dialog.locator("[data-retail-panel][aria-busy]")).to_have_count(0)
    expect(dialog.locator("form, [name], [form], [hx-post], [type=submit], [data-retail-confirm], [data-literal]")) \
        .to_have_count(0)
    # data-retail-copy is the removal hook. Only the client may mark that block expired.
    copy = stale.locator(":scope > [data-retail-copy]")
    expect(copy).to_have_attribute("hx-history", "false")
    assert copy.evaluate("el => el.hasAttribute('data-retail-expired') && !el.closest('form')")
    expect(dialog.locator("[data-retail-expired]")).to_have_count(1)
    expect(stale.locator("input, textarea")).to_have_count(len(FIELDS))
    expect(copy.locator(":scope > label > textarea[readonly][autocomplete=off]")).to_have_count(len(FIELDS))
    assert SYNOPSIS not in copy.text_content()
    assert copy.locator("details pre").text_content() == "\n\n".join(
        f"{label}:\n{value}" for label, value in FIELDS.values())
    for label, value in FIELDS.values():
        control = copy.get_by_role("textbox", name=label, exact=True)
        expect(control).to_be_visible()
        expect(control).to_be_enabled()
        assert control.input_value() == value  # spaces, blank lines and the final newline matter
        assert control.evaluate("""(el, caption) => el.readOnly && !el.form && !el.closest('form') &&
            Array.from(el.labels).some(label => label.getClientRects().length > 0 &&
                label.firstChild.textContent.trim() === caption)""", label)
    assert dialog.evaluate("""(el, ticket) => {
        const card = el.closest('.scan-result');
        const opener = card.querySelector('[data-retail-open]');
        return opener && !opener.hasAttribute('hx-vals') && !card.outerHTML.includes(ticket);
    }""", ticket)
    expect(warning).to_be_focused()


def _gone(page):
    # Hidden controls would still disclose the draft on the next opening.
    expect(page.locator("[data-retail-dialog] [readonly], [data-retail-copy], [data-retail-expired]")).to_have_count(0)
    assert page.evaluate("""() => {
        const text = [document.documentElement.outerHTML, JSON.stringify([localStorage, sessionStorage]),
            ...Array.from(document.querySelectorAll('input,textarea'), el => el.value)].join(' ');
        return !text.includes('Hartland') && !text.includes('Dedication on flyleaf');
    }""")


@pytest.mark.parametrize("where,leave,code", [
    ("scan", "cancel", "2928377166533"), ("fill", "close", "2928377166540"),
    ("scan", "refresh", "2928377166557"), ("fill", "account", "2928377166564"),
    ("scan", "signed out", "2928377166588"), ("fill", "escape", "2928377166595"),
    ("scan", "blur", "2928377166618"),
])
def test_expired_edit_lives_only_in_the_open_review(live_server, authed_page, library, where, leave, code):
    page = authed_page
    db, shelf = library
    dialog, edit, ticket = _edit(page, live_server, shelf, where, code)
    storage = _watch_storage(page)
    posts = []
    page.on("request", lambda r: posts.append((r.method, urlsplit(r.url).path))
            if r.method not in {"GET", "HEAD", "OPTIONS"} else None)
    _submit(page, edit, ticket, code, eligible=True)
    _copy_only(dialog, ticket)
    page.keyboard.press("Enter")
    expect(dialog.locator("[data-retail-focus]")).to_be_focused()
    assert storage.evaluate("untouched => untouched()")

    if leave == "refresh":
        with page.expect_response(lambda r: "/api/recent-scans?" in r.url):
            page.reload()
        expect(page.locator("#isbn-input")).to_be_visible()
    elif leave == "account":
        page.evaluate("() => announceDrawnForAnother()")  # app.js's owner-mismatch notification
    elif leave == "signed out":
        page.evaluate("() => announceSignedOut()")
    elif leave == "blur":
        page.evaluate("() => window.dispatchEvent(new Event('blur'))")
    else:
        if leave == "cancel":
            dialog.locator("[data-retail-cancel]").click()
        elif leave == "escape":
            page.keyboard.press("Escape")
        else:
            dialog.evaluate("el => el.close()")
        expect(dialog).to_be_hidden()
    _gone(page)
    if leave != "refresh":
        assert storage.evaluate("untouched => untouched()")
    assert_page_quiet(page)
    assert posts == [("POST", REVIEW)]
    assert _books(db, code, SEARCH_ISBN, "9780306406157") == []


def _only_warning(page, dialog, storage, db, code):
    warning = dialog.locator("[data-retail-step=stale] [data-retail-focus]")
    expect(warning).to_contain_text("Scan the book again.")
    expect(warning).to_be_focused()
    expect(dialog.locator("form, input, textarea, [data-retail-confirm]")).to_have_count(0)
    _gone(page)
    assert storage.evaluate("untouched => untouched()")
    assert _books(db, code, SEARCH_ISBN, "9780306406157") == []
    assert_page_quiet(page)


def test_an_invalid_receipt_gets_only_the_warning(live_server, authed_page, library):
    page = authed_page
    db, shelf = library
    code = "2928377166601"
    dialog, edit, ticket = _edit(page, live_server, shelf, "scan", code)
    storage = _watch_storage(page)
    bad = ticket.rsplit(".", 1)[0] + ".invalid"
    edit.locator("[name=ticket]").evaluate("(el, value) => el.value = value", bad)
    _submit(page, edit, bad, code, eligible=False)
    _only_warning(page, dialog, storage, db, code)


def test_an_owner_change_invalidates_a_pending_copy(live_server, authed_page, library):
    page = authed_page
    db, shelf = library
    code = "2928377166625"
    dialog, edit, ticket = _edit(page, live_server, shelf, "scan", code)
    storage = _watch_storage(page)
    # The server answered the original editor legitimately. Invalidate the
    # pending copy at the sender before htmx consumes that real answer.
    edit.evaluate("""form => form.addEventListener('htmx:beforeOnLoad',
        () => announceDrawnForAnother(), {capture: true, once: true})""")
    _submit(page, edit, ticket, code, eligible=True)
    _only_warning(page, dialog, storage, db, code)


def test_a_reader_switch_during_the_final_preview_cannot_recover_the_previous_edit(
        live_server, authed_page, library):
    page = authed_page
    db, shelf = library
    code = "2928377166632"
    dialog, edit, ticket = _edit(page, live_server, shelf, "scan", code)
    storage = _watch_storage(page)
    # The page metadata is unchanged. Simulate another tab changing the
    # readable reader cookie after the server has checked the first reader.
    edit.evaluate("""form => form.addEventListener('htmx:beforeOnLoad', () => {
        document.cookie = 'shelf_reading_as=1007; Path=/; SameSite=Strict';
        form.closest('dialog').dataset.readerChanged = String(document.cookie.includes('shelf_reading_as=1007'));
    }, {capture: true, once: true})""")
    try:
        _submit(page, edit, ticket, code, eligible=True)
        expect(dialog).to_have_attribute("data-reader-changed", "true")
        _only_warning(page, dialog, storage, db, code)
    finally:
        page.context.clear_cookies(name="shelf_reading_as")


def test_blur_during_check_keeps_the_original_edit_instead_of_losing_the_words(
        live_server, authed_page, library):
    from tests.e2e.conftest import _wait_held

    page = authed_page
    db, shelf = library
    code = "2928377166649"
    dialog, edit, ticket = _edit(page, live_server, shelf, "scan", code)
    storage = _watch_storage(page)
    for field, (_, value) in FIELDS.items():
        edit.locator(f"[name={field}]").fill(value)
    held = []
    page.route("**" + REVIEW, lambda route: held.append(route), times=1)
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith(REVIEW)):
        edit.get_by_role("button", name="Review changes").click()
    _wait_held(page, held)
    expect(dialog.locator("[data-retail-panel]")).to_have_attribute("aria-busy", "true")
    page.evaluate("() => window.dispatchEvent(new Event('blur'))")
    held[0].continue_()
    expect(dialog.locator("[data-retail-panel][aria-busy]")).to_have_count(0)
    expect(edit.get_by_role("button", name="Review changes")).to_be_enabled()
    expect(edit.locator("[name=ticket]")).to_have_value(ticket)
    for field, (_, value) in FIELDS.items():
        assert edit.locator(f"[name={field}]").input_value() == value
    expect(dialog.locator("[data-retail-expired], [data-retail-confirm]")).to_have_count(0)
    dialog.locator("[data-retail-cancel]").click()
    _gone(page)
    assert storage.evaluate("untouched => untouched()")
    assert _books(db, code, SEARCH_ISBN, "9780306406157") == []
    assert_page_quiet(page)


def _start_expiry_session(page, shelf):
    """Create a real session and follow its HX-Redirect before scanning."""
    path = "/api/shelf-fill/sessions"
    page.fill("#fill-start-name", "Expiry review")
    page.select_option("#fill-start-location", str(shelf))
    with page.expect_navigation():
        with page.expect_response(lambda r: r.request.method == "POST" and urlsplit(r.url).path == path) as created:
            page.get_by_role("button", name="Start session").click()
    reply = created.value
    assert reply.status == 200
    redirect = reply.header_value("hx-redirect")
    assert redirect
    [session] = parse_qs(urlsplit(redirect).query)["session"]
    assert int(session) > 0
    expect(page.locator('[x-data="shelfFillPage"]')).to_have_attribute("data-fill-session", session)
    expect(page.locator("#shelf-fill-location")).to_have_value(str(shelf))
    expect(page.locator("#shelf-fill-media-type")).to_have_value("book")


def _change_after_swap(edit, change):
    # settle:0 is synchronous. Listen on the surviving panel, not the removed
    # form, and witness both events for the very same check before returning.
    edit.evaluate("""(form, change) => {
        const panel = form.closest('[data-retail-panel]');
        panel.addEventListener('htmx:afterSwap', event => {
            const {xhr, requestConfig} = event.detail;
            if (event.target !== panel || requestConfig.elt !== form || form.isConnected ||
                !panel.querySelector(':scope > [data-retail-step="stale"]') ||
                panel.querySelector('[data-retail-copy]')) return;
            if (change === 'reader') {
                document.cookie = 'shelf_reading_as=1007; Path=/; SameSite=Strict';
                if (!document.cookie.split('; ').includes('shelf_reading_as=1007')) return;
            } else {
                const root = panel.closest('[x-data="shelfFillPage"]');
                const original = form.dataset.retailEditor;
                if (!original || root.dataset.fillSession !== original) return;
                root.dataset.fillSession = String(Number(original) + 1);
                if (root.dataset.fillSession === original) return;
            }
            panel.addEventListener('htmx:afterSettle', settled => {
                if (settled.target === panel && settled.detail.xhr === xhr) panel.dataset.settledChange = change;
            }, {once: true});
        }, {once: true});
    }""", change)


def test_reader_switch_after_the_expired_swap_discards_the_prepared_copy(live_server, authed_page, library):
    page = authed_page
    db, shelf = library
    code = "2928377166656"
    dialog, edit, ticket = _edit(page, live_server, shelf, "scan", code)
    storage = _watch_storage(page)
    _change_after_swap(edit, "reader")
    try:
        _submit(page, edit, ticket, code, eligible=True)
        expect(dialog.locator("[data-retail-panel]")).to_have_attribute("data-settled-change", "reader")
        _only_warning(page, dialog, storage, db, code)
    finally:
        page.context.clear_cookies(name="shelf_reading_as")


@pytest.mark.parametrize("changed,code", [(False, "2928377166663"), (True, "2928377166670")])
def test_expired_copy_belongs_to_the_open_fill_session(live_server, authed_page, library, changed, code):
    page = authed_page
    db, shelf = library
    dialog, edit, ticket = _edit(page, live_server, shelf, "session", code)
    session = page.locator('[x-data="shelfFillPage"]').get_attribute("data-fill-session")
    assert session and int(session) > 0
    expect(edit).to_have_attribute("data-retail-editor", session)
    storage = _watch_storage(page)
    if changed:
        _change_after_swap(edit, "session")
    _submit(page, edit, ticket, code, eligible=True)
    if changed:
        expect(dialog.locator("[data-retail-panel]")).to_have_attribute("data-settled-change", "session")
        _only_warning(page, dialog, storage, db, code)
    else:
        _copy_only(dialog, ticket)
        dialog.locator("[data-retail-cancel]").click()
        _gone(page)
        assert storage.evaluate("untouched => untouched()")
        assert _books(db, code, SEARCH_ISBN, "9780306406157") == []
        assert_page_quiet(page)
    assert db.execute("SELECT 1 FROM fill_entries WHERE session_id = ?", (int(session),)).fetchone() is None


@pytest.mark.parametrize("using,code", [("keyboard", "2928377166687"), ("click", "2928377166694")])
def test_select_all_expired_fields_then_retire_only_the_opener(live_server, authed_page, library, using, code):
    page = authed_page
    db, shelf = library
    dialog, edit, ticket = _edit(page, live_server, shelf, "scan", code)
    card = page.locator("#scan-results .scan-result").first
    opener = card.locator("[data-retail-open]")
    manual = card.locator("form[hx-post$='/api/items/manual']")
    storage = _watch_storage(page)
    posts = []
    page.on("request", lambda r: posts.append(urlsplit(r.url).path) if r.method == "POST" else None)
    _submit(page, edit, ticket, code, eligible=True)
    _copy_only(dialog, ticket)

    details = dialog.locator("[data-retail-copy] details")
    summary, block = details.locator("summary"), details.locator("pre")
    expect(block).to_be_hidden()
    if using == "keyboard":
        # _copy_only left focus on the warning. The disclosure comes before
        # the individual fields, and the expanded block is next in tab order.
        page.keyboard.press("Tab")
        expect(summary).to_be_focused()
        page.keyboard.press("Enter")
        expect(block).to_be_visible()
        if summary.evaluate("el => el === document.activeElement"):
            page.keyboard.press("Tab")
    else:
        summary.click()
        expect(block).to_be_visible()
        block.click()
    expect(block).to_be_focused()
    expected = "\n\n".join(f"{label}:\n{value}" for label, value in FIELDS.values())
    assert expected.endswith("\n")
    # Read the browser's Selection, not textContent or the clipboard. A mouse
    # click can collapse a selection made earlier by the focus handler.
    assert block.evaluate("""el => {
        const selection = window.getSelection();
        if (!selection || selection.isCollapsed || selection.rangeCount !== 1 ||
            !selection.containsNode(el, true)) return null;
        return selection.toString();
    }""") == expected

    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(opener).to_be_focused()
    expect(opener).to_have_attribute("aria-disabled", "true")
    page.keyboard.press("Enter")
    expect(dialog).to_be_hidden()
    expect(opener).to_be_focused()
    _gone(page)
    expect(manual.locator("[name=title]")).to_be_editable()
    expect(manual.locator("[name=cover]")).to_be_enabled()
    expect(manual.locator("button[type=submit]")).to_be_enabled()
    # An enabled button alone misses a card-wide veto. Probe the cancellable
    # guard without issuing a manual filing request.
    assert manual.evaluate("""form => form.dispatchEvent(new CustomEvent('htmx:confirm', {
        bubbles: true, cancelable: true,
        detail: {elt: form, target: form.closest('.scan-result'), verb: 'post', path: form.getAttribute('hx-post')}
    }))""")
    assert storage.evaluate("untouched => untouched()")
    assert_page_quiet(page)
    assert posts == [REVIEW]
    assert _books(db, code, SEARCH_ISBN, "9780306406157") == []


def _shown_expired_copy(page, server, library, code):
    db, shelf = library
    assert _books(db, code, SEARCH_ISBN, "9780306406157") == []
    dialog, edit, ticket = _edit(page, server, shelf, "scan", code)
    storage = _watch_storage(page)
    writes = []
    page.on("request", lambda r: writes.append((r.method, urlsplit(r.url).path))
            if r.method not in {"GET", "HEAD", "OPTIONS"} else None)
    _submit(page, edit, ticket, code, eligible=True)
    _copy_only(dialog, ticket)
    return dialog, ticket, storage, writes


def test_only_an_access_refusal_on_the_body_discards_a_shown_copy(live_server, authed_page, library):
    page, code = authed_page, "2928377169503"
    dialog, ticket, storage, writes = _shown_expired_copy(page, live_server, library, code)
    # The fetch wrapper dispatches on body without bubbling, unlike htmx.
    refuse = "detail => document.body.dispatchEvent(new CustomEvent('shelfRefused', {detail}))"
    for detail in ({"kind": "rate", "retry_after": 10}, {"kind": "body", "limit_bytes": 1048576}):
        page.evaluate(refuse, {"target": "body", **detail})
        _copy_only(dialog, ticket)
    page.evaluate(refuse, {"target": "body", "kind": "access"})
    _only_warning(page, dialog, storage, library[0], code)
    assert writes == [("POST", REVIEW)]


def test_focus_rechecks_the_first_reader_cookie_after_settlement(live_server, authed_page, library):
    from tests.e2e.test_readers import _create_reader, _switch_to

    page, base, code = authed_page, live_server["url"], "2928377169510"
    reader = _create_reader(page, base, {"reader_names": []}, "Expiry focus reader")
    _switch_to(page, base, reader)
    dialog, ticket, storage, writes = _shown_expired_copy(page, live_server, library, code)
    focus = "() => window.dispatchEvent(new Event('focus'))"
    page.evaluate(focus)
    _copy_only(dialog, ticket)
    # The root cookie still agrees. A last-match lookup would keep the draft.
    try:
        cookies = page.evaluate("""() => {
            document.cookie = 'shelf_reading_as=1007; Path=/scan; SameSite=Strict';
            return document.cookie.split('; ').filter(s => s.startsWith('shelf_reading_as='));
        }""")
        assert cookies == ["shelf_reading_as=1007", f"shelf_reading_as={reader}"]
        page.evaluate(focus)
        _only_warning(page, dialog, storage, library[0], code)
    finally:
        page.context.clear_cookies(name="shelf_reading_as", path="/scan")
    page.evaluate(focus)  # Restoring the original reader cannot resurrect the copy.
    _only_warning(page, dialog, storage, library[0], code)
    assert writes == [("POST", REVIEW)]


def test_background_reader_navigation_retires_the_copy_without_blur(live_server, authed_page, library):
    from tests.e2e.conftest import assert_page_clean, attach_page_guard
    from tests.e2e.test_readers import _create_reader

    page, base, code = authed_page, live_server["url"], "2928377169527"
    # Create the other tab before the copy exists. Submit its real forms without
    # bringing it forwards. Only the application sends the pageshow signal.
    other = attach_page_guard(page.context.new_page())
    try:
        reader = _create_reader(other, base, {"reader_names": []}, "Expiry background reader")
        other.add_init_script("""window.addEventListener('pageshow', () => {
            document.documentElement.dataset.expiryShown = 'yes';
        }, {once: true});""")
        page.bring_to_front()
        dialog, ticket, storage, writes = _shown_expired_copy(page, live_server, library, code)
        witness = page.evaluate_handle("""reader => {
            const channel = new BroadcastChannel('shelf-page-ready');
            const seen = {channel, messages: [], interruptions: []};
            for (const name of ['blur', 'focus', 'pagehide', 'pageshow', 'storage']) {
                window.addEventListener(name, () => seen.interruptions.push(name));
            }
            document.addEventListener('visibilitychange', () => seen.interruptions.push('visibility'));
            channel.onmessage = event => {
                const first = document.cookie.split('; ').find(s => s.startsWith('shelf_reading_as='));
                seen.messages.push([event.origin === location.origin && event.data === null,
                    !first ? 'self' : first === reader ? 'reader' : 'unexpected']);
            };
            return seen;
        }""", f"shelf_reading_as={reader}")

        def shown_as(person):
            expect(other.locator("html")).to_have_attribute("data-expiry-shown", "yes")
            # The message may already have arrived while we checked the other tab.
            assert witness.evaluate("""seen => {
                if (seen.messages.length > 0) return true;
                return new Promise(resolve => {
                    function arrived() {
                        clearTimeout(timer);
                        resolve(seen.messages.length > 0);
                    }
                    const timer = setTimeout(() => {
                        seen.channel.removeEventListener('message', arrived);
                        resolve(false);
                    }, 5000);
                    seen.channel.addEventListener('message', arrived, {once: true});
                });
            }""")
            assert witness.evaluate("seen => seen.messages.splice(0)") == [[True, person]]
            assert witness.evaluate("seen => seen.interruptions") == []

        other.goto(f"{base}/")
        shown_as("self")
        _copy_only(dialog, ticket)  # A wake-up alone is not a change of reader.
        option = other.locator(f'[data-testid="reading-as-option"][data-reader-id="{reader}"]')
        for button, person in ((option, "reader"), (other.get_by_test_id("reading-as-back"), "self")):
            with other.expect_navigation(url=f"{base}/") as home:
                button.evaluate("button => button.form.requestSubmit(button)")
            assert home.value.status == 200
            post = home.value.request.redirected_from
            assert post.method == "POST" and urlsplit(post.url).path == "/reading-as" and post.response().status == 303
            expect(other.locator('meta[name="shelf-reading-as"]')).to_have_attribute(
                "content", str(reader) if person == "reader" else "")
            shown_as(person)
            _only_warning(page, dialog, storage, library[0], code)
        witness.evaluate("seen => seen.channel.close()")
        assert witness.evaluate("seen => seen.interruptions") == []
        assert writes == [("POST", REVIEW)]
        assert_page_clean(other)
        assert_page_quiet(other)
    finally:
        other.close()
