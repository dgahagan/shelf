"""E2E: an answer takes the focus only if the person has not moved on (app.js).

htmx focuses the first `[autofocus]` in what it swaps in. Every answer here is
parked by a `page.route` handler, so what the person does while it is out is
known; waits beside a parked request use `page.wait_for_timeout` (G246). The
focus is read only once `.htmx-added` is gone, because htmx gives the focus in
the step that removes it (G189).
"""
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    _wait_held,
    assert_page_clean,
    attach_page_guard,
)
from tests.e2e.test_copy_departures import DESKTOP, _open, _open_form, _seed
from tests.e2e.test_copy_departures import own_rows as own_rows
from tests.e2e.test_scan import _render_status_card
from tests.e2e.test_scan_failures import PAGES
from tests.e2e.test_scan_failures import scan_at as scan_at, shelf_id as shelf_id, where as where
from tests.e2e.test_scan_queue import A, B, C, Held, _scan, _shown

pytestmark = pytest.mark.e2e

FIVE = "input[name=legacy_supplement]"


def _settled(pg):
    expect(pg.locator(".htmx-added")).to_have_count(0)


def _hold(pg, pattern):
    held = []
    pg.route(pattern, lambda route: held.append(route))
    return held


def _five(code):
    """The card that asks for five more digits, which wants the focus."""
    return {"content_type": "text/html",
            "body": _render_status_card("legacy_incomplete", isbn=code)}


def _html(body):
    return {"content_type": "text/html", "body": body}


# --- 1. A new control in the place of the pressed one ---


@pytest.mark.parametrize("moved", ["stays", "moves", "moves into the old panel"])
def test_the_departure_form_takes_the_focus_only_from_who_stayed(
        live_server, authed_page, own_rows, moved):
    pg = authed_page
    item, (copy, _other), _ = _seed(live_server["data_dir"], "Late focus")
    _open(pg, live_server, item, DESKTOP)
    # Once before the measured time. The browser itself focuses the first
    # `autofocus` put into a page where nothing has the focus, but only once.
    _open_form(pg, copy)
    pg.get_by_test_id("departure-cancel").click()
    expect(pg.get_by_test_id("departure-form")).to_have_count(0)
    _settled(pg)
    pg.get_by_test_id(f"edit-copy-{copy}").click()
    pg.get_by_test_id(f"copy-left-{copy}").wait_for()
    _settled(pg)
    held = _hold(pg, re.compile(r"/departure(\?|$)"))
    pg.get_by_test_id(f"copy-left-{copy}").focus()
    pg.keyboard.press("Enter")
    _wait_held(pg, held)
    menu = pg.get_by_test_id("account-menu-button")
    if moved == "moves":
        menu.focus()
    elif moved == "moves into the old panel":
        pg.locator(f"#copy-condition-{copy}").focus()
    held[0].continue_()
    expect(pg.get_by_test_id("departure-form")).to_be_visible()
    _settled(pg)
    if moved == "moves":
        expect(menu).to_be_focused()
    else:
        # The field in the old panel went with it, so nobody has the focus.
        expect(pg.get_by_test_id("departure-reason-donated")).to_be_focused()


@pytest.fixture
def no_saved_searches(live_server):
    yield
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        conn.execute("DELETE FROM saved_searches WHERE name LIKE 'Late focus %'")
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("moved", ["stays", "clears", "moves"])
def test_a_form_sent_by_enter_in_a_field(live_server, authed_page, no_saved_searches, moved):
    """The field still has the focus, and text, when the answer comes. That is
    not moving on, and neither is emptying it."""
    pg = authed_page
    pg.goto(f"{live_server['url']}/browse?media_type_filter=book")
    pg.wait_for_load_state("networkidle")
    pg.get_by_test_id("saved-searches-button").click()
    name = pg.locator("#saved-search-name")
    expect(name).to_be_visible()
    _settled(pg)
    held = _hold(pg, re.compile(r"/api/saved-searches$"))
    name.click()
    pg.keyboard.type(f"Late focus {moved}")
    pg.keyboard.press("Enter")
    _wait_held(pg, held)
    search = pg.locator("[data-testid=search-input]:visible")
    if moved == "moves":
        search.focus()
    elif moved == "clears":
        name.press("Control+a")
        name.press("Delete")
        expect(name).to_have_value("")
    held[0].continue_()
    row = pg.get_by_role("link", name=f"Late focus {moved}", exact=True)
    expect(row).to_have_count(1)
    _settled(pg)
    expect(search if moved == "moves" else row).to_be_focused()


