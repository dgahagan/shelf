"""E2E: scans made faster than Shelf answers all go out, in order (scan-queue.js).

A USB scanner types a code and sends Enter without waiting for the last reply.
Each test parks the scan requests with a `page.route` handler, types on, and
releases the replies itself, so what is in flight at each step is known. Waits
beside a parked request use `page.wait_for_timeout` (G246). A step that must send
nothing ends with a fixed wait: there is no event to wait for.

The pages, the shelf and the toast recorder come from `test_scan_failures.py`.
"""
import json
import sqlite3
import uuid
from urllib.parse import parse_qs

import pytest
from playwright.sync_api import expect

from app.auth import hash_password
from tests.e2e.conftest import assert_page_clean, attach_page_guard, scoped_connect, template_env
from tests.e2e.test_scan_failures import LOST, PAGES, SIGNED_OUT, _on_scan, _toasts
from tests.e2e.test_scan_failures import scan_at as scan_at, shelf_id as shelf_id, where as where

pytestmark = pytest.mark.e2e

A, B, C = "9780000118001", "9780000118002", "9780000118003"
SCAN = PAGES["scan"]
FILL = PAGES["shelf_fill"]
PICKER = {"scanPage": "#location", "shelfFillPage": "#shelf-fill-location"}


def _seeded(live_server, table, name):
    """The id of a row by name. A serial run shares the server with other files,
    so the row may be there already (G253)."""
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        row = conn.execute(f"SELECT id FROM {table} WHERE name = ?", (name,)).fetchone()
        if row:
            return str(row[0])
        cur = conn.execute(f"INSERT INTO {table} (name) VALUES (?)", (name,))
        conn.commit()
        return str(cur.lastrowid)
    finally:
        conn.close()


def _session(live_server, shelf_id, name):
    """A new Shelf Fill session on the shelf."""
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        session = conn.execute(
            "INSERT INTO fill_sessions (household_id, name, location_id, location_name) "
            "SELECT household_id, ?, id, name FROM locations WHERE id = ?",
            (name, shelf_id)).lastrowid
        conn.commit()
        return session
    finally:
        conn.close()


@pytest.fixture
def other_shelf(live_server, setup_admin):
    return _seeded(live_server, "locations", "Scan Queue Shelf")


class Held:
    """The scan requests of one page, parked until a test answers them."""

    def __init__(self, pg, where):
        self.pg, self.where, self.routes, self.answered = pg, where, [], 0
        # The history is the server's; an old card must not pass for a new one.
        pg.route("**/api/recent-scans**",
                 lambda route: route.fulfill(content_type="text/html", body=""))
        pg.route("**" + where["api"], lambda route: self.routes.append(route))

    def wait(self, n):
        """Exactly n requests have been made, and no more follow."""
        for _ in range(100):
            if len(self.routes) >= n:
                break
            self.pg.wait_for_timeout(50)
        self.pg.wait_for_timeout(300)
        assert len(self.routes) == n, self.sent()

    def values(self, name):
        """What each request carries for one field; None where it is absent."""
        return [parse_qs(r.request.post_data or "", keep_blank_values=True).get(name, [None])[0]
                for r in self.routes]

    def sent(self):
        return self.values("isbn")

    def answer(self, **reply):
        """Answer the oldest parked request, with a card unless told otherwise."""
        route = self.routes[self.answered]
        code = self.sent()[self.answered]
        self.answered += 1
        if not reply:
            reply = {"content_type": "text/html", "body": _card(code)}
        route.fulfill(**reply)


def _card(code):
    return template_env().get_template("fragments/scan_result.html").render(
        status="added", isbn=code, title=f"Book {code}", item_id=7, media_type="book", mode="add")


def _shown(pg, where, code):
    """Wait for the card that answers `code`."""
    expect(pg.locator(f"{where['list']} .scan-result", has_text=f"Book {code}").first).to_be_visible()


def _listed(pg, *codes):
    """The scans listed as not sent, in order; none means the list is hidden."""
    expect(pg.get_by_test_id("scan-queue-codes").locator("li")).to_have_text(list(codes))
    expect(pg.get_by_test_id("scan-queue-failed")).to_be_visible(visible=bool(codes))


def _status(pg, text):
    expect(pg.get_by_test_id("scan-queue-status")).to_have_text(text)


def _scan(pg, where, code):
    pg.focus(where["field"])
    pg.keyboard.type(code)
    pg.keyboard.press("Enter")


# --- Firefox ---

# What Firefox does, for a suite that runs in Chromium: a submit triggered on a form
# while its own submit event is under way is dropped without an error.
_NO_NESTED_SUBMIT = """
let under = null;
window.addEventListener('submit', evt => {
    under = evt.target;
    setTimeout(() => { under = null; }, 0);
}, true);
const dispatch = EventTarget.prototype.dispatchEvent;
EventTarget.prototype.dispatchEvent = function (evt) {
    if (evt.type === 'submit' && this === under) { window.__dropped = true; return true; }
    return dispatch.call(this, evt);
};
"""


@pytest.mark.parametrize("by", ["enter", "button"])
@pytest.mark.firefox
def test_a_scan_does_not_go_out_inside_the_submit_event(scan_at, where, by):
    pg = scan_at(where)
    pg.evaluate("() => {" + _NO_NESTED_SUBMIT + "}")
    held = Held(pg, where)
    if by == "enter":
        _scan(pg, where, A)
        _scan(pg, where, B)
    else:
        for code in (A, B):
            pg.fill(where["field"], code)
            pg.locator("form[data-scan-queue]").get_by_role("button", name="Scan", exact=True).click()
    held.wait(1)
    held.answer()
    _shown(pg, where, A)
    held.wait(2)
    assert held.sent() == [A, B]
    _listed(pg)
    assert not pg.evaluate("window.__dropped")


# --- Nothing is lost while a scan is out ---


@pytest.mark.parametrize("typed_before_reply", [13, 6])
@pytest.mark.firefox
def test_a_second_hardware_scan_is_sent(scan_at, where, typed_before_reply):
    """The field is focused once: a scanner never clicks back into it."""
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    pg.keyboard.type(B[:typed_before_reply])
    if typed_before_reply == 13:
        pg.keyboard.press("Enter")
    held.answer()
    _shown(pg, where, A)
    if typed_before_reply != 13:
        expect(pg.locator(where["field"])).to_have_value(B[:typed_before_reply])
        pg.keyboard.type(B[typed_before_reply:])
        pg.keyboard.press("Enter")
    held.wait(2)
    assert held.sent() == [A, B]


