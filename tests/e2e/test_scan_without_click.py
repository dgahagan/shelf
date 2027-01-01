"""E2E: a scan made after any button on the scan pages reaches the barcode field.

A hardware scanner types into whatever has the focus, so every code here is typed
with no click before it. The scan requests are parked by `Held`; waits beside one
use `page.wait_for_timeout` (G246).
"""
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import insert_item
from tests.e2e.test_scan_failures import scan_at as scan_at, shelf_id as shelf_id, where as where
from tests.e2e.test_scan_magazine import _assist, _magazine, _search
from tests.e2e.test_scan_magazine import open_page as open_page
from tests.e2e.test_scan_queue import B, FILL, PICKER, SCAN, Held, _seeded
from tests.e2e.test_scan_queue import other_shelf as other_shelf

pytestmark = pytest.mark.e2e

LABEL = "SHF-7K2M9Q"
CODES = [B, "0123456789012", LABEL, "COPY-42"]
RATED = "9780000194107"


def _mode(pg, name):
    pg.get_by_role("button", name=name, exact=True).click()


def _bare(pg):
    """Click where there is no control, so that nothing has the focus."""
    pg.locator("h1").click()
    expect(pg.locator("body")).to_be_focused()


def _type_scan(pg, held, code):
    """Type a code as a scanner does. It is one request, whole, and the field is free."""
    n = len(held.routes) + 1
    pg.keyboard.type(code)
    pg.keyboard.press("Enter")
    held.wait(n)
    assert held.sent()[-1] == code
    field = pg.locator(held.where["field"])
    expect(field).to_have_value("")
    expect(field).to_be_focused()


def _untouched(pg, where):
    """The keys just typed have not reached the barcode field."""
    pg.wait_for_timeout(100)  # time for a focus that must not come
    expect(pg.locator(where["field"])).not_to_be_focused()
    expect(pg.locator(where["field"])).to_have_value("")


def _tab_to(pg, control):
    """Reach a control with Tab, as a person does (G288)."""
    for _ in range(60):
        pg.keyboard.press("Tab")
        if control.evaluate("el => el === document.activeElement"):
            break
    expect(control).to_be_focused()


def _key(pg, key="9", **more):
    """Send one keydown by hand; the page has handled it when this returns."""
    pg.evaluate("""([key, more]) => { document.body.dispatchEvent(new KeyboardEvent('keydown',
        {key, bubbles: true, cancelable: true, ...more})); }""", [key, more])


# --- 1. The next scan is caught ---


@pytest.mark.parametrize("mode, sent, code", [
    *[("Wishlist", "wishlist", code) for code in CODES],
    ("Return", "return", B), ("Lookup", "lookup", B), ("Quick Rate", "quick_rate", B),
])
def test_after_a_mode_button(scan_at, mode, sent, code):
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    _mode(pg, mode)
    _type_scan(pg, held, code)
    assert held.values("mode") == [sent]


@pytest.mark.firefox
def test_after_a_click_on_the_bare_page(scan_at, where):
    pg = scan_at(where)
    held = Held(pg, where)
    _bare(pg)
    _type_scan(pg, held, B)


def test_after_a_tick_box(scan_at, where):
    """An <input> too, but it takes no text."""
    pg = scan_at(where)
    held = Held(pg, where)
    pg.locator("#scan-sounds").click()
    expect(pg.locator("#scan-sounds")).to_be_focused()
    _type_scan(pg, held, B)


def test_a_half_typed_code_is_replaced(scan_at):
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    pg.locator(SCAN["field"]).fill("9780000")
    _mode(pg, "Wishlist")
    _type_scan(pg, held, B)


@pytest.fixture
def own_audits(live_server, setup_admin):
    """Remove the audits a test starts: Leave does not end one, and other files
    expect an empty list of open audits (G253)."""
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    conn.execute("PRAGMA foreign_keys = ON")
    last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_sessions").fetchone()[0]
    try:
        yield
    finally:
        conn.execute("DELETE FROM audit_sessions WHERE id > ?", (last,))
        conn.commit()
        conn.close()


@pytest.mark.parametrize("scope", ["location", "library"])
def test_after_an_audit_is_started_and_left(scan_at, own_audits, shelf_id, scope):
    pg = scan_at(SCAN)
    held = Held(pg, SCAN)
    _mode(pg, "Inventory")
    pg.select_option("#location", str(shelf_id))
    pg.get_by_test_id(f"audit-start-{scope}").click()
    expect(pg.get_by_test_id("audit-strip-title")).to_be_visible()
    audit = pg.get_by_test_id("audit-strip-body").get_attribute("data-audit-id")
    assert audit
    _type_scan(pg, held, B)
    with pg.expect_response(lambda r: "/api/audits/summary" in r.url and r.ok):
        held.answer()  # the strip draws itself again after a scan
    expect(pg.locator(".htmx-added")).to_have_count(0)
    pg.get_by_test_id("audit-leave").click()
    expect(pg.get_by_test_id("audit-start-library")).to_be_visible()
    _type_scan(pg, held, LABEL)
    assert held.values("audit_id") == [audit, ""]
    assert held.values("mode") == ["inventory"] * 2


