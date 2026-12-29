"""#299: keep the retailer scan and manual draft while reviewing a book edition."""
import sqlite3
from contextlib import closing
from functools import cache

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _COVER_BACK, _boot_server, _run_setup_wizard, _wait_held, assert_page_quiet,
)

pytestmark = pytest.mark.e2e

REVIEW = "/api/books/retail/review"
CONFIRM = "/api/books/retail/confirm"
EXPIRED = "2928377166571"
SEARCH_ISBN = "9780992688011"
SHELF_ISBN = "9780306406157"
UNCERTAIN_ISBN = "9780441172719"


@cache
def _book_app():
    """Only in the throwaway server. UPC misses use the suite's shared stub."""
    from app.main import app
    from app.services import openlibrary, provider_result, retail_review

    async def search(query, client, **kwargs):
        books = [{"title": "Tide Tables"}, {"title": "Tide Almanac, first edition", "isbn": SEARCH_ISBN}]
        return provider_result.found("openlibrary", [b for b in books if query in b["title"]])

    async def lookup(isbn, client):
        titles = {SEARCH_ISBN: "Tide Almanac, first edition", SHELF_ISBN: "The Birch Ledger",
                  UNCERTAIN_ISBN: "High Water"}
        return provider_result.found("openlibrary", {"title": titles[isbn], "authors": "Ada Finch"})

    # Give one card a real, already expired receipt without advancing the login clock.
    sign = retail_review.sign

    def issue(request, scan, **kwargs):
        if scan.raw == EXPIRED:
            kwargs["expires"] = 1
        return sign(request, scan, **kwargs)

    openlibrary.search_books, openlibrary.lookup = search, lookup
    retail_review.sign = issue
    return app


async def _app(scope, receive, send):
    await _book_app()(scope, receive, send)


@pytest.fixture(scope="module")
def live_server(upc_stub):
    with _boot_server(clear_env=("SHELF_I18N",), upc_stub_url=upc_stub["url"],
                      target="tests.e2e.test_retail_review:_app") as server:
        yield server


@pytest.fixture(scope="module")
def setup_admin(live_server, browser):
    return _run_setup_wizard(browser, live_server["url"])


@pytest.fixture
def library(live_server):
    with closing(sqlite3.connect(live_server["data_dir"] / "shelf.db")) as db:
        yield db


def _books(db, code, isbn, other=None):
    return db.execute(
        "SELECT title, media_type, upc, isbn FROM items WHERE upc = ? OR isbn IN (?, ?)",
        (code.zfill(13), isbn, other),
    ).fetchall()


def _post(page, button, path=REVIEW):
    expect(button).to_be_visible()
    expect(page.locator(".htmx-added")).to_have_count(0)  # swapped forms are bound (G189)
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(path)) as reply:
        button.click()
    assert reply.value.ok


def _scan(page, server, code):
    with page.expect_response(lambda r: "/api/recent-scans?" in r.url):
        page.goto(f"{server['url']}/scan")
    page.select_option("#media-type", "book")
    page.fill("#isbn-input", code)
    _post(page, page.get_by_test_id("scan-submit"), "/api/scan")
    card = page.locator("#scan-results .scan-result").first
    expect(card).to_have_attribute("data-scan-status", "not_found")
    expect(card.locator("[data-scan-title]")).to_have_text(code)
    return card


def _open(page, card):
    _post(page, card.locator("[data-retail-open]"))
    dialog = card.locator("[data-retail-dialog]")
    expect(dialog.locator("[data-retail-step=search]")).to_be_visible()
    expect(page.locator(".htmx-added")).to_have_count(0)
    expect(dialog.locator("[name=query]")).to_be_focused()
    return dialog


def _review(page, dialog):
    _post(page, dialog.get_by_role("button", name="Review changes"))
    expect(dialog.locator("[data-retail-step=confirm]")).to_be_visible()
    return dialog.locator("[data-retail-confirm] button[type=submit]")


def test_title_pick_files_only_the_corrected_edition_and_rescans_locally(
    live_server, authed_page, library, upc_stub,
):
    page = authed_page
    code, corrected = "2928377166533", "9780804429573"
    before = upc_stub["requests"].count(("/lookup", code))
    card = _scan(page, live_server, code)
    assert upc_stub["requests"].count(("/lookup", code)) == before + 1
    dialog = _open(page, card)
    expect(dialog).to_contain_text(code)
    dialog.locator("[name=query]").fill("Tide")
    _post(page, dialog.get_by_role("button", name="Search by title"))
    _post(page, dialog.get_by_role("button", name="Tide Almanac"))
    edit = dialog.locator("[data-retail-step=edit]")
    expect(edit.locator("[name=title]")).to_have_value("Tide Almanac, first edition")
    expect(edit.locator("[name=isbn]")).to_have_value(SEARCH_ISBN)
    title = "Tide Almanac, coastal edition"
    edit.locator("[name=title]").fill(title)
    edit.locator("[name=isbn]").fill(corrected)
    save = _review(page, dialog)
    expect(dialog).to_contain_text(title)
    expect(dialog).to_contain_text(corrected)
    assert _books(library, code, corrected, SEARCH_ISBN) == []

    _post(page, save, CONFIRM)
    expect(card).to_have_attribute("data-scan-status", "added")
    link = card.locator("[data-scan-title] a")
    expect(link).to_have_text(title)
    saved = link.get_attribute("href")
    page.fill("#isbn-input", code)
    _post(page, page.get_by_test_id("scan-submit"), "/api/scan")
    expect(card).to_have_attribute("data-scan-status", "duplicate")
    expect(link).to_have_attribute("href", saved)
    assert upc_stub["requests"].count(("/lookup", code)) == before + 1
    assert _books(library, code, corrected, SEARCH_ISBN) == [(title, "book", code, corrected)]
    assert_page_quiet(page)


