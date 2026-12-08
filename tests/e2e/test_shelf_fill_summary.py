"""E2E: a late pick on a Shelf Fill choice card cannot overwrite another shelf's summary (#255).

A film disc is scanned onto shelf A and answers with a choice card. The picker
then moves to shelf B, and the pick is made afterwards. The pick's response
carries A's summary out of band; shelf-fill.js must refuse it and re-fetch the
summary of the shelf the picker is on, through the picker itself.

This file boots its own server with a TMDb key (the same override as
`test_scan_film.py`): without the key the film ladder is skipped and the disc is
filed at once instead of offering the choice card. The disc, shelves and titles
are invented. Each test has its own console and 5xx collectors (G168).

The camera path (#268) follows the same rule. `onScan` fetches the scan itself
and inserts the reply by hand, so htmx never sees the out-of-band summary in it:
shelf-fill.js must take that summary out of the card list, put it in the panel
when it is the picker's shelf, and otherwise refuse it and re-fetch the panel.
`onScan` is driven through `Alpine.$data`, as `test_scan.py`'s camera tests do;
the scanned barcode is an owned book's invented ISBN, so the scan places it.
"""
import sqlite3
import time

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _boot_server, _run_setup_wizard, insert_item

pytestmark = pytest.mark.e2e

DISC = "434343434343"  # "Copper Meridian Sealed": two films, 1951 and 1987 (TMDb 920003)
FILM_PICK = "form[hx-post*='/api/shelf-fill/film-pick']"


@pytest.fixture(scope="module")
def live_server(upc_stub):
    with _boot_server(
        {"TMDB_API_KEY": "0123456789abcdef0123456789abcdef"},
        clear_env=("SHELF_I18N",), upc_stub_url=upc_stub["url"],
    ) as server:
        yield server


@pytest.fixture(scope="module")
def setup_admin(live_server, browser):
    return _run_setup_wizard(browser, live_server["url"])


@pytest.fixture
def fill_page(authed_page):
    """`authed_page` plus console-error and 5xx collectors, asserted empty at teardown (G168)."""
    console_errors: list[str] = []
    server_errors: list[tuple[str, int]] = []
    authed_page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    authed_page.on("response", lambda r: server_errors.append((r.url, r.status)) if r.status >= 500 else None)
    yield authed_page
    assert console_errors == [], console_errors
    assert server_errors == [], server_errors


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


def _filed_at(live_server) -> list[int | None]:
    conn = _db(live_server)
    try:
        return [r[0] for r in conn.execute(
            "SELECT c.location_id FROM item_copies c JOIN items i ON i.id = c.item_id "
            "WHERE i.upc IN (?, ?)", (DISC, "0" + DISC))]
    finally:
        conn.close()


def _forget_disc(live_server):
    """The disc is filed by every test's pick; clear it so the next scan offers the choice again."""
    conn = _db(live_server)
    try:
        conn.execute("PRAGMA foreign_keys = ON")  # a raw connection has it off (G149)
        ids = [r[0] for r in conn.execute("SELECT id FROM items WHERE upc IN (?, ?)", (DISC, "0" + DISC))]
        for item_id in ids:
            conn.execute("DELETE FROM scan_log WHERE item_id = ?", (item_id,))  # FK without a cascade
            conn.execute("DELETE FROM item_copies WHERE item_id = ?", (item_id,))
            conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        conn.commit()
    finally:
        conn.close()


def _summary(page):
    return page.locator("#shelf-fill-summary")


def _is_summary_get(r):
    return r.request.method == "GET" and "/api/shelf-fill/summary" in r.url


