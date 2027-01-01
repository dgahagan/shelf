"""E2E: a book that the library borrowed (#368), from the edit form to Returned."""

import re
import sqlite3
import struct
import zlib
from datetime import date, timedelta
from itertools import combinations, product

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, insert_item

pytestmark = pytest.mark.e2e

LATE = (date.today() - timedelta(days=2)).isoformat()
LATER = (date.today() + timedelta(days=20)).isoformat()
LONG = "Bibliothek" * 9


@pytest.fixture
def db(live_server):
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    conn.execute("PRAGMA foreign_keys=ON")  # the cascade (G149)
    yield conn
    conn.execute("DELETE FROM items WHERE title LIKE 'E2E Borrowed%'")
    conn.commit()
    conn.close()


def _cover():
    """A plain PNG, 300 by 450. No picture library: the locked test packages have none."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = (b"\0" + bytes((120, 130, 110)) * 300) * 450
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 300, 450, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def _loan(db, item, lender="City library", due=None):
    db.execute("INSERT INTO borrowings (item_id, lender, borrowed_on, due_date) VALUES (?, ?, date('now'), ?)",
               (item, lender, due))
    db.commit()


def test_borrow_and_return_with_the_keyboard(live_server, authed_page, db):
    page, base = authed_page, live_server["url"]
    item = insert_item(live_server["data_dir"], title="E2E Borrowed One", owned=1)
    page.goto(f"{base}/item/{item}/edit")
    owned = page.get_by_role("checkbox", name="I own this item", exact=True)
    borrowed = page.get_by_role("checkbox", name="Borrowed", exact=True)
    lender = page.get_by_label("Borrowed from")
    expect(owned).to_be_checked()
    expect(lender).to_be_hidden()

    # The two boxes switch each other off.
    borrowed.focus()
    page.keyboard.press("Space")
    expect(borrowed).to_be_checked()
    expect(owned).not_to_be_checked()
    expect(lender).to_be_visible()
    owned.focus()
    page.keyboard.press("Space")
    expect(borrowed).not_to_be_checked()
    expect(lender).to_be_hidden()
    borrowed.focus()
    page.keyboard.press("Space")
    expect(lender).to_be_visible()  # Tab goes past a field that is not shown yet
    page.keyboard.press("Tab")
    expect(lender).to_be_focused()
    page.keyboard.type("Anna")
    page.get_by_label("Due back").fill(LATE)
    lender.press("Enter")
    page.wait_for_url(f"{base}/item/{item}")

    line = page.get_by_test_id("borrowed-line")
    expect(line).to_contain_text("Borrowed from Anna on")
    expect(line).to_contain_text("Overdue")

    # Change date: a closed form that a key opens.
    change = page.get_by_role("button", name="Change date: E2E Borrowed One")
    expect(change).to_have_attribute("aria-expanded", "false")
    change.focus()
    page.keyboard.press("Enter")
    expect(change).to_have_attribute("aria-expanded", "true")
    line.get_by_label("Due back").fill(LATER)
    line.get_by_role("button", name="Save").press("Enter")
    expect(line).to_contain_text(f"due back {LATER}")
    expect(line).not_to_contain_text("Overdue")

    line.get_by_role("button", name="Returned").press("Enter")
    expect(page.get_by_test_id("borrowed-before")).to_contain_text("Borrowed before (1)")
    expect(line).to_have_count(0)
    assert db.execute("SELECT owned FROM items WHERE id = ?", (item,)).fetchone()[0] == 0
    assert_page_clean(page)


def test_a_refused_save_keeps_what_was_typed(live_server, authed_page, db):
    """Another tab said "I own this" and this one says "Borrowed": the form as sent stays."""
    page, base = authed_page, live_server["url"]
    item = insert_item(live_server["data_dir"], title="E2E Borrowed Typed", owned=0)
    page.goto(f"{base}/item/{item}/edit")
    page.get_by_role("checkbox", name="Borrowed", exact=True).check()
    page.get_by_label("Borrowed from").fill("Anna")
    page.evaluate("() => { document.getElementById('lender').removeAttribute('maxlength'); }")
    page.get_by_label("Borrowed from").fill("x" * 101)
    page.get_by_label("Borrowed from").press("Enter")
    expect(page.get_by_test_id("edit-error")).to_contain_text("at most 100 characters")
    expect(page.get_by_label("Borrowed from")).to_have_value("x" * 101)
    page.get_by_label("Borrowed from").fill("Anna")
    page.get_by_label("Borrowed from").press("Enter")
    page.wait_for_url(f"{base}/item/{item}")
    expect(page.get_by_test_id("borrowed-line")).to_contain_text("Borrowed from Anna")
    assert_page_clean(page)


def test_the_borrowing_page_returns_and_stays(live_server, authed_page, db):
    page, base = authed_page, live_server["url"]
    for title, due in (("E2E Borrowed Late", LATE), ("E2E Borrowed Later", LATER)):
        _loan(db, insert_item(live_server["data_dir"], title=title, owned=0), due=due)
    page.goto(f"{base}/borrowing")
    rows = page.get_by_test_id("borrowed-loan")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("E2E Borrowed Late")
    page.get_by_role("button", name="Returned: E2E Borrowed Late", exact=True).click()
    expect(rows).to_have_count(1)
    expect(page).to_have_url(f"{base}/borrowing")
    page.get_by_role("button", name="Change date: E2E Borrowed Later").click()
    rows.first.get_by_label("Due back").fill("")
    rows.first.get_by_role("button", name="Save").click()
    expect(rows.first).to_contain_text("No due date")
    expect(page).to_have_url(f"{base}/borrowing")
    assert_page_clean(page)


def test_the_date_of_a_lent_item_and_the_bell(live_server, authed_page, db):
    page, base = authed_page, live_server["url"]
    item = insert_item(live_server["data_dir"], title="E2E Borrowed Lent", owned=1)
    db.execute("INSERT OR IGNORE INTO borrowers (name) VALUES ('E2E Anna')")
    db.execute("INSERT INTO checkouts (item_id, borrower_id, checked_out, due_date) "
               "SELECT ?, id, datetime('now', '-9 days'), ? FROM borrowers WHERE name = 'E2E Anna'", (item, LATE))
    db.commit()
    page.goto(f"{base}/item/{item}")
    page.get_by_role("button", name="Change date: E2E Borrowed Lent · E2E Anna").press("Enter")
    box = page.get_by_test_id("lent-actions")
    box.get_by_label("Due back").fill((date.today() + timedelta(days=1)).isoformat())
    box.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Lent to E2E Anna")).to_contain_text((date.today() + timedelta(days=1)).isoformat())
    _loan(db, insert_item(live_server["data_dir"], title="E2E Borrowed Late", owned=0), due=LATE)
    page.goto(f"{base}/browse")
    page.get_by_role("button", name=re.compile("^Notices")).click()
    expect(page.locator("[data-notice=lent_soon]")).to_contain_text("due back to you soon")
    page.locator("[data-notice=borrowed]").click()
    expect(page).to_have_url(f"{base}/borrowing")
    assert_page_clean(page)


def test_the_days_of_the_reminder_are_saved(live_server, authed_page, db):
    page, base = authed_page, live_server["url"]
    page.goto(f"{base}/settings?tab=library")
    days = page.get_by_label("Remind before the due date (days)")
    expect(days).to_have_value("3")
    days.fill("5")
    with page.expect_response(lambda r: r.url.endswith("/api/settings/lending")):
        days.press("Enter")
    page.goto(f"{base}/settings?tab=library")
    expect(days).to_have_value("5")
    db.execute("DELETE FROM settings WHERE key = 'lending_remind_days'")
    assert_page_clean(page)


_CONTRAST = """(el) => {
    const rgb = (c) => { const x = document.createElement('canvas').getContext('2d');
        x.fillStyle = c; x.fillRect(0, 0, 1, 1); return [...x.getImageData(0, 0, 1, 1).data]; };
    const lum = (c) => { const [r, g, b] = c.slice(0, 3).map(v => { v /= 255;
        return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
    let box = el;
    while (rgb(getComputedStyle(box).backgroundColor)[3] < 255) box = box.parentElement;
    const [a, b] = [lum(rgb(getComputedStyle(el).color)), lum(rgb(getComputedStyle(box).backgroundColor))];
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1280])
def test_it_fits_and_can_be_read(live_server, authed_page, db, width, scheme):
    page, base = authed_page, live_server["url"]
    page.set_viewport_size({"width": width, "height": 900})
    page.emulate_media(color_scheme=scheme)
    ids = [insert_item(live_server["data_dir"], title=f"E2E Borrowed Look {n}", owned=0, wishlisted=n == 1)
           for n in range(2)]
    _loan(db, ids[0], lender=LONG, due=LATE)
    _loan(db, ids[1], due=LATER)
    for path in (f"/item/{ids[0]}", f"/item/{ids[1]}/edit", "/borrowing", "/browse?q=E2E+Borrowed+Look"):
        page.goto(base + path)
        expect(page.get_by_text(re.compile("Borrowed|Bring back")).first).to_be_attached()
        wide = page.evaluate("() => document.documentElement.scrollWidth - innerWidth")
        assert wide <= 0, f"{path} is {wide}px too wide"
    for view in ("list", "grid"):  # ends on the cards
        page.evaluate("(v) => localStorage.setItem('shelf-view', v)", view)
        page.goto(f"{base}/browse?q=E2E+Borrowed+Look")
        marks = page.locator("[data-testid=borrowed-badge]:visible")
        expect(marks).to_have_count(2)
        for i in range(2):
            assert marks.nth(i).evaluate(_CONTRAST) >= 4.5
    # On a card the Borrowed mark and the Wishlist mark do not cover each other.
    card = page.locator(f"a[data-item-id='{ids[1]}']")
    boxes = card.evaluate("""(el) => [...el.querySelectorAll('div')]
        .filter(s => /^(Borrowed|Wishlist)$/.test(s.textContent.trim()) && s.getClientRects().length)
        .map(s => { const b = s.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; })""")
    assert len(boxes) == 2, boxes
    a, b = boxes
    assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1], boxes
    assert_page_clean(page)


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("borrowed", [True, False])
def test_the_marks_keep_apart_on_the_smallest_cover(live_server, authed_page, db, width, borrowed):
    """Borrowed is the widest mark, and it may cover neither Private nor the select box.
    Without it, Wishlist stays clear of the select box, and New of Private."""
    page, base = authed_page, live_server["url"]
    page.set_viewport_size({"width": width, "height": 900})
    for n, (late, wished, new) in enumerate(product([True, False], repeat=3)):
        item = insert_item(live_server["data_dir"], title=f"E2E Borrowed Mark {n}", owned=0, wishlisted=wished)
        (live_server["data_dir"] / "covers" / f"{item}.jpg").write_bytes(_cover())
        db.execute("UPDATE items SET visibility = 'private', cover_path = ?, created_at = datetime('now', ?) "
                   "WHERE id = ?", (f"covers/{item}.jpg", "-1 hour" if new else "-30 days", item))
        db.commit()
        if borrowed:
            _loan(db, item, due=LATE if late else LATER)
    page.goto(f"{base}/browse?q=E2E+Borrowed+Mark")
    page.evaluate("() => localStorage.setItem('shelf-view', 'grid')")
    page.reload()
    page.locator("[data-cover-size-input]:visible").first.press("Home")
    page.get_by_role("button", name="Select", exact=True).first.click()
    cards = page.locator("a[data-item-id]:visible")
    expect(cards).to_have_count(8)
    for card in cards.all():
        card.scroll_into_view_if_needed()
        expect(card.locator("img")).to_have_js_property("naturalWidth", 300)
        boxes = card.evaluate("""(el) => [...el.querySelectorAll('div.absolute.z-10')]
            .filter(s => s.getClientRects().length)
            .map(s => { const b = s.getBoundingClientRect(); return [s.textContent.trim(), b.left, b.top, b.right, b.bottom]; })""")
        assert len(boxes) >= 2 + borrowed, boxes
        for a, b in combinations(boxes, 2):
            if {a[0], b[0]} & {"Borrowed", "Bring back", "Private", "Wishlist"}:
                assert a[3] <= b[1] or b[3] <= a[1] or a[4] <= b[2] or b[4] <= a[2], (a, b)
    assert_page_clean(page)


def test_a_second_save_of_a_page_that_stayed_says_which_place_it_sent(live_server, authed_page, db):
    """The load after the save was stopped, so the form can save again. Its hidden
    place has to follow, or that save would read the old one as a choice."""
    page, base = authed_page, live_server["url"]
    hall = db.execute("INSERT INTO locations (name, household_id) VALUES ('E2E Borrowed Hall', 1)").lastrowid
    db.commit()
    item = insert_item(live_server["data_dir"], title="E2E Borrowed Stays", owned=0)
    _loan(db, item)
    try:
        page.goto(f"{base}/item/{item}/edit")
        page.get_by_label("Location", exact=True).select_option(str(hall))
        page.route(f"{base}/item/{item}", lambda route: route.fulfill(status=204))
        page.get_by_role("button", name=re.compile("^Save")).first.click()
        expect(page.locator("[name=original_location_id]")).to_have_value(str(hall))
    finally:
        page.unroute(f"{base}/item/{item}")
        db.execute("DELETE FROM items WHERE id = ?", (item,))
        db.execute("DELETE FROM locations WHERE id = ?", (hall,))
        db.commit()


def test_returned_asks_before_several_copies_lose_their_place(live_server, authed_page, db):
    """A book of ours that was ticked as borrowed by mistake. With one copy nothing asks."""
    page, base = authed_page, live_server["url"]
    hall = db.execute("INSERT INTO locations (name, household_id) VALUES ('E2E Borrowed Hall', 1)").lastrowid
    db.commit()
    item = insert_item(live_server["data_dir"], title="E2E Borrowed Twice", owned=0, location_id=hall)
    asked, answer = [], []
    page.on("dialog", lambda d: (asked.append(d.message), d.accept() if answer.pop() else d.dismiss()))

    def places():
        return [r[0] for r in db.execute("SELECT location_id FROM item_copies WHERE item_id = ?", (item,))]

    def again(copies):
        db.execute("DELETE FROM borrowings WHERE item_id = ?", (item,))
        db.execute("DELETE FROM item_copies WHERE item_id = ?", (item,))
        db.execute("UPDATE items SET location_id = ? WHERE id = ?", (hall, item))
        for n in range(1, copies + 1):
            db.execute("INSERT INTO item_copies (item_id, copy_number, location_id, is_primary) VALUES (?, ?, ?, ?)",
                       (item, n, hall, n == 1))
        _loan(db, item)
        del asked[:]

    def untick():
        page.get_by_role("checkbox", name="Borrowed", exact=True).uncheck()
        page.get_by_test_id("save-btn").click()

    def press():
        page.locator("main").get_by_test_id("borrowed-return").click()  # the only open loan

    try:
        for path, act in ((f"/item/{item}", press), ("/borrowing", press), (f"/item/{item}/edit", untick)):
            again(2)
            page.goto(base + path)
            answer.append(False)
            act()
            page.wait_for_timeout(300)  # a form that went out in spite of Cancel
            assert len(asked) == 1 and "All 2 copies of this item lose their location." in asked[0], path
            assert places() == [hall, hall] and page.url == base + path
            answer.append(True)
            with page.expect_navigation():
                act()
            assert len(asked) == 2, path
            assert places() == [None, None], path
        again(1)
        page.goto(f"{base}/item/{item}")
        with page.expect_navigation():
            press()
        assert asked == [] and places() == [None]
        # Bought, not returned: the places stay, so nothing asks.
        again(2)
        page.goto(f"{base}/item/{item}/edit")
        page.get_by_role("checkbox", name="I own this item", exact=True).check()
        with page.expect_navigation():
            page.get_by_test_id("save-btn").click()
        assert asked == [] and places() == [hall, hall]
        assert_page_clean(page)
    finally:
        db.execute("DELETE FROM items WHERE id = ?", (item,))
        db.execute("DELETE FROM locations WHERE id = ?", (hall,))
        db.commit()
