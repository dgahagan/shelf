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
