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
from tests.e2e.test_scan_failures import PAGES, _on_scan, _toasts
from tests.e2e.test_scan_failures import scan_at as scan_at, shelf_id as shelf_id, where as where
from tests.e2e.test_scan_queue import (
    A,
    B,
    C,
    FILL,
    PICKER,
    SCAN,
    Held,
    _card,
    _fail,
    _scan,
    _session,
    _shown,
    _title_results,
    _with_card,
)
from tests.e2e.test_scan_queue import other_shelf as other_shelf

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


def _five_for(where, code):
    """The same card as the page itself gets it: its answer goes to the page's own
    scan route."""
    return {"content_type": "text/html",
            "body": _render_status_card("legacy_incomplete", isbn=code, scan_action=where["api"])}


def _pick_for(where, code):
    """A card that asks which book it is."""
    return {"content_type": "text/html",
            "body": _render_status_card("legacy_ambiguous", isbn=code, scan_action=where["api"], legacy_candidates=[
                {"isbn13": code, "isbn10": "0000194026", "title": "Dune", "authors": "Frank Herbert"}])}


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


# --- The answer to a scan card gives the barcode field the focus ---

PICK = "[data-scan-status=legacy_ambiguous] form button[type=submit]"


def _card_waiting(scan_at, where, reply, control):
    """A page with a card that waits for an answer, and the control that gives it."""
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    held.answer(**reply(where, A))
    expect(pg.locator(control)).to_be_visible()
    _settled(pg)
    return pg, held


def _answer_card(pg, held, how):
    """Answer the card with the digits, or a pick by mouse or by keyboard."""
    n = len(held.routes) + 1
    if how == "digits":
        expect(pg.locator(FIVE)).to_be_focused()
        pg.keyboard.type("12345")
        pg.keyboard.press("Enter")
    elif how == "click":
        pg.locator(PICK).click()
    else:
        pg.locator(PICK).focus()
        pg.keyboard.press("Enter")
    held.wait(n)


ANSWERS = pytest.mark.parametrize("how", ["digits", "click", "enter"])


def _waiting_for(scan_at, where, how):
    return _card_waiting(scan_at, where, *((_five_for, FIVE) if how == "digits" else (_pick_for, PICK)))


@ANSWERS
@pytest.mark.parametrize("width, height", [(390, 844), (1280, 800)], ids=["phone", "desktop"])
def test_the_next_scan_can_follow_an_answered_card_at_once(scan_at, where, how, width, height):
    pg, held = _waiting_for(scan_at, where, how)
    pg.set_viewport_size({"width": width, "height": height})
    pg.locator(FIVE if how == "digits" else PICK).scroll_into_view_if_needed()
    before = pg.evaluate("window.scrollY")
    _answer_card(pg, held, how)
    expect(pg.locator(where["field"])).to_be_focused()
    assert abs(pg.evaluate("window.scrollY") - before) <= 1
    pg.keyboard.type(B)
    pg.keyboard.press("Enter")
    held.wait(3)  # sent beside the answer, which is still out
    held.answer()
    _shown(pg, where, A)
    held.answer()
    _shown(pg, where, B)
    expect(pg.locator(where["field"])).to_be_focused()
    pg.keyboard.type(C)
    pg.keyboard.press("Enter")
    held.wait(4)
    assert held.sent()[2:] == [B, C]


def test_somebody_who_goes_elsewhere_while_the_answer_is_out_stays_there(scan_at, where):
    pg, held = _waiting_for(scan_at, where, "digits")
    _answer_card(pg, held, "digits")
    pg.focus("#default-tags")
    held.answer()
    _shown(pg, where, A)
    expect(pg.locator("#default-tags")).to_be_focused()


FAULTS = pytest.mark.parametrize("fault", ["500", "lost", "401"])