@pytest.mark.parametrize("dismiss,code", [("Cancel", "2928377166540"), ("Escape", "2928377166557")])
def test_dismiss_keeps_the_same_manual_card_and_upload(live_server, authed_page, library, dismiss, code):
    page = authed_page
    card = _scan(page, live_server, code)
    manual = card.locator("form[hx-post$='/api/items/manual']")
    title, cover = manual.locator("[name=title]"), manual.locator("[name=cover]")
    title.fill("My handwritten title")
    cover.set_input_files({"name": "my-cover.gif", "mimeType": "image/gif", "buffer": _COVER_BACK})
    original = cover.evaluate_handle("el => ({card: el.closest('.scan-result'), file: el.files[0]})")

    dialog = _open(page, card)
    dialog.locator("[name=isbn]").fill(SEARCH_ISBN)
    _post(page, dialog.get_by_role("button", name="Look up ISBN"))
    _review(page, dialog)
    if dismiss == "Escape":
        page.keyboard.press("Escape")
    else:
        dialog.locator("[data-retail-cancel]").click()
    expect(dialog).to_be_hidden()
    expect(card.locator("[data-retail-open]")).to_be_focused()
    expect(title).to_be_visible()
    expect(title).to_have_value("My handwritten title")
    assert cover.evaluate("""(el, old) => el.closest('.scan-result') === old.card &&
        el.files[0] === old.file && el.files[0].name === 'my-cover.gif'""", original)
    assert _books(library, code, SEARCH_ISBN) == []
    assert_page_quiet(page)


def test_shelf_fill_isbn_pick_places_the_copy_without_a_session(live_server, authed_page, library):
    page = authed_page
    shelf = library.execute("INSERT INTO locations (name) VALUES ('Birch shelf')").lastrowid
    library.commit()
    code = "036000291452"
    page.goto(f"{live_server['url']}/shelf-fill")
    expect(page.locator("#shelf-fill-location")).to_be_visible()
    with page.expect_response(lambda r: "/api/shelf-fill/summary?" in r.url and f"location_id={shelf}" in r.url):
        page.select_option("#shelf-fill-location", str(shelf))
    summary = page.locator("#shelf-fill-summary")
    expect(summary).to_have_attribute("data-location-id", str(shelf))
    page.select_option("#shelf-fill-media-type", "book")
    page.fill("#shelf-fill-barcode", code)
    _post(page, page.get_by_test_id("shelf-fill-submit"), "/api/shelf-fill/scan")
    card = page.locator("#shelf-fill-results .scan-result").first
    dialog = _open(page, card)
    expect(dialog).to_contain_text(code)
    dialog.locator("[name=isbn]").fill("0-306-40615-2")
    _post(page, dialog.get_by_role("button", name="Look up ISBN"))
    save = _review(page, dialog)
    expect(dialog).to_contain_text("Birch shelf")
    assert _books(library, code, SHELF_ISBN) == []
    _post(page, save, "/api/shelf-fill/book-pick")
    expect(card).to_have_attribute("data-scan-status", "moved")
    expect(card.get_by_test_id("shelf-fill-position")).to_have_text("#1")
    expect(summary).to_contain_text("1 item on this shelf")
    assert _books(library, code, SHELF_ISBN) == [("The Birch Ledger", "book", "0" + code, SHELF_ISBN)]
    assert_page_quiet(page)


def test_late_title_reply_cannot_replace_a_reopened_search(live_server, authed_page):
    page = authed_page
    card = _scan(page, live_server, "2928377166564")
    dialog = _open(page, card)
    dialog.locator("[name=query]").fill("Tide")
    # Release the real provider-backed preview after reopening. loadend covers both
    # a browser abort on Cancel and a delivered response that must not be swapped.
    dialog.evaluate("""el => el.addEventListener('htmx:beforeSend', e => {
        e.detail.xhr.addEventListener('loadend', () => { el.dataset.lookupEnded = 'yes'; });
    }, {once: true})""")
    held = []
    page.route("**" + REVIEW, lambda route: held.append(route), times=1)
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith(REVIEW)):
        dialog.get_by_role("button", name="Search by title").click()
    _wait_held(page, held)
    reply = held[0].fetch()
    assert reply.ok and "Tide Almanac" in reply.text()
    dialog.locator("[data-retail-cancel]").click()
    expect(dialog).to_be_hidden()
    fresh = _open(page, card)
    fresh.locator("[name=query]").fill("New search")
    held[0].fulfill(response=reply)
    expect(dialog).to_have_attribute("data-lookup-ended", "yes")
    expect(fresh.locator("[name=query]")).to_have_value("New search")
    expect(fresh.get_by_role("button", name="Tide Almanac")).to_have_count(0)


def test_expired_review_offers_no_save(live_server, authed_page, library):
    page = authed_page
    card = _scan(page, live_server, EXPIRED)
    _post(page, card.locator("[data-retail-open]"))
    expect(card.locator("[data-retail-step=stale]")).to_contain_text("Scan the book again")
    expect(card.locator("[data-retail-confirm]")).to_have_count(0)
    assert _books(library, EXPIRED, SEARCH_ISBN) == []
    assert_page_quiet(page)