def test_control_two_slow_scans_are_both_sent(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    pg.focus(where["field"])
    for n, code in enumerate((A, B), 1):
        pg.keyboard.type(code)
        pg.keyboard.press("Enter")
        held.wait(n)
        held.answer()
        _shown(pg, where, code)
    assert held.sent() == [A, B]


@pytest.mark.firefox
def test_scans_go_out_one_at_a_time_in_scan_order(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    for code in (A, B, C):
        _scan(pg, where, code)
    for n, code in enumerate((A, B, C), 1):
        held.wait(n)  # the next one waits for this one's answer
        assert held.sent()[-1] == code
        held.answer()
        _shown(pg, where, code)
    held.wait(3)


def test_the_same_barcode_twice_is_two_scans(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    _scan(pg, where, A)
    held.wait(1)
    held.answer()
    held.wait(2)
    assert held.sent() == [A, A]


def test_the_same_barcode_twice_in_a_session_has_two_keys(scan_at, live_server, shelf_id):
    """With one key the server would take the second copy for a repeat."""
    session = _session(live_server, shelf_id, "Two copies")
    pg = scan_at(FILL)
    held = Held(pg, FILL)
    pg.goto(f"{live_server['url']}/shelf-fill?session={session}")
    pg.wait_for_load_state("networkidle")
    _scan(pg, FILL, A)
    _scan(pg, FILL, A)
    held.wait(1)
    held.answer()
    held.wait(2)
    keys = [r.request.headers.get("x-shelf-fill-key") for r in held.routes]
    assert all(keys) and keys[0] != keys[1], keys


# --- A scan keeps the settings it was made with ---


def test_each_scan_carries_its_own_location(scan_at, where, shelf_id, other_shelf):
    pg = scan_at(where)
    held = Held(pg, where)
    picker = PICKER[where["data"]]
    pg.select_option(picker, str(shelf_id))
    _scan(pg, where, A)
    _scan(pg, where, B)
    pg.select_option(picker, other_shelf)
    _scan(pg, where, C)
    for n in (1, 2, 3):
        held.wait(n)
        held.answer()
    assert held.sent() == [A, B, C]
    assert held.values("location_id") == [str(shelf_id), str(shelf_id), other_shelf]


def test_each_scan_carries_its_own_mode(scan_at):
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    _scan(pg, SCAN, A)
    _scan(pg, SCAN, B)
    pg.get_by_role("button", name="Lookup", exact=True).click()
    _scan(pg, SCAN, C)
    for n in (1, 2, 3):
        held.wait(n)
        held.answer()
    assert held.values("mode") == ["add", "add", "lookup"]
    # Lookup disables Default tags, so only the Add scans carry the field (G90).
    assert held.values("tags") == ["", "", None]


def test_each_loan_carries_its_own_borrower(scan_at, live_server, setup_admin):
    first = _seeded(live_server, "borrowers", "Scan Queue Ada")
    second = _seeded(live_server, "borrowers", "Scan Queue Ben")
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    pg.get_by_role("button", name="Lend", exact=True).click()
    picker = pg.locator("select[name=borrower_id]")
    picker.select_option(first)
    _scan(pg, SCAN, A)
    _scan(pg, SCAN, B)
    picker.select_option(second)
    _scan(pg, SCAN, C)
    for n in (1, 2, 3):
        held.wait(n)
        held.answer()
    assert held.values("borrower_id") == [first, first, second]


def test_a_repeated_field_name_keeps_every_value(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    pg.locator(where["field"]).evaluate("""el => ['1', '2', '3'].forEach(v => {
        const i = document.createElement('input');
        i.type = 'hidden'; i.name = 'twice'; i.value = v;
        el.form.appendChild(i);
    })""")
    _scan(pg, where, A)
    held.wait(1)
    assert parse_qs(held.routes[0].request.post_data)["twice"] == ["1", "2", "3"]


# --- What sends nothing ---


def test_enter_twice_is_one_scan(scan_at, where):
    """Many scanners end a code with CR and LF."""
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    pg.keyboard.press("Enter")
    held.wait(1)
    held.answer()
    _shown(pg, where, A)
    held.wait(1)


def test_an_empty_submit_sends_nothing(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, "")
    _scan(pg, where, "   ")
    held.wait(0)
    assert pg.evaluate("window.__toasts") == []
    _scan(pg, where, f" {A} ")
    held.wait(1)
    assert held.sent() == [A]


@pytest.mark.parametrize("where, mode, words", [
    (SCAN, "Lend", "Select a borrower first"),
    (SCAN, "Move", "Select a location first"),
    (FILL, None, "Choose a shelf location first"),
], ids=["lend", "move", "shelf_fill"])
@pytest.mark.firefox
def test_a_refused_scan_stays_in_the_field(scan_at, where, mode, words):
    pg = scan_at(where)
    held = Held(pg, where)
    if mode:
        pg.get_by_role("button", name=mode, exact=True).click()
    else:
        pg.select_option(PICKER[where["data"]], "")
    _scan(pg, where, A)
    assert _toasts(pg) == [[words, "bg-shelf-error"]]
    expect(pg.locator(where["field"])).to_have_value(A)
    held.wait(0)


# --- The end of a request ---


def test_the_next_scan_goes_after_a_500(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    _scan(pg, where, B)
    held.wait(1)
    held.answer(status=500, body="")
    held.wait(2)
    assert _toasts(pg) == [["Scan failed", "bg-shelf-error"]]
    held.answer()
    _shown(pg, where, B)
    assert held.sent() == [A, B]


def test_a_scan_that_never_starts_does_not_hold_up_the_next(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    pg.locator(where["field"]).evaluate(
        "el => el.form.addEventListener('htmx:beforeRequest', e => e.preventDefault(), {once: true})")
    _scan(pg, where, A)
    assert _toasts(pg) == [["Scan failed", "bg-shelf-error"]]
    _scan(pg, where, B)
    held.wait(1)
    assert held.sent() == [B]


def test_a_reply_leaves_the_field_and_the_focus_alone(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    pg.keyboard.type("97800")
    pg.focus("#default-tags")
    held.answer()
    _shown(pg, where, A)
    held.wait(1)
    expect(pg.locator(where["field"])).to_have_value("97800")
    expect(pg.locator("#default-tags")).to_be_focused()


def test_a_scan_refused_for_another_person_holds_back_the_one_behind_it(
        scan_at, where, live_server, second_user):
    """The page was drawn for the first person. A reload would put the code out of
    sight, and the scan behind it would be refused too, with a message of its own."""
    pg = scan_at(where)
    _somebody_else(pg, live_server["url"], second_user)
    held = Held(pg, where)
    _scan(pg, where, A)
    _scan(pg, where, B)
    held.wait(1)
    _fail(pg, held, "409")
    _listed(pg, A, B)
    assert _toasts(pg) == [[OTHER, "bg-shelf-error"]]
    held.wait(1)
    assert pg.evaluate("window.__samePage") is True


def test_a_page_brought_back_from_the_cache_sends_only_new_scans(scan_at, where):
    """The library or the person may have changed while the page was away. The
    events are sent by hand: a headless browser keeps no page in that cache."""
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    _scan(pg, where, B)
    held.wait(1)
    pg.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}))")
    held.answer()
    _shown(pg, where, A)
    held.wait(1)
    pg.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
    _listed(pg, B)
    _scan(pg, where, C)
    held.wait(2)
    assert held.sent() == [A, C]


def test_a_page_brought_back_from_the_cache_reads_the_stored_list_again(scan_at, where):
    """A newer copy of the page, in the same tab, stored a scan while this one was away."""
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    held.answer(status=500, body="")
    _listed(pg, A)
    pg.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}))")
    pg.evaluate("""(code) => {
        const key = Object.keys(sessionStorage).find((k) => k.startsWith('shelf-scan-queue:'));
        const scans = JSON.parse(sessionStorage.getItem(key));
        scans.push(scans[0].map(([n, v]) => [n, n === 'isbn' ? code : v]));
        sessionStorage.setItem(key, JSON.stringify(scans));
    }""", B)
    pg.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
    _listed(pg, A, B)


# --- Scans that were not sent ---


def _fail(pg, held, how):
    """End the oldest parked request without an answer."""
    if how == "500":
        return held.answer(status=500, body="")
    if how == "no_card":
        return held.answer(content_type="text/html", body="<p>Something else</p>")
    if how == "429":
        from starlette.requests import Request

        from app.main import _refusal

        refusal = _refusal(Request({"type": "http", "headers": [(b"hx-request", b"true")]}), 7)
        return held.answer(status=refusal.status_code, headers=dict(refusal.headers), body=refusal.body)
    route = held.routes[held.answered]
    held.answered += 1
    if how == "lost":
        route.abort("failed")
    else:
        route.continue_()  # 401 or 409: the server itself refuses


@pytest.mark.parametrize("how, words", [
    ("500", "Scan failed"),
    ("429", "Too many requests — try again in 7 s"),
    ("lost", LOST),
    ("no_card", "Scan failed"),
], ids=["500", "429", "lost", "no_card"])
def test_a_failed_scan_is_listed_and_the_next_one_goes(scan_at, where, how, words):
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    _scan(pg, where, B)
    held.wait(1)
    _fail(pg, held, how)
    held.wait(2)
    assert _toasts(pg) == [[words, "bg-shelf-error"]]
    _listed(pg, A)
    _status(pg, "1 scan not sent")
    held.answer()
    _shown(pg, where, B)
    assert held.sent() == [A, B]
    _listed(pg, A)


def test_signed_out_the_scan_behind_is_listed_unsent(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    pg.context.clear_cookies()
    _scan(pg, where, A)
    _scan(pg, where, B)
    held.wait(1)
    _fail(pg, held, "401")
    _listed(pg, A, B)
    _status(pg, "2 scans not sent")
    assert _toasts(pg) == [[SIGNED_OUT, "bg-shelf-error"]]
    held.wait(1)


def test_a_scan_that_never_starts_is_listed(scan_at, where):
    """The second time too: a sent-again scan must not pass for a started one,
    or the queue would wait for its end for ever."""
    pg = scan_at(where)
    held = Held(pg, where)
    stop_next = ("el => el.form.addEventListener('htmx:beforeRequest', "
                 "e => e.preventDefault(), {once: true})")
    _scan(pg, where, A)
    held.wait(1)
    _fail(pg, held, "500")
    _listed(pg, A)
    pg.locator(where["field"]).evaluate(stop_next)
    pg.get_by_test_id("scan-queue-resend").click()
    _listed(pg, A)
    held.wait(1)
    pg.get_by_test_id("scan-queue-resend").click()
    held.wait(2)
    assert held.sent() == [A, A]


def test_an_error_card_is_an_answer(scan_at, where):
    card = template_env().get_template("fragments/scan_result.html").render(
        status="error", isbn=A, message="Invalid ISBN", mode="add")
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    held.answer(content_type="text/html", body=card)
    expect(pg.locator(f"{where['list']} [data-scan-status=error]")).to_have_count(1)
    held.wait(1)
    _listed(pg)
    _status(pg, "")


@pytest.mark.firefox
def test_send_again_keeps_the_order_and_the_settings(scan_at, where, shelf_id, other_shelf):
    pg = scan_at(where)
    held = Held(pg, where)
    picker = PICKER[where["data"]]
    pg.select_option(picker, str(shelf_id))
    _scan(pg, where, A)
    _scan(pg, where, B)
    for n in (1, 2):
        held.wait(n)
        _fail(pg, held, "500")
    _listed(pg, A, B)
    _status(pg, "2 scans not sent")
    pg.select_option(picker, other_shelf)
    pg.get_by_test_id("scan-queue-resend").click()
    expect(pg.locator(where["field"])).to_be_focused()
    _listed(pg)
    for n, code in ((3, A), (4, B)):
        held.wait(n)
        held.answer()
        _shown(pg, where, code)
    assert held.sent() == [A, B, A, B]
    assert held.values("location_id") == [str(shelf_id)] * 4
    _listed(pg)
    _status(pg, "")


def test_send_again_goes_behind_a_waiting_scan(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    for code in (A, B, C):
        _scan(pg, where, code)
    held.wait(1)
    _fail(pg, held, "500")
    held.wait(2)
    _status(pg, "1 scan waiting · 1 scan not sent")
    pg.get_by_test_id("scan-queue-resend").click()
    _status(pg, "2 scans waiting")
    for n in (2, 3, 4):
        held.wait(n)
        held.answer()
    assert held.sent() == [A, B, C, A]


def test_a_scan_that_fails_again_is_listed_once(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    _fail(pg, held, "500")
    _listed(pg, A)
    pg.get_by_test_id("scan-queue-resend").click()
    held.wait(2)
    _listed(pg)
    _fail(pg, held, "500")
    _listed(pg, A)
    _status(pg, "1 scan not sent")
    held.wait(2)


def test_send_again_repeats_the_key_of_a_lost_scan(scan_at, live_server, shelf_id):
    """The server may have filed it before the reply was lost."""
    session = _session(live_server, shelf_id, "Lost reply")
    pg = scan_at(FILL)
    held = Held(pg, FILL)
    pg.goto(f"{live_server['url']}/shelf-fill?session={session}")
    pg.wait_for_load_state("networkidle")
    _scan(pg, FILL, A)
    held.wait(1)
    _fail(pg, held, "lost")
    _listed(pg, A)
    pg.get_by_test_id("scan-queue-resend").click()
    held.wait(2)
    keys = [r.request.headers.get("x-shelf-fill-key") for r in held.routes]
    assert keys[0] and keys[0] == keys[1], keys


def _open_session(scan_at, live_server, shelf_id, name):
    session = _session(live_server, shelf_id, name)
    pg = scan_at(FILL)
    held = Held(pg, FILL)
    pg.goto(f"{live_server['url']}/shelf-fill?session={session}")
    pg.wait_for_load_state("networkidle")
    return pg, held


def _keys(held):
    return [r.request.headers.get("x-shelf-fill-key") for r in held.routes]


def test_two_quick_scans_keep_their_own_keys_when_the_first_is_lost(scan_at, live_server, shelf_id):
    """The second is another copy, so it must not pass for a repeat of the first."""
    pg, held = _open_session(scan_at, live_server, shelf_id, "Two copies, one lost")
    _scan(pg, FILL, A)
    _scan(pg, FILL, A)
    held.wait(1)
    _fail(pg, held, "lost")
    held.wait(2)
    held.answer()
    _listed(pg, A)
    pg.get_by_test_id("scan-queue-resend").click()
    held.wait(3)
    first, second, again = _keys(held)
    assert first and second and first != second and again == first, _keys(held)


@pytest.mark.parametrize("how", ["lost", "500", "no_card"])
def test_a_rescan_of_a_lost_scan_and_send_again_share_its_key(scan_at, live_server, shelf_id, how):
    """The server may have filed the lost one, so all three are one filing."""
    pg, held = _open_session(scan_at, live_server, shelf_id, f"Rescan {how}")
    _scan(pg, FILL, A)
    held.wait(1)
    _fail(pg, held, how)
    _listed(pg, A)
    _scan(pg, FILL, A)
    held.wait(2)
    held.answer()
    _shown(pg, FILL, A)
    pg.get_by_test_id("scan-queue-resend").click()
    held.wait(3)
    assert _keys(held)[0] and len(set(_keys(held))) == 1, _keys(held)


def test_scans_read_back_after_a_reload_each_get_a_new_key(scan_at, live_server, shelf_id):
    pg, held = _open_session(scan_at, live_server, shelf_id, "Reloaded")
    _scan(pg, FILL, A)
    _scan(pg, FILL, A)
    held.wait(1)
    pg.reload()
    _listed(pg, A, A)
    pg.get_by_test_id("scan-queue-resend").click()
    held.wait(2)
    held.answered = 1  # the reload ended the first request
    _fail(pg, held, "lost")
    held.wait(3)
    keys = _keys(held)
    assert all(keys) and len(set(keys)) == 3, keys


def test_discard_sends_nothing(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    _fail(pg, held, "500")
    _listed(pg, A)
    pg.get_by_test_id("scan-queue-discard").click()
    expect(pg.locator(where["field"])).to_be_focused()
    _listed(pg)
    _status(pg, "")
    held.wait(1)


def test_the_scan_that_is_out_is_not_counted_as_waiting(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    _status(pg, "")
    _scan(pg, where, B)
    _status(pg, "1 scan waiting")
    _scan(pg, where, C)
    _status(pg, "2 scans waiting")


def test_the_list_fits_the_card_at_every_width(scan_at, where):
    """A long code wraps, and on Scan the list is not squeezed into the barcode's
    third of the card, which would not scroll sideways either."""
    pg = scan_at(where)
    pg.route("**" + where["api"], lambda route: route.fulfill(status=500, body=""))
    codes = (A, B, C, "9" * 60)
    for code in codes:
        _scan(pg, where, code)
    _listed(pg, *codes)
    _assert_box_fits(pg)


def _assert_box_fits(pg, widths=(390, 640, 1280)):
    for width in widths:
        pg.set_viewport_size({"width": width, "height": 900})
        got = pg.get_by_test_id("scan-queue-failed").evaluate("""el => {
            const box = el.getBoundingClientRect(), form = el.closest('form').getBoundingClientRect();
            const parts = [...el.querySelectorAll('*')];
            return {page: document.documentElement.scrollWidth, view: document.documentElement.clientWidth,
                    beside: form.width - box.width,
                    cut: parts.filter(p => p.scrollWidth > p.clientWidth + 1
                                           || p.getBoundingClientRect().right > box.right).length};
        }""")
        assert got["page"] <= got["view"], (width, got)
        assert got["cut"] == 0, (width, got)
        assert got["beside"] <= 60, (width, got)  # the card's own padding and border


def _list_many(pg, where, codes):
    """List `codes` as unsent: the stored scan of the page's own first code, repeated."""
    pg.evaluate("""([key, codes]) => {
        const scan = JSON.parse(sessionStorage.getItem(key))[0];
        sessionStorage.setItem(key, JSON.stringify(
            codes.map(code => scan.map(([n, v]) => [n, n === 'isbn' ? code : v]))));
    }""", [_key(pg, where), codes])
    pg.reload()
    pg.wait_for_load_state("networkidle")
    _listed(pg, *codes)


@pytest.mark.parametrize("width, height", [(1280, 800), (390, 844)], ids=["desktop", "phone"])
def test_a_long_list_does_not_move_send_again(scan_at, where, width, height):
    pg = scan_at(where)
    pg.set_viewport_size({"width": width, "height": height})
    held = Held(pg, where)
    _fail_one(pg, held, where, A)
    resend, codes = pg.get_by_test_id("scan-queue-resend"), pg.get_by_test_id("scan-queue-codes")
    top = "el => el.getBoundingClientRect().top + window.scrollY"
    tops = []
    for count in (1, 22):
        _list_many(pg, where, [str(9780000118001 + n) for n in range(count)])
        expect(resend).to_be_visible()
        tops.append(resend.evaluate(top))
    assert tops[0] == tops[1]
    got = codes.evaluate("el => [el.getBoundingClientRect().height, el.scrollHeight, el.clientHeight]")
    assert got[0] <= 192 and got[1] > got[2], got
    button, box = resend.bounding_box(), codes.bounding_box()
    assert button["y"] + button["height"] <= box["y"], (button, box)


# --- Unsent scans are kept over a reload ---


def _stored(pg):
    """This tab's stored queues: the barcodes under each key."""
    entries = pg.evaluate("""() => Object.keys(sessionStorage)
        .filter(k => k.startsWith('shelf-scan-queue:'))
        .map(k => [k, sessionStorage.getItem(k)])""")
    return {key: [dict(fields)["isbn"] for fields in json.loads(text)] for key, text in entries}


def _key(pg, where):
    owner = pg.locator("form[data-scan-queue]").get_attribute("data-scan-owner")
    return f"shelf-scan-queue:{owner}:{where['api']}"


def _fail_one(pg, held, where, code):
    """A scan that ends up in the list."""
    n = len(held.routes) + 1
    _scan(pg, where, code)
    held.wait(n)
    _fail(pg, held, "500")
    _listed(pg, code)


def _sign_in(pg, base, creds, path):
    """Sign in again in the same tab, so sessionStorage is the one from before."""
    pg.context.clear_cookies()
    pg.goto(f"{base}/login")
    _fill_sign_in(pg, base, creds)
    pg.goto(base + path)
    pg.wait_for_load_state("networkidle")


def _fill_sign_in(pg, base, creds):
    pg.fill("input[name=username]", creds["username"])
    pg.fill("input[name=password]", creds["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{base}/", timeout=10_000)


@pytest.fixture
def second_user(live_server, setup_admin):
    """Another member of the same library."""
    creds = {"username": f"scan_queue_{uuid.uuid4().hex[:8]}", "password": "Scan-queue-pass-1"}
    db_path = live_server["data_dir"] / "shelf.db"
    conn = scoped_connect(db_path)
    try:
        user_id = conn.execute(
            "INSERT INTO users (username, password, display_name, role) VALUES (?, ?, 'Second', 'editor') "
            "RETURNING id", (creds["username"], hash_password(creds["password"]))).fetchone()[0]
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'member')",
                     (user_id,))
        conn.commit()
    finally:
        conn.close()
    yield creds
    conn = scoped_connect(db_path)
    try:
        conn.execute("DELETE FROM household_members WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def test_unsent_scans_are_listed_after_a_reload(scan_at, where, shelf_id, other_shelf):
    """One failed, one out and one waiting: listed in that order, and none is
    sent until Send again."""
    pg = scan_at(where)
    held = Held(pg, where)
    picker = PICKER[where["data"]]
    pg.select_option(picker, str(shelf_id))
    _fail_one(pg, held, where, A)
    _scan(pg, where, B)
    _scan(pg, where, C)
    held.wait(2)
    # Stored while the request is still out, not only when the reload ends it.
    assert _stored(pg) == {_key(pg, where): [A, B, C]}
    pg.reload()
    pg.wait_for_load_state("networkidle")
    held.answered = 2  # the reload dropped the second request
    _listed(pg, A, B, C)
    _status(pg, "3 scans not sent")
    held.wait(2)
    pg.select_option(picker, other_shelf)
    pg.get_by_test_id("scan-queue-resend").click()
    for n in (3, 4, 5):
        held.wait(n)
        held.answer()
    assert held.sent() == [A, B, A, B, C]
    assert held.values("location_id") == [str(shelf_id)] * 5
    _listed(pg)
    expect(pg.locator(".htmx-request")).to_have_count(0)
    assert _stored(pg) == {}


def test_discard_forgets_the_stored_scans(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _fail_one(pg, held, where, A)
    pg.get_by_test_id("scan-queue-discard").click()
    assert _stored(pg) == {}
    pg.reload()
    pg.wait_for_load_state("networkidle")
    _listed(pg)


def test_a_failed_scan_survives_signing_in_again(scan_at, where, live_server, setup_admin):
    pg = scan_at(where)
    pg.context.clear_cookies()
    _scan(pg, where, A)  # the server refuses it: 401
    _listed(pg, A)
    _sign_in(pg, live_server["url"], setup_admin, where["path"])
    _listed(pg, A)


def test_another_person_in_the_same_tab_does_not_see_them(
        scan_at, where, live_server, setup_admin, second_user):
    pg = scan_at(where)
    held = Held(pg, where)
    _fail_one(pg, held, where, A)
    _sign_in(pg, live_server["url"], second_user, where["path"])
    expect(pg.locator(where["field"])).to_be_visible()
    _listed(pg)
    _status(pg, "")
    _sign_in(pg, live_server["url"], setup_admin, where["path"])
    _listed(pg, A)


def test_another_librarys_scans_stay_stored_and_unseen(scan_at, where):
    pg = scan_at(where)
    library, rest = _key(pg, where).removeprefix("shelf-scan-queue:").split(":", 1)
    other = f"shelf-scan-queue:{int(library) + 1000}:{rest}"
    text = json.dumps([[["isbn", B]]])
    pg.evaluate("([k, v]) => sessionStorage.setItem(k, v)", [other, text])
    pg.reload()
    pg.wait_for_load_state("networkidle")
    _listed(pg)
    held = Held(pg, where)
    _fail_one(pg, held, where, A)
    pg.get_by_test_id("scan-queue-discard").click()
    assert _stored(pg) == {other: [B]}


def test_the_scan_pages_list_is_not_shown_on_shelf_fill(scan_at, live_server):
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    _fail_one(pg, held, SCAN, A)
    pg.goto(live_server["url"] + FILL["path"])
    pg.wait_for_load_state("networkidle")
    expect(pg.locator(FILL["field"])).to_be_visible()
    _listed(pg)
    pg.goto(live_server["url"] + SCAN["path"])
    pg.wait_for_load_state("networkidle")
    _listed(pg, A)


_WRITES_REFUSED = """
Storage.prototype.setItem = function () {
    throw new DOMException('The quota has been exceeded.', 'QuotaExceededError');
};
"""
_NO_STORAGE = "Object.defineProperty(window, 'sessionStorage', { configurable: true, value: null });"


@pytest.mark.parametrize("script", [_WRITES_REFUSED, _NO_STORAGE], ids=["writes", "missing"])
def test_without_storage_scans_are_still_sent_and_listed(scan_at, where, live_server, script):
    pg = scan_at(where)
    pg.add_init_script(script)
    pg.reload()
    pg.wait_for_load_state("networkidle")
    held = Held(pg, where)
    _scan(pg, where, A)
    _scan(pg, where, B)
    held.wait(1)
    held.answer()
    _shown(pg, where, A)
    held.wait(2)
    _fail(pg, held, "500")
    _listed(pg, B)
    # Nothing is said about storage: the only error is the 500's.
    assert [t for t in _toasts(pg) if t[1] == "bg-shelf-error"] == [["Scan failed", "bg-shelf-error"]]


@pytest.mark.parametrize("text, kept", [
    ("{not json", []),
    ('{"isbn": "1"}', []),
    ("null", []),
    (json.dumps([1, "x", None, [["isbn"]], [["mode", "add"]], [["isbn", 5]], [["isbn", ""]],
                 [["isbn", A, "more"]], [["isbn", B], "x"]]), []),
    (json.dumps([None, [["isbn", A]], [["isbn", 5]]]), [A]),
], ids=["not_json", "not_a_list", "null", "no_scans", "one_good"])
def test_a_corrupt_entry_is_dropped(scan_at, where, text, kept):
    pg = scan_at(where)
    pg.evaluate("([k, v]) => sessionStorage.setItem(k, v)", [_key(pg, where), text])
    pg.reload()
    pg.wait_for_load_state("networkidle")
    expect(pg.locator(where["field"])).to_be_visible()
    _listed(pg, *kept)
    _status(pg, "1 scan not sent" if kept else "")


# --- Signed out: the line beside the list ---

KEPT = "You are signed out. Sign in, then open this page again and choose Send again. Your scans are kept."
NOT_KEPT = "You are signed out. Sign in in the new tab, then come back to this one and choose Send again."
OTHER = "This page is open for another person or library. Nothing was saved."
# With no unsent scan on the page. Beside one, a reload can lose it.
OTHER_RELOAD = OTHER + " Reload the page to go on as you are now."
# Room for the reading-as reload's own marker, but not for the list.
_MARKER_ONLY = """
const setItem = Storage.prototype.setItem;
Storage.prototype.setItem = function (key, value) {
    if (key.startsWith('shelf-scan-queue:')) throw new DOMException('Full.', 'QuotaExceededError');
    return setItem.call(this, key, value);
};
"""


def _line(pg):
    return pg.get_by_test_id("scan-queue-signed-out")


def _elsewhere(pg):
    """The block for scans refused because the page is another person's."""
    return pg.get_by_test_id("scan-queue-elsewhere")


def _signed_out_scan(pg, held, where, code):
    """A scan the server refuses because nobody is signed in."""
    n = len(held.routes) + 1
    pg.context.clear_cookies()
    _scan(pg, where, code)
    held.wait(n)
    _fail(pg, held, "401")
    expect(_line(pg)).to_be_visible()


def _without_storage(pg, script):
    pg.add_init_script(script)
    pg.reload()
    pg.wait_for_load_state("networkidle")


def _tab_from(pg, link):
    """Click a link that opens a new tab, guarded from its first request."""
    pg.context.once("page", attach_page_guard)
    with pg.context.expect_page() as opened:
        link.click()
    tab = opened.value
    tab.wait_for_url("**/login")
    return tab


def _sign_in_beside(pg, base, creds):
    """Sign in through the list's link, in the tab it opens."""
    tab = _tab_from(pg, pg.get_by_test_id("scan-queue-sign-in"))
    _fill_sign_in(tab, base, creds)
    assert_page_clean(tab)
    tab.close()


def _sign_in_again(pg, base, creds):
    """Sign in in a tab of its own, for when the list has no link."""
    pg.context.clear_cookies()
    tab = attach_page_guard(pg.context.new_page())
    tab.goto(f"{base}/login")
    _fill_sign_in(tab, base, creds)
    assert_page_clean(tab)
    tab.close()


def _somebody_else(pg, base, creds):
    """Another person signs in in a tab beside this page, which stays as it is."""
    _sign_in_again(pg, base, creds)
    pg.evaluate("window.__samePage = true; window.__toasts = []")


def _send_again(pg):
    pg.evaluate("window.__toasts = []")
    pg.get_by_test_id("scan-queue-resend").click()


def test_the_signed_out_line_follows_the_answers(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _fail_one(pg, held, where, A)
    expect(_line(pg)).to_be_hidden()

    _signed_out_scan(pg, held, where, B)
    expect(_line(pg).locator("p:visible")).to_have_text([KEPT])
    line, box, button = (pg.get_by_test_id(name).bounding_box() for name in (
        "scan-queue-signed-out", "scan-queue-failed", "scan-queue-resend"))
    assert box["y"] <= line["y"] and line["y"] + line["height"] <= button["y"], (box, line, button)

    _scan(pg, where, C)
    held.wait(3)
    _fail(pg, held, "lost")
    _listed(pg, A, B, C)
    expect(_line(pg)).to_be_visible()

    _scan(pg, where, "9780000118004")
    held.wait(4)
    held.answer()
    _shown(pg, where, "9780000118004")
    _listed(pg, A, B, C)
    expect(_line(pg)).to_be_hidden()

    _signed_out_scan(pg, held, where, "9780000118005")
    _scan(pg, where, "9780000118006")
    held.wait(6)
    _fail(pg, held, "500")
    _listed(pg, A, B, C, "9780000118005", "9780000118006")
    expect(_line(pg)).to_be_hidden()


def test_the_box_fits_the_card_with_the_signed_out_line(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _signed_out_scan(pg, held, where, "9" * 60)
    _assert_box_fits(pg)


def test_signing_in_through_the_link_brings_the_scans_back(scan_at, where, live_server, setup_admin):
    pg = scan_at(where)
    held = Held(pg, where)
    _signed_out_scan(pg, held, where, A)
    _scan(pg, where, B)
    held.wait(2)
    _fail(pg, held, "401")
    _listed(pg, A, B)
    pg.get_by_test_id("scan-queue-sign-in").click()
    pg.wait_for_url("**/login")
    assert len(pg.context.pages) == 1
    _fill_sign_in(pg, live_server["url"], setup_admin)
    pg.goto(live_server["url"] + where["path"])
    pg.wait_for_load_state("networkidle")
    _listed(pg, A, B)
    expect(_line(pg)).to_be_hidden()
    held.wait(2)
    _send_again(pg)
    for n, code in ((3, A), (4, B)):
        held.wait(n)
        held.answer()
        _shown(pg, where, code)
    assert held.sent() == [A, B, A, B]
    _listed(pg)


@pytest.mark.parametrize("script", [_WRITES_REFUSED, _NO_STORAGE], ids=["writes", "missing"])
def test_without_storage_the_link_opens_a_new_tab(scan_at, where, live_server, setup_admin, script):
    pg = scan_at(where)
    _without_storage(pg, script)
    held = Held(pg, where)
    _signed_out_scan(pg, held, where, A)
    expect(_line(pg).locator("p:visible")).to_have_text([NOT_KEPT])
    _sign_in_beside(pg, live_server["url"], setup_admin)
    _listed(pg, A)
    held.wait(1)
    _send_again(pg)
    held.wait(2)
    held.answer()
    _shown(pg, where, A)
    assert held.sent() == [A, A]
    _listed(pg)


def test_send_again_delivers_only_for_the_same_person(scan_at, where, live_server, setup_admin, second_user):
    """Nothing asks first: each time the server judges who is signed in now."""
    pg = scan_at(where)
    _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, where)
    _signed_out_scan(pg, held, where, A)

    def refused(how, words, block):
        n = len(held.routes) + 1
        _send_again(pg)
        expect(pg.locator(where["field"])).to_be_focused()
        held.wait(n)
        _fail(pg, held, how)
        _listed(pg, A)
        assert _toasts(pg) == [[words, "bg-shelf-error"]]
        expect(_line(pg)).to_be_visible(visible=block == "signed out")
        expect(_elsewhere(pg)).to_be_visible(visible=block == "elsewhere")
        expect(pg.locator(where["field"])).to_be_focused()

    refused("401", SIGNED_OUT, "signed out")
    _sign_in_beside(pg, live_server["url"], second_user)
    refused("409", OTHER, "elsewhere")
    _sign_in_again(pg, live_server["url"], setup_admin)
    refused("500", "Scan failed", None)
    _send_again(pg)
    held.wait(5)
    held.answer()
    _shown(pg, where, A)
    _listed(pg)


def test_someone_elses_scan_is_refused_and_listed_too(scan_at, where, live_server, setup_admin, second_user):
    """The page cannot know who holds the scanner, so the new scan joins the list."""
    pg = scan_at(where)
    _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, where)
    _signed_out_scan(pg, held, where, A)
    _sign_in_beside(pg, live_server["url"], second_user)
    _scan(pg, where, B)
    held.wait(2)
    _fail(pg, held, "409")
    _listed(pg, A, B)
    expect(_line(pg)).to_be_hidden()
    pg.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
    _send_again(pg)
    held.wait(3)
    _fail(pg, held, "409")
    _listed(pg, A, B)
    assert _toasts(pg) == [[OTHER, "bg-shelf-error"]]
    _sign_in_again(pg, live_server["url"], setup_admin)
    _send_again(pg)
    for n, code in ((4, A), (5, B)):
        held.wait(n)
        held.answer()
        _shown(pg, where, code)
    _listed(pg)


def _refuses_the_second_person(pg, held, sent):
    """Send again files nothing for them: the server refuses the one request."""
    _send_again(pg)
    held.wait(sent + 1)
    _fail(pg, held, "409")
    _listed(pg, A)
    assert _toasts(pg) == [[OTHER, "bg-shelf-error"]]
    held.wait(sent + 1)


def test_send_again_is_refused_after_a_signed_out_camera_scan(scan_at, where, live_server, second_user):
    """The listed scan failed for another reason; only the camera saw the 401."""
    pg = scan_at(where)
    _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, where)
    _fail_one(pg, held, where, A)
    pg.context.clear_cookies()
    pg.unroute("**" + where["api"])
    _on_scan(pg, where)
    pg.route("**" + where["api"], lambda route: held.routes.append(route))
    tab = _tab_from(pg, pg.get_by_test_id("overlay-sign-in"))
    _fill_sign_in(tab, live_server["url"], second_user)
    assert_page_clean(tab)
    tab.close()
    pg.locator('[x-show="scanPaused"]').get_by_role("button", name="Scan Next").click()
    _refuses_the_second_person(pg, held, 1)


def test_send_again_is_refused_after_a_signed_out_pick(scan_at, where, live_server, second_user):
    card = template_env().get_template("fragments/scan_result.html").render(
        status="legacy_ambiguous", isbn=B, mode="add", media_type="book", scan_action=where["api"],
        legacy_candidates=[{"isbn13": B, "isbn10": "0000194026", "title": "Dune", "authors": "Frank Herbert"}])
    pg = scan_at(where)
    held = Held(pg, where)
    _fail_one(pg, held, where, A)
    _scan(pg, where, B)
    held.wait(2)
    held.answer(content_type="text/html", body=card)
    pick = pg.locator(f"{where['list']} [data-scan-status=legacy_ambiguous] form button[type=submit]").first
    expect(pick).to_be_visible()
    expect(pg.locator(".htmx-added")).to_have_count(0)  # htmx has bound the pick (G189)
    pg.context.clear_cookies()
    pick.click()
    held.wait(3)
    with pg.expect_response(lambda r: r.request.method == "POST" and r.status == 401):
        _fail(pg, held, "401")
    _sign_in_again(pg, live_server["url"], second_user)
    expect(_line(pg)).to_be_hidden()  # the list is stored, so the line is about its own scans
    _refuses_the_second_person(pg, held, 3)


def test_two_clicks_on_send_again_send_each_scan_once(scan_at, where, live_server, setup_admin):
    pg = scan_at(where)
    _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, where)
    _signed_out_scan(pg, held, where, A)
    _sign_in_beside(pg, live_server["url"], setup_admin)
    pg.get_by_test_id("scan-queue-resend").evaluate("el => { el.click(); el.click(); }")
    held.wait(2)
    held.answer()
    _shown(pg, where, A)
    held.wait(2)
    _listed(pg)


@pytest.fixture
def reader(live_server, setup_admin):
    """A managed reader of the admin's."""
    db_path = live_server["data_dir"] / "shelf.db"
    conn = scoped_connect(db_path)
    try:
        admin = conn.execute("SELECT id FROM users WHERE username = ?", (setup_admin["username"],)).fetchone()[0]
        reader_id = conn.execute(
            "INSERT INTO users (username, password, display_name, role, managed) "
            "VALUES (?, ?, 'Queue Reader', 'viewer', 1) RETURNING id",
            (f"~reader-{uuid.uuid4().hex[:8]}", hash_password("unused-pass-1"))).fetchone()[0]
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'viewer')",
                     (reader_id,))
        conn.execute("INSERT INTO reader_guardians (reader_id, guardian_id, household_id) VALUES (?, ?, 1)",
                     (reader_id, admin))
        conn.commit()
    finally:
        conn.close()
    yield reader_id
    conn = scoped_connect(db_path)
    try:
        conn.execute("DELETE FROM reader_guardians WHERE reader_id = ?", (reader_id,))
        conn.execute("DELETE FROM household_members WHERE user_id = ?", (reader_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (reader_id,))
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("script", [_WRITES_REFUSED, _MARKER_ONLY], ids=["writes", "marker_only"])
def test_a_list_in_memory_survives_the_reader_check(scan_at, where, live_server, setup_admin, reader, script):
    """Signing in again ends reading as someone, and the page would reload for that."""
    pg = scan_at(where)
    base = live_server["url"]
    pg.context.add_cookies([{"name": "shelf_reading_as", "value": str(reader), "url": base}])
    _without_storage(pg, script)
    assert _key(pg, where).split(":")[3] == str(reader)
    held = Held(pg, where)
    _signed_out_scan(pg, held, where, A)
    _sign_in_beside(pg, base, setup_admin)
    pg.evaluate("window.__samePage = true")
    back = "document.dispatchEvent(new Event('visibilitychange'))"
    pg.evaluate(back)
    pg.wait_for_timeout(500)
    assert pg.evaluate("window.__samePage") is True
    _send_again(pg)
    held.wait(2)
    _fail(pg, held, "409")
    _listed(pg, A)
    assert _toasts(pg) == [[OTHER, "bg-shelf-error"]]
    if script is _MARKER_ONLY:
        # With nothing left to lose, the page is drawn again as before.
        pg.get_by_test_id("scan-queue-discard").click()
        with pg.expect_navigation():
            pg.evaluate(back)


def _pick_shelf(pg, where):
    """Shelf Fill needs a shelf; a reload may have dropped it."""
    if where is FILL and not pg.locator("#shelf-fill-location").input_value():
        pg.select_option("#shelf-fill-location", index=1)
        expect(pg.locator(".htmx-added")).to_have_count(0)


def _drawn_for_a_reader(pg, base, creds, reader, script=None):
    """A page drawn for the reader, then a new sign-in, which ends reading as them."""
    pg.context.add_cookies([{"name": "shelf_reading_as", "value": str(reader), "url": base}])
    if script:
        pg.add_init_script(script)
    pg.reload()
    pg.wait_for_load_state("networkidle")
    _sign_in_again(pg, base, creds)
    pg.evaluate("window.__samePage = true; window.__toasts = []")


def test_a_scan_refused_for_another_reader_joins_a_list_in_memory(
        scan_at, where, live_server, setup_admin, reader):
    """The server's 409 asks for a reload, which would lose the list."""
    pg = scan_at(where)
    _drawn_for_a_reader(pg, live_server["url"], setup_admin, reader, _WRITES_REFUSED)
    held = Held(pg, where)
    _scan(pg, where, A)
    held.wait(1)
    with pg.expect_response(lambda r: r.request.method == "POST" and r.status == 409):
        _fail(pg, held, "409")
    assert _toasts(pg) == [[OTHER, "bg-shelf-error"]]
    _listed(pg, A)
    _refuses_the_second_person(pg, held, 1)
    assert pg.evaluate("window.__samePage") is True


def _overlay(pg):
    return pg.locator('[x-show="scanPaused"]')


def test_a_camera_scan_refused_for_another_reader_keeps_a_list_in_memory(
        scan_at, where, live_server, setup_admin, reader):
    pg = scan_at(where)
    _drawn_for_a_reader(pg, live_server["url"], setup_admin, reader, _WRITES_REFUSED)
    held = Held(pg, where)
    _pick_shelf(pg, where)
    _fail_one(pg, held, where, A)
    pg.unroute("**" + where["api"])
    _on_scan(pg, where)
    expect(_overlay(pg).get_by_text(OTHER, exact=True)).to_be_visible()
    expect(pg.get_by_test_id("overlay-sign-in")).to_be_hidden()
    _listed(pg, A)
    expect(_elsewhere(pg)).to_be_visible()
    assert pg.evaluate("window.__samePage") is True


@pytest.mark.parametrize("camera", [False, True], ids=["typed", "camera"])
def test_a_scan_refused_for_another_reader_keeps_the_page_with_storage_too(
        scan_at, where, live_server, setup_admin, reader, camera):
    pg = scan_at(where)
    _drawn_for_a_reader(pg, live_server["url"], setup_admin, reader)
    _pick_shelf(pg, where)
    if camera:
        _on_scan(pg, where)
        expect(_overlay(pg).get_by_text(OTHER_RELOAD, exact=True)).to_be_visible()
        _listed(pg)  # the camera has no list
    else:
        _scan(pg, where, A)
        assert _toasts(pg) == [[OTHER, "bg-shelf-error"]]
        _listed(pg, A)
        assert _stored(pg) == {_key(pg, where): [A]}
    assert pg.evaluate("window.__samePage") is True


def test_the_overlays_link_opens_a_new_tab_too(scan_at):
    pg = scan_at(SCAN)
    _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, SCAN)
    _signed_out_scan(pg, held, SCAN, A)
    pg.unroute("**" + SCAN["api"])
    _on_scan(pg, SCAN)
    tab = _tab_from(pg, pg.get_by_test_id("overlay-sign-in"))
    assert_page_clean(tab)
    tab.close()
    _listed(pg, A)


def test_a_page_brought_back_from_the_cache_drops_the_signed_out_line(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _signed_out_scan(pg, held, where, A)
    pg.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}))")
    pg.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
    expect(_line(pg)).to_be_hidden()
    _listed(pg, A)


def test_the_sign_in_link_is_reached_with_tab(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _signed_out_scan(pg, held, where, A)
    expect(pg.locator(where["field"])).to_be_focused()
    link = pg.get_by_test_id("scan-queue-sign-in")
    for _ in range(40):
        pg.keyboard.press("Tab")
        if link.evaluate("el => el === document.activeElement"):
            break
    expect(link).to_be_focused()
    pg.keyboard.press("Enter")
    pg.wait_for_url("**/login")


# --- Another request on the page is refused while scans are not sent ---


def _search_by_title(pg, shelf):
    pg.locator("#title-search-input").press_sequentially("dune")


def _change_shelf(pg, shelf):
    pg.select_option("#shelf-fill-location", shelf)


def _start_session(pg, shelf):
    pg.fill("#fill-start-name", "Refused session")
    pg.select_option("#fill-start-location", shelf)
    pg.get_by_test_id("fill-session-start").locator("button[type=submit]").click()


ANOTHER_REQUEST = pytest.mark.parametrize("where, act", [
    (SCAN, _search_by_title), (FILL, _change_shelf), (FILL, _start_session),
], ids=["title_search", "shelf_change", "session_form"])


def _refused_elsewhere(pg, act, shelf, status):
    """Do something other than a scan, and wait for the server to refuse it."""
    pg.evaluate("window.__samePage = true; window.__toasts = []")
    with pg.expect_response(lambda r: r.status == status):
        act(pg, shelf)


@ANOTHER_REQUEST
def test_signed_out_elsewhere_the_page_keeps_scans_only_in_memory(
        scan_at, live_server, setup_admin, other_shelf, where, act):
    pg = scan_at(where)
    _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, where)
    _fail_one(pg, held, where, A)
    pg.context.clear_cookies()
    _refused_elsewhere(pg, act, other_shelf, 401)
    assert _toasts(pg) == [[SIGNED_OUT, "bg-shelf-error"]]
    assert pg.evaluate("window.__samePage") is True
    _listed(pg, A)
    expect(_line(pg).locator("p:visible")).to_have_text([NOT_KEPT])
    _sign_in_beside(pg, live_server["url"], setup_admin)
    held.wait(1)
    _send_again(pg)
    held.wait(2)
    held.answer()
    _shown(pg, where, A)
    assert held.sent() == [A, A]
    _listed(pg)


@ANOTHER_REQUEST
def test_signed_out_elsewhere_the_page_goes_to_sign_in_when_the_list_is_stored(
        scan_at, live_server, setup_admin, other_shelf, where, act):
    pg = scan_at(where)
    held = Held(pg, where)
    _fail_one(pg, held, where, A)
    pg.context.clear_cookies()
    act(pg, other_shelf)
    pg.wait_for_url("**/login")
    _fill_sign_in(pg, live_server["url"], setup_admin)
    pg.goto(live_server["url"] + where["path"])
    pg.wait_for_load_state("networkidle")
    _listed(pg, A)
    held.wait(1)


def test_signed_out_elsewhere_with_nothing_unsent_the_page_goes_to_sign_in(scan_at, other_shelf):
    pg = scan_at(SCAN)
    _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, SCAN)
    _scan(pg, SCAN, A)
    held.wait(1)
    held.answer()
    _shown(pg, SCAN, A)
    pg.context.clear_cookies()
    _search_by_title(pg, other_shelf)
    pg.wait_for_url("**/login")