@FAULTS
@pytest.mark.parametrize("how", ["enter", "button"])
def test_after_a_failed_answer_the_five_digits_have_the_focus_again(scan_at, where, how, fault):
    pg, held = _waiting_for(scan_at, where, "digits")
    if fault == "401":
        pg.context.clear_cookies()
    _send_answer(pg, held, "digits" if how == "enter" else "look it up")
    expect(pg.locator(where["field"])).to_be_focused()
    _fail(pg, held, fault)
    five = pg.locator(FIVE)
    expect(five).to_be_focused()
    assert five.evaluate("el => [el.selectionStart, el.selectionEnd]") == [0, 5]
    pg.keyboard.type("54321")
    expect(five).to_have_value("54321")


def test_five_digits_answered_by_a_server_error_get_one_message(scan_at, where):
    """The card stays as it is, so without the message nothing says that the press failed."""
    pg, held = _waiting_for(scan_at, where, "digits")
    pg.evaluate("window.__toasts = []")
    _answer_card(pg, held, "digits")
    _fail(pg, held, "500")
    assert _toasts(pg) == [[
        "That did not work. Reload the page to see what is saved, then try again.", "bg-shelf-error"]]
    five = pg.locator(FIVE)
    expect(five).to_be_focused()
    assert five.evaluate("el => [el.selectionStart, el.selectionEnd]") == [0, 5]


def _manual_for(where, code):
    """A "not found" card, with the form to add the item by hand."""
    return {"content_type": "text/html", "body": _render_status_card("not_found", isbn=code)}


TITLE = ".scan-result input[name=title]"
SENDERS = {"pick": (_pick_for, PICK), "pick by enter": (_pick_for, PICK),
           "look it up": (_five_for, FIVE), "manual form": (_manual_for, TITLE)}


def _send_answer(pg, held, how):
    """Answer the card, and wait until the request is out."""
    if how == "look it up":
        n = len(held.routes) + 1
        pg.locator(FIVE).fill("12345")
        pg.get_by_role("button", name="Look it up").click()
        held.wait(n)
    elif how == "manual form":
        n = len(held.routes) + 1
        pg.locator(TITLE).fill("Dune")
        pg.locator(TITLE).press("Enter")
        held.wait(n)
    else:
        _answer_card(pg, held, {"pick": "click", "pick by enter": "enter"}.get(how, how))


def _card_to_answer(scan_at, where, how):
    pg, held = _card_waiting(scan_at, where, *SENDERS[how])
    if how == "manual form":
        pg.route("**/api/items/manual", lambda route: held.routes.append(route))
    return pg, held


def _next_request_is_the_scan(pg, held, where, code):
    """Type a code with no click first, as a barcode scanner does."""
    n = len(held.routes) + 1
    pg.keyboard.type(code)
    pg.keyboard.press("Enter")
    held.wait(n)
    assert held.routes[-1].request.url.endswith(where["api"])
    assert held.sent()[-1] == code
    assert held.values("legacy_supplement")[-1] is None


@FAULTS
@pytest.mark.parametrize("how", list(SENDERS))
def test_a_code_scanned_after_a_failed_answer_is_the_next_request(scan_at, where, how, fault):
    pg, held = _card_to_answer(scan_at, where, how)
    if fault == "401":
        pg.context.clear_cookies()
    _send_answer(pg, held, how)
    _fail(pg, held, fault)
    pg.wait_for_timeout(300)  # time for a focus that must not come
    expect(pg.locator(FIVE if how == "look it up" else where["field"])).to_be_focused()
    _next_request_is_the_scan(pg, held, where, B)


@pytest.mark.parametrize("how", list(SENDERS))
def test_a_late_failure_takes_nothing_after_another_scan(scan_at, where, how):
    """The scan made after the answer has its card before the answer fails."""
    pg, held = _card_to_answer(scan_at, where, how)
    _send_answer(pg, held, how)
    _next_request_is_the_scan(pg, held, where, B)
    late = held.routes.pop(1)
    held.answer()
    _shown(pg, where, B)
    late.fulfill(status=500, body="")
    pg.wait_for_timeout(300)  # time for a focus that must not come
    expect(pg.locator(where["field"])).to_be_focused()
    _next_request_is_the_scan(pg, held, where, C)