# --- 2. The barcode field ---


@pytest.mark.parametrize("typed", ["", "978"], ids=["nothing typed", "digits typed"])
def test_digits_typed_while_a_five_digit_card_is_on_its_way(scan_at, where, typed):
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    pg.keyboard.type(typed)
    held.answer(**_five(A))
    expect(pg.locator(FIVE)).to_be_visible()
    _settled(pg)
    if typed:
        expect(pg.locator(where["field"])).to_be_focused()
        pg.keyboard.type(B[len(typed):])
        expect(pg.locator(where["field"])).to_have_value(B)
        expect(pg.locator(FIVE)).to_have_value("")
    else:
        expect(pg.locator(FIVE)).to_be_focused()
        pg.keyboard.type("12345")
        expect(pg.locator(FIVE)).to_have_value("12345")
        expect(pg.locator(where["field"])).to_have_value("")


@pytest.mark.parametrize("typed", ["", "978"], ids=["nothing typed", "digits typed"])
def test_digits_typed_before_a_waiting_scan_goes_out(scan_at, where, typed):
    """The second scan is sent by the queue when the first is answered. The digits
    of the third are in the field by then, and they do not change until the
    second is answered (codex-R1)."""
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    _scan(pg, where, B)
    pg.keyboard.type(typed)
    held.answer()
    _shown(pg, where, A)
    held.wait(2)
    held.answer(**_five(B))
    expect(pg.locator(FIVE)).to_be_visible()
    _settled(pg)
    if typed:
        expect(pg.locator(where["field"])).to_be_focused()
        pg.keyboard.type(C[len(typed):])
        expect(pg.locator(where["field"])).to_have_value(C)
        expect(pg.locator(FIVE)).to_have_value("")
    else:
        expect(pg.locator(FIVE)).to_be_focused()


def test_a_second_five_digit_card_leaves_the_first_ones_field_alone(scan_at, where):
    """Two scans in a row that both need five digits: whoever types into the
    first card goes on there."""
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    _scan(pg, where, B)
    held.answer(**_five(A))
    first = pg.locator(f"form:has(input[name=isbn][value='{A}']) {FIVE}")
    second = pg.locator(f"form:has(input[name=isbn][value='{B}']) {FIVE}")
    expect(first).to_be_focused()
    pg.keyboard.type("12")
    held.wait(2)
    held.answer(**_five(B))
    expect(second).to_be_visible()
    _settled(pg)
    expect(first).to_be_focused()
    pg.keyboard.type("345")
    expect(first).to_have_value("12345")


# --- 3. An out-of-band part ---


@pytest.mark.parametrize("typed", ["", "978"], ids=["nothing typed", "digits typed"])
def test_an_out_of_band_part_follows_the_same_rule(scan_at, typed):
    pg = scan_at(PAGES["scan"])
    held = Held(pg, PAGES["scan"])
    _scan(pg, PAGES["scan"], A)
    held.wait(1)
    pg.keyboard.type(typed)
    card = _render_status_card("added", isbn=A, title=f"Book {A}", item_id=7)
    held.answer(**_html(card + '<div hx-swap-oob="innerHTML:#title-search-results">'
                               '<button type="button" id="oob-part" autofocus>Part</button></div>'))
    _shown(pg, PAGES["scan"], A)
    expect(pg.locator("#oob-part")).to_be_visible()
    _settled(pg)
    expect(pg.locator("#isbn-input" if typed else "#oob-part")).to_be_focused()


# --- 4. Two requests out at once ---