def test_a_form_refused_for_another_reader_keeps_a_list_in_memory(
        scan_at, live_server, setup_admin, reader, other_shelf):
    pg = scan_at(FILL)
    _drawn_for_a_reader(pg, live_server["url"], setup_admin, reader, _WRITES_REFUSED)
    held = Held(pg, FILL)
    _fail_one(pg, held, FILL, A)
    _refused_elsewhere(pg, _start_session, other_shelf, 409)
    assert _toasts(pg) == [[OTHER, "bg-shelf-error"]]
    assert pg.evaluate("window.__samePage") is True
    _listed(pg, A)
    expect(_line(pg)).to_be_hidden()  # somebody is signed in
    expect(_elsewhere(pg)).to_be_visible()
    _refuses_the_second_person(pg, held, 1)


def test_a_form_refused_for_another_reader_keeps_the_page_with_storage_too(
        scan_at, live_server, setup_admin, reader, other_shelf):
    """And the list is there after a reload, for its own reader only."""
    pg = scan_at(FILL)
    base = live_server["url"]
    _drawn_for_a_reader(pg, base, setup_admin, reader)
    held = Held(pg, FILL)
    _fail_one(pg, held, FILL, A)
    _refused_elsewhere(pg, _start_session, other_shelf, 409)
    assert _toasts(pg) == [[OTHER, "bg-shelf-error"]]
    assert pg.evaluate("window.__samePage") is True
    _listed(pg, A)
    pg.reload()
    pg.wait_for_load_state("networkidle")
    _listed(pg)
    pg.context.add_cookies([{"name": "shelf_reading_as", "value": str(reader), "url": base}])
    pg.reload()
    pg.wait_for_load_state("networkidle")
    _listed(pg, A)
    held.wait(1)