def test_a_failed_answer_leaves_a_half_typed_code_alone(scan_at, where):
    pg, held = _waiting_for(scan_at, where, "digits")
    _answer_card(pg, held, "digits")
    pg.keyboard.type("978")
    _fail(pg, held, "500")
    pg.wait_for_timeout(300)  # time for a focus that must not come
    expect(pg.locator(where["field"])).to_be_focused()
    expect(pg.locator(where["field"])).to_have_value("978")


def test_after_a_camera_scan_an_answer_does_not_open_the_keyboard(scan_at, where):
    """Focusing the barcode field on a phone opens the keyboard over the result."""
    pg = scan_at(where)
    held = Held(pg, where)
    pg.unroute("**" + where["api"])
    pg.route("**" + where["api"], lambda route: route.fulfill(**_five_for(where, A)))
    _on_scan(pg, where)
    pg.unroute("**" + where["api"])
    pg.route("**" + where["api"], lambda route: held.routes.append(route))
    overlay = pg.locator('[x-show="scanPaused"]')
    if where is PAGES["shelf_fill"]:  # Scan closes its camera for this card
        overlay.get_by_role("button", name="Scan Next").click()
    expect(overlay).to_be_hidden()
    five = pg.locator(FIVE)
    five.fill("12345")
    five.press("Enter")
    held.wait(1)
    expect(pg.locator(where["field"])).not_to_be_focused()
    held.answer()
    _shown(pg, where, A)
    expect(pg.locator(where["field"])).not_to_be_focused()

    _scan(pg, where, B)  # by keyboard or scanner: from here on the field has it again
    held.wait(2)
    held.answer(**_five_for(where, B))
    expect(five).to_be_focused()
    _settled(pg)
    _answer_card(pg, held, "digits")
    expect(pg.locator(where["field"])).to_be_focused()


@pytest.mark.parametrize("typed", ["", "978"], ids=["nothing typed", "digits typed"])
def test_a_card_that_answers_a_pick_takes_the_focus_only_from_an_empty_field(scan_at, where, typed):
    """The digits were in the barcode field before the pick was pressed, so they do
    not change while the pick is out."""
    pg, held = _waiting_for(scan_at, where, "click")
    pg.locator(where["field"]).fill(typed)
    _answer_card(pg, held, "click")
    held.answer(**_five_for(where, A))
    expect(pg.locator(FIVE)).to_be_visible()
    _settled(pg)
    expect(pg.locator(where["field"] if typed else FIVE)).to_be_focused()


def test_a_pick_leaves_a_half_typed_code_to_be_finished(scan_at, where):
    """Nothing is selected for a card: the person may be in the middle of the code."""
    pg, held = _waiting_for(scan_at, where, "click")
    pg.locator(where["field"]).fill(B[:3])
    _answer_card(pg, held, "click")
    pg.keyboard.type(B[3:])
    pg.keyboard.press("Enter")
    held.wait(3)
    assert held.sent() == [A, A, B]


# --- An item added from elsewhere on the page gives the barcode field the focus ---


def _held_title_add(pg, how="click"):
    """Add a title search result, and hold the request."""
    adds = _hold(pg, "**/api/games/add")
    add = _title_results(pg)
    add.scroll_into_view_if_needed()
    before = pg.evaluate("window.scrollY")
    if how == "click":
        add.click()
    else:
        add.focus()
        pg.keyboard.press("Enter")
    _wait_held(pg, adds)
    assert abs(pg.evaluate("window.scrollY") - before) <= 1
    return adds[0]


