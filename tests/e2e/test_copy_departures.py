"""E2E: record, correct and undo that a copy left, on the item page.

Rows carry the `Left E2E` title prefix and are removed at the end of each test
with their places, scan history and people, so a later file never finds them
(G34, G253). Every assertion looks only at those rows. A departure is seeded
by SQL where the test is not about recording it.

Toasts are read from the toast container, which a reload empties: the toast
after a change of ownership must come from the *next* page (G267).
"""
import re
import sqlite3
import uuid

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _wait_held,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
    scoped_connect,
)

pytestmark = pytest.mark.e2e

PREFIX = "Left E2E"
PASSWORD = "Left-e2e-pass-1"
DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}
VIEWPORTS = [pytest.param(DESKTOP, id="desktop"), pytest.param(PHONE, id="phone")]
ITEM_URL = re.compile(r"/item/\d+")
LONG_NOTE = "W" * 500


def _db(data_dir):
    return sqlite3.connect(str(data_dir / "shelf.db"))


@pytest.fixture
def own_rows(live_server):
    """Removes this file's items, places, scan history and people afterwards."""
    yield
    conn = _db(live_server["data_dir"])
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        orphans = set(conn.execute("PRAGMA foreign_key_check"))
        conn.execute("DELETE FROM scan_log WHERE item_id IN (SELECT id FROM items WHERE title LIKE 'Left E2E %')")
        conn.execute("DELETE FROM items WHERE title LIKE 'Left E2E %'")
        conn.execute("DELETE FROM locations WHERE name LIKE 'Left E2E %'")
        ids = [r[0] for r in conn.execute("SELECT id FROM users WHERE username LIKE 'left_e2e_%'")]
        for user_id in ids:
            conn.execute("DELETE FROM household_members WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
        assert set(conn.execute("PRAGMA foreign_key_check")) <= orphans
    finally:
        conn.close()


def _title(name):
    return f"{PREFIX} {name} {uuid.uuid4().hex[:6]}"


def _seed(data_dir, name, *, copies=2, departed=(), note=None, barcode=None, **item_fields):
    """An owned book with `copies` copies; returns (item id, [copy ids], [place names]).

    `departed` lists the 1-based copy numbers that have already left, with a
    note on each when `note` is given. The first live copy is the primary.
    """
    title = _title(name)
    fields = {"owned": 1, **item_fields}
    item = insert_item(data_dir, title=title, **fields)
    conn = _db(data_dir)
    ids, places = [], []
    try:
        for number in range(1, copies + 1):
            place = f"Left E2E place {number} {uuid.uuid4().hex[:6]}"
            loc = conn.execute("INSERT INTO locations (name) VALUES (?)", (place,)).lastrowid
            gone = number in departed
            primary = int(not gone and not any(
                n not in departed for n in range(1, number)))
            ids.append(conn.execute(
                "INSERT INTO item_copies (item_id, copy_number, location_id, is_primary, copy_barcode,"
                " left_on, left_reason, left_note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (item, number, loc, primary, barcode if (barcode and number == 1) else None,
                 "2026-01-02" if gone else None, "donated" if gone else None,
                 note if gone else None),
            ).lastrowid)
            places.append(place)
        first_live = next((n for n in range(1, copies + 1) if n not in departed), None)
        if first_live:
            conn.execute("UPDATE items SET location_id = (SELECT location_id FROM item_copies WHERE id = ?) WHERE id = ?",
                         (ids[first_live - 1], item))
        conn.commit()
    finally:
        conn.close()
    return item, ids, places


def _stored(data_dir, item_id):
    conn = _db(data_dir)
    try:
        owned = conn.execute("SELECT owned FROM items WHERE id = ?", (item_id,)).fetchone()[0]
        copies = conn.execute(
            "SELECT copy_number, left_on, left_reason, left_note FROM item_copies WHERE item_id = ? ORDER BY copy_number",
            (item_id,)).fetchall()
        return owned, copies
    finally:
        conn.close()


def _seed_viewer(data_dir):
    from app.auth import hash_password

    name = f"left_e2e_viewer_{uuid.uuid4().hex[:6]}"
    conn = scoped_connect(data_dir / "shelf.db", household_id=1)
    try:
        user_id = conn.execute(
            "INSERT INTO users (username, password, display_name, role) VALUES (?, ?, ?, ?) RETURNING id",
            (name, hash_password(PASSWORD), name, "viewer"),
        ).fetchone()[0]
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'viewer')", (user_id,))
        conn.commit()
    finally:
        conn.close()
    return name