@pytest.mark.parametrize("where, act", [(SCAN, _search_by_title), (FILL, _change_shelf)],
                         ids=["scan", "shelf_fill"])
def test_a_late_answer_does_not_take_the_sign_in_line_away(
        scan_at, live_server, setup_admin, other_shelf, where, act):
    """The second scan went out while the person was still signed in. Its card says
    nothing about the refusal that came after."""
    pg = scan_at(where)
    _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, where)
    _fail_one(pg, held, where, A)
    _scan(pg, where, B)
    held.wait(2)
    pg.context.clear_cookies()
    _refused_elsewhere(pg, act, other_shelf, 401)
    expect(_line(pg)).to_be_visible()
    held.answer()
    _shown(pg, where, B)
    _listed(pg, A)
    expect(_line(pg)).to_be_visible()
    _sign_in_beside(pg, live_server["url"], setup_admin)
    _send_again(pg)
    held.wait(3)
    held.answer()
    _shown(pg, where, A)
    _listed(pg)
    expect(_line(pg)).to_be_hidden()  # this scan went out after the refusal


def test_send_again_shows_the_sign_in_line_when_it_learns_of_the_sign_out(
        scan_at, live_server, second_user):
    """The refusal before it was another person's, so the other block was up."""
    pg = scan_at(FILL)
    _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, FILL)
    _somebody_else(pg, live_server["url"], second_user)
    _scan(pg, FILL, A)
    held.wait(1)
    _fail(pg, held, "409")
    expect(_elsewhere(pg)).to_be_visible()
    expect(_line(pg)).to_be_hidden()
    pg.context.clear_cookies()
    _send_again(pg)
    held.wait(2)
    _fail(pg, held, "401")
    expect(_line(pg)).to_be_visible()
    expect(_elsewhere(pg)).to_be_hidden()
    assert _toasts(pg) == [[SIGNED_OUT, "bg-shelf-error"]]
    _listed(pg, A)