@pytest.mark.parametrize("how", ["click", "enter"])
@pytest.mark.parametrize("width, height", [(390, 844), (1280, 800)], ids=["phone", "desktop"])
def test_the_next_scan_can_follow_a_title_add_at_once(scan_at, how, width, height):
    pg = scan_at(SCAN)
    pg.set_viewport_size({"width": width, "height": height})
    held = Held(pg, SCAN)
    field = pg.locator(SCAN["field"])
    add = _held_title_add(pg, how)
    expect(field).to_be_focused()
    add.fulfill(**_html(_card(A)))
    _shown(pg, SCAN, A)
    _settled(pg)
    expect(field).to_be_focused()
    _next_request_is_the_scan(pg, held, SCAN, B)
    assert held.sent() == [B]


def _add_by_hand(pg, name, how):
    """Add an item in the panel, by the server itself; its Title field."""
    pg.locator("[data-manual-toggle]").click()
    panel = pg.locator("[data-manual-host=panel]")
    title = panel.locator("input[name=title]")
    title.fill(name)
    with pg.expect_response(lambda r: r.url.endswith("/api/items/manual") and r.ok):
        if how == "button":
            panel.get_by_role("button", name="Add to Collection").click()
        else:
            title.press("Enter")
    expect(pg.locator(f"{SCAN['list']} .scan-result", has_text=name)).to_be_visible()
    _settled(pg)
    return title


def _filed(live_server, name):
    """The titles filed that begin with `name`."""
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        return [title for title, in conn.execute(
            "SELECT title FROM items WHERE title LIKE ?", (name + "%",))]
    finally:
        conn.close()


@pytest.mark.parametrize("how", ["button", "enter"])
def test_the_next_scan_can_follow_an_item_added_by_hand(scan_at, live_server, how):
    """With the server's own answer. The code must not land behind the title, where
    its Enter would file a second item."""
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    name = f"Late focus by hand {how}"
    title = _add_by_hand(pg, name, how)
    expect(pg.locator(SCAN["field"])).to_be_focused()
    _next_request_is_the_scan(pg, held, SCAN, B)
    expect(title).to_have_value(name)
    assert _filed(live_server, name) == [name]


@pytest.mark.parametrize("by", ["title add", "by hand"])
def test_a_scan_after_an_add_replaces_a_half_typed_code(scan_at, by):
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    pg.locator(SCAN["field"]).fill("9780000")
    if by == "title add":
        _held_title_add(pg).fulfill(**_html(_card(A)))
        _shown(pg, SCAN, A)
        _settled(pg)
    else:
        _add_by_hand(pg, "Late focus half typed", "enter")
    _next_request_is_the_scan(pg, held, SCAN, B)
    assert held.sent() == [B]


def test_an_add_does_not_select_what_somebody_is_typing(scan_at):
    """The field had the focus already, so the code in it is not an old one."""
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    adds = _hold(pg, "**/api/games/add")
    add = _title_results(pg)
    pg.focus(SCAN["field"])
    pg.keyboard.type(B[:3])
    add.dispatch_event("click")  # a press that leaves the focus where it is
    _wait_held(pg, adds)
    pg.keyboard.type(B[3:])
    pg.keyboard.press("Enter")
    held.wait(1)
    assert held.sent() == [B]


def _session_with_a_scan_to_decide(scan_at, live_server, shelf_id):
    """A session's page, and its Look up again button."""
    session = _session(live_server, shelf_id, "Late focus")
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        conn.execute(
            "INSERT INTO fill_entries (household_id, session_id, request_key, barcode, location_id, result) "
            "SELECT household_id, id, 'late-focus-' || id, ?, location_id, 'deferred' FROM fill_sessions WHERE id = ?",
            (A, session))
        conn.commit()
    finally:
        conn.close()
    pg = scan_at(FILL)
    held = Held(pg, FILL)
    pg.goto(f"{live_server['url']}/shelf-fill?session={session}")
    pg.wait_for_load_state("networkidle")
    return pg, held, pg.get_by_role("button", name="Look up again")