def test_signed_out_preview_leaves_the_edit_in_place(live_server, authed_page, library):
    page = authed_page
    code = "2928377166588"
    card = _scan(page, live_server, code)
    dialog = _open(page, card)
    dialog.locator("[name=isbn]").fill(SEARCH_ISBN)
    _post(page, dialog.get_by_role("button", name="Look up ISBN"))
    dialog.locator("[name=title]").fill("My draft")
    page.route("**" + REVIEW, lambda route: route.fulfill(
        status=401, headers={"HX-Redirect": "/login"}, body=""), times=1)
    with page.expect_response(lambda r: r.url.endswith(REVIEW) and r.status == 401):
        dialog.get_by_role("button", name="Review changes").click()
    expect(dialog.locator("[data-retail-panel][aria-busy]")).to_have_count(0)
    expect(dialog.locator("[name=title]")).to_have_value("My draft")
    assert page.url.endswith("/scan") and _books(library, code, SEARCH_ISBN) == []


def test_missing_confirmation_card_cannot_resubmit_after_native_close(live_server, authed_page, library):
    page = authed_page
    code = "2928377166595"
    card = _scan(page, live_server, code)
    dialog = _open(page, card)
    dialog.locator("[name=isbn]").fill(UNCERTAIN_ISBN)
    _post(page, dialog.get_by_role("button", name="Look up ISBN"))
    save = _review(page, dialog)
    # Simulate a native close while the server is filing. A proxy drops the
    # card after commit; it cannot be safe to repeat the confirmation.
    held, writes = [], []
    page.on("request", lambda r: writes.append(r.url) if r.method == "POST" else None)
    page.route("**" + CONFIRM, lambda route: held.append(route), times=1)
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith(CONFIRM)):
        save.click()
    _wait_held(page, held)
    dialog.evaluate("el => el.close()")
    expect(dialog).to_be_hidden()
    manual = card.locator("form[hx-post$='/api/items/manual']")
    manual.locator("[name=title]").fill("Second filing")
    card.get_by_test_id("save-unresolved").click()
    manual.locator("button[type=submit]").click()
    assert writes == [live_server["url"] + CONFIRM]
    reply = held[0].fetch()
    assert reply.ok and 'data-scan-status="added"' in reply.text()
    field = page.locator("#isbn-input")
    next_code = "2928377166618"
    field.fill(next_code[:5])
    held[0].fulfill(status=200, content_type="text/html", body="")
    expect(card.locator("[data-retail-uncertain]")).to_be_visible()
    expect(field).to_be_focused()
    page.keyboard.type(next_code[5:])
    expect(field).to_have_value(next_code)
    expect(card.locator("[data-retail-open]")).to_have_attribute("aria-disabled", "true")
    expect(card.locator("[data-retail-confirm]")).to_have_count(0)
    expect(card.get_by_test_id("save-unresolved")).to_be_disabled()
    expect(manual.locator("button[type=submit]")).to_be_disabled()
    with page.expect_response(lambda r: r.url.endswith("/api/recent-scans?mode=lookup")):
        page.get_by_role("button", name="Lookup", exact=True).click()
    expect(page.locator("#scan-results")).to_have_text("No recent activity for this mode.")
    expect(page.locator("[data-retail-uncertain]")).to_be_visible()
    expect(page.locator("[data-retail-uncertain]")).to_contain_text(code)
    assert writes == [live_server["url"] + CONFIRM]
    assert _books(library, code, UNCERTAIN_ISBN, SEARCH_ISBN) == [("High Water", "book", code, UNCERTAIN_ISBN)]
    assert len(_books(library, code, SEARCH_ISBN)) == 1
    assert_page_quiet(page)


def test_lookup_history_waits_for_review_dismissal(live_server, authed_page):
    page = authed_page
    card = _scan(page, live_server, "2928377166601")
    path = "/api/recent-scans?mode=lookup"
    held = []
    page.route("**/api/recent-scans*", lambda route: held.append(route), times=1)
    with page.expect_request(lambda r: r.url.endswith(path)):
        page.get_by_role("button", name="Lookup", exact=True).click()
    _wait_held(page, held)
    dialog = _open(page, card)
    with page.expect_response(lambda r: r.url.endswith(path)) as answer:
        held[0].continue_()
    assert answer.value.ok and "No recent activity for this mode." in answer.value.text()
    expect(dialog).to_be_visible()
    dialog.locator("[data-retail-cancel]").click()
    expect(page.locator("#scan-results")).to_have_text("No recent activity for this mode.")
    assert_page_quiet(page)


def test_closing_as_the_first_preview_arrives_keeps_the_next_barcode(live_server, authed_page):
    page = authed_page
    card = _scan(page, live_server, "2928377166625")
    opener = card.locator("[data-retail-open]")
    # Close just before the reply is handled, so the XHR ends before the
    # browser delivers the queued close event. The next scan has started.
    opener.evaluate("""el => el.addEventListener('htmx:beforeOnLoad', e => {
        const dialog = el.closest('.scan-result').querySelector('[data-retail-dialog]');
        if (!dialog.open) throw new Error('Expected an open review');
        dialog.close();
        const field = document.querySelector('#isbn-input');
        field.focus();
        field.value = '29283';
        e.detail.xhr.addEventListener('loadend', () => { el.dataset.previewEnded = 'yes'; }, {once: true});
    }, {capture: true, once: true})""")
    _post(page, opener)
    expect(opener).to_have_attribute("data-preview-ended", "yes")
    expect(card.locator("[data-retail-dialog]")).to_be_hidden()
    expect(card.locator("[data-retail-step]")).to_have_count(0)
    field = page.locator("#isbn-input")
    expect(field).to_be_focused()
    page.keyboard.type("77166632")
    expect(field).to_have_value("2928377166632")
    assert_page_quiet(page)