def _open(page, live_server, item, viewport):
    page.set_viewport_size(viewport)
    page.goto(f"{live_server['url']}/item/{item}")
    page.wait_for_load_state("networkidle")


def _settled(page):
    """A swap has landed and its controls are bound (G189)."""
    expect(page.locator(".htmx-added")).to_have_count(0)


def _toast(page, text):
    expect(page.locator("#toast-container").get_by_text(text, exact=True)).to_be_visible()


def _is_post(suffix):
    return lambda r: r.request.method == "POST" and r.url.split("?")[0].endswith(suffix)


def _open_form(page, copy_id):
    """Edit, then 'This copy has left…'; the first reason takes the focus."""
    page.get_by_test_id(f"edit-copy-{copy_id}").click()
    page.get_by_test_id(f"copy-left-{copy_id}").click()
    expect(page.get_by_test_id("departure-form")).to_be_visible()
    _settled(page)


def _no_overflow(page):
    assert page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_a_copy_leaves_is_corrected_and_comes_back(live_server, authed_page, own_rows, viewport):
    page, data = authed_page, live_server["data_dir"]
    item, (c1, c2), (_place1, place2) = _seed(data, f"Pair {viewport['width']}")
    _open(page, live_server, item, viewport)

    # A copy of two leaves: the other one's location shows, the list names it.
    _open_form(page, c1)
    first = page.get_by_test_id("departure-reason-donated")
    expect(first).to_be_focused()
    for reason in ("donated", "sold", "gifted", "replaced", "lost"):
        expect(page.get_by_test_id(f"departure-reason-{reason}")).not_to_be_checked()
    expect(page.get_by_test_id("departure-ownership")).to_have_count(0)
    first.check()
    with page.expect_response(_is_post(f"/copies/{c1}/departure")) as reply:
        page.get_by_test_id("departure-save").click()
    assert reply.value.status == 200
    row = page.get_by_test_id(f"departed-copy-{c1}")
    expect(row).to_contain_text("#1")
    expect(row).to_contain_text("Donated")
    _toast(page, "Copy #1 recorded as gone")
    # The place names also sit in the Add copy form's menu, so read the links.
    places = page.locator("#item-copies a[href*='location_filter']")
    expect(places).to_have_count(1)
    expect(places).to_have_text(place2)
    _settled(page)
    assert _stored(data, item)[0] == 1

    # Correct its date and reason.
    page.get_by_test_id(f"edit-departure-{c1}").click()
    expect(page.get_by_test_id("departure-form")).to_be_visible()
    expect(page.get_by_test_id("departure-reason-donated")).to_be_checked()
    expect(page.get_by_test_id("departure-ownership")).to_have_count(0)
    _settled(page)
    page.get_by_test_id("departure-reason-sold").check()
    page.get_by_test_id("departure-date").fill("2026-01-03")
    with page.expect_response(_is_post(f"/copies/{c1}/departure/edit")):
        page.get_by_test_id("departure-save").click()
    row = page.get_by_test_id(f"departed-copy-{c1}")
    expect(row).to_contain_text("Sold")
    expect(row).to_contain_text("2026-01-03")
    _toast(page, "Departure saved")
    _settled(page)
    assert _stored(data, item)[1][0][1:3] == ("2026-01-03", "sold")

    # Put it back.
    with page.expect_response(_is_post(f"/copies/{c1}/departure/return")):
        page.get_by_test_id(f"put-back-copy-{c1}").click()
    expect(page.get_by_test_id("departed-list")).to_have_count(0)
    _toast(page, "Copy #1 is back")
    _settled(page)
    assert all(c[1] is None for c in _stored(data, item)[1])

    # The last copy: send it without the ownership answer, read why, then answer.
    # One copy leaves first, so the next is the last.
    _open_form(page, c1)
    page.get_by_test_id("departure-reason-lost").check()
    with page.expect_response(_is_post(f"/copies/{c1}/departure")):
        page.get_by_test_id("departure-save").click()
    expect(page.get_by_test_id(f"departed-copy-{c1}")).to_be_visible()
    _settled(page)
    _open_form(page, c2)
    expect(page.get_by_test_id("departure-ownership")).to_be_visible()
    page.get_by_test_id("departure-reason-gifted").check()
    page.get_by_test_id("departure-note").fill("To Sam,\nwith the dust jacket")
    with page.expect_response(_is_post(f"/copies/{c2}/departure")) as refused:
        page.get_by_test_id("departure-save").click()
    assert refused.value.status == 200
    error = page.get_by_test_id("departure-error")
    expect(error).to_have_text("This is the last copy. Say whether you still own it.")
    expect(error).to_be_in_viewport()
    expect(page.get_by_test_id("departure-save")).to_be_focused()
    expect(page.get_by_test_id("departure-reason-gifted")).to_be_checked()
    expect(page.get_by_test_id("departure-note")).to_have_value("To Sam,\nwith the dust jacket")
    assert _stored(data, item)[1][1][1] is None
    _settled(page)

    page.get_by_test_id("departure-gone").check()
    with page.expect_navigation(url=ITEM_URL):
        page.get_by_test_id("departure-save").click()
    _toast(page, "Copy #2 recorded as gone. The item is no longer marked as owned.")
    assert _stored(data, item)[0] == 0
    page.reload()
    page.wait_for_load_state("networkidle")
    expect(page.locator("#toast-container > *")).to_have_count(0)
    assert page.evaluate("sessionStorage.getItem('shelf-page-flash')") is None
    expect(page.get_by_test_id(f"departed-note-{c2}")).to_have_text("To Sam,\nwith the dust jacket")

    # Putting one back makes the item owned again, by way of a reload.
    with page.expect_navigation(url=ITEM_URL):
        page.get_by_test_id(f"put-back-copy-{c2}").click()
    _toast(page, "Copy #2 is back, and the item is marked as owned again.")
    assert _stored(data, item)[0] == 1
    page.get_by_test_id(f"put-back-copy-{c1}").click()
    _toast(page, "Copy #1 is back")
    expect(page.get_by_test_id("departed-list")).to_have_count(0)
    assert_page_quiet(page)


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_putting_a_copy_back_on_a_wishlisted_item_clears_the_badge(live_server, authed_page, own_rows, viewport):
    page, data = authed_page, live_server["data_dir"]
    item, (copy,), _ = _seed(data, f"Wish {viewport['width']}", copies=1, departed=(1,),
                             owned=0, wishlisted=True)
    _open(page, live_server, item, viewport)
    expect(page.get_by_test_id("wishlist-badge")).to_be_visible()
    with page.expect_navigation(url=ITEM_URL):
        page.get_by_test_id(f"put-back-copy-{copy}").click()
    _toast(page, "Copy #1 is back, and the item is marked as owned again.")
    expect(page.get_by_test_id("wishlist-badge")).to_have_count(0)
    assert _stored(data, item)[0] == 1
    assert_page_quiet(page)


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_an_unbroken_500_character_note_never_widens_the_page(live_server, authed_page, own_rows, viewport):
    page, data = authed_page, live_server["data_dir"]
    item, (copy, _live), _ = _seed(data, f"Long {viewport['width']}", departed=(1,), note=LONG_NOTE)
    _open(page, live_server, item, viewport)
    note = page.get_by_test_id(f"departed-note-{copy}")
    expect(note).to_have_text(LONG_NOTE)
    expect(note).to_be_visible()
    _no_overflow(page)

    page.get_by_test_id(f"edit-departure-{copy}").click()
    expect(page.get_by_test_id("departure-note")).to_have_value(LONG_NOTE)
    expect(page.get_by_test_id("departure-note")).to_be_visible()
    _settled(page)
    _no_overflow(page)
    # The same text, typed into a fresh form, is what the server then keeps whole.
    page.get_by_test_id("departure-cancel").click()
    expect(page.get_by_test_id(f"departed-note-{copy}")).to_have_text(LONG_NOTE)
    assert_page_quiet(page)