def _stars(scan_at, live_server):
    """A Quick Rate card from the server, and its stars. The scans after it are held."""
    db_path = live_server["data_dir"] / "shelf.db"
    pg = scan_at(SCAN)
    conn = sqlite3.connect(str(db_path))
    try:
        seeded = conn.execute("SELECT 1 FROM items WHERE isbn = ?", (RATED,)).fetchone()
    finally:
        conn.close()
    if not seeded:
        insert_item(live_server["data_dir"], title="Scan Without Click", isbn=RATED)
    Held(pg, SCAN)  # for its empty history
    pg.unroute("**" + SCAN["api"])
    _mode(pg, "Quick Rate")
    pg.fill(SCAN["field"], RATED)
    pg.press(SCAN["field"], "Enter")
    stars = pg.locator("[data-rating-control] button[id]:not([id$=clear])")
    expect(stars).to_have_count(10)
    expect(pg.locator(".htmx-added")).to_have_count(0)
    return pg, Held(pg, SCAN), stars


def _rated(pg, star, act):
    with pg.expect_response(lambda r: "/rating" in r.url and r.ok):
        act()
    expect(star).to_have_attribute("aria-pressed", "true")
    expect(pg.locator(".htmx-added")).to_have_count(0)
    expect(star).to_be_focused()


def test_after_a_star(scan_at, live_server):
    pg, held, stars = _stars(scan_at, live_server)
    _rated(pg, stars.nth(5), stars.nth(5).click)
    _type_scan(pg, held, B)
    assert held.values("mode") == ["quick_rate"]


def test_the_stars_by_keyboard(scan_at, live_server):
    """Tab and Enter work as before; only a digit leaves the stars."""
    pg, held, stars = _stars(scan_at, live_server)
    expect(pg.locator(SCAN["field"])).to_be_focused()
    _tab_to(pg, stars.first)
    pg.keyboard.press("Tab")
    expect(stars.nth(1)).to_be_focused()
    _rated(pg, stars.nth(1), lambda: pg.keyboard.press("Enter"))
    pg.keyboard.press("Tab")
    expect(stars.nth(2)).to_be_focused()
    pg.keyboard.press("9")
    expect(pg.locator(SCAN["field"])).to_be_focused()
    expect(pg.locator(SCAN["field"])).to_have_value("9")
    assert held.sent() == []


def test_after_use_result(open_page, where):
    pg = open_page(where)
    _assist(pg)
    card = _magazine(pg, where)
    slot = _search(pg, card)
    held = Held(pg, where)
    slot.get_by_role("button", name="Use result").last.click()
    expect(card.locator("[data-scan-title]")).to_have_text("Result good")
    expect(pg.locator(".htmx-added")).to_have_count(0)
    _type_scan(pg, held, B)


@pytest.mark.firefox
def test_the_page_does_not_scroll(scan_at, where):
    """Read right after a keydown sent by hand: at a real one the browser itself then
    scrolls the field into view, to put the character in."""
    pg = scan_at(where)
    pg.evaluate("document.body.style.paddingBottom = '3000px'")
    _bare(pg)
    pg.evaluate("window.scrollTo(0, 2000)")
    field = pg.locator(where["field"])
    assert field.evaluate("el => el.getBoundingClientRect().bottom") < 0
    before = pg.evaluate("window.scrollY")
    _key(pg)
    expect(field).to_be_focused()
    assert pg.evaluate("window.scrollY") == before


# --- 2. A list box ---


@pytest.fixture
def borrower(live_server, setup_admin):
    return _seeded(live_server, "borrowers", "Scan Queue Ada")


@pytest.mark.parametrize("code", [B, LABEL])
@pytest.mark.parametrize("which", ["location", "borrower", "shelf fill"])
def test_after_a_choice_with_the_pointer(scan_at, other_shelf, borrower, which, code):
    """The label's S would jump to another shelf if the list box still had the focus."""
    where = FILL if which == "shelf fill" else SCAN
    pg = scan_at(where)
    held = Held(pg, where)
    name, choice = "location_id", other_shelf
    if which == "borrower":
        _mode(pg, "Lend")
        name, choice = "borrower_id", borrower
    elif which == "location":
        _mode(pg, "Move")
    picker = pg.locator("select[name=borrower_id]" if which == "borrower" else PICKER[where["data"]])
    picker.click()
    picker.select_option(choice)
    _type_scan(pg, held, code)
    assert held.values(name) == [choice]
    expect(picker).to_have_value(choice)


@pytest.mark.firefox
def test_a_choice_with_the_keyboard_keeps_the_focus(scan_at, other_shelf, where):
    """The last press before it was a pointer's, which must not count any more."""
    pg = scan_at(where)
    picker = pg.locator(PICKER[where["data"]])
    _bare(pg)
    _tab_to(pg, picker)
    chosen = picker.input_value()
    # A shelf is chosen already on Shelf Fill, and it may be the last one.
    pg.keyboard.press("ArrowDown" if where is SCAN else "ArrowUp")
    expect(picker).not_to_have_value(chosen)
    pg.wait_for_timeout(100)  # time for a blur that must not come
    expect(picker).to_be_focused()
    pg.keyboard.press("9")  # a list box uses letters and digits itself
    _untouched(pg, where)
    expect(picker).to_be_focused()