@pytest.mark.parametrize("status,dismiss,code", [(429, "Cancel", "2928377166649"), (503, "Escape", "2928377166656")])
def test_acknowledging_only_replaces_the_button_then_cancel_keeps_the_warning_and_file(
        live_server, authed_page, library, upc_stub, monkeypatch, status, dismiss, code):
    from tests.e2e.conftest import _UPC_STUB_TABLE

    answer = _UPC_STUB_TABLE["000000000429"] if status == 429 else (503, {"Retry-After": "25173"}, b"{}")
    monkeypatch.setitem(_UPC_STUB_TABLE, code, answer)
    before = upc_stub["requests"].count(("/lookup", code))
    page = authed_page
    card = _scan(page, live_server, code)
    warning = "rate-limiting us" if status == 429 else "UPC Item DB returned an error"
    expect(card).to_contain_text(warning)
    expect(card.locator("[data-retail-open]")).to_have_count(0)
    manual = card.locator("form[hx-post$='/api/items/manual']")
    title, cover = manual.locator("[name=title]"), manual.locator("[name=cover]")
    title.fill("Handwritten")
    cover.set_input_files({"name": "cover.gif", "mimeType": "image/gif", "buffer": _COVER_BACK})
    original = cover.evaluate_handle("el => ({card: el.closest('.scan-result'), file: el.files[0]})")
    calls = upc_stub["requests"].count(("/lookup", code))
    assert calls == before + 1
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    ack = "/api/books/retail/acknowledge"
    _post(page, card.locator("[data-retail-ack]"), ack)
    expect(card.locator("[data-retail-open]")).to_be_visible()
    expect(card.locator("[data-retail-dialog]")).to_be_hidden()
    expect(card.locator("[data-retail-step]")).to_have_count(0)
    assert posts == [live_server["url"] + ack]
    dialog = _open(page, card)
    if dismiss == "Escape":
        page.keyboard.press("Escape")
    else:
        dialog.locator("[data-retail-cancel]").click()
    expect(dialog).to_be_hidden()
    expect(card.locator("[data-retail-open]")).to_be_focused()
    expect(card).to_contain_text(warning)
    expect(title).to_have_value("Handwritten")
    assert cover.evaluate("(el, old) => el.closest('.scan-result') === old.card && el.files[0] === old.file", original)
    assert posts == [live_server["url"] + ack, live_server["url"] + REVIEW]
    assert upc_stub["requests"].count(("/lookup", code)) == calls
    assert _books(library, code, SEARCH_ISBN) == []
    assert_page_quiet(page)


_WARNING_ACK = "/api/books/retail/acknowledge"


def _ack_draft(page, server, card, warning):
    expect(card).to_have_attribute("data-scan-status", "not_found")
    expect(card).to_contain_text(warning)
    expect(page.locator(".htmx-added")).to_have_count(0)
    expect(card.locator("[data-retail-open]")).to_have_count(0)
    ack = card.locator("[data-retail-ack]")
    expect(ack).to_be_visible()
    manual = card.locator("form[hx-post$='/api/items/manual']")
    title, cover = manual.locator("[name=title]"), manual.locator("[name=cover]")
    title.fill("Pencilled on the flyleaf")
    cover.set_input_files({"name": "flyleaf.gif", "mimeType": "image/gif", "buffer": _COVER_BACK})
    original = cover.evaluate_handle("el => ({card: el.closest('.scan-result'), form: el.form, file: el.files[0]})")
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)

    def check_draft():
        expect(card).to_contain_text(warning)
        expect(title).to_be_visible()
        expect(title).to_have_value("Pencilled on the flyleaf")
        assert cover.evaluate("""(el, old) => el.closest('.scan-result') === old.card && el.form === old.form &&
            el.files[0] === old.file && el.files[0].name === 'flyleaf.gif'""", original)
        expect(manual.locator("button[type=submit]")).to_be_enabled()
        expect(card.get_by_test_id("save-unresolved")).to_be_enabled()
        expect(card.locator("[data-retail-dialog]")).to_have_count(1)
        expect(card.locator("[data-retail-dialog]")).to_be_hidden()
        expect(card.locator("[data-retail-step]")).to_have_count(0)
        assert posts == [server["url"] + _WARNING_ACK]

    return ack, manual, check_draft


def test_sign_out_during_ack_keeps_the_scan_warning_and_upload(
        live_server, authed_page, library, upc_stub, monkeypatch):
    from tests.e2e.conftest import _UPC_STUB_TABLE

    page, code = authed_page, "2928377168810"
    monkeypatch.setitem(_UPC_STUB_TABLE, code, _UPC_STUB_TABLE["000000000429"])
    before = upc_stub["requests"].count(("/lookup", code))
    card = _scan(page, live_server, code)
    ack, _, check_draft = _ack_draft(page, live_server, card, "rate-limiting us")
    ack.evaluate("""el => el.addEventListener('htmx:afterRequest', e => {
        el.dataset.ackResult = e.detail.successful ? 'success' : 'refused';
    }, {once: true})""")
    assert_page_quiet(page)  # The expected 401 itself logs a resource error (G168).
    address = page.url
    ack.focus()
    page.keyboard.down("Space")
    # Lose only this context's login during the press. The real server refuses
    # the click on key-up, including its usual htmx redirect.
    page.context.clear_cookies(name="access_token")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(_WARNING_ACK)) as reply:
        page.keyboard.up("Space")
    assert reply.value.status == 401 and reply.value.headers["hx-redirect"] == "/login"
    assert "x-shelf-fill-session" not in reply.value.request.headers
    expect(ack).to_have_attribute("data-ack-result", "refused")
    expect(page.locator("#toast-container > .bg-shelf-error")).to_have_text([
        "You are signed out. Sign in and try again."])
    expect(ack).to_be_enabled()
    expect(ack).to_be_focused()
    expect(ack).not_to_have_attribute("aria-busy", "true")
    expect(ack).not_to_have_attribute("data-busy-owned", "")
    expect(card.locator("[data-retail-open]")).to_have_count(0)
    assert page.url == address
    check_draft()
    assert upc_stub["requests"].count(("/lookup", code)) == before + 1
    assert _books(library, code, SEARCH_ISBN) == []


