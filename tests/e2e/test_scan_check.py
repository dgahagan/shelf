"""E2E: "Check before adding" on the Scan page (#340).

A scan with the switch on brings a card with Add and Cancel, and files nothing.
Several cards can wait, and a hardware scanner's Enter must press none of them.
`Held` (test_scan_queue.py) parks the scans; the Adds are parked here in the same
way. The server's side is in tests/test_scan_check.py; one test here goes the
whole way through it. Waits beside a parked request are fixed ones (G246).
"""
from urllib.parse import parse_qs

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    assert_page_clean, attach_page_guard, scoped_connect, template_env,
)
from tests.e2e.test_scan_failures import LOST, _toasts
from tests.e2e.test_scan_failures import scan_at as scan_at, shelf_id as shelf_id
from tests.e2e.test_scan_queue import (
    A, B, C, SCAN, _WRITES_REFUSED, Held, _card, _listed, _scan,
)
from tests.e2e.test_scan_without_click import _mode, _tab_to

pytestmark = pytest.mark.e2e

#: The one product the stand-in for UPC Item DB knows (tests/e2e/conftest.py).
CHIPS = "000000000000"


def _check_card(code, title=None, picked="", unanswered="", **shown):
    title = title or f"Book {code}"
    record = {"title": title, "subtitle": "", "authors": "Frank Herbert", "publisher": "Chilton",
              "publish_year": 1965, "media_type": "book", "code": code, **shown}
    return template_env().get_template("fragments/scan_check.html").render(
        status="scan_check", ticket=f"ticket-{code}", note="", wishlist=False, shown=record,
        title_only=False, media_type_label="Book", picked_label=picked, location_name="", tags=[],
        status_word="", also_in=[], search_status="offline" if unanswered else "", search_provider=unanswered)


def _html(body):
    return {"content_type": "text/html", "body": body}


class Desk:
    """The Scan page with the switch on, its scans and its Adds parked."""

    def __init__(self, pg):
        self.pg, self.held, self.adds, self.added = pg, Held(pg, SCAN), [], 0
        pg.route("**/api/scan/add", lambda route: self.adds.append(route))
        self.switch.check()

    @property
    def switch(self):
        return self.pg.get_by_test_id("scan-check-switch")

    @property
    def field(self):
        return self.pg.locator(SCAN["field"])

    @property
    def cards(self):
        return self.pg.locator("#scan-results [data-scan-status=scan_check]")

    def waits(self, *codes):
        """These cards wait, newest first, and the line says how many."""
        expect(self.cards.locator("[data-scan-title]")).to_have_text([f"Book {c}" for c in codes])
        n = len(codes)
        expect(self.pg.get_by_test_id("scan-check-count")).to_have_text(
            "" if not n else "1 scan waiting for Add" if n == 1 else f"{n} scans waiting for Add")

    def found(self, code):
        """Scan a code and answer with its check card."""
        n = len(self.held.routes) + 1
        _scan(self.pg, SCAN, code)
        self.held.wait(n)
        self.held.answer(**_html(_check_card(code)))
        expect(self.cards.first).to_contain_text(code)

    def press_add(self, code):
        self.pg.get_by_role("button", name=f"Add: Book {code}", exact=True).first.click()

    def sent_adds(self, *codes):
        """Exactly these cards were added, in this order; no more follow."""
        for _ in range(100):
            if len(self.adds) >= len(codes):
                break
            self.pg.wait_for_timeout(50)
        self.pg.wait_for_timeout(300)
        assert [parse_qs(r.request.post_data)["ticket"] for r in self.adds] == [[f"ticket-{c}"] for c in codes]

    def answer_add(self, **reply):
        self.adds[self.added].fulfill(**reply)
        self.added += 1


@pytest.fixture
def desk(scan_at):
    return Desk(scan_at(SCAN))


# --- The switch -------------------------------------------------------------


def _checks(held):
    return held.values("check")


def test_the_switch_is_off_first_and_remembered(scan_at):
    """16."""
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    switch = pg.get_by_label("Check before adding")
    expect(switch).not_to_be_checked()
    _scan(pg, SCAN, A)
    held.wait(1)
    held.answer()
    switch.check()
    _scan(pg, SCAN, B)
    held.wait(2)
    held.answer()
    assert _checks(held) == [None, "1"]

    pg.reload()
    pg.wait_for_load_state("networkidle")
    expect(switch).to_be_checked()
    switch.uncheck()
    pg.reload()
    pg.wait_for_load_state("networkidle")
    expect(switch).not_to_be_checked()