def _scan_to_choice_card(page, live_server, shelf_a: int):
    """Open Shelf Fill on shelf A, scan the disc, and wait for the film choice card."""
    _forget_disc(live_server)
    page.goto(f"{live_server['url']}/shelf-fill")
    page.wait_for_load_state("networkidle")
    page.select_option("#shelf-fill-location", str(shelf_a))
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf_a))
    page.fill("#shelf-fill-barcode", DISC)
    page.get_by_test_id("shelf-fill-submit").click()
    card = page.locator("#shelf-fill-results .scan-result").first
    expect(card).to_have_attribute("data-scan-status", "film_choice", timeout=20_000)
    expect(page.locator(".htmx-added")).to_have_count(0)  # htmx has bound the card's forms (G189)
    return card


def _pick(card, page):
    card.locator(FILM_PICK, has=page.locator("input[name=tmdb_id][value='920003']")) \
        .locator("button[type=submit]").click()


def test_a_late_pick_leaves_the_current_shelfs_summary_alone(live_server, fill_page):
    page = fill_page
    shelf_a = _shelf(live_server, "T4 Summary Shelf A")
    shelf_b = _shelf(live_server, "T4 Summary Shelf B")
    card = _scan_to_choice_card(page, live_server, shelf_a)

    page.select_option("#shelf-fill-location", str(shelf_b))
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf_b))
    expect(_summary(page)).to_contain_text("Empty shelf")
    expect(page.locator(".htmx-added")).to_have_count(0)

    # Arm the waiter for the recovery GET before the click (G83).
    with page.expect_response(
        lambda r: _is_summary_get(r) and f"location_id={shelf_b}" in r.url
    ) as refetch:
        _pick(card, page)
    assert refetch.value.ok

    added = page.locator("#shelf-fill-results .scan-result[data-scan-status='moved']").first
    expect(added).to_be_visible(timeout=10_000)
    expect(added).to_contain_text("Copper Meridian")
    expect(page.locator("#shelf-fill-summary")).to_have_count(1)
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf_b))
    expect(_summary(page)).to_contain_text("Empty shelf")
    assert _filed_at(live_server) == [shelf_a]

    # The item is on shelf A: choosing A in the picker shows one item.
    page.select_option("#shelf-fill-location", str(shelf_a))
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf_a))
    expect(_summary(page)).to_contain_text("1 item on this shelf")


def test_a_held_recovery_does_not_beat_a_later_shelf_choice(live_server, fill_page):
    page = fill_page
    shelf_a = _shelf(live_server, "T4 Hold Shelf A")
    shelf_b = _shelf(live_server, "T4 Hold Shelf B")
    shelf_c = _shelf(live_server, "T4 Hold Shelf C")
    card = _scan_to_choice_card(page, live_server, shelf_a)
    page.select_option("#shelf-fill-location", str(shelf_b))
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf_b))
    expect(page.locator(".htmx-added")).to_have_count(0)

    held: list = []

    def hold_b(route):
        if f"location_id={shelf_b}" in route.request.url:
            held.append(route)
        else:
            route.continue_()

    page.route("**/api/shelf-fill/summary*", hold_b)
    _pick(card, page)
    # B's recovery GET is now in flight and held.
    deadline = time.monotonic() + 10
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert held, "the recovery GET for shelf B was never sent"

    page.select_option("#shelf-fill-location", str(shelf_c))
    # C's request queues behind the held one (hx-sync); B's summary is still on screen.
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf_b))

    # Release B's response after the picker moved to C: it is dropped, and C's wins.
    # Watch the panel from this moment: a fresh B summary must never replace it (it
    # self-corrects once C's GET lands, so an end-state check cannot see it).
    page.evaluate("""() => {
        window.__sawB = false;
        const shown = document.getElementById('shelf-fill-summary');  // B's, already on screen
        new MutationObserver(() => {
            const el = document.getElementById('shelf-fill-summary');
            if (el && el !== shown && el.getAttribute('data-location-id') === %s) window.__sawB = true;
        }).observe(document.body, {childList: true, subtree: true, attributes: true});
    }""" % repr(str(shelf_b)))
    for route in held:
        route.continue_()
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf_c))
    page.wait_for_timeout(500)
    assert page.evaluate("window.__sawB") is False, "shelf B's held summary reached the panel"
    expect(page.locator("#shelf-fill-summary")).to_have_count(1)
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf_c))
    page.unroute("**/api/shelf-fill/summary*")