@pytest.mark.parametrize("code,move_on", [("2928377168827", False), ("2928377168834", True)])
def test_session_ack_uses_its_shelf_fill_session_and_keeps_the_manual_form(
        live_server, authed_page, library, upc_stub, monkeypatch, code, move_on):
    from urllib.parse import parse_qs

    from tests.e2e.conftest import _UPC_STUB_TABLE

    page, name = authed_page, f"Flyleaf {code}"
    monkeypatch.setitem(_UPC_STUB_TABLE, code, (503, {"Retry-After": "25173"}, b"{}"))
    before = upc_stub["requests"].count(("/lookup", code))
    shelf = library.execute("INSERT INTO locations (name) VALUES (?)", (name,)).lastrowid
    library.commit()
    page.goto(f"{live_server['url']}/shelf-fill")
    page.select_option("#shelf-fill-media-type", "book")
    page.fill("#fill-start-name", name)
    page.select_option("#fill-start-location", str(shelf))
    with page.expect_navigation():
        page.get_by_role("button", name="Start session").click()
    session = page.url.split("session=")[1].split("&")[0]
    expect(page.locator('[x-data="shelfFillPage"]')).to_have_attribute("data-fill-session", session)
    expect(page.get_by_test_id("fill-session-bar")).to_contain_text(name)
    expect(page.locator("#fill-session-panel")).to_be_visible()
    expect(page.locator("#shelf-fill-location")).to_have_value(str(shelf))
    expect(page.locator("#shelf-fill-media-type")).to_have_value("book")
    page.fill("#shelf-fill-barcode", code)
    _post(page, page.get_by_test_id("shelf-fill-submit"), "/api/shelf-fill/scan")
    card = page.locator("#shelf-fill-results .scan-result").first
    ack, manual, check_draft = _ack_draft(page, live_server, card, "UPC Item DB returned an error")
    expect(manual.locator("[name=location_id]")).to_have_value(str(shelf))
    # Hold only the outgoing acknowledgement. Continue it unchanged to the
    # module server, including the headers that htmx actually sent.
    held = []
    page.route("**" + _WARNING_ACK, lambda route: held.append(route), times=1)
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith(_WARNING_ACK)):
        ack.press("Space")
    _wait_held(page, held)
    title = manual.locator("[name=title]")
    if move_on:
        title.focus()
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(_WARNING_ACK)) as reply:
        held[0].continue_()
    assert reply.value.status == 200
    request = reply.value.request
    assert request.headers["x-shelf-fill-session"] == session
    assert "x-shelf-fill-key" not in request.headers and "x-shelf-fill-seq" not in request.headers
    assert request.headers["x-csrf-token"] and request.headers["x-shelf-page-owner"]
    assert request.headers["x-shelf-reading-as"] == "self"
    fields = parse_qs(request.post_data, keep_blank_values=True)
    assert set(fields) == {"acknowledge", "receipt"} and fields["acknowledge"] == ["yes"]
    assert len(fields["receipt"]) == 1 and fields["receipt"][0]
    opener = card.locator("[data-retail-open]")
    expect(opener).to_be_visible()
    expect(title if move_on else opener).to_be_focused()
    expect(ack).to_have_count(0)
    check_draft()
    expect(manual.locator("[name=location_id]")).to_have_value(str(shelf))
    expect(card.get_by_test_id("fill-decide-later")).to_be_enabled()
    assert not library.execute("SELECT 1 FROM fill_entries WHERE session_id = ?", (session,)).fetchone()
    assert upc_stub["requests"].count(("/lookup", code)) == before + 1
    assert _books(library, code, SEARCH_ISBN) == []
    assert_page_quiet(page)


def _ack_case(page, server, library, upc_stub, monkeypatch, code):
    from tests.e2e.conftest import _UPC_STUB_TABLE

    # Reuse the recorded quota reply, but scan a fresh, valid retail EAN.
    monkeypatch.setitem(_UPC_STUB_TABLE, code, _UPC_STUB_TABLE["000000000429"])
    before = upc_stub["requests"].count(("/lookup", code))
    card = _scan(page, server, code)
    assert upc_stub["requests"].count(("/lookup", code)) == before + 1
    ack, manual, check_draft = _ack_draft(page, server, card, "rate-limiting us")
    address = page.url

    def check():
        assert page.url == address
        check_draft()
        expect(card.locator("[data-retail-open]")).to_have_count(0)
        assert upc_stub["requests"].count(("/lookup", code)) == before + 1
        assert _books(library, code, SEARCH_ISBN) == []

    return card, ack, manual.locator("[name=title]"), check


def _hold_ack_reply(page, ack):
    # The sender still gets afterRequest when detached. Record completion on
    # the surviving list, after htmx has made its swap and success decisions.
    ack.evaluate("""el => {
        const list = el.closest('#scan-results');
        el.addEventListener('htmx:afterRequest', e => {
            const {xhr, successful} = e.detail;
            xhr.addEventListener('loadend', () => {
                list.dataset.ackResult = successful ? 'success' : 'refused';
                list.dataset.ackEnded = String(xhr.status);
            }, {once: true});
        }, {once: true});
    }""")
    held = []
    page.route("**" + _WARNING_ACK, lambda route: held.append(route), times=1)
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith(_WARNING_ACK)):
        ack.press("Space")
    _wait_held(page, held)
    expect(ack).to_be_disabled()
    expect(ack).to_have_attribute("aria-busy", "true")

    def release(*, status=200, body=None, stale=False):
        with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(_WARNING_ACK)) as reply:
            if body is None:
                held[0].continue_()
            else:
                held[0].fulfill(status=200, content_type="text/html", body=body)
        assert reply.value.status == status
        results = page.locator("#scan-results")
        expect(results).to_have_attribute("data-ack-ended", str(status))
        expect(results).to_have_attribute("data-ack-result", "success" if stale else "refused")
        if status == 200:
            assert_page_quiet(page)
        return reply.value

    return release