# --- Another person or another library, with the real server ---

OPENED = "This page was opened for another person or library, so these scans were not sent."
BACK = ("To send them, sign in as that person in that library again and choose Send again. "
        "To scan as you are now, reload this page and scan them again. ")


def _filed(live_server):
    """How many items and copies there are, in every library."""
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        return [conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in ("items", "item_copies")]
    finally:
        conn.close()


@pytest.fixture
def second_library(live_server, setup_admin):
    """Another library of the admin's. The test files nothing in it."""
    db_path = live_server["data_dir"] / "shelf.db"
    conn = scoped_connect(db_path)
    try:
        library = conn.execute("INSERT INTO households (name) VALUES ('Scan Queue Library') RETURNING id").fetchone()[0]
        conn.execute("INSERT INTO household_members (household_id, user_id, role) "
                     "SELECT ?, id, 'owner' FROM users WHERE username = ?", (library, setup_admin["username"]))
        conn.commit()
    finally:
        conn.close()
    yield library
    conn = scoped_connect(db_path)
    try:
        conn.execute("DELETE FROM household_members WHERE household_id = ?", (library,))
        conn.execute("DELETE FROM households WHERE id = ?", (library,))
        conn.commit()
    finally:
        conn.close()


def _switch_library(pg, base, library):
    """Through the account menu, in a tab beside this page."""
    tab = attach_page_guard(pg.context.new_page())
    tab.goto(f"{base}/")
    tab.get_by_test_id("account-menu-button").click()
    button = tab.locator(f'[data-testid="account-menu-switch"][data-library-id="{library}"]')
    with tab.expect_navigation():
        button.click()
    assert_page_clean(tab)
    tab.close()
    pg.evaluate("window.__samePage = true; window.__toasts = []")