def test_a_late_pick_with_the_picker_cleared_leaves_the_panel_empty(live_server, fill_page):
    page = fill_page
    shelf_a = _shelf(live_server, "T4 Clear Shelf A")
    card = _scan_to_choice_card(page, live_server, shelf_a)

    summary_gets: list[str] = []
    page.on("request", lambda r: summary_gets.append(r.url)
            if r.method == "GET" and "/api/shelf-fill/summary" in r.url else None)
    page.select_option("#shelf-fill-location", "")
    expect(_summary(page)).to_have_attribute("data-location-id", "")
    expect(_summary(page).locator("[data-testid=shelf-fill-summary-counts]")).to_have_count(0)
    expect(page.locator(".htmx-added")).to_have_count(0)
    sent_before_pick = len(summary_gets)
    assert summary_gets and "location_id=0" in summary_gets[-1]

    _pick(card, page)
    added = page.locator("#shelf-fill-results .scan-result[data-scan-status='moved']").first
    expect(added).to_be_visible(timeout=10_000)
    expect(page.locator("#shelf-fill-summary")).to_have_count(1)
    expect(_summary(page)).to_have_attribute("data-location-id", "")
    expect(_summary(page).locator("[data-testid=shelf-fill-summary-counts]")).to_have_count(0)
    assert len(summary_gets) == sent_before_pick, summary_gets  # no recovery GET with nothing chosen


_ON_SCAN = """(code) => {
    const el = document.querySelector('[x-data="shelfFillPage"]');
    return Alpine.$data(el).onScan(code);
}"""


def _copy_shelves(live_server, item_id: int) -> list[int | None]:
    conn = _db(live_server)
    try:
        return [r[0] for r in conn.execute(
            "SELECT location_id FROM item_copies WHERE item_id = ?", (item_id,))]
    finally:
        conn.close()


def _open_on(page, live_server, shelf: int):
    page.goto(f"{live_server['url']}/shelf-fill")
    page.wait_for_load_state("networkidle")
    page.select_option("#shelf-fill-location", str(shelf))
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf))
    expect(page.locator(".htmx-added")).to_have_count(0)  # the panel swap has settled (G189)


def test_a_camera_scan_updates_the_summary_of_the_shelf_it_filed_to(live_server, fill_page):
    page = fill_page
    shelf_a = _shelf(live_server, "T5 Camera Shelf A")
    _shelf(live_server, "T5 Camera Shelf B")
    isbn = "9780992688011"  # invented, valid check digit
    item_id = insert_item(live_server["data_dir"], title="Camera Same Shelf Book", isbn=isbn)
    _open_on(page, live_server, shelf_a)
    expect(_summary(page)).to_contain_text("Empty shelf")

    page.evaluate("async (code) => { await (%s)(code); }" % _ON_SCAN, isbn)

    card = page.locator("#shelf-fill-results .scan-result[data-scan-status='moved']")
    expect(card).to_have_count(1)
    expect(card).to_contain_text("Camera Same Shelf Book")
    # The reply's summary went to the panel, not into the card list.
    expect(page.locator("#shelf-fill-summary")).to_have_count(1)
    expect(page.locator("#shelf-fill-results #shelf-fill-summary")).to_have_count(0)
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf_a))
    expect(_summary(page)).to_contain_text("1 item on this shelf")
    assert _copy_shelves(live_server, item_id) == [shelf_a]