@pytest.mark.parametrize("code,case,move_on", [
    ("2928377169114", "owner", False), ("2928377169121", "owner", True),
    ("2928377169138", "empty", False), ("2928377169145", "unmarked", True),
    ("2928377169190", "blank", False), ("2928377169206", "hidden", True),
    ("2928377169213", "disabled", False), ("2928377169220", "trigger", False),
])
def test_refused_ack_keeps_the_button_and_draft(
        live_server, authed_page, library, upc_stub, monkeypatch, code, case, move_on):
    page = authed_page
    card, ack, title, check = _ack_case(page, live_server, library, upc_stub, monkeypatch, code)
    original = ack.evaluate_handle("el => el")
    if case == "owner":
        # Simulate a stale page, not a change to the shared account. csrf.js
        # sends this page's marker and the real middleware refuses the write.
        page.locator('head meta[name="shelf-page-owner"]').evaluate("el => { el.content = '999999:999999:'; }")
        assert_page_quiet(page)  # The expected 409 itself logs a resource error (G168).
    release = _hold_ack_reply(page, ack)
    if move_on:
        title.focus()
    if case == "owner":
        reply = release(status=409)
        assert reply.request.headers["x-shelf-page-owner"] == "999999:999999:"
        assert reply.headers["hx-refresh"] == "true"
        message = ("This page is open for another person or library. Nothing was saved. "
                   "Reload the page to go on as you are now.")
    else:
        opener = ('<button type="button" data-retail-open aria-haspopup="dialog" '
                  'hx-post="/api/books/retail/review" hx-target="next [data-retail-panel]" '
                  'hx-vals=\'{"step":"start","ticket":"extra"}\' ')
        release(body={
            "empty": "", "unmarked": '<p role="alert">Unrelated message</p>',
            "blank": '<p role="alert" data-retail-unavailable tabindex="-1" class="mb-3 text-shelf-warning"> </p>',
            "hidden": '<p role="alert" data-retail-unavailable tabindex="-1" class="mb-3 text-shelf-warning" hidden>Gone</p>',
            "disabled": opener + 'class="min-h-11 mb-3 px-4 py-2 bg-shelf-accent text-white rounded-lg text-sm font-medium" disabled>Search</button>',
            "trigger": opener + 'class="min-h-11 mb-3 px-4 py-2 bg-shelf-accent text-white rounded-lg text-sm font-medium" hx-trigger="load">Search</button>',
        }[case])
        message = "Scan failed"
    expect(page.locator("#toast-container > .bg-shelf-error")).to_have_text([message])
    expect(ack).to_be_enabled()
    expect(ack).not_to_have_attribute("aria-busy", "true")
    assert ack.evaluate("(el, old) => el === old", original)
    expect(title if move_on else ack).to_be_focused()
    expect(card.locator("[data-retail-unavailable]")).to_have_count(0)
    check()


@pytest.mark.parametrize("code,move_on", [("2928377169152", False), ("2928377169169", True)])
def test_stale_ack_only_replaces_the_button_with_an_alert(
        live_server, authed_page, library, upc_stub, monkeypatch, code, move_on):
    page = authed_page
    card, ack, title, check = _ack_case(page, live_server, library, upc_stub, monkeypatch, code)
    # The real receipt belongs to Scan, never to a Shelf Fill session.
    ack.evaluate("""el => el.setAttribute('hx-headers', '{"X-Shelf-Fill-Session":"17"}')""")
    release = _hold_ack_reply(page, ack)
    if move_on:
        title.focus()
    reply = release(stale=True)
    assert reply.request.headers["x-shelf-fill-session"] == "17"
    assert "x-shelf-fill-key" not in reply.request.headers
    alert = card.locator("p[role=alert][data-retail-unavailable]")
    expect(alert).to_be_visible()
    expect(alert).to_have_text("This review is no longer available. Scan the book again.")
    expect(title if move_on else alert).to_be_focused()
    expect(ack).to_have_count(0)
    expect(page.locator("#toast-container > .bg-shelf-error")).to_have_count(0)
    check()


def test_detached_ack_discards_a_real_opener_and_keeps_the_next_barcode(
        live_server, authed_page, library, upc_stub, monkeypatch):
    page = authed_page
    card, ack, _, check = _ack_case(page, live_server, library, upc_stub, monkeypatch, "2928377169176")
    release = _hold_ack_reply(page, ack)
    parked = card.evaluate_handle("el => { el.remove(); return el; }")
    field = page.locator("#isbn-input")
    field.fill("29283")
    reply = release()
    assert "data-retail-open" in reply.text()
    expect(field).to_be_focused()
    page.keyboard.type("77169183")
    expect(field).to_have_value("2928377169183")
    expect(page.locator("#scan-results [data-retail-open]")).to_have_count(0)
    assert parked.evaluate("""el => !el.isConnected && !!el.querySelector('[data-retail-ack]') &&
        !el.querySelector('[data-retail-open]')""")
    # Reattach only after loadend to check the original form and File object.
    page.locator("#scan-results").evaluate("(list, el) => list.prepend(el)", parked)
    check()
    expect(ack).to_be_enabled()
    expect(ack).not_to_have_attribute("aria-busy", "true")
    expect(ack).not_to_have_attribute("data-busy-owned", "")
    expect(page.locator("#htmx-indicator")).to_have_css("opacity", "0")