def test_a_list_box_of_another_form_keeps_the_focus(scan_at):
    pg = scan_at(SCAN)
    pg.locator("[data-manual-toggle]").click()
    picker = pg.locator("[data-manual-host=panel] select[name=media_type]")
    picker.click()
    picker.select_option("dvd")
    pg.wait_for_timeout(100)  # time for a blur that must not come
    expect(picker).to_be_focused()


# --- 3. What is not taken ---


@pytest.mark.parametrize("where, control", [
    (SCAN, "#title-search-input"), (SCAN, "#default-tags"), (FILL, "#default-tags"),
    (SCAN, "[data-manual-host=panel] input[name=title]"),
], ids=["title search", "tags", "tags on shelf fill", "panel"])
def test_digits_typed_in_a_text_field_stay_there(scan_at, where, control):
    pg = scan_at(where)
    searches = []

    def answer(route):
        searches.append(route)
        route.fulfill(content_type="text/html", body="")

    pg.route("**/api/title-search**", answer)
    if "panel" in control:
        pg.locator("[data-manual-toggle]").click()
    pg.locator(control).click()
    pg.keyboard.type("1984")
    _untouched(pg, where)
    expect(pg.locator(control)).to_have_value("1984")
    if control == "#title-search-input":
        # The search waits 400 ms. Sent while the page closes, it would miss the route
        # and reach the server.
        for _ in range(100):
            if searches:
                break
            pg.wait_for_timeout(50)
        assert searches


def test_digits_typed_in_an_editable_element_stay_there(scan_at):
    pg = scan_at(SCAN)
    pg.evaluate("""() => { const editor = document.createElement('div'); editor.contentEditable = 'true';
        editor.id = 'an-editor'; document.body.append(editor); editor.focus(); }""")
    pg.keyboard.type("1984")
    _untouched(pg, SCAN)
    expect(pg.locator("#an-editor")).to_have_text("1984")


def test_digits_typed_with_the_launcher_open(scan_at, where):
    """The second time nothing in the dialog has the focus. The page behind it cannot
    get it either, but a half-typed code there must not be touched."""
    pg = scan_at(where)
    _bare(pg)
    pg.keyboard.press("Control+k")
    query = pg.locator("#page-launcher-query")
    expect(query).to_be_focused()
    pg.keyboard.type("1984")
    _untouched(pg, where)
    expect(query).to_have_value("1984")

    field = pg.locator(where["field"])
    field.evaluate("el => { el.value = '978'; el.setSelectionRange(3, 3); }")
    query.evaluate("el => el.blur()")
    pg.keyboard.type("1984")
    pg.wait_for_timeout(100)
    expect(field).to_have_value("978")
    assert field.evaluate("el => [el.selectionStart, el.selectionEnd]") == [3, 3]


def test_digits_typed_with_the_shortcut_help_open(scan_at, where):
    pg = scan_at(where)
    _bare(pg)
    pg.keyboard.press("?")
    expect(pg.locator("#shortcut-modal")).to_be_visible()
    pg.keyboard.type("1984")
    _untouched(pg, where)


@pytest.mark.parametrize("held_key", ["Control", "Alt", "Meta"])
def test_a_digit_with_a_modifier(scan_at, held_key):
    pg = scan_at(SCAN)
    _bare(pg)
    pg.keyboard.press(f"{held_key}+4")
    _untouched(pg, SCAN)
    pg.keyboard.press("4")  # the listener is alive
    expect(pg.locator(SCAN["field"])).to_be_focused()


def test_a_key_that_is_composing_or_was_handled(scan_at):
    pg = scan_at(SCAN)
    _bare(pg)
    _key(pg, isComposing=True)
    _untouched(pg, SCAN)
    pg.evaluate("document.body.addEventListener('keydown', e => e.preventDefault(), {once: true})")
    _key(pg)
    _untouched(pg, SCAN)
    _key(pg)  # the listener is alive
    expect(pg.locator(SCAN["field"])).to_be_focused()


@pytest.mark.parametrize("key, path", [("s", "/scan"), ("b", "/browse")])
def test_the_letters_that_open_a_page(scan_at, live_server, where, key, path):
    pg = scan_at(where)
    _bare(pg)
    with pg.expect_navigation(url=live_server["url"] + path, timeout=10_000):
        pg.keyboard.press(key)


def test_the_other_shortcuts(scan_at):
    pg = scan_at(SCAN)
    _bare(pg)
    pg.keyboard.press("/")
    expect(pg.locator("#title-search-input")).to_be_focused()
    _bare(pg)
    pg.keyboard.press("?")
    expect(pg.locator("#shortcut-modal")).to_be_visible()
    pg.keyboard.press("Escape")
    expect(pg.locator("#shortcut-modal")).to_be_hidden()
    _bare(pg)
    pg.keyboard.press("Control+k")
    expect(pg.locator("#page-launcher")).to_be_visible()
    _untouched(pg, SCAN)
