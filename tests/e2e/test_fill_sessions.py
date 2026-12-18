"""E2E: a Shelf Fill session keeps what was filed and what was put aside.

One flow on the shared server: start a session, file two catalogued books, put
an unknown UPC aside, reload, see the open decision from a second browser
context, resolve it with Look up again so it takes its place between the two,
remove another, finish with one still open, reopen, delete. Items and shelf
positions survive the delete.

The shared server has been used by earlier files (G253): shelves are created
fresh per test, seeded rows are reused by barcode, and nothing here expects an
empty list or a free session name. The UPC stub answers every code below with
the well-formed "not known" reply, so no live call is made. The invented books
carry real ISBN check digits (the move path makes no lookup). Every page, the
second device's too, is held to no console error and no 5xx through the page
guard's own recorders (`assert_page_quiet`, G168, G224).
"""
import sqlite3

import pytest
from playwright.sync_api import expect

from app.services import upc as upc_svc
from tests.e2e.conftest import assert_page_clean, assert_page_quiet, attach_page_guard, insert_item

pytestmark = pytest.mark.e2e

ISBN_A = "9780140449136"
ISBN_LONG = "9780262033848"   # filed with an unbroken title, for the narrow-page check
ISBN_B = "9780439023528"
TITLE_A = "T11 Alpha Volume"
TITLE_B = "T11 Bravo Volume"
UPC_ASIDE = "036000291452"    # put aside, then resolved by Look up again
UPC_REMOVED = "012345678905"  # put aside, then removed
UPC_OPEN = "042100005264"     # left open when the session is finished
TITLE_ASIDE = "T11 Charlie Volume"


@pytest.fixture
def fill_page(authed_page):
    """`authed_page`, held to no console error and no 5xx at teardown (G168).

    Read through the guard's own recorders, which run from page creation and
    keep its retry bookkeeping, rather than listeners added after login (codex M4).
    """
    yield authed_page
    assert_page_quiet(authed_page)


def _db(live_server):
    return sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))


def _shelf(live_server, name: str) -> int:
    conn = _db(live_server)
    try:
        cur = conn.execute("INSERT INTO locations (name) VALUES (?)", (name,))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _book(live_server, isbn: str, title: str) -> int:
    """The row for this ISBN: reused when an earlier run left one (G253)."""
    conn = _db(live_server)
    try:
        row = conn.execute("SELECT id FROM items WHERE isbn = ?", (isbn,)).fetchone()
    finally:
        conn.close()
    if row:
        return row[0]
    return insert_item(live_server["data_dir"], title=title, isbn=isbn, owned=1)


def _on_shelf(live_server, shelf: int) -> list[str]:
    """Titles on the shelf, in shelf order."""
    conn = _db(live_server)
    try:
        return [r[0] for r in conn.execute(
            "SELECT i.title FROM item_copies c JOIN items i ON i.id = c.item_id "
            "WHERE c.location_id = ? ORDER BY c.position_order", (shelf,))]
    finally:
        conn.close()


def _entry_count(live_server, session: int) -> int:
    conn = _db(live_server)
    try:
        return conn.execute("SELECT COUNT(*) FROM fill_entries WHERE session_id = ?",
                            (session,)).fetchone()[0]
    finally:
        conn.close()


def _start(page, live_server, shelf: int, name: str) -> int:
    """Start a session from the page and return its id."""
    page.goto(f"{live_server['url']}/shelf-fill?location={shelf}")
    page.wait_for_load_state("networkidle")
    page.fill("#fill-start-name", name)
    page.select_option("#fill-start-location", str(shelf))
    with page.expect_navigation():
        page.get_by_role("button", name="Start session").click()
    assert "session=" in page.url
    expect(page.get_by_test_id("fill-session-bar")).to_contain_text(name)
    return int(page.url.split("session=")[1].split("&")[0])


def _scan(page, code: str, *, enter: bool = False):
    """Type a barcode, submit it and return the new top card."""
    expect(page.locator(".htmx-added")).to_have_count(0)  # htmx has bound the page (G189)
    page.fill("#shelf-fill-barcode", code)
    with page.expect_response(
        lambda r: r.request.method == "POST" and r.url.split("?")[0].endswith("/api/shelf-fill/scan")
    ) as scan:
        if enter:
            page.press("#shelf-fill-barcode", "Enter")
        else:
            page.get_by_test_id("shelf-fill-submit").click()
    assert scan.value.ok
    card = page.locator("#shelf-fill-results .scan-result").first
    expect(card).to_be_visible()
    expect(page.locator(".htmx-added")).to_have_count(0)
    return card