def test_the_next_scan_can_follow_look_up_again_at_once(scan_at, live_server, shelf_id):
    """The button is far below the barcode field, and the page stays where it is."""
    pg, held, button = _session_with_a_scan_to_decide(scan_at, live_server, shelf_id)
    field = pg.locator(FILL["field"])
    pg.evaluate("document.body.style.paddingBottom = '3000px'")
    button.evaluate("el => window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 80)")
    before = pg.evaluate("window.scrollY")
    assert field.evaluate("el => el.getBoundingClientRect().bottom") < 0
    button.click()
    held.wait(1)
    expect(field).to_be_focused()
    assert abs(pg.evaluate("window.scrollY") - before) <= 1
    held.answer()
    _shown(pg, FILL, A)
    _settled(pg)
    expect(field).to_be_focused()
    assert abs(pg.evaluate("window.scrollY") - before) <= 1
    _next_request_is_the_scan(pg, held, FILL, B)
    assert held.sent() == [A, B]


@pytest.mark.parametrize("typed", ["", B[:8]], ids=["nothing typed", "digits typed"])
def test_a_card_that_answers_look_up_again_does_not_take_the_next_scan(
        scan_at, live_server, shelf_id, typed):
    """The digits were in the field before the press, and the scan replaces them. If the
    card took the focus, the code would go through its five-digit field (codex-R1)."""
    pg, held, button = _session_with_a_scan_to_decide(scan_at, live_server, shelf_id)
    pg.locator(FILL["field"]).fill(typed)
    button.click()
    held.wait(1)
    held.answer(**_five_for(FILL, A))
    expect(pg.locator(FIVE)).to_be_visible()
    _settled(pg)
    if not typed:
        expect(pg.locator(FIVE)).to_be_focused()
        return
    expect(pg.locator(FILL["field"])).to_be_focused()
    pg.keyboard.type(B)
    pg.keyboard.press("Enter")
    held.wait(2)
    assert held.sent() == [A, B]
    assert held.values("legacy_supplement") == [None, None]


@pytest.mark.parametrize("status", [500, 401])
def test_a_failed_title_add_does_not_give_the_focus_to_a_card(scan_at, status):
    """The five digits that wait belong to another book. The 401 is a plain one,
    as for a user removed meanwhile. test_scan_queue.py has the one of an expired session."""
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    _with_card(pg, held, SCAN, "legacy_incomplete", A)
    add = _held_title_add(pg)
    pg.evaluate("window.__toasts = []")
    add.fulfill(status=status, body="")
    assert len(_toasts(pg)) == 1  # and 300 ms for a focus that must not come
    expect(pg.locator(FIVE)).to_be_visible()
    expect(pg.locator(SCAN["field"])).to_be_focused()
    _next_request_is_the_scan(pg, held, SCAN, B)


@pytest.mark.parametrize("by", ["title add", "by hand"])
def test_a_late_failure_takes_nothing_after_an_item_was_added(scan_at, by):
    """The five digits fail after the person has gone on to add another item. A label
    of under eight characters would stay in the card's field (codex-B1)."""
    pg, held = _waiting_for(scan_at, SCAN, "digits")
    _answer_card(pg, held, "digits")
    if by == "title add":
        add = _held_title_add(pg)
    else:
        adds = _hold(pg, "**/api/items/manual")
        pg.locator("[data-manual-toggle]").click()
        title = pg.locator("[data-manual-host=panel] input[name=title]")
        title.fill("Late focus after digits")
        title.press("Enter")
        _wait_held(pg, adds)
        add = adds[0]
    _fail(pg, held, "500")
    pg.wait_for_timeout(300)  # time for a focus that must not come
    expect(pg.locator(SCAN["field"])).to_be_focused()
    _next_request_is_the_scan(pg, held, SCAN, "COPY-42")
    add.fulfill(**_html(_card(B)))
    _shown(pg, SCAN, B)


