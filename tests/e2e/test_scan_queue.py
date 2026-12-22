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
from tests.e2e.conftest import scoped_connect, template_env
from tests.e2e.test_scan_failures import LOST, PAGES, _toasts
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


# --- Nothing is lost while a scan is out ---


@pytest.mark.parametrize("typed_before_reply", [13, 6])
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


def test_no_waiting_scan_is_sent_into_a_reload(scan_at, where):
    """The page was drawn for another person: the server says 409, and htmx
    reloads. A scan sent then would be refused too, or lose its answer."""
    pg = scan_at(where)
    held = Held(pg, where)
    _scan(pg, where, A)
    _scan(pg, where, B)
    held.wait(1)
    with pg.expect_navigation():
        held.answer(status=409, headers={"HX-Refresh": "true"}, body="stale")
    pg.wait_for_load_state("networkidle")
    held.wait(1)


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
        route.continue_()  # 401: the test cleared the cookies, and the server refuses


@pytest.mark.parametrize("how, words", [
    ("500", "Scan failed"),
    ("429", "Too many requests — try again in 7 s"),
    ("401", "Scan failed"),
    ("lost", LOST),
    ("no_card", "Scan failed"),
], ids=["500", "429", "401", "lost", "no_card"])
def test_a_failed_scan_is_listed_and_the_next_one_goes(scan_at, where, how, words):
    pg = scan_at(where)
    held = Held(pg, where)
    if how == "401":
        pg.context.clear_cookies()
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
    for width in (390, 640, 1280):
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
    pg.fill("input[name=username]", creds["username"])
    pg.fill("input[name=password]", creds["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{base}/", timeout=10_000)
    pg.goto(base + path)
    pg.wait_for_load_state("networkidle")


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