def test_the_switch_is_for_add_and_wishlist(desk):
    """16."""
    for mode, shown in [("Lookup", False), ("Wishlist", True), ("Return", False), ("Add", True)]:
        _mode(desk.pg, mode)
        expect(desk.switch).to_be_visible(visible=shown)
        n = len(desk.held.routes) + 1
        _scan(desk.pg, SCAN, A)
        desk.held.wait(n)
        desk.held.answer()
        assert _checks(desk.held)[-1] == ("1" if shown else None)


_NO_LOCAL_STORAGE = "Object.defineProperty(window, 'localStorage', { configurable: true, value: null });"


@pytest.mark.parametrize("script", [_WRITES_REFUSED, _NO_LOCAL_STORAGE], ids=["writes", "missing"])
def test_the_switch_works_without_storage(scan_at, script):
    """16."""
    pg = scan_at(SCAN)
    pg.add_init_script(script)
    pg.reload()
    pg.wait_for_load_state("networkidle")
    desk = Desk(pg)
    desk.found(A)
    assert _checks(desk.held) == ["1"]
    desk.waits(A)


# --- Scans, one after the other ---------------------------------------------


def test_a_second_scan_does_not_answer_the_first(desk):
    """17."""
    _scan(desk.pg, SCAN, A)
    desk.pg.keyboard.type(B)
    desk.pg.keyboard.press("Enter")
    desk.held.wait(1)
    desk.held.answer(**_html(_check_card(A)))
    desk.held.wait(2)
    desk.held.answer(**_html(_check_card(B)))
    desk.waits(B, A)
    desk.sent_adds()


@pytest.mark.parametrize("ends", [["Enter"], ["Enter", "Enter"]], ids=["CR", "CR LF"])
@pytest.mark.parametrize("on", ["add", "cancel"])
def test_a_scan_with_the_focus_on_a_button_presses_nothing(desk, on, ends):
    """18."""
    desk.found(A)
    _tab_to(desk.pg, desk.cards.get_by_test_id(f"scan-check-{on}"))
    desk.pg.keyboard.type(B)
    for key in ends:
        desk.pg.keyboard.press(key)
    desk.held.wait(2)
    desk.held.answer(**_html(_check_card(B)))
    desk.waits(B, A)
    desk.sent_adds()


def test_a_card_takes_neither_the_focus_nor_a_half_typed_code(desk):
    """19."""
    _scan(desk.pg, SCAN, A)
    desk.held.wait(1)
    desk.pg.keyboard.type("97800")
    desk.held.answer(**_html(_check_card(A)))
    desk.waits(A)
    desk.pg.wait_for_timeout(300)  # time for a focus that must not come
    expect(desk.field).to_be_focused()
    expect(desk.field).to_have_value("97800")