_RESULTS = '<button type="button" id="title-hit" autofocus>A title</button>'


def _search_then_scan(scan_at):
    """A title search is out; then a scan is made, and is out too."""
    pg = scan_at(PAGES["scan"])
    held = Held(pg, PAGES["scan"])
    searches = _hold(pg, "**/api/title-search**")
    pg.locator("#title-search-input").click()
    pg.keyboard.type("dune")
    _wait_held(pg, searches)
    _scan(pg, PAGES["scan"], A)
    held.wait(1)
    return pg, held, searches[0]


def test_each_answer_is_judged_by_its_own_request(scan_at):
    pg, held, search = _search_then_scan(scan_at)
    # The person has left the title field, so the search takes nothing. The
    # barcode field is as it was when the scan went out, so the scan may.
    search.fulfill(**_html(_RESULTS))
    expect(pg.locator("#title-hit")).to_be_visible()
    _settled(pg)
    expect(pg.locator("#isbn-input")).to_be_focused()
    held.answer(**_five(A))
    expect(pg.locator(FIVE)).to_be_visible()
    _settled(pg)
    expect(pg.locator(FIVE)).to_be_focused()


def test_a_late_answer_does_not_undo_another_ones_focus(scan_at):
    """The search answer lands between the card's swap and its settling
    (codex-R2). A long settle delay makes sure of that order."""
    pg, held, search = _search_then_scan(scan_at)
    pg.evaluate("() => { htmx.config.defaultSettleDelay = 1500; }")
    held.answer(**_five(A))
    expect(pg.locator(FIVE)).to_be_visible()
    search.fulfill(**_html(_RESULTS))
    expect(pg.locator("#title-hit")).to_be_visible()
    assert pg.locator(".htmx-added.scan-result").count() == 1, "the card settled too early"
    _settled(pg)
    expect(pg.locator(FIVE)).to_be_focused()


# --- 5. Page loads ---


def test_a_page_load_still_focuses_its_field(server_factory, browser):
    server = server_factory({"HARDCOVER_TOKEN": "fixture-token"})
    base = server["url"]
    ctx = browser.new_context()
    pg = attach_page_guard(ctx.new_page())

    def focused(path, selector):
        pg.goto(base + path)
        pg.wait_for_load_state("networkidle")
        expect(pg.locator(selector)).to_be_focused()

    try:
        focused("/setup", "#username")
        admin = _run_setup_wizard(browser, base)
        focused("/login", "#username")
        pg.fill("#username", admin["username"])
        pg.fill("input[name=password]", admin["password"])
        pg.keyboard.press("Enter")
        pg.wait_for_url(f"{base}/", timeout=10_000)
        focused("/discover", "input[name=q][type=search]")
        focused("/scan", "#isbn-input")
        focused("/shelf-fill", "#shelf-fill-barcode")

        pg.goto(f"{base}/library/sharing")
        with pg.expect_response(lambda r: r.url.endswith("/api/library/invites") and r.ok):
            pg.get_by_test_id("sharing-invite-create").click()
        link = pg.get_by_test_id("sharing-invite-link").input_value()
        ctx.clear_cookies()
        focused(link.removeprefix(base), "#username")
        assert_page_clean(pg)
    finally:
        ctx.close()


# --- Events another script or a test sends ---


def test_events_without_a_request_are_ignored(live_server, authed_page):
    """Each listener reads `detail`, which may be missing or half filled (G252)."""
    pg = authed_page
    pg.goto(f"{live_server['url']}/scan")
    pg.wait_for_load_state("networkidle")
    pg.evaluate("""() => {
        for (const name of ['htmx:beforeSend', 'htmx:beforeSwap', 'htmx:afterSwap'])
            for (const detail of [undefined, null, {}, {xhr: null}, {xhr: new EventTarget()},
                                  {xhr: new EventTarget(), elt: null}])
                document.body.dispatchEvent(new CustomEvent(name, {detail, bubbles: true}));
    }""")
    expect(pg.locator("#isbn-input")).to_be_focused()
    assert_page_clean(pg)