def _camera(pg, where, active):
    """Open or close the page's camera, without a device behind it."""
    pg.evaluate("([name, on]) => { Alpine.$data(document.querySelector(`[x-data=\"${name}\"]`)).cameraActive = on; }",
                [where["data"], active])
    expect(pg.get_by_text("Stop Camera", exact=True)).to_be_visible(visible=active)


@pytest.mark.parametrize("then", ["open", "closed", "typed scan"])
def test_an_open_camera_counts_before_its_first_scan(scan_at, live_server, shelf_id, where, then):
    """The keyboard would cover the camera's picture. Closing it unused, or a typed
    scan beside it, ends that: a scanner's next code must not get lost."""
    if where["path"] == FILL["path"]:
        pg, held, button = _session_with_a_scan_to_decide(scan_at, live_server, shelf_id)
    else:
        pg = scan_at(where)
        held = Held(pg, where)
        adds = _hold(pg, "**/api/games/add")
        button = _title_results(pg)
    _camera(pg, where, True)
    if then == "closed":
        _camera(pg, where, False)
    elif then == "typed scan":
        _scan(pg, where, B)
        held.wait(1)
        held.answer()
        _shown(pg, where, B)
        _settled(pg)
    before = len(held.routes)
    button.click()
    if where["path"] == FILL["path"]:
        held.wait(before + 1)
    else:
        _wait_held(pg, adds)
    field = pg.locator(where["field"])
    if then == "open":
        expect(field).not_to_be_focused()
    else:
        expect(field).to_be_focused()


def test_after_a_camera_scan_a_title_add_does_not_open_the_keyboard(scan_at):
    pg = scan_at(SCAN)
    Held(pg, SCAN)
    pg.unroute("**" + SCAN["api"])
    pg.route("**" + SCAN["api"], lambda route: route.fulfill(**_html(_card(A))))
    _on_scan(pg, SCAN)
    overlay = pg.locator('[x-show="scanPaused"]')
    overlay.get_by_role("button", name="Scan Next").click()
    expect(overlay).to_be_hidden()
    add = _held_title_add(pg)
    expect(pg.locator(SCAN["field"])).not_to_be_focused()
    add.fulfill(**_html(_card(B)))
    _shown(pg, SCAN, B)
    _settled(pg)
    expect(pg.locator(SCAN["field"])).not_to_be_focused()


@pytest.mark.parametrize("camera", ["open", "closed again"])
@pytest.mark.parametrize("how", ["button", "enter"])
def test_after_a_camera_scan_a_scanner_can_follow_an_item_added_by_hand(
        scan_at, live_server, how, camera):
    """The barcode field stays without the focus, for a phone's sake. The panel must not
    keep it either: the code's Enter would file a second item."""
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    _camera(pg, SCAN, True)
    pg.evaluate("document.dispatchEvent(new CustomEvent('shelf:camera-scan'))")
    if camera == "closed again":
        _camera(pg, SCAN, False)
    name = f"Late focus camera {camera} {how}"
    title = _add_by_hand(pg, name, how)
    expect(pg.locator(SCAN["field"])).not_to_be_focused()
    pg.keyboard.type(B)
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(1000)  # time for a second item that must not come
    assert _filed(live_server, name) == [name]
    held.wait(1)
    assert held.sent() == [B]
    expect(title).to_have_value(name)