def test_an_owned_item_with_no_copy_is_recorded_from_its_own_button(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    item, _, _ = _seed(data, "Bare", copies=0)
    _open(page, live_server, item, DESKTOP)
    expect(page.get_by_test_id("add-copy")).to_be_visible()
    page.get_by_test_id("item-left").click()
    expect(page.get_by_test_id("departure-form")).to_be_visible()
    expect(page.locator("#departure-heading")).to_have_text("This item has left")
    _settled(page)
    page.get_by_test_id("departure-reason-lost").check()
    page.get_by_test_id("departure-gone").check()
    with page.expect_navigation(url=ITEM_URL):
        page.get_by_test_id("departure-save").click()
    expect(page.locator("#toast-container")).to_contain_text("The item is no longer marked as owned.")
    owned, copies = _stored(data, item)
    assert owned == 0
    assert [c[2] for c in copies] == ["lost"]
    expect(page.locator("[data-testid^=departed-copy-]")).to_have_count(1)
    expect(page.get_by_test_id("item-left")).to_have_count(0)
    assert_page_quiet(page)


def test_the_keyboard_alone_opens_fills_and_submits_the_form(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    item, _, _ = _seed(data, "Keys", copies=0)
    _open(page, live_server, item, PHONE)
    page.get_by_test_id("item-left").focus()
    page.keyboard.press("Enter")
    expect(page.get_by_test_id("departure-form")).to_be_visible()
    _settled(page)
    expect(page.get_by_test_id("departure-reason-donated")).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_test_id("departure-reason-sold")).to_be_checked()
    page.keyboard.press("Tab")
    expect(page.get_by_test_id("departure-date")).to_be_focused()
    # A date input has a stop for its month, day and year, and for its picker.
    for _ in range(6):
        if page.evaluate("document.activeElement.dataset.testid") == "departure-note":
            break
        page.keyboard.press("Tab")
    expect(page.get_by_test_id("departure-note")).to_be_focused()
    page.keyboard.type("Sold at the fair")
    page.keyboard.press("Tab")
    expect(page.get_by_test_id("departure-gone")).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_test_id("departure-kept")).to_be_checked()
    page.keyboard.press("Tab")
    expect(page.get_by_test_id("departure-save")).to_be_focused()
    with page.expect_response(_is_post("/departure")):
        page.keyboard.press("Enter")
    expect(page.locator("[data-testid^=departed-copy-]")).to_have_count(1)
    owned, copies = _stored(data, item)
    assert owned == 1
    assert copies[0][2:] == ("sold", "Sold at the fair")
    assert_page_quiet(page)