@pytest.mark.parametrize("code,extra", [
    ("2928377169237", "htmx-request"), ("2928377169244", "htmx-indicator"),
])
def test_ack_refuses_a_search_button_that_cannot_be_used(
        live_server, authed_page, library, upc_stub, monkeypatch, code, extra):
    page = authed_page
    card, ack, _, check = _ack_case(page, live_server, library, upc_stub, monkeypatch, code)
    release = _hold_ack_reply(page, ack)
    reply = ('<button type="button" data-retail-open aria-haspopup="dialog" '
             'hx-post="/api/books/retail/review" hx-target="next [data-retail-panel]" '
             'hx-vals=\'{"step":"start","ticket":"extra"}\' '
             'class="min-h-11 mb-3 px-4 py-2 bg-shelf-accent text-white rounded-lg text-sm font-medium '
             f'{extra}">Find by title or ISBN</button>')
    release(body=reply)
    expect(page.locator("#toast-container > .bg-shelf-error")).to_have_text(["Scan failed"])
    expect(ack).to_be_enabled()
    expect(ack).to_be_focused()
    expect(ack).not_to_have_attribute("aria-busy", "true")
    expect(card.locator("[data-retail-unavailable]")).to_have_count(0)
    check()


@pytest.mark.parametrize("code,ack_first", [("2928377169251", True), ("2928377169268", False)])
def test_detached_ack_shares_progress_with_another_request(
        live_server, authed_page, library, upc_stub, monkeypatch, code, ack_first):
    page = authed_page
    card, ack, _, check = _ack_case(page, live_server, library, upc_stub, monkeypatch, code)
    bar = page.locator("#htmx-indicator")
    expect(bar).to_have_css("opacity", "0")
    release = _hold_ack_reply(page, ack)
    parked = card.evaluate_handle("el => { el.remove(); return el; }")
    # A second HTMX request with its own sender and no replacement content.
    waiting = []
    path = "/api/recent-scans?mode=add"

    def hold_other(route):
        waiting.append(route)

    # Keep interception active until both replies have been released. Two
    # one-shot routes can leave Playwright with no handlers after the first reply.
    page.route("**" + path, hold_other)
    page.locator("#scan-results").evaluate("""(list, path) => {
        list.addEventListener('htmx:beforeSend', e => {
            e.detail.xhr.addEventListener('loadend', () => { list.dataset.otherEnded = 'yes'; }, {once: true});
        }, {once: true});
        htmx.ajax('GET', shelfUrl(path), {source: list, target: list, swap: 'none'});
    }""", path)
    _wait_held(page, waiting)
    expect(bar).to_have_css("opacity", "1")

    def finish_other():
        waiting[0].fulfill(status=204)
        expect(page.locator("#scan-results")).to_have_attribute("data-other-ended", "yes")

    first, last = (release, finish_other) if ack_first else (finish_other, release)
    first()
    still_pending = "data-other-ended" if ack_first else "data-ack-ended"
    assert page.locator("#scan-results").get_attribute(still_pending) is None
    assert bar.evaluate("el => el.style.opacity === '1' && parseFloat(el.style.width) < 100")
    last()
    page.unroute("**" + path, hold_other)
    assert len(waiting) == 1
    expect(bar).to_have_css("opacity", "0")
    page.locator("#scan-results").evaluate("(list, el) => list.prepend(el)", parked)
    expect(ack).to_be_enabled()
    check()
    assert_page_quiet(page)


def _viewer_review(page, server, library, upc_stub, code):
    before = upc_stub["requests"].count(("/lookup", code))
    card = _scan(page, server, code)
    address = page.url
    manual = card.locator("form[hx-post$='/api/items/manual']")
    title, cover = manual.locator("[name=title]"), manual.locator("[name=cover]")
    title.fill("Written on the endpaper")
    cover.set_input_files({"name": "endpaper.gif", "mimeType": "image/gif", "buffer": _COVER_BACK})
    original = cover.evaluate_handle("""el => ({card: el.closest('.scan-result'), form: el.form,
        title: el.form.querySelector('[name=title]'), cover: el, file: el.files[0]})""")
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    dialog = _open(page, card)
    dialog.locator("[name=isbn]").fill(SEARCH_ISBN)

    def check_closed(previews):
        expect(dialog).to_have_count(1)
        expect(dialog).to_be_hidden()
        assert dialog.evaluate("el => !el.open")
        panel = dialog.locator("[data-retail-panel]")
        expect(panel).to_have_text("")
        expect(panel.locator("*")).to_have_count(0)
        expect(dialog.locator("form, [data-retail-panel][aria-busy], [data-retail-copy]")).to_have_count(0)
        expect(card).to_have_attribute("data-scan-status", "not_found")
        expect(title).to_be_visible()
        expect(title).to_be_editable()
        expect(title).to_have_value("Written on the endpaper")
        expect(cover).to_be_enabled()
        assert cover.evaluate("""(el, old) => el.closest('.scan-result') === old.card && el.form === old.form &&
            el.form.querySelector('[name=title]') === old.title && el === old.cover &&
            el.files[0] === old.file && el.files[0].name === 'endpaper.gif'""", original)
        expect(manual.locator("button[type=submit]")).to_be_enabled()
        expect(card.get_by_test_id("save-unresolved")).to_be_enabled()
        assert_page_quiet(page)
        assert page.url == address
        assert posts == [server["url"] + REVIEW] * previews
        assert upc_stub["requests"].count(("/lookup", code)) == before + 1
        assert _books(library, code, SEARCH_ISBN) == []

    return card, dialog, check_closed