def _rows(page):
    return page.locator("#fill-session-panel [data-fill-entry]")


def _put_aside(page, card):
    with page.expect_response(lambda r: r.url.endswith("/defer")) as resp:
        card.get_by_test_id("fill-decide-later").click()
    assert resp.value.ok
    aside = page.locator("#shelf-fill-results .scan-result").first
    expect(aside).to_have_attribute("data-scan-status", "put_aside")
    expect(page.locator(".htmx-added")).to_have_count(0)


def _login(browser, live_server, creds):
    ctx = browser.new_context()
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{live_server['url']}/login")
    pg.fill("input[name=username]", creds["username"])
    pg.fill("input[name=password]", creds["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    return ctx, pg


def test_a_session_keeps_the_shelf_and_the_scans_put_aside(live_server, fill_page, browser, setup_admin):
    page = fill_page
    shelf = _shelf(live_server, "T11 Flow Shelf")
    _book(live_server, ISBN_A, TITLE_A)
    _book(live_server, ISBN_B, TITLE_B)
    name = "T11 flow session"
    session = _start(page, live_server, shelf, name)

    # The page is seeded from the session: its shelf is picked.
    expect(page.locator("#shelf-fill-location")).to_have_value(str(shelf))
    expect(page.locator("#fill-session-panel")).to_be_visible()
    expect(page.locator("#fill-session-counts")).to_contain_text("0 to decide")

    # Enter in the barcode field still submits with the bar present (G116).
    card = _scan(page, ISBN_A, enter=True)
    expect(card).to_contain_text(TITLE_A)
    expect(_rows(page)).to_have_count(1)

    # An unknown UPC asks; Decide later puts it aside and files nothing.
    card = _scan(page, UPC_ASIDE)
    expect(card).to_have_attribute("data-scan-status", "not_found")
    _put_aside(page, card)
    expect(page.locator("#fill-session-counts")).to_contain_text("1 to decide")

    _scan(page, ISBN_B)
    expect(_rows(page)).to_have_count(3)
    assert _on_shelf(live_server, shelf) == [TITLE_A, TITLE_B]

    # A reload keeps the session: the address names it, and the panel is back.
    page.reload()
    page.wait_for_load_state("networkidle")
    assert f"session={session}" in page.url
    expect(page.get_by_test_id("fill-session-bar")).to_contain_text(name)
    expect(_rows(page)).to_have_count(3)
    expect(page.locator("#fill-session-panel [data-fill-result='deferred']")).to_contain_text(UPC_ASIDE)

    # A second browser context, with no session open, sees one to decide.
    ctx, other = _login(browser, live_server, setup_admin)
    other.goto(f"{live_server['url']}/shelf-fill")
    other.wait_for_load_state("networkidle")
    mine = other.locator(f"[data-fill-session='{session}']")
    expect(mine).to_contain_text(name)
    expect(mine.locator("[data-fill-open-decisions]")).to_contain_text("1 to decide")
    assert_page_clean(other)
    assert_page_quiet(other)
    ctx.close()

    # Another copy of the UPC is catalogued meanwhile; Look up again files it
    # in the put-aside entry's place, between A and B (Arrange order).
    _book_aside = insert_item(live_server["data_dir"], title=TITLE_ASIDE,
                              upc=upc_svc.normalize_upc(UPC_ASIDE), owned=1)
    expect(page.locator(".htmx-added")).to_have_count(0)
    with page.expect_response(
        lambda r: r.request.method == "POST" and r.url.split("?")[0].endswith("/api/shelf-fill/scan")
    ) as again:
        page.get_by_role("button", name="Look up again").click()
    assert again.value.ok
    expect(page.locator("#shelf-fill-results .scan-result").first).to_contain_text(TITLE_ASIDE)
    expect(page.locator("#fill-session-panel [data-fill-result='deferred']")).to_have_count(0)
    expect(_rows(page)).to_have_count(3)
    assert _on_shelf(live_server, shelf) == [TITLE_A, TITLE_ASIDE, TITLE_B]

    # Remove drops a put-aside entry (a misread barcode).
    card = _scan(page, UPC_REMOVED)
    expect(card).to_have_attribute("data-scan-status", "not_found")
    _put_aside(page, card)
    expect(_rows(page)).to_have_count(4)
    with page.expect_response(lambda r: r.url.endswith("/remove")) as removed:
        page.locator("#fill-session-panel").get_by_role("button", name="Remove").click()
    assert removed.value.ok
    expect(_rows(page)).to_have_count(3)
    expect(page.locator("#fill-session-panel [data-fill-result='deferred']")).to_have_count(0)

    # Finishing with one still open says so, in the confirmation (G28).
    card = _scan(page, UPC_OPEN)
    _put_aside(page, card)
    messages: list[str] = []

    def accept(dialog):
        messages.append(dialog.message)
        dialog.accept()

    page.once("dialog", accept)
    with page.expect_navigation():
        page.get_by_test_id("fill-session-finish").click()
    assert messages == ["Finish this session? 1 scan is still to decide."]
    expect(page.get_by_test_id("fill-session-bar")).to_contain_text("finished")
    # The reload drops Finish's toast; the bar says what is left (codex B3).
    expect(page.get_by_test_id("fill-session-bar")).to_contain_text("1 to decide")
    expect(page.get_by_test_id("fill-session-finish")).to_have_count(0)

    # Reopen it from the list: its own row reloads the page into the session
    # (codex B1), so the very next scan is recorded, with no reload by hand.
    row = page.locator(f"#fill-session-list [data-fill-session='{session}']")
    expect(row).to_have_attribute("data-fill-state", "finished")
    with page.expect_navigation():
        row.get_by_role("button", name="Reopen").click()
    expect(page.get_by_test_id("fill-session-finish")).to_be_visible()
    expect(page.locator("#fill-session-panel")).to_be_visible()
    before = _entry_count(live_server, session)
    _scan(page, ISBN_B)  # B is last on the shelf already, so the order below holds
    assert _entry_count(live_server, session) == before + 1
    expect(_rows(page)).to_have_count(before + 1)

    # Delete: the bar's menu asks, then the page goes back to the plain
    # Shelf Fill page. The items and their positions stay.
    messages.clear()
    page.once("dialog", accept)
    page.locator("#fill-session-bar summary").click()
    with page.expect_navigation():
        page.locator("#fill-session-bar").get_by_role("button", name="Delete").click()
    assert messages == [
        "Delete this session? 1 scan to decide goes with it. "
        "Items and shelf positions stay as they are."
    ]
    assert "session=" not in page.url
    expect(page.locator(f"[data-fill-session='{session}']")).to_have_count(0)
    assert _on_shelf(live_server, shelf) == [TITLE_A, TITLE_ASIDE, TITLE_B]


def _fits(page):
    widths = page.evaluate(
        "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    assert widths[0] <= widths[1], widths


def test_a_long_session_name_does_not_widen_the_page(live_server, fill_page):
    page = fill_page
    page.set_viewport_size({"width": 360, "height": 800})
    shelf = _shelf(live_server, "T11 Narrow Shelf")
    session = _start(page, live_server, shelf, "W" * 190)
    _fits(page)
    # A filed row's unbroken title and author wrap too (codex M1, G43, G195).
    _book(live_server, ISBN_LONG, "X" * 200)
    _scan(page, ISBN_LONG)
    expect(_rows(page)).to_have_count(1)
    _fits(page)
    row = page.request.delete(
        f"{live_server['url']}/api/shelf-fill/sessions/{session}",
        headers={"X-CSRF-Token": page.evaluate("() => window.csrfToken()")})
    assert row.ok


def test_a_stale_session_reply_does_not_undo_a_newer_one(live_server, fill_page):
    """codex-B5: on the htmx path, counts and a panel older than the ones
    applied are dropped. htmx hands the guard a DocumentFragment; the element
    is read inside it."""
    page = fill_page
    shelf = _shelf(live_server, "T11 Stale Shelf")
    _start(page, live_server, shelf, "T11 stale session")
    card = _scan(page, UPC_REMOVED)
    _put_aside(page, card)
    counts = page.locator("#fill-session-counts")
    expect(counts).to_contain_text("1 to decide")
    # As if a later request's reply had already been applied.
    page.evaluate("() => { lastFillOob['fill-session-counts'] = 1e9;"
                  " lastFillOob['fill-session-panel'] = 1e9; }")
    with page.expect_response(lambda r: r.url.endswith("/remove")) as removed:
        page.locator("#fill-session-panel").get_by_role("button", name="Remove").click()
    assert removed.value.ok
    expect(page.locator(".htmx-request")).to_have_count(0)
    # The reply was older than what the page shows: neither part swapped.
    expect(counts).to_contain_text("1 to decide")
    expect(page.locator("#fill-session-panel [data-fill-result='deferred']")).to_have_count(1)