def _focus_is_on_the_page(page):
    """No control has it, once the page has painted (G286)."""
    page.wait_for_load_state("networkidle")
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    assert page.evaluate("document.activeElement.tagName") == "BODY"


def _focused_and_in_view(page, control):
    """It has the focus and stands between the sticky bar and the window's end.
    The browser puts the old scroll position back late, so wait for the load."""
    expect(control).to_be_focused()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(300)
    expect(control).to_be_focused()
    edges = control.evaluate("""el => {
        const r = el.getBoundingClientRect();
        const bar = document.querySelector('nav.sticky').getBoundingClientRect();
        return {bar: bar.bottom, top: r.top, bottom: r.bottom, height: innerHeight};
    }""")
    assert edges["bar"] <= edges["top"] < edges["bottom"] <= edges["height"], edges


@pytest.mark.parametrize("viewport", [
    pytest.param(DESKTOP, id="desktop"), pytest.param({"width": 640, "height": 480}, id="short")])
@pytest.mark.parametrize("copies", [1, 0], ids=["last-copy", "no-copy-row"])
def test_the_focus_follows_the_copy_through_both_reloads(live_server, authed_page, own_rows, copies, viewport):
    """Each change of ownership reloads the page, and the control that was
    pressed is gone after it. The copy's own Edit takes the focus. A short
    window is also what a zoomed desktop gives."""
    page, data = authed_page, live_server["data_dir"]
    item, ids, _ = _seed(data, f"Focus {copies}", copies=copies)
    _open(page, live_server, item, viewport)
    if copies:
        _open_form(page, ids[0])
    else:
        page.get_by_test_id("item-left").click()
        expect(page.get_by_test_id("departure-form")).to_be_visible()
        _settled(page)
    page.get_by_test_id("departure-reason-lost").check()
    page.get_by_test_id("departure-gone").check()
    page.keyboard.press("Tab")
    expect(page.get_by_test_id("departure-save")).to_be_focused()
    with page.expect_navigation(url=ITEM_URL):
        page.keyboard.press("Enter")
    _toast(page, "Copy #1 recorded as gone. The item is no longer marked as owned.")
    departed = page.locator("[data-testid^=edit-departure-]")
    _focused_and_in_view(page, departed)
    page.reload()
    _focus_is_on_the_page(page)

    departed.focus()
    page.keyboard.press("Tab")
    expect(page.locator("[data-testid^=put-back-copy-]")).to_be_focused()
    with page.expect_navigation(url=ITEM_URL):
        page.keyboard.press("Enter")
    _toast(page, "Copy #1 is back, and the item is marked as owned again.")
    _focused_and_in_view(page, page.locator("[data-testid^=edit-copy-]"))
    page.reload()
    _focus_is_on_the_page(page)
    assert_page_quiet(page)