@pytest.mark.parametrize("reply", ["added", "lost", "500"])
def test_after_add_the_next_code_goes_into_the_field(desk, reply):
    """20. A lost reply leaves the card, and Add can be pressed again."""
    desk.found(A)
    _tab_to(desk.pg, desk.cards.get_by_test_id("scan-check-add"))
    desk.pg.keyboard.press("Enter")
    desk.sent_adds(A)
    expect(desk.field).to_be_focused()
    if reply == "added":
        desk.answer_add(**_html(_card(A)))
        desk.waits()
        expect(desk.pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    elif reply == "lost":
        desk.adds[0].abort("failed")
        assert LOST in [text for text, _colour in _toasts(desk.pg)]
        desk.waits(A)
    else:
        desk.answer_add(status=500, body="")
        desk.pg.wait_for_timeout(300)
        desk.waits(A)
    desk.pg.keyboard.type(B)
    desk.pg.keyboard.press("Enter")
    desk.held.wait(2)
    assert desk.held.sent() == [A, B]
    if reply != "added":
        desk.press_add(A)
        desk.sent_adds(A, A)


def test_the_same_code_twice_is_two_cards(desk):
    """21."""
    desk.found(A)
    desk.found(A)
    desk.waits(A, A)
    desk.cards.nth(1).get_by_test_id("scan-check-add").click()
    desk.sent_adds(A)
    desk.answer_add(**_html(_card(A)))
    desk.waits(A)
    expect(desk.pg.locator("#scan-results > .scan-result").nth(0)).to_have_attribute(
        "data-scan-status", "scan_check")
    expect(desk.pg.locator("#scan-results > .scan-result").nth(1)).to_have_attribute(
        "data-scan-status", "added")


HISTORY = '<div class="scan-result" data-old>Old scan</div>'


def test_waiting_cards_stay_when_the_mode_changes(desk):
    """22."""
    desk.pg.route("**/api/recent-scans**", lambda route: route.fulfill(**_html(HISTORY)))
    desk.found(A)
    desk.found(B)
    for mode in ("Wishlist", "Lend", "Add"):
        with desk.pg.expect_response("**/api/recent-scans**"):
            _mode(desk.pg, mode)
        expect(desk.pg.locator("[data-old]")).to_have_count(1)
        desk.waits(B, A)
        expect(desk.pg.locator("#scan-results > .scan-result").nth(2)).to_have_text("Old scan")
    desk.press_add(A)
    desk.sent_adds(A)
    desk.answer_add(**_html(_card(A)))
    desk.waits(B)


def test_an_add_that_is_out_survives_a_mode_change(desk):
    """22. Its answer finds its card."""
    desk.found(A)
    desk.press_add(A)
    desk.sent_adds(A)
    _mode(desk.pg, "Wishlist")
    desk.pg.wait_for_timeout(300)
    desk.answer_add(**_html(_card(A)))
    desk.waits()
    expect(desk.pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)


def test_a_history_asked_for_before_a_card_came_still_lands(scan_at):
    """The card is not a newer history. One that was filed meanwhile is."""
    desk = Desk(scan_at(SCAN))
    asked = []
    desk.pg.route("**/api/recent-scans**", lambda route: asked.append(route))
    _mode(desk.pg, "Wishlist")
    desk.found(A)
    asked[0].fulfill(**_html(HISTORY))
    expect(desk.pg.locator("[data-old]")).to_have_count(1)
    desk.waits(A)
    _mode(desk.pg, "Add")
    desk.press_add(A)
    desk.sent_adds(A)
    desk.answer_add(**_html(_card(A)))
    expect(desk.pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    asked[1].fulfill(**_html(""))
    desk.pg.wait_for_timeout(300)  # time for a history that must not land
    expect(desk.pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)


@pytest.mark.parametrize("key", ["Enter", "Space"])
def test_cancel_takes_the_card_away_and_sends_nothing(desk, key):
    """23."""
    desk.found(A)
    desk.found(B)
    sent = []
    desk.pg.on("request", lambda r: sent.append(r.url))
    cancel = desk.pg.get_by_role("button", name=f"Cancel: Book {B}", exact=True)
    _tab_to(desk.pg, cancel)
    desk.pg.keyboard.press(key)
    desk.waits(A)
    expect(desk.field).to_be_focused()
    expect(desk.field).to_have_value("")
    assert _toasts(desk.pg)[-1][0] == "Not added"
    assert sent == []


def test_cancel_does_nothing_while_add_is_out(desk):
    """23. The item may be filed already."""
    desk.found(A)
    desk.press_add(A)
    desk.sent_adds(A)
    desk.cards.get_by_test_id("scan-check-cancel").click()
    desk.waits(A)
    desk.answer_add(status=500, body="")
    expect(desk.cards.get_by_test_id("scan-check-add")).to_be_enabled()
    desk.cards.get_by_test_id("scan-check-cancel").click()
    desk.waits()


def test_send_again_asks_as_the_scan_did(desk):
    """24."""
    _scan(desk.pg, SCAN, C)
    desk.held.wait(1)
    desk.held.answer(status=500, body="")
    _listed(desk.pg, C)
    desk.switch.uncheck()
    desk.pg.get_by_test_id("scan-queue-resend").click()
    desk.held.wait(2)
    assert _checks(desk.held) == ["1", "1"]


LONG = "Donaudampfschifffahrtselektrizitätenhauptbetriebswerkbauunterbeamtengesellschaft"


def test_a_phone_shows_the_whole_card(live_server, browser, setup_admin):
    """24. At 320 px, with labels as long as German ones, nothing is cut off."""
    ctx = browser.new_context(viewport={"width": 320, "height": 640}, locale="de-DE", has_touch=True)
    try:
        pg = attach_page_guard(ctx.new_page())
        pg.goto(f"{live_server['url']}/login")
        pg.fill("input[name=username]", setup_admin["username"])
        pg.fill("input[name=password]", setup_admin["password"])
        pg.click("button[type=submit]")
        pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        desk = Desk(pg)
        _scan(pg, SCAN, A)
        desk.held.wait(1)
        body = _check_card(A, f"{LONG}: {LONG}", subtitle=LONG, authors=f"{LONG}, {LONG}", publisher=LONG)
        body = body.replace(">Add</button>", ">Zur Wunschliste hinzufügen</button>")
        desk.held.answer(**_html(body))
        expect(desk.cards).to_have_count(1)
        assert pg.evaluate("document.documentElement.scrollWidth") <= 320
        cut = desk.cards.evaluate("""card => [...card.querySelectorAll('p, span, button')]
            .filter(el => el.scrollWidth > el.clientWidth + 1 && el.clientWidth || (() => {
                const a = el.getBoundingClientRect(), b = card.getBoundingClientRect();
                return a.left < b.left || a.right > b.right + 1; })())
            .map(el => el.textContent.trim().slice(0, 40))""")
        assert cut == []
        for name in ("add", "cancel"):
            assert desk.cards.get_by_test_id(f"scan-check-{name}").bounding_box()["height"] >= 44
        assert_page_clean(pg)
    finally:
        ctx.close()


# --- The camera ---------------------------------------------------------------


class Overlay:
    """The camera's overlay, for scans made without a device. The scanner behind it
    is a stand-in that records what the page asks of it."""

    def __init__(self, desk):
        self.desk, self.pg = desk, desk.pg
        self.box = desk.pg.locator('[x-show="scanPaused"]')
        self.pg.evaluate("""() => {
            window.__camera = [];
            const data = Alpine.$data(document.querySelector('[x-data="scanPage"]'));
            data.cameraActive = true;
            data.scanner = Object.fromEntries(['pause', 'resume', 'stop'].map(
                what => [what, async () => { window.__camera.push(what); }]));
        }""")

    def scan(self, code, body=None):
        self.pg.evaluate("""code => { window.__scan =
            Alpine.$data(document.querySelector('[x-data="scanPage"]')).onScan(code); }""", code)
        n = len(self.desk.held.routes)
        for _ in range(100):
            if len(self.desk.held.routes) > self.desk.held.answered:
                break
            self.pg.wait_for_timeout(50)
        assert len(self.desk.held.routes) in (n, n + 1)
        self.desk.held.routes[-1].fulfill(**_html(body or _check_card(code)))
        self.desk.held.answered = len(self.desk.held.routes)
        self.pg.evaluate("() => window.__scan")
        self.title(code)

    def title(self, code):
        expect(self.box.get_by_test_id("overlay-title")).to_have_text(f"Book {code}")

    def button(self, name):
        return self.box.get_by_role("button", name=name, exact=True)

    def asks(self, asks=True):
        for name in ("overlay-add", "overlay-cancel"):
            expect(self.box.get_by_test_id(name)).to_be_visible(visible=asks)

    def camera(self):
        return self.pg.evaluate("window.__camera")


@pytest.fixture
def overlay(desk):
    return Overlay(desk)


def test_the_overlay_asks_and_add_shows_the_result(overlay, desk):
    """25. One way to file: the overlay presses the card's own Add."""
    overlay.scan(A)
    overlay.asks()
    assert 'name="check"\r\n\r\n1\r\n' in desk.held.routes[0].request.post_data
    assert overlay.camera() == ["pause"]  # paused, not closed
    overlay.button("Add").click()
    desk.sent_adds(A)
    for name in ("Add", "Cancel", "Scan Next"):
        expect(overlay.button(name)).to_be_disabled()
    desk.answer_add(**_html(_card(A)))
    overlay.asks(False)
    overlay.title(A)
    expect(overlay.box.locator("span.rounded-full")).to_have_text("added")
    desk.waits()
    expect(desk.pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    expect(desk.field).not_to_be_focused()  # a phone's keyboard would open
    overlay.button("Scan Next").click()
    expect(overlay.box).to_be_hidden()
    assert overlay.camera() == ["pause", "resume"]
    desk.sent_adds(A)


@pytest.mark.parametrize("how", ["lost", "500"])
def test_an_add_that_fails_in_the_overlay_can_be_pressed_again(overlay, desk, how):
    """25."""
    overlay.scan(A)
    overlay.button("Add").click()
    desk.sent_adds(A)
    if how == "lost":
        desk.adds[0].abort("failed")
        desk.added = 1
    else:
        desk.answer_add(status=500, body="")
    expect(overlay.button("Add")).to_be_enabled()
    assert _toasts(desk.pg)
    desk.waits(A)
    overlay.button("Add").click()
    desk.sent_adds(A, A)
    desk.answer_add(**_html(_card(A)))
    overlay.asks(False)
    desk.waits()


def test_cancel_in_the_overlay_starts_the_camera_again(overlay, desk):
    """25."""
    overlay.scan(A)
    overlay.button("Cancel").click()
    expect(overlay.box).to_be_hidden()
    desk.waits()
    assert overlay.camera() == ["pause", "resume"]
    expect(desk.field).not_to_be_focused()
    desk.sent_adds()


def test_after_cancel_the_item_still_in_view_is_not_asked_about_again(overlay, desk):
    """The camera reads the barcode again and again. It counts anew once it was away
    for three seconds; another one counts at once."""
    page_data = "Alpine.$data(document.querySelector('[x-data=\"scanPage\"]'))"
    overlay.scan(A)
    overlay.button("Cancel").click()
    expect(overlay.box).to_be_hidden()
    # Seen 2 s ago, twice: together longer than 3 s, and never away.
    for _ in range(2):
        desk.pg.evaluate(f"code => {{ const d = {page_data}; d.lastScanTime -= 2000; d.onScan(code); }}", A)
        expect(overlay.box).to_be_hidden()
    assert len(desk.held.routes) == 1
    desk.pg.evaluate(f"() => {{ {page_data}.lastScanTime -= 3000; }}")
    overlay.scan(A)
    overlay.asks()


def test_scan_next_leaves_the_card_waiting(overlay, desk):
    """26."""
    overlay.scan(A)
    overlay.button("Scan Next").click()
    expect(overlay.box).to_be_hidden()
    desk.waits(A)
    overlay.scan(B)
    desk.waits(B, A)
    overlay.button("Add").click()
    desk.sent_adds(B)  # the card on show, not the one that waits
    desk.answer_add(**_html(_card(B)))
    desk.waits(A)


@pytest.mark.parametrize("answer", ["add", "cancel"])
def test_a_card_answered_in_the_list_frees_the_overlay(overlay, desk, answer):
    overlay.scan(A)
    desk.cards.get_by_test_id(f"scan-check-{answer}").click()
    if answer == "add":
        desk.sent_adds(A)
        overlay.button("Add").click()
        desk.sent_adds(A)  # not twice
        desk.answer_add(**_html(_card(A)))
    expect(overlay.box).to_be_hidden()
    desk.waits()


def test_closing_the_camera_while_add_is_out(overlay, desk):
    overlay.scan(A)
    overlay.button("Add").click()
    desk.sent_adds(A)
    desk.pg.get_by_role("button", name="Stop Camera").click()
    desk.answer_add(**_html(_card(A)))
    expect(desk.pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    expect(overlay.box).to_be_hidden()
    Overlay(desk).scan(B)
    expect(overlay.button("Add")).to_be_enabled()


def test_the_overlay_shows_another_type_and_a_providers_picture(overlay, desk):
    picture = "https://covers.openlibrary.org/b/id/42-M.jpg"
    desk.pg.route(picture, lambda route: route.fulfill(content_type="image/gif", body=(
        b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,"
        b"\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;")))
    overlay.scan(A)
    expect(overlay.box.get_by_test_id("overlay-type")).to_be_hidden()
    overlay.button("Cancel").click()
    overlay.scan(B, _check_card(B, cover_url=picture, picked="DVD / Blu-ray"))
    expect(overlay.box.get_by_test_id("overlay-type")).to_have_text("Book (you picked DVD / Blu-ray)")
    expect(overlay.box.locator("img")).to_have_attribute("src", picture)


# --- Through the real server ------------------------------------------------


def _filed(live_server):
    conn = scoped_connect(live_server["data_dir"] / "shelf.db")
    try:
        return conn.execute("SELECT COUNT(*) FROM items WHERE upc LIKE ?", (f"%{CHIPS}",)).fetchone()[0]
    finally:
        conn.close()


@pytest.fixture
def no_chips(live_server, setup_admin):
    """Other files of a serial run scan the same product (G253)."""
    def clear():
        conn = scoped_connect(live_server["data_dir"] / "shelf.db")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("DELETE FROM scan_log WHERE item_id IN (SELECT id FROM items WHERE upc LIKE ?)", (f"%{CHIPS}",))
        conn.execute("DELETE FROM items WHERE upc LIKE ?", (f"%{CHIPS}",))
        conn.commit()
        conn.close()
    clear()
    yield
    clear()


def test_the_real_server_files_the_item_at_add(scan_at, live_server, no_chips):
    pg = scan_at(SCAN)
    pg.select_option("#media-type", "cd")
    pg.get_by_test_id("scan-check-switch").check()
    _scan(pg, SCAN, CHIPS)
    card = pg.locator("#scan-results > .scan-result").first
    expect(card).to_have_attribute("data-scan-status", "scan_check", timeout=20_000)
    expect(card).to_contain_text("Shelf found only the title.")
    assert _toasts(pg)[-1][0].startswith("Check: ")
    assert _filed(live_server) == 0
    card.get_by_test_id("scan-check-add").click()
    expect(card).to_have_attribute("data-scan-status", "added")
    expect(pg.get_by_test_id("scan-check-count")).to_have_text("")
    assert _filed(live_server) == 1