def _choice(where, status, code):
    """A scan card that waits for an answer."""
    return template_env().get_template("fragments/scan_result.html").render(
        status=status, isbn=code, mode="add", media_type="book", scan_action=where["api"],
        legacy_candidates=[{"isbn13": code, "isbn10": "0000194026", "title": "Dune", "authors": "Frank Herbert"}])


def _with_card(pg, held, where, status, code):
    """Bring a card that waits for an answer onto the page."""
    n = len(held.routes) + 1
    _scan(pg, where, code)
    held.wait(n)
    held.answer(content_type="text/html", body=_choice(where, status, code))
    card = pg.locator(f"{where['list']} [data-scan-status={status}]")
    expect(card).to_be_visible()
    expect(pg.locator(".htmx-added")).to_have_count(0)  # htmx has bound its form (G189)
    return card


SENDERS = ["send_again", "scan", "camera", "pick", "five_digits"]


def _refused_as_somebody_else(pg, held, where, sender, card):
    """Send something from the first person's page; the server refuses it."""
    n = len(held.routes) + 1
    listed = [A]
    if sender == "camera":
        pg.unroute("**" + where["api"])
        _on_scan(pg, where)
        pg.route("**" + where["api"], lambda route: held.routes.append(route))
        overlay = _overlay(pg)
        expect(overlay.get_by_text(OTHER, exact=True)).to_be_visible()
        expect(overlay.get_by_test_id("overlay-sign-in")).to_be_hidden()
        overlay.get_by_role("button", name="Scan Next").click()
        assert pg.evaluate("window.__toasts") == []
    else:
        if sender == "send_again":
            pg.get_by_test_id("scan-queue-resend").click()
        elif sender == "scan":
            _scan(pg, where, B)
            listed = [A, B]
        elif sender == "pick":
            card.locator("form button[type=submit]").first.click()
        else:
            card.locator("input[name=legacy_supplement]").fill("12345")
            card.locator("input[name=legacy_supplement]").press("Enter")
        held.wait(n)
        _fail(pg, held, "409")
        assert _toasts(pg) == [[OTHER, "bg-shelf-error"]]
        held.wait(n)
    _listed(pg, *listed)
    expect(_elsewhere(pg)).to_be_visible()
    expect(_line(pg)).to_be_hidden()
    assert pg.evaluate("window.__samePage") is True
    if card:
        expect(card).to_be_visible()
    return listed


def _delivers(pg, held, where, codes):
    """Send again, as the person and in the library of the page."""
    n = len(held.routes)
    _send_again(pg)
    for i, code in enumerate(codes, 1):
        held.wait(n + i)
        held.answer()
        _shown(pg, where, code)
    _listed(pg)
    expect(_elsewhere(pg)).to_be_hidden()


def _page_with_a_failed_scan(scan_at, where, sender):
    pg = scan_at(where)
    held = Held(pg, where)
    card = None
    if sender in ("pick", "five_digits"):
        status = "legacy_ambiguous" if sender == "pick" else "legacy_incomplete"
        card = _with_card(pg, held, where, status, C)
    _fail_one(pg, held, where, A)
    return pg, held, card


@pytest.mark.parametrize("sender", SENDERS)
def test_nothing_is_filed_for_somebody_who_signed_in_elsewhere(
        scan_at, where, live_server, setup_admin, second_user, sender):
    """The listed scan failed for another reason, so the page had no warning."""
    base = live_server["url"]
    pg, held, card = _page_with_a_failed_scan(scan_at, where, sender)
    before = _filed(live_server)
    _somebody_else(pg, base, second_user)
    listed = _refused_as_somebody_else(pg, held, where, sender, card)
    assert _filed(live_server) == before
    _sign_in_again(pg, base, setup_admin)
    _delivers(pg, held, where, listed)


@pytest.mark.parametrize("sender", SENDERS)
def test_nothing_is_filed_in_a_library_chosen_elsewhere(
        scan_at, where, live_server, second_library, sender):
    """The same person, who changed the library in another tab."""
    base = live_server["url"]
    pg, held, card = _page_with_a_failed_scan(scan_at, where, sender)
    before = _filed(live_server)
    _switch_library(pg, base, second_library)
    listed = _refused_as_somebody_else(pg, held, where, sender, card)
    assert _filed(live_server) == before
    _switch_library(pg, base, 1)
    _delivers(pg, held, where, listed)


@pytest.mark.parametrize("how, words", [("409", OTHER), ("401", SIGNED_OUT)], ids=["elsewhere", "signed_out"])
def test_a_refused_list_is_one_request_and_one_message(
        scan_at, where, live_server, second_user, how, words):
    pg = scan_at(where)
    held = Held(pg, where)
    for n, code in enumerate((A, B, C), 1):
        _scan(pg, where, code)
        held.wait(n)
        _fail(pg, held, "500")
    _listed(pg, A, B, C)
    if how == "409":
        _somebody_else(pg, live_server["url"], second_user)
    else:
        pg.context.clear_cookies()
    _send_again(pg)
    held.wait(4)
    _fail(pg, held, how)
    _listed(pg, A, B, C)
    assert _toasts(pg) == [[words, "bg-shelf-error"]]
    held.wait(4)
    assert held.sent() == [A, B, C, A]


@pytest.mark.parametrize("script, last", [
    (None, "The list is kept in this tab for them."),
    (_WRITES_REFUSED, "Reloading loses this list."),
], ids=["stored", "in_memory"])
def test_the_block_for_another_persons_page_follows_the_answers(
        scan_at, where, live_server, setup_admin, second_user, script, last):
    pg = scan_at(where)
    if script:
        _without_storage(pg, script)
    held = Held(pg, where)
    _somebody_else(pg, live_server["url"], second_user)
    _scan(pg, where, A)
    held.wait(1)
    _fail(pg, held, "409")
    expect(_elsewhere(pg).locator("p:visible")).to_have_text([OPENED, BACK + last])
    expect(_line(pg)).to_be_hidden()

    _scan(pg, where, B)
    held.wait(2)
    _fail(pg, held, "lost")  # says nothing about who is signed in
    _listed(pg, A, B)
    expect(_elsewhere(pg)).to_be_visible()

    _sign_in_again(pg, live_server["url"], setup_admin)
    _scan(pg, where, C)
    held.wait(3)
    held.answer()
    _shown(pg, where, C)
    _listed(pg, A, B)
    expect(_elsewhere(pg)).to_be_hidden()


def test_a_late_answer_does_not_take_the_other_block_away(
        scan_at, live_server, second_user, other_shelf):
    """The second scan went out before the refusal of the session form."""
    pg = scan_at(FILL)
    held = Held(pg, FILL)
    _fail_one(pg, held, FILL, A)
    _scan(pg, FILL, B)
    held.wait(2)
    _somebody_else(pg, live_server["url"], second_user)
    _refused_elsewhere(pg, _start_session, other_shelf, 409)
    expect(_elsewhere(pg)).to_be_visible()
    held.answer()
    _shown(pg, FILL, B)
    _listed(pg, A)
    expect(_elsewhere(pg)).to_be_visible()