def test_a_waiting_scan_that_goes_out_takes_no_focus(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    _scan(pg, where, B)
    held.wait(1)
    tags = pg.locator("#default-tags")
    tags.focus()
    held.answer()
    _shown(pg, where, A)
    held.wait(2)
    expect(tags).to_be_focused()
    held.answer()
    _shown(pg, where, B)
    expect(tags).to_be_focused()


# --- A whole code in the five-digit field is the next scan ---

EAN, LABEL = "9780000118019", "SHF-000012"
TAKEN = ["Taken as a new scan. The older book is still waiting for its five digits.", "bg-shelf-accent2"]


@pytest.mark.parametrize("code", [EAN, LABEL], ids=["ean", "label"])
def test_a_whole_code_in_the_five_digit_field_is_a_new_scan(scan_at, where, shelf_id, other_shelf, code):
    """With the settings the page has now, not those of the older book's card."""
    pg = scan_at(where)
    picker = PICKER[where["data"]]
    pg.select_option(picker, str(shelf_id))
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    held.answer(**_five_for(where, A))
    expect(pg.locator(FIVE)).to_be_focused()
    _settled(pg)
    pg.select_option(picker, other_shelf)
    pg.evaluate("window.__toasts = []")
    pg.focus(FIVE)
    pg.keyboard.type(code)
    expect(pg.locator(FIVE)).to_have_value(code)  # nothing is cut off
    pg.keyboard.press("Enter")
    held.wait(2)
    assert _toasts(pg) == [TAKEN]
    assert held.sent() == [A, code]
    assert held.values("legacy_supplement") == [None, None]
    assert held.values("location_id") == [str(shelf_id), other_shelf]
    expect(pg.locator(FIVE)).to_have_value("")
    expect(pg.locator(where["field"])).to_be_focused()
    held.answer()
    _shown(pg, where, code)
    expect(pg.locator(FIVE)).to_be_visible()


@pytest.mark.parametrize("typed, button", [("12345", False), (" 12345 ", False), (" 12345 ", True)],
                         ids=["plain", "spaces", "spaces and the button"])
def test_five_digits_are_the_answer(scan_at, where, typed, button):
    pg, held = _waiting_for(scan_at, where, "digits")
    pg.keyboard.type(typed)
    if button:
        pg.get_by_role("button", name="Look it up").click()
    else:
        pg.keyboard.press("Enter")
    held.wait(2)
    assert held.values("legacy_supplement") == [None, "12345"]
    assert held.sent() == [A, A]


@pytest.mark.parametrize("typed, left", [
    ("1234", "1234"), ("1234567", "1234567"), ("COPY-42", "COPY-42"), ("        ", ""), (" 1234   ", "1234"),
], ids=["four", "seven", "short label", "spaces", "four and spaces"])
def test_anything_else_in_the_five_digit_field_is_refused_on_the_spot(scan_at, where, typed, left):
    pg, held = _waiting_for(scan_at, where, "digits")
    pg.evaluate("window.__toasts = []")
    pg.keyboard.type(typed)
    pg.keyboard.press("Enter")
    held.wait(1)
    five = pg.locator(FIVE)
    expect(five).to_have_value(left)
    expect(five).to_be_focused()
    assert five.evaluate("el => el.checkValidity()") is False
    assert pg.evaluate("window.__toasts") == []


def test_a_short_copy_label_belongs_in_the_barcode_field(scan_at, where):
    pg, held = _waiting_for(scan_at, where, "digits")
    _scan(pg, where, "COPY-42")
    held.wait(2)
    assert held.sent() == [A, "COPY-42"]


def test_a_whole_code_stays_in_the_field_when_the_page_refuses_it_in_lend(scan_at):
    """Changing the mode draws the history over the results, so the card is
    answered after that."""
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    _scan(pg, SCAN, A)
    held.wait(1)
    with pg.expect_response(lambda r: "/api/recent-scans" in r.url):
        pg.get_by_role("button", name="Lend", exact=True).click()
    expect(pg.locator(f"{SCAN['list']} > *")).to_have_count(0)
    held.answer(**_five_for(SCAN, A))
    expect(pg.locator(FIVE)).to_be_visible()
    _settled(pg)
    _refused_by_the_page(pg, held, "Select a borrower first")


def test_a_whole_code_stays_in_the_field_with_no_shelf(scan_at):
    pg, held = _waiting_for(scan_at, FILL, "digits")
    pg.select_option(PICKER[FILL["data"]], "")
    _refused_by_the_page(pg, held, "Choose a shelf location first")


def _refused_by_the_page(pg, held, words):
    pg.evaluate("window.__toasts = []")
    pg.locator(FIVE).focus()
    pg.keyboard.type(EAN)
    pg.keyboard.press("Enter")
    assert _toasts(pg) == [[words, "bg-shelf-error"]]
    expect(pg.locator(FIVE)).to_have_value(EAN)
    held.wait(1)


def test_a_whole_code_replaces_the_digits_of_a_failed_answer(scan_at, where):
    pg, held = _waiting_for(scan_at, where, "digits")
    _answer_card(pg, held, "digits")
    _fail(pg, held, "500")
    expect(pg.locator(FIVE)).to_be_focused()
    pg.keyboard.type(EAN)
    expect(pg.locator(FIVE)).to_have_value(EAN)
    pg.keyboard.press("Enter")
    held.wait(3)
    assert held.sent() == [A, A, EAN]
    assert held.values("legacy_supplement") == [None, "12345", None]


def test_a_code_begun_before_the_card_has_settled_is_not_cut_in_two(scan_at, where):
    """htmx gives the focus 20 ms after the swap, which can be in the middle of a
    scanner's code. A long settle delay makes sure of that order."""
    pg = scan_at(where)
    pg.evaluate("() => { htmx.config.defaultSettleDelay = 1500; }")
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    held.answer(**_five_for(where, A))
    expect(pg.locator(FIVE)).to_be_visible()
    pg.keyboard.type(B[:4])
    assert pg.locator(".htmx-added.scan-result").count() == 1, "the card settled too early"
    _settled(pg)
    pg.keyboard.type(B[4:])
    expect(pg.locator(where["field"])).to_have_value(B)
    expect(pg.locator(FIVE)).to_have_value("")


def test_a_run_of_scans_with_one_older_barcode_loses_none(scan_at, where):
    """Ten codes 60 ms apart; the third needs five digits, and its card takes the
    focus while the rest are being scanned."""
    codes = [str(9780000118100 + n) for n in range(10)]
    pg = scan_at(where)
    held = Held(pg, where)
    pg.focus(where["field"])

    def answer_what_is_out():
        while held.answered < len(held.routes):
            code = held.sent()[held.answered]
            held.answer(**(_five_for(where, code) if code == codes[2] else {}))

    for n, code in enumerate(codes):
        pg.keyboard.type(code)
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(60)
        if n % 2:
            answer_what_is_out()
    for _ in range(200):
        if len(held.routes) == len(codes) and held.answered == len(codes):
            break
        answer_what_is_out()
        pg.wait_for_timeout(50)
    held.wait(len(codes))
    assert held.sent() == codes
    assert held.values("legacy_supplement") == [None] * len(codes)
    expect(pg.locator(FIVE)).to_have_count(1)


def test_the_code_after_the_five_digit_card_goes_through_its_field_whole(scan_at, where):
    """The same run, but the card certainly has the focus when the fifth code comes:
    in the run above it may never get it."""
    codes = [str(9780000118100 + n) for n in range(10)]
    pg = scan_at(where)
    held = Held(pg, where)
    pg.focus(where["field"])
    pg.evaluate("window.__toasts = []")

    def scan(some):
        for code in some:
            pg.keyboard.type(code)
            pg.keyboard.press("Enter")
            pg.wait_for_timeout(60)

    scan(codes[:4])
    for n in range(3):
        held.wait(n + 1)
        held.answer(**(_five_for(where, codes[2]) if n == 2 else {}))
    expect(pg.locator(FIVE)).to_be_focused()
    _settled(pg)
    scan(codes[4:])
    for n in range(3, len(codes)):
        held.wait(n + 1)
        held.answer()
    _shown(pg, where, codes[-1])
    assert held.sent() == codes
    assert held.values("legacy_supplement") == [None] * len(codes)
    assert [t for t in _toasts(pg) if t == TAKEN] == [TAKEN]
    expect(pg.locator(FIVE)).to_have_value("")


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