def test_a_late_camera_scan_leaves_the_current_shelfs_summary_alone(live_server, fill_page):
    page = fill_page
    shelf_a = _shelf(live_server, "T5 Late Camera Shelf A")
    shelf_b = _shelf(live_server, "T5 Late Camera Shelf B")
    isbn = "9780992688028"  # invented, valid check digit
    item_id = insert_item(live_server["data_dir"], title="Camera Late Scan Book", isbn=isbn)
    _open_on(page, live_server, shelf_a)

    held: list = []
    page.route("**/api/shelf-fill/scan", lambda route: held.append(route))
    # Not awaited: the scan's POST is held until the picker has moved to B.
    page.evaluate("(code) => { (%s)(code); }" % _ON_SCAN, isbn)
    deadline = time.monotonic() + 10
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert held, "the camera scan's POST was never sent"

    page.select_option("#shelf-fill-location", str(shelf_b))
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf_b))
    expect(_summary(page)).to_contain_text("Empty shelf")
    expect(page.locator(".htmx-added")).to_have_count(0)

    # Watch the panel from here: A's summary must never reach it, even briefly
    # (the recovery GET would put B back, so an end-state check cannot see it).
    page.evaluate("""() => {
        window.__sawA = false;
        new MutationObserver(() => {
            const el = document.getElementById('shelf-fill-summary');
            if (el && el.getAttribute('data-location-id') === %s) window.__sawA = true;
        }).observe(document.body, {childList: true, subtree: true, attributes: true});
    }""" % repr(str(shelf_a)))
    # Arm the waiter for the recovery GET before releasing the scan (G83).
    with page.expect_response(
        lambda r: _is_summary_get(r) and f"location_id={shelf_b}" in r.url, timeout=10_000
    ) as refetch:
        held[0].continue_()
    assert refetch.value.ok

    card = page.locator("#shelf-fill-results .scan-result[data-scan-status='moved']")
    expect(card).to_have_count(1)
    expect(card).to_contain_text("Camera Late Scan Book")
    expect(page.locator("#shelf-fill-summary")).to_have_count(1)
    expect(page.locator("#shelf-fill-results #shelf-fill-summary")).to_have_count(0)
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf_b))
    expect(_summary(page)).to_contain_text("Empty shelf")
    assert page.evaluate("window.__sawA") is False, "shelf A's summary reached the panel"
    assert _copy_shelves(live_server, item_id) == [shelf_a]
    page.unroute("**/api/shelf-fill/scan")


# #278: a summary is applied only if it is the newest for its shelf. Each Shelf
# Fill request carries X-Shelf-Fill-Seq and the summary echoes it, so a reply
# sent earlier than the one on screen is dropped. The two submissions come
# from two independent controls, the camera path and the typed form: htmx
# queues two submissions of one form, so they could never be in flight together.


def _hold_first_scan(page) -> list:
    """Hold the first POST to /scan (the camera's) before the server sees it; pass the rest."""
    held: list = []

    def handler(route):
        if not held and route.request.method == "POST":
            held.append(route)
        else:
            route.continue_()

    page.route("**/api/shelf-fill/scan", handler)
    return held


def _start_held_camera_scan(page, held: list, isbn: str):
    # Not awaited: the camera scan's POST is held by the route.
    page.evaluate("(code) => { (%s)(code); }" % _ON_SCAN, isbn)
    deadline = time.monotonic() + 10
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert held, "the camera scan's POST was never sent"


def _typed_scan(page, isbn: str):
    page.fill("#shelf-fill-barcode", isbn)
    # Arm the waiter before the click (G83); the held camera POST has no response yet.
    with page.expect_response(
        lambda r: r.request.method == "POST" and "/api/shelf-fill/scan" in r.url
    ):
        page.get_by_test_id("shelf-fill-submit").click()


def _watch_for_count(page, text: str):
    """Record whether the panel ever shows `text` from now on (an end-state check cannot see a flash)."""
    page.evaluate("""(text) => {
        window.__sawStale = false;
        new MutationObserver(() => {
            const el = document.getElementById('shelf-fill-summary');
            if (el && el.textContent.indexOf(text) !== -1) window.__sawStale = true;
        }).observe(document.body, {childList: true, subtree: true, characterData: true});
    }""", text)