def _viewer_edit(page, dialog):
    _post(page, dialog.get_by_role("button", name="Look up ISBN"))
    edit = dialog.locator('[data-retail-step="edit"] > form[data-retail-editor]')
    expect(edit.locator("[name=isbn]")).to_have_value(SEARCH_ISBN)
    title = edit.locator("[name=title]")
    expect(title).to_have_value("Tide Almanac, first edition")
    title.fill("Annotated harbour edition")
    expect(title).to_have_value("Annotated harbour edition")
    expect(dialog.locator("[data-retail-panel][aria-busy]")).to_have_count(0)
    return edit


@pytest.mark.parametrize("stage,code", [("edit", "2928377169404"), ("confirm", "2928377169411")])
def test_changed_reader_dismisses_a_late_successful_preview(
        live_server, authed_page, library, upc_stub, stage, code):
    page = authed_page
    _, dialog, check_closed = _viewer_review(page, live_server, library, upc_stub, code)
    if stage == "edit":
        button = dialog.get_by_role("button", name="Look up ISBN")
        marker, title = "data-retail-editor", "Tide Almanac, first edition"
    else:
        edit = _viewer_edit(page, dialog)
        button = edit.get_by_role("button", name="Review changes")
        marker, title = "data-retail-confirm", "Annotated harbour edition"

    # Let the server answer the original reader. Change only the readable
    # reader marker, before the sender's ordinary beforeOnLoad listeners run.
    expect(page.locator(".htmx-added")).to_have_count(0)
    button.evaluate("""button => {
        const form = button.form, panel = form.closest('[data-retail-panel]');
        const dialog = panel.closest('dialog');
        form.addEventListener('htmx:beforeOnLoad', event => {
            const {xhr, target, requestConfig} = event.detail;
            if (xhr.status !== 200 || target !== panel || requestConfig.elt !== form || !dialog.open ||
                document.cookie.split('; ').some(s => s.startsWith('shelf_reading_as='))) return;
            document.cookie = 'shelf_reading_as=1007; Path=/; SameSite=Strict';
            if (!document.cookie.split('; ').includes('shelf_reading_as=1007')) return;
            let exposed = false;
            panel.addEventListener('htmx:afterSwap', swap => {
                if (swap.detail.xhr === xhr && panel.querySelector('[data-retail-step]')) exposed = true;
            }, {once: true});
            xhr.addEventListener('loadend', () => {
                dialog.dataset.readerResult = exposed ? 'exposed' : 'discarded';
            }, {once: true});
        }, {capture: true, once: true});
    }""")
    try:
        with page.expect_response(lambda r: r.request.method == "POST" and r.url == live_server["url"] + REVIEW) as sent:
            button.click()
        reply = sent.value
        assert reply.status == 200 and reply.request.headers["x-shelf-reading-as"] == "self"
        assert reply.request.headers["x-shelf-page-owner"] == page.evaluate("window.shelfPageOwner()")
        body = reply.text()
        assert f'data-retail-step="{stage}"' in body and marker in body and title in body
        expect(dialog).to_have_attribute("data-reader-result", "discarded")
        check_closed(2 if stage == "edit" else 3)
    finally:
        page.context.clear_cookies(name="shelf_reading_as")


@pytest.mark.parametrize("immediate,code", [(False, "2928377169428"), (True, "2928377169435")])
def test_native_close_never_reveals_the_old_editor_while_reopening(
        live_server, authed_page, library, upc_stub, immediate, code):
    page = authed_page
    card, dialog, check_closed = _viewer_review(page, live_server, library, upc_stub, code)
    _viewer_edit(page, dialog)
    opener = card.locator("[data-retail-open]")
    panel = dialog.locator("[data-retail-panel]")
    held = []

    def hold(route):
        held.append(route)
        dialog.evaluate("el => { el.dataset.reopenHeld = 'yes'; }")

    page.route("**" + REVIEW, hold, times=1)
    dialog.evaluate("""el => el.addEventListener('close', () => {
        el.dataset.nativeClosed = 'yes';
    }, {once: true})""")
    if immediate:
        # close() queues its event. Reopen in the very same task, before
        # either that event or the new search reply can hide a stale editor.
        assert dialog.evaluate("""el => {
            const panel = el.querySelector('[data-retail-panel]');
            const opener = el.closest('.scan-result').querySelector('[data-retail-open]');
            el.close();
            if (el.open) return false;
            opener.click();
            return el.open && !el.dataset.nativeClosed && !panel.childElementCount && !panel.textContent.trim();
        }""")
    else:
        dialog.evaluate("el => el.close()")
        expect(dialog).to_have_attribute("data-native-closed", "yes")
        check_closed(2)
        opener.click()

    expect(dialog).to_have_attribute("data-reopen-held", "yes")
    expect(dialog).to_have_attribute("data-native-closed", "yes")
    expect(dialog).to_be_visible()
    expect(panel).to_have_attribute("aria-busy", "true")
    expect(panel).to_have_text("")
    expect(panel.locator("*")).to_have_count(0)
    assert len(held) == 1 and held[0].request.method == "POST"
    with page.expect_response(lambda r: r.request == held[0].request) as fresh:
        held[0].continue_()
    assert fresh.value.status == 200 and 'data-retail-step="search"' in fresh.value.text()
    expect(dialog.locator("[data-retail-step=search]")).to_be_visible()
    expect(dialog.locator("[name=query]")).to_be_focused()
    expect(dialog.locator("[name=isbn]")).to_have_value("")
    expect(dialog.locator("[data-retail-editor], [data-retail-confirm], [data-retail-copy]")).to_have_count(0)
    dialog.locator("[data-retail-cancel]").click()
    check_closed(3)