def _plant(page, **entry):
    """Leave a message for the next page, as shelfReloadWithToast does."""
    page.evaluate("e => sessionStorage.setItem('shelf-page-flash', JSON.stringify(e))",
                  {"message": "Planted", "type": "success", **entry})


def test_a_saved_focus_is_used_only_when_it_can_be(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    item, (copy,), _ = _seed(data, "Planted", copies=1)
    _open(page, live_server, item, DESKTOP)
    for entry in ({"focus": "no-such-element"}, {"focus": 7}, {"focus": ""}, {}):
        _plant(page, **entry)
        page.reload()
        _toast(page, "Planted")
        _focus_is_on_the_page(page)
    # The same way with a real id, so the four above were read at all.
    _plant(page, focus=f"copy-edit-{copy}")
    page.reload()
    edit = page.get_by_test_id(f"edit-copy-{copy}")
    expect(edit).to_be_focused()

    # A control that has the focus first keeps it.
    page.add_init_script("""document.addEventListener('DOMContentLoaded', () => {
        const b = document.querySelector('[data-testid="add-copy"]');
        if (b) b.focus();
    })""")
    _plant(page, focus=f"copy-edit-{copy}")
    page.reload()
    _toast(page, "Planted")
    expect(page.get_by_test_id("add-copy")).to_be_focused()
    assert_page_quiet(page)


def test_a_stopped_reload_leaves_no_focus_for_a_later_visit(live_server, authed_page, own_rows):
    """The reload can fail or be stopped. Its focus belongs to it alone: opening
    the page later shows the message and moves nothing."""
    page, data = authed_page, live_server["data_dir"]
    item, (copy,), _ = _seed(data, "Stopped", copies=1)
    _open(page, live_server, item, DESKTOP)
    stopped = []

    def stop(route):
        stopped.append(route.request.url)
        route.fulfill(status=204)

    page.route(f"**/item/{item}", stop, times=1)
    page.evaluate("""id => setTimeout(() => document.body.dispatchEvent(new CustomEvent(
        'shelfReloadWithToast', {detail: {message: 'Planted', type: 'success', focus: id}})), 0)""",
                  f"copy-edit-{copy}")
    for _ in range(100):
        if stopped:
            break
        page.wait_for_timeout(50)
    assert stopped
    page.wait_for_timeout(300)

    page.goto(f"{live_server['url']}/item/{item}")
    _toast(page, "Planted")
    _focus_is_on_the_page(page)


def test_a_viewer_sees_the_row_but_not_the_note_or_a_control(live_server, browser, authed_page, own_rows):
    data = live_server["data_dir"]
    item, (copy, _live), _ = _seed(data, "Viewer", departed=(1,), note="Private words for editors")
    viewer = _seed_viewer(data)
    ctx = browser.new_context(viewport=DESKTOP)
    page = attach_page_guard(ctx.new_page())
    try:
        page.goto(f"{live_server['url']}/login")
        page.fill("input[name=username]", viewer)
        page.fill("input[name=password]", PASSWORD)
        page.click("button[type=submit]")
        page.wait_for_url(f"{live_server['url']}/", timeout=10_000)
        page.goto(f"{live_server['url']}/item/{item}")
        page.wait_for_load_state("networkidle")
        row = page.get_by_test_id(f"departed-copy-{copy}")
        expect(row).to_contain_text("Donated")
        expect(page.get_by_test_id(f"departed-note-{copy}")).to_have_count(0)
        for testid in (f"edit-departure-{copy}", f"put-back-copy-{copy}", "item-left"):
            expect(page.get_by_test_id(testid)).to_have_count(0)
        source = page.content()
        assert "Private words for editors" not in source
        assert "/departure" not in source
        assert_page_quiet(page)
    finally:
        ctx.close()


def test_scanning_a_departed_copys_label_says_so_and_links_to_the_item(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    code = f"LEFT-E2E-{uuid.uuid4().hex[:8].upper()}"
    item, (copy, _live), _ = _seed(data, "Scanned", departed=(1,), barcode=code)
    title = _stored_title(data, item)
    page.goto(f"{live_server['url']}/scan")
    page.wait_for_load_state("networkidle")
    page.fill("#isbn-input", code)
    with page.expect_response(lambda r: r.url.endswith("/api/scan") and r.request.method == "POST"):
        page.get_by_test_id("scan-submit").click()
    card = page.locator("#scan-results [data-scan-status=copy_left]").filter(has_text=title)
    expect(card).to_have_count(1)
    expect(card.locator("[data-scan-detail]")).to_have_text("Copy #1 was donated on 2026-01-02")
    expect(card).to_contain_text("no longer here")
    assert "warning" in card.locator("span", has_text="no longer here").first.get_attribute("class")
    with page.expect_navigation(url=re.compile(rf"/item/{item}$")):
        card.get_by_role("link", name=title).click()
    expect(page.get_by_test_id(f"departed-copy-{copy}")).to_be_visible()
    assert_page_quiet(page)


def _stored_title(data, item):
    conn = _db(data)
    try:
        return conn.execute("SELECT title FROM items WHERE id = ?", (item,)).fetchone()[0]
    finally:
        conn.close()


def _enter(page, control):
    """Reach it with Tab from where the focus is, press it, and wait until the
    answer's controls work. `focus()` would also reach a control Tab skips (G288)."""
    expect(control).to_be_visible()
    key = "Tab" if control.evaluate(
        "el => document.activeElement.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING"
    ) else "Shift+Tab"
    for _ in range(80):
        page.keyboard.press(key)
        if control.evaluate("el => el === document.activeElement"):
            break
    expect(control).to_be_focused()
    _next_enter(page)


def _next_enter(page):
    """Enter on whatever has the focus, without moving it first."""
    with page.expect_response(lambda r: "/api/items/" in r.url and r.status == 200):
        page.keyboard.press("Enter")
    _settled(page)


@pytest.mark.parametrize("viewport", [
    pytest.param(DESKTOP, id="desktop"), pytest.param(PHONE, id="phone"),
    pytest.param({"width": 640, "height": 480}, id="short")])
def test_the_keyboard_goes_on_after_each_copy_change(live_server, authed_page, own_rows, viewport):
    """The pressed control is gone after every one of these swaps. The answer
    names the next one, and Enter works on it at once."""
    page, data = authed_page, live_server["data_dir"]
    item, (first, second), _ = _seed(data, "Go on", copies=2)
    conn = _db(data)
    conn.execute("UPDATE item_copies SET missing_since = '2026-12-01' WHERE id = ?", (first,))
    conn.commit()
    conn.close()
    _open(page, live_server, item, viewport)
    edit = page.get_by_test_id(f"edit-copy-{second}")
    edit_departed = page.get_by_test_id(f"edit-departure-{second}")
    place = page.locator(f"#copy-location-{second}")
    cancel = page.get_by_test_id("cancel-copy")
    left = page.get_by_test_id(f"copy-left-{second}")

    _enter(page, edit)
    _focused_and_in_view(page, place)
    before = place.input_value()
    page.keyboard.press("ArrowUp")  # the select's own key
    assert place.input_value() != before

    _enter(page, page.get_by_test_id("assign-copy-code"))
    barcode = page.locator(f"#copy-barcode-{second}")
    _focused_and_in_view(page, barcode)
    expect(barcode).to_have_value(re.compile(r"^SHF-"))
    # Enter inside a text field is Save too.
    _next_enter(page)
    _focused_and_in_view(page, edit)

    _next_enter(page)
    _enter(page, page.get_by_test_id("save-copy"))
    _focused_and_in_view(page, edit)

    _next_enter(page)
    _enter(page, cancel)
    _focused_and_in_view(page, edit)

    _next_enter(page)
    _enter(page, left)
    expect(page.get_by_test_id("departure-reason-donated")).to_be_focused()
    _enter(page, page.get_by_test_id("departure-cancel"))
    _focused_and_in_view(page, edit)

    _next_enter(page)
    _enter(page, left)
    page.keyboard.press("Space")
    expect(page.get_by_test_id("departure-reason-donated")).to_be_checked()
    _enter(page, page.get_by_test_id("departure-save"))
    _focused_and_in_view(page, edit_departed)

    _next_enter(page)
    _enter(page, page.get_by_test_id("departure-save"))
    _focused_and_in_view(page, edit_departed)
    _next_enter(page)
    _enter(page, page.get_by_test_id("departure-cancel"))
    _focused_and_in_view(page, edit_departed)

    _enter(page, page.get_by_test_id(f"put-back-copy-{second}"))
    _focused_and_in_view(page, edit)

    _enter(page, page.get_by_test_id(f"copy-found-{first}"))
    _focused_and_in_view(page, page.get_by_test_id(f"edit-copy-{first}"))

    _enter(page, page.get_by_test_id("add-copy"))
    added = [c[0] for c in _copy_ids(data, item) if c[0] not in (first, second)]
    assert len(added) == 1
    _focused_and_in_view(page, page.get_by_test_id(f"edit-copy-{added[0]}"))

    # One of three: the first copy left takes the focus.
    messages = []
    page.on("dialog", lambda d: (messages.append(d.message), d.accept()))
    _next_enter(page)
    _enter(page, page.get_by_test_id("remove-copy"))
    assert messages == ["Move copy #3 to Trash? Restore it from Trash to get it back."]
    _focused_and_in_view(page, page.get_by_test_id(f"edit-copy-{first}"))
    _next_enter(page)
    _enter(page, page.get_by_test_id("remove-copy"))
    _focused_and_in_view(page, edit)

    # The last copy: only the form to add one is left.
    _next_enter(page)
    _enter(page, page.get_by_test_id("remove-copy"))
    assert messages[1:] == [f"Move copy #{n} to Trash? Restore it from Trash to get it back." for n in (1, 2)]
    _focused_and_in_view(page, page.locator("#copy-add-location"))
    page.keyboard.press("Tab")
    expect(page.get_by_test_id("add-copy")).to_be_focused()
    page.keyboard.press("Tab")
    expect(page.get_by_test_id("item-left")).to_be_focused()

    # Cancel on an item with no copy goes back to that button.
    _next_enter(page)
    expect(page.get_by_test_id("departure-reason-donated")).to_be_focused()
    _enter(page, page.get_by_test_id("departure-cancel"))
    _focused_and_in_view(page, page.get_by_test_id("item-left"))
    _next_enter(page)
    expect(page.get_by_test_id("departure-form")).to_be_visible()
    assert_page_quiet(page)


def _copy_ids(data_dir, item_id):
    conn = _db(data_dir)
    try:
        return conn.execute("SELECT id FROM item_copies WHERE item_id = ? ORDER BY id", (item_id,)).fetchall()
    finally:
        conn.close()


def test_the_focus_arrives_when_the_control_already_works(live_server, authed_page, own_rows):
    """htmx binds what it swapped in after a delay (G189). A press in the moment
    the focus arrives must be sent, so the focus comes after that."""
    page, data = authed_page, live_server["data_dir"]
    item, (copy,), _ = _seed(data, "At once", copies=1)
    _open(page, live_server, item, DESKTOP)
    _enter(page, page.get_by_test_id(f"edit-copy-{copy}"))
    page.evaluate("""id => document.addEventListener('focusin', e => {
        if (e.target.id === id) e.target.click();
    })""", f"copy-edit-{copy}")
    _enter(page, page.get_by_test_id("cancel-copy"))
    expect(page.locator(f"#copy-location-{copy}")).to_be_focused()
    assert_page_quiet(page)


def test_a_focus_moved_while_the_save_is_out_stays(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    item, (copy,), _ = _seed(data, "Held", copies=1)
    _open(page, live_server, item, DESKTOP)
    _enter(page, page.get_by_test_id(f"edit-copy-{copy}"))
    held = []
    page.route(f"**/api/items/{item}/copies/{copy}", lambda route: held.append(route))
    page.get_by_test_id("save-copy").focus()
    page.keyboard.press("Enter")
    _wait_held(page, held)
    menu = page.get_by_test_id("account-menu-button")
    menu.focus()
    with page.expect_response(_is_post(f"/copies/{copy}")):
        held[0].continue_()
    expect(page.get_by_test_id(f"edit-copy-{copy}")).to_be_visible()
    _settled(page)
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    expect(menu).to_be_focused()

    # The event itself: an id that is not there, or no id, moves nothing.
    menu.blur()
    for detail in ({"id": "no-such-element"}, {"id": 7}, {"id": ""}, {}):
        page.evaluate("d => document.body.dispatchEvent(new CustomEvent('shelfFocus', {detail: d}))", detail)
        _focus_is_on_the_page(page)
    assert_page_quiet(page)