def test_the_box_fits_the_card_with_the_other_block_in_german(scan_at, where, live_server, second_user):
    pg = scan_at(where)
    pg.context.set_extra_http_headers({"Accept-Language": "de"})
    pg.reload()
    pg.wait_for_load_state("networkidle")
    held = Held(pg, where)
    _somebody_else(pg, live_server["url"], second_user)
    _scan(pg, where, A)
    held.wait(1)
    _fail(pg, held, "409")
    expect(_elsewhere(pg)).to_contain_text("Diese Seite wurde für eine andere Person oder Bibliothek geöffnet")
    _assert_box_fits(pg, (320, 390, 640, 1280))


# --- A refused form on a page with nothing unsent ---


def _title_results(pg):
    """Answer the title search with one game, and return its Add button."""
    html = template_env().get_template("fragments/game_search_results.html").render(
        results=[{"title": "Picker Quest", "igdb_id": 77}], platform="ps4")
    pg.route("**/api/title-search**", lambda route: route.fulfill(content_type="text/html", body=html))
    pg.locator("#title-search-input").press_sequentially("picker")
    add = pg.locator("#title-search-results").get_by_role("button", name="Add", exact=True)
    expect(add).to_be_visible()
    expect(pg.locator(".htmx-added")).to_have_count(0)
    return add


def _title_add(pg, shelf):
    _title_results(pg).click()


@pytest.mark.parametrize("where, act", [(SCAN, _title_add), (FILL, _start_session)],
                         ids=["title_add", "session_form"])
def test_a_refused_form_keeps_the_page_with_nothing_unsent(
        scan_at, live_server, second_user, other_shelf, where, act):
    pg = scan_at(where)
    before = _filed(live_server)
    _somebody_else(pg, live_server["url"], second_user)
    _refused_elsewhere(pg, act, other_shelf, 409)
    assert _toasts(pg) == [[OTHER_RELOAD, "bg-shelf-error"]]
    assert pg.evaluate("window.__samePage") is True
    _listed(pg)
    expect(_elsewhere(pg)).to_be_hidden()
    assert _filed(live_server) == before


def test_a_refused_pick_with_nothing_unsent_says_to_reload(scan_at, where, live_server, second_user):
    pg = scan_at(where)
    held = Held(pg, where)
    card = _with_card(pg, held, where, "legacy_ambiguous", A)
    _somebody_else(pg, live_server["url"], second_user)
    card.locator("form button[type=submit]").first.click()
    held.wait(2)
    _fail(pg, held, "409")
    assert _toasts(pg) == [[OTHER_RELOAD, "bg-shelf-error"]]
    _listed(pg)


def test_no_reload_is_advised_while_a_scan_is_still_out(scan_at, live_server, second_user):
    """It is not in the list yet, but a reload would lose it all the same."""
    pg = scan_at(SCAN)
    _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, SCAN)
    add = _title_results(pg)
    _somebody_else(pg, live_server["url"], second_user)
    _scan(pg, SCAN, A)
    held.wait(1)
    with pg.expect_response(lambda r: r.status == 409):
        add.click()
    assert _toasts(pg) == [[OTHER, "bg-shelf-error"]]
    _listed(pg)


def test_a_refused_add_whose_result_was_replaced_keeps_the_page(scan_at, live_server, second_user):
    """A second search takes the first result's form off the page while its Add is
    out. The events of a form that has left the page do not reach <body>."""
    pg = scan_at(SCAN)
    _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, SCAN)
    _fail_one(pg, held, SCAN, A)
    add = _title_results(pg)
    _somebody_else(pg, live_server["url"], second_user)
    _press_and_search_again(pg, add).continue_()
    assert _toasts(pg) == [[OTHER, "bg-shelf-error"]]
    assert pg.evaluate("window.__samePage") is True
    _listed(pg, A)
    expect(_elsewhere(pg)).to_be_visible()


def _press_and_search_again(pg, add):
    """Press a result's Add, and replace that result by a second search while the
    request is out. Returns the parked request."""
    adds = []
    pg.route("**/api/games/add", lambda route: adds.append(route))
    old = pg.locator("#title-search-results form").element_handle()
    add.click()
    for _ in range(100):
        if adds:
            break
        pg.wait_for_timeout(50)
    with pg.expect_response(lambda r: "/api/title-search" in r.url and "two" in r.url):
        pg.locator("#title-search-input").press_sequentially(" two")
    for _ in range(100):
        if not old.evaluate("el => el.isConnected"):
            break
        pg.wait_for_timeout(50)
    assert not old.evaluate("el => el.isConnected")
    return adds[0]


# --- An Add after the session ended ---


def _ready_to_add(pg, by):
    """The button that adds an item: a title search result's, or the panel's."""
    if by == "title add":
        return _title_results(pg)
    pg.locator("[data-manual-toggle]").click()
    panel = pg.locator("[data-manual-host=panel]")
    panel.locator("input[name=title]").fill("Kept in the panel")
    return panel.get_by_role("button", name="Add to Collection")


ADDS = pytest.mark.parametrize("by", ["title add", "by hand"])


@ADDS
@pytest.mark.parametrize("stored", [True, False], ids=["stored", "memory"])
def test_a_signed_out_add_keeps_the_page_and_the_next_scan(
        scan_at, live_server, setup_admin, by, stored):
    """Nothing is unsent when the Add is refused, so there is no list and no link yet."""
    pg = scan_at(SCAN)
    if not stored:
        _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, SCAN)
    before = _filed(live_server)
    button = _ready_to_add(pg, by)
    pg.context.clear_cookies()
    _refused_elsewhere(pg, lambda *_: button.click(), None, 401)
    assert _toasts(pg) == [[SIGNED_OUT, "bg-shelf-error"]]
    assert pg.evaluate("window.__samePage") is True
    expect(pg.locator("input[type=password]")).to_have_count(0)  # no sign-in form pasted in
    _listed(pg)
    if by == "by hand":
        expect(pg.locator("[data-manual-host=panel] input[name=title]")).to_have_value("Kept in the panel")

    pg.keyboard.type(B)  # with no click, as a scanner does
    pg.keyboard.press("Enter")
    held.wait(1)
    _fail(pg, held, "401")
    _listed(pg, B)
    expect(_line(pg).locator("p:visible")).to_have_text([KEPT if stored else NOT_KEPT])
    assert pg.evaluate("window.__samePage") is True
    if stored:
        pg.get_by_test_id("scan-queue-sign-in").click()
        pg.wait_for_url("**/login")
        _fill_sign_in(pg, live_server["url"], setup_admin)
        pg.goto(live_server["url"] + SCAN["path"])
        pg.wait_for_load_state("networkidle")
        _listed(pg, B)
    else:
        _sign_in_beside(pg, live_server["url"], setup_admin)
    _send_again(pg)
    held.wait(2)
    held.answer()
    _shown(pg, SCAN, B)
    assert held.sent() == [B, B]
    _listed(pg)
    assert _filed(live_server) == before


def test_a_signed_out_add_whose_result_was_replaced_keeps_the_page(scan_at):
    pg = scan_at(SCAN)
    add = _title_results(pg)
    pg.context.clear_cookies()
    pg.evaluate("window.__samePage = true; window.__toasts = []")
    _press_and_search_again(pg, add).continue_()
    assert _toasts(pg) == [[SIGNED_OUT, "bg-shelf-error"]]
    assert pg.evaluate("window.__samePage") is True


@ADDS
def test_an_add_answered_without_a_card_is_no_failed_scan(scan_at, by):
    pg = scan_at(SCAN)
    Held(pg, SCAN)
    button = _ready_to_add(pg, by)
    pg.route("**/api/games/add" if by == "title add" else "**/api/items/manual",
             lambda route: route.fulfill(content_type="text/html", body="<p>No card here</p>"))
    pg.evaluate("window.__toasts = []")
    with pg.expect_response(lambda r: r.url.endswith(("/api/games/add", "/api/items/manual"))):
        button.click()
    pg.wait_for_timeout(300)  # time for a message that must not come
    assert pg.evaluate("window.__toasts") == []
    expect(pg.locator(SCAN["list"])).to_contain_text("No card here")


# --- A cover check, which nobody pressed, is refused ---


def _held_cover_check(pg, held, code):
    """Answer the oldest scan with a new card whose cover is still on its way, sign
    out, and hold the check the card sends after 1.5 s."""
    checks = []
    pg.route("**/cover-status**", lambda route: checks.append(route))
    pg.context.clear_cookies()
    held.answer(content_type="text/html", body=template_env().get_template("fragments/scan_result.html").render(
        status="added", isbn=code, title=f"Book {code}", item_id=7, media_type="book", mode="add",
        cover_pending=True))
    _shown(pg, held.where, code)
    return checks


def _refuse_cover_check(pg, checks):
    """Let the server refuse the check. The card's own toast is out of the way first."""
    for _ in range(100):
        if checks:
            break
        pg.wait_for_timeout(50)
    pg.evaluate("window.__samePage = true; window.__toasts = []")
    with pg.expect_response(lambda r: "/cover-status" in r.url and r.status == 401):
        checks[0].continue_()
    pg.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")


@pytest.mark.parametrize("behind", [[], [B, C]], ids=["nothing behind", "two behind"])
def test_a_refused_cover_check_does_not_leave_the_page(
        scan_at, where, live_server, setup_admin, behind):
    """The next code would land in Username and be lost."""
    pg = scan_at(where)
    held = Held(pg, where)
    for code in [A, *behind]:
        _scan(pg, where, code)
    held.wait(1)
    checks = _held_cover_check(pg, held, A)
    if behind:
        held.wait(2)
        _fail(pg, held, "401")
        _listed(pg, *behind)
    _refuse_cover_check(pg, checks)
    assert pg.evaluate("window.__toasts") == []
    n, last = len(held.routes), "9780000118004"
    pg.keyboard.type(last)
    pg.keyboard.press("Enter")
    held.wait(n + 1)
    _fail(pg, held, "401")
    _listed(pg, *behind, last)
    assert pg.evaluate("window.__samePage") is True
    assert _toasts(pg) == [[SIGNED_OUT, "bg-shelf-error"]]
    expect(pg.locator(f"{where['list']} [data-cover-pending]")).to_have_count(1)

    pg.get_by_test_id("scan-queue-sign-in").click()
    pg.wait_for_url("**/login")
    _fill_sign_in(pg, live_server["url"], setup_admin)
    pg.goto(live_server["url"] + where["path"])
    pg.wait_for_load_state("networkidle")
    _listed(pg, *behind, last)
    _delivers(pg, held, where, [*behind, last])


def test_a_refused_cover_check_says_so_when_the_list_is_only_in_memory(scan_at, where):
    pg = scan_at(where)
    _without_storage(pg, _WRITES_REFUSED)
    held = Held(pg, where)
    _fail_one(pg, held, where, B)
    _scan(pg, where, A)
    held.wait(2)
    _refuse_cover_check(pg, _held_cover_check(pg, held, A))
    assert _toasts(pg) == [[SIGNED_OUT, "bg-shelf-error"]]
    assert pg.evaluate("window.__samePage") is True
    _listed(pg, B)
    expect(pg.get_by_test_id("scan-queue-sign-in")).to_be_visible()