def test_an_older_camera_reply_does_not_replace_a_newer_typed_summary(live_server, fill_page):
    """The camera scan commits first, but its reply is held until a typed scan's
    newer summary is on screen: the camera's older count must never reach the panel."""
    page = fill_page
    shelf = _shelf(live_server, "T9 Older Reply Shelf")
    camera_isbn, typed_isbn = "9780992688035", "9780992688042"  # invented, valid check digits
    camera_id = insert_item(live_server["data_dir"], title="Seq Camera Book", isbn=camera_isbn)
    typed_id = insert_item(live_server["data_dir"], title="Seq Typed Book", isbn=typed_isbn)
    _open_on(page, live_server, shelf)
    expect(_summary(page)).to_contain_text("Empty shelf")

    held = _hold_first_scan(page)
    _start_held_camera_scan(page, held, camera_isbn)
    # The camera POST reaches the server now and commits; its reply (one item) is kept back.
    camera_reply = held[0].fetch()
    assert camera_reply.ok
    assert _copy_shelves(live_server, camera_id) == [shelf]

    _typed_scan(page, typed_isbn)
    expect(_summary(page)).to_contain_text("2 items on this shelf")
    assert _copy_shelves(live_server, typed_id) == [shelf]

    _watch_for_count(page, "1 item on this shelf")
    with page.expect_response(
        lambda r: _is_summary_get(r) and f"location_id={shelf}" in r.url, timeout=10_000
    ) as refetch:
        held[0].fulfill(response=camera_reply)
    assert refetch.value.ok

    cards = page.locator("#shelf-fill-results .scan-result[data-scan-status='moved']")
    expect(cards).to_have_count(2)
    expect(page.locator("#shelf-fill-summary")).to_have_count(1)
    expect(page.locator("#shelf-fill-results #shelf-fill-summary")).to_have_count(0)
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf))
    expect(_summary(page)).to_contain_text("2 items on this shelf")
    assert page.evaluate("window.__sawStale") is False, "the camera's older summary reached the panel"
    page.unroute("**/api/shelf-fill/scan")


def test_a_camera_scan_that_commits_last_still_shows_its_count(live_server, fill_page):
    """codex-R4: the camera's request is sent first but reaches the server only
    after a typed scan has committed, so its dropped reply is the newer state.
    The drop must re-fetch the panel, which then shows both items."""
    page = fill_page
    shelf = _shelf(live_server, "T9 Late Commit Shelf")
    camera_isbn, typed_isbn = "9780992688059", "9780992688066"  # invented, valid check digits
    camera_id = insert_item(live_server["data_dir"], title="Late Commit Camera Book", isbn=camera_isbn)
    typed_id = insert_item(live_server["data_dir"], title="Late Commit Typed Book", isbn=typed_isbn)
    _open_on(page, live_server, shelf)
    expect(_summary(page)).to_contain_text("Empty shelf")

    held = _hold_first_scan(page)
    _start_held_camera_scan(page, held, camera_isbn)
    assert _copy_shelves(live_server, camera_id) != [shelf]  # the server has not seen it

    _typed_scan(page, typed_isbn)
    expect(_summary(page)).to_contain_text("1 item on this shelf")
    assert _copy_shelves(live_server, typed_id) == [shelf]

    # Release the camera POST: it commits now and its reply (two items, but an
    # older sequence) is dropped; one refresh GET brings the panel to two items.
    with page.expect_response(
        lambda r: _is_summary_get(r) and f"location_id={shelf}" in r.url, timeout=10_000
    ) as refetch:
        held[0].continue_()
    assert refetch.value.ok

    cards = page.locator("#shelf-fill-results .scan-result[data-scan-status='moved']")
    expect(cards).to_have_count(2)
    expect(page.locator("#shelf-fill-summary")).to_have_count(1)
    expect(_summary(page)).to_have_attribute("data-location-id", str(shelf))
    expect(_summary(page)).to_contain_text("2 items on this shelf")
    assert _copy_shelves(live_server, camera_id) == [shelf]
    page.unroute("**/api/shelf-fill/scan")