# --- The block comes into view ---


def _box(locator):
    return locator.evaluate("el => { const b = el.getBoundingClientRect(); return [b.top, b.bottom, b.height]; }")


def _bar_bottom(pg):
    return pg.locator("[data-top-bar]").evaluate("el => el.getBoundingClientRect().bottom")


def _assert_in_view(pg, locator):
    expect(locator).to_be_visible()
    top, bottom, height = _box(locator)
    assert height > 0
    assert _bar_bottom(pg) <= top and bottom <= pg.evaluate("window.innerHeight"), (top, bottom)


def _scrolled_away(pg, locator):
    """Scroll until the list is above the window, and prove it."""
    pg.evaluate("document.body.style.paddingBottom = '3000px'")
    list_box = pg.get_by_test_id("scan-queue-failed")
    height = _box(list_box)[2]
    assert height > 0  # a hidden box has an empty rectangle, which proves nothing
    locator.evaluate("(el, top) => window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - top)",
                     _bar_bottom(pg) + 20)
    assert _box(list_box)[1] <= _bar_bottom(pg), _box(list_box)


WIDTHS = pytest.mark.parametrize("width, height", [(320, 700), (390, 844), (1280, 800)],
                                 ids=["320", "390", "1280"])


@WIDTHS
def test_the_sign_in_link_comes_into_view_after_a_refused_search(scan_at, width, height):
    pg = scan_at(SCAN)
    _without_storage(pg, _WRITES_REFUSED)
    pg.set_viewport_size({"width": width, "height": height})
    held = Held(pg, SCAN)
    _fail_one(pg, held, SCAN, A)
    box = pg.locator("#title-search-input")
    box.focus()
    _scrolled_away(pg, box)
    pg.context.clear_cookies()
    _refused_elsewhere(pg, _search_by_title, None, 401)
    link = pg.get_by_test_id("scan-queue-sign-in")
    _assert_in_view(pg, link)
    expect(box).to_be_focused()

    # A block that is in view stays where it is.
    pg.evaluate("window.scrollBy(0, 40)")
    _assert_in_view(pg, _line(pg))
    before = _box(link)
    pg.evaluate("window.__toasts = []")
    with pg.expect_response(lambda r: r.status == 401):
        pg.evaluate("htmx.trigger('#title-search-input', 'input')")
    assert len(_toasts(pg)) == 1
    assert _box(link) == before


@WIDTHS
def test_the_other_block_comes_into_view_after_a_refused_add(
        scan_at, live_server, second_user, width, height):
    pg = scan_at(SCAN)
    _without_storage(pg, _WRITES_REFUSED)
    pg.set_viewport_size({"width": width, "height": height})
    held = Held(pg, SCAN)
    _fail_one(pg, held, SCAN, A)
    add = _title_results(pg)
    _somebody_else(pg, live_server["url"], second_user)
    _scrolled_away(pg, add)
    with pg.expect_response(lambda r: r.status == 409):
        add.click()
    assert _toasts(pg) == [[OTHER, "bg-shelf-error"]]
    _assert_in_view(pg, _elsewhere(pg))


@pytest.mark.firefox
def test_a_refused_camera_scan_does_not_scroll_the_page(scan_at, live_server, second_user):
    """The overlay covers the page, and says why."""
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    _fail_one(pg, held, SCAN, A)
    _somebody_else(pg, live_server["url"], second_user)
    search = pg.locator("#title-search-input")
    _scrolled_away(pg, search)
    before = _box(search)
    pg.unroute("**" + SCAN["api"])
    _on_scan(pg, SCAN)
    expect(_overlay(pg).get_by_text(OTHER, exact=True)).to_be_visible()
    expect(_elsewhere(pg)).to_be_visible()
    # The block above makes the page longer by some 80 pixels, and the browser keeps
    # what is on screen: Chromium to the pixel, Firefox 2 pixels lower. Nobody sees
    # that, and here the camera covers the page.
    assert _box(search) == pytest.approx(before, abs=3)


def _far_below(pg, where, card):
    """Put the card where many newer ones would push it, scroll to its five-digit
    field, and prove that the barcode form is above the window."""
    pg.evaluate("""list => {
        document.querySelector(list).style.paddingTop = '1500px';
        document.body.style.paddingBottom = '3000px';
    }""", where["list"])
    five = card.locator("input[name=legacy_supplement]")
    five.evaluate("(el, top) => window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - top)",
                  _bar_bottom(pg) + 20)
    form = _box(pg.locator("form[data-scan-queue]"))
    assert form[2] > 0 and form[1] <= _bar_bottom(pg), form
    return five


def _refuse_scan(pg, held, how):
    """Answer the oldest scan that is out as the server does when it refuses one.
    Returns the block this shows."""
    if how == "signed out":
        held.answer(status=401, headers={"HX-Redirect": "/login"}, body="")
        return _line(pg)
    held.answer(status=409, headers={"HX-Refresh": "true"}, body="")
    return _elsewhere(pg)


REFUSED = pytest.mark.parametrize("how", ["signed out", "elsewhere"])


@REFUSED
@WIDTHS
def test_the_block_comes_into_view_after_a_scan_from_a_card(scan_at, where, width, height, how):
    pg = scan_at(where)
    pg.set_viewport_size({"width": width, "height": height})
    held = Held(pg, where)
    five = _far_below(pg, where, _with_card(pg, held, where, "legacy_incomplete", A))
    five.focus()
    pg.keyboard.type(B)
    pg.keyboard.press("Enter")
    held.wait(2)
    pg.evaluate("window.__toasts = []")
    block = _refuse_scan(pg, held, how)
    _assert_in_view(pg, block)
    if how == "signed out":
        _assert_in_view(pg, pg.get_by_test_id("scan-queue-sign-in"))
    expect(pg.locator(where["field"])).to_be_focused()
    assert _toasts(pg) == [[SIGNED_OUT if how == "signed out" else OTHER, "bg-shelf-error"]]
    _listed(pg, B)


@REFUSED
def test_the_block_comes_into_view_for_a_card_scan_that_was_still_waiting(scan_at, where, how):
    """The refused scan came from the barcode field, but the person has gone on to
    the card since."""
    pg = scan_at(where)
    pg.set_viewport_size({"width": 390, "height": 844})
    held = Held(pg, where)
    card = _with_card(pg, held, where, "legacy_incomplete", A)
    _scan(pg, where, B)
    held.wait(2)
    _far_below(pg, where, card).focus()
    pg.keyboard.type(C)
    pg.keyboard.press("Enter")
    held.wait(2)
    _assert_in_view(pg, _refuse_scan(pg, held, how))
    _listed(pg, B, C)


@REFUSED
@pytest.mark.parametrize("sent_again", [False, True], ids=["scanned", "sent again"])
def test_a_refused_scan_from_the_barcode_field_does_not_scroll(scan_at, where, how, sent_again):
    """The person is at the field, and the list is just below it. The same after Send
    again, even for a scan that first came from a card."""
    pg = scan_at(where)
    held = Held(pg, where)
    n = 1
    if sent_again:
        card = _with_card(pg, held, where, "legacy_incomplete", A)
        card.locator("input[name=legacy_supplement]").fill(B)
        card.locator("input[name=legacy_supplement]").press("Enter")
        held.wait(2)
        _fail(pg, held, "500")
        _listed(pg, B)
        pg.get_by_test_id("scan-queue-resend").click()
        n = 3
    else:
        _scan(pg, where, B)
    held.wait(n)
    pg.set_viewport_size({"width": 390, "height": 320})
    field = pg.locator(where["field"])
    pg.evaluate("document.body.style.paddingBottom = '3000px'")
    field.evaluate("el => window.scrollTo(0, el.getBoundingClientRect().bottom + window.scrollY - innerHeight + 10)")
    before = pg.evaluate("window.scrollY")
    block = _refuse_scan(pg, held, how)
    expect(block).to_be_visible()
    _listed(pg, B)
    assert _box(block)[1] > pg.evaluate("window.innerHeight")  # it does not fit, so it could have scrolled
    assert pg.evaluate("window.scrollY") == before
    expect(field).to_be_focused()


TAGS = "#default-tags"
TITLE = "[data-manual-host=panel] input[name=title]"


@REFUSED
@pytest.mark.parametrize("where, other", [(SCAN, TITLE), (FILL, TAGS), (SCAN, None), (FILL, None)],
                         ids=["scan-title", "fill-tags", "scan-nothing", "fill-nothing"])
def test_the_block_leaves_somebody_who_types_elsewhere_alone(scan_at, where, other, how):
    """The answer is slow, and the person has gone on in another field meanwhile. With
    the focus nowhere the block still comes into view."""
    pg = scan_at(where)
    pg.set_viewport_size({"width": 390, "height": 500})
    held = Held(pg, where)
    if other == TITLE:
        pg.locator("[data-manual-toggle]").click()
        expect(pg.locator(TITLE)).to_be_visible()
    five = _far_below(pg, where, _with_card(pg, held, where, "legacy_incomplete", A))
    five.focus()
    pg.keyboard.type(B)
    pg.keyboard.press("Enter")
    held.wait(2)
    if other is None:
        pg.evaluate("document.activeElement.blur()")
        _assert_in_view(pg, _refuse_scan(pg, held, how))
        return
    field = pg.locator(other)
    field.evaluate("""(el, top) => {
        window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - top);
        el.focus({preventScroll: true});
    }""", _bar_bottom(pg) + 20)
    pg.keyboard.type("Du")
    before = _box(field)
    block = _refuse_scan(pg, held, how)
    expect(block).to_be_visible()
    top, bottom, _height = _box(block)
    assert top < _bar_bottom(pg) or bottom > 500, "in view, so nothing would have scrolled"
    assert _box(field) == before
    pg.keyboard.type("ne")
    expect(field).to_be_focused()
    expect(field).to_have_value("Dune")


def test_a_reload_for_another_reader_says_that_the_list_is_kept(scan_at, live_server, setup_admin, reader):
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    _signed_out_scan(pg, held, SCAN, A)
    _sign_in_again(pg, live_server["url"], setup_admin)
    pg.context.add_cookies([{"name": "shelf_reading_as", "value": str(reader), "url": live_server["url"]}])
    with pg.expect_navigation():
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    pg.wait_for_load_state("networkidle")
    _listed(pg)
    assert _toasts(pg) == [["“Reading as” was changed in another tab, so this page was loaded again. "
                            "The scans that were not sent are kept in this tab. "
                            "You see them again after you switch back.", "bg-shelf-accent2"]]


def test_a_reload_for_another_reader_counts_the_scan_that_is_out(scan_at, live_server, reader):
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    _scan(pg, SCAN, A)
    held.wait(1)
    pg.context.add_cookies([{"name": "shelf_reading_as", "value": str(reader), "url": live_server["url"]}])
    with pg.expect_navigation():
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    pg.wait_for_load_state("networkidle")
    [[said, _kind]] = _toasts(pg)
    assert "The scans that were not sent are kept in this tab." in said
    pg.context.clear_cookies(name="shelf_reading_as")
    pg.reload()
    _listed(pg, A)
