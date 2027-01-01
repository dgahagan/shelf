"""E2E: a book that the library borrowed (#368), from the edit form to Returned."""

import re
import sqlite3
import struct
import zlib
from datetime import date, timedelta
from itertools import combinations, product

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, insert_item
from tests.e2e.test_up_next import _login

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


# The mark above the others, private, new, borrowed: every mix that a cover can show.
_MIXES = [(top, private, new, borrowed) for top, private, new, borrowed in product(
    ("wishlist", "lent", "overdue", "read", ""), (True, False), (True, False), ("", "late", "later"))
    if private or new or borrowed or top]
_BOXES = """(cards) => cards.map(el => [...el.querySelectorAll('div.absolute.z-10')]
    .filter(s => s.getClientRects().length)
    .map(s => { const b = s.getBoundingClientRect(), c = el.getBoundingClientRect();
        return {word: s.innerText.trim(), box: s.getAttribute('x-show') === 'selectMode',
            cut: s.scrollWidth > s.clientWidth, title: s.title,
            left: b.left - c.left, top: b.top - c.top, right: b.right - c.left, bottom: b.bottom - c.top,
            width: c.width}; }))"""


@pytest.fixture
def marked_covers(live_server, db):
    """One cover for each mix of marks."""
    person = db.execute("INSERT INTO borrowers (name, household_id) VALUES ('E2E Borrowed Person', 1)").lastrowid
    db.commit()
    for n, (top, private, new, borrowed) in enumerate(_MIXES):
        item = insert_item(live_server["data_dir"], title=f"E2E Borrowed Mark {n}", owned=int(not borrowed),
                           wishlisted=top == "wishlist", reading_status="read" if top == "read" else None)
        (live_server["data_dir"] / "covers" / f"{item}.jpg").write_bytes(_cover())
        db.execute("UPDATE items SET visibility = ?, cover_path = ?, created_at = datetime('now', ?) WHERE id = ?",
                   ("private" if private else "household", f"covers/{item}.jpg", "-1 hour" if new else "-30 days", item))
        if top in ("lent", "overdue"):
            db.execute("INSERT INTO checkouts (item_id, borrower_id, checked_out, due_date) VALUES (?, ?, ?, ?)",
                       (item, person, LATE, LATE if top == "overdue" else LATER))
        db.commit()
        if borrowed:
            _loan(db, item, due=LATE if borrowed == "late" else LATER)
    yield
    db.execute("DELETE FROM items WHERE title LIKE 'E2E Borrowed Mark%'")
    db.execute("DELETE FROM borrowers WHERE id = ?", (person,))
    db.commit()


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("locale", ["en-US", "de-DE", "fr-FR"])
def test_the_marks_keep_apart_on_every_cover_size(
        live_server, browser, setup_admin, marked_covers, width, locale):
    """No mark covers another one or the select box, whatever the words are in this
    language. Each has one line, and a word that is cut stays whole in the title."""
    ctx, page = _login(browser, live_server, setup_admin,
                       {"viewport": {"width": width, "height": 900}, "locale": locale})
    try:
        page.goto(f"{live_server['url']}/browse?q=E2E+Borrowed+Mark")
        page.evaluate("() => localStorage.setItem('shelf-view', 'grid')")
        page.reload()
        cards = page.locator("a[data-item-id]:visible")
        slider = page.locator("[data-cover-size-input]:visible").first
        select = page.get_by_role("button", name=re.compile("^(Select|Auswählen|Sélectionner)$")).first
        expect(cards).to_have_count(len(_MIXES))
        faults = []
        for selecting in (False, True):
            if selecting:
                select.click()
                expect(page.locator("[x-show=selectMode].z-10:visible").first).to_be_visible()
            slider.press("Home")
            for _ in range(6):  # 50% to 100%
                for marks in cards.evaluate_all(_BOXES):
                    assert sum(m["box"] for m in marks) == selecting, marks
                    for a, b in combinations(marks, 2):
                        if not (a["right"] <= b["left"] or b["right"] <= a["left"]
                                or a["bottom"] <= b["top"] or b["bottom"] <= a["top"]):
                            faults.append((selecting, a, b))
                    for m in marks:
                        if m["left"] < 0 or m["right"] > m["width"] or m["bottom"] - m["top"] > 21:
                            faults.append((selecting, m))
                        if m["cut"] and m["word"] not in m["title"]:
                            faults.append((selecting, "no title", m))
                slider.press("ArrowRight")
        assert faults == [], faults[:4]
        assert_page_clean(page)
    finally:
        ctx.close()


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


@pytest.fixture
def two_places(db):
    places = [db.execute("INSERT INTO locations (name, household_id) VALUES (?, 1)", (name,)).lastrowid
              for name in ("E2E Borrowed Hall", "E2E Borrowed Attic")]
    db.commit()
    yield places
    db.execute("DELETE FROM locations WHERE id IN (?, ?)", places)
    db.commit()


@pytest.mark.parametrize("moved", [False, True])
def test_back_after_returned_does_not_put_the_book_on_its_old_shelf(
        live_server, authed_page, db, two_places, moved):
    """Back fills the edit form with what it held. A place that was changed on purpose
    in the same save stays, and so does what was typed."""
    page, base = authed_page, live_server["url"]
    hall, attic = two_places
    item = insert_item(live_server["data_dir"], title="E2E Borrowed Back", owned=0, location_id=hall)
    db.execute("INSERT INTO item_copies (item_id, copy_number, location_id, is_primary) "
               "SELECT ?, 1, ?, 1 WHERE NOT EXISTS (SELECT 1 FROM item_copies WHERE item_id = ?)", (item, hall, item))
    _loan(db, item)
    place = page.get_by_label("Location", exact=True)
    publisher = page.get_by_label("Publisher", exact=True)

    def places():
        return [db.execute(f"SELECT location_id FROM {table} WHERE {key} = ?", (item,)).fetchone()[0]
                for table, key in (("items", "id"), ("item_copies", "item_id"))]

    def save():
        with page.expect_navigation(url=f"{base}/item/{item}"):
            page.get_by_test_id("save-btn").click()

    try:
        page.goto(f"{base}/item/{item}/edit")
        page.get_by_role("checkbox", name="Borrowed", exact=True).uncheck()
        publisher.fill("E2E House")
        if moved:
            place.select_option(str(attic))
        save()
        want = attic if moved else None
        assert places() == [want, want]

        page.go_back()
        expect(publisher).to_have_value("E2E House")
        expect(place).to_have_value(str(want or ""))
        publisher.fill("E2E Other House")
        save()
        assert places() == [want, want]
        assert db.execute("SELECT publisher FROM items WHERE id = ?", (item,)).fetchone()[0] == "E2E Other House"

        # Text that was not saved is there after Back as well.
        page.go_back()
        publisher.fill("E2E Not Saved")
        page.goto(f"{base}/borrowing")
        page.go_back()
        expect(publisher).to_have_value("E2E Not Saved")

        # A shelf that somebody picks now is a choice.
        place.select_option(str(hall))
        save()
        assert places() == [hall, hall]
        assert_page_clean(page)
    finally:
        db.execute("DELETE FROM items WHERE id = ?", (item,))
        db.commit()


def test_a_place_set_elsewhere_since_returned_survives_back_and_save(live_server, authed_page, db, two_places):
    page, base = authed_page, live_server["url"]
    hall, attic = two_places
    item = insert_item(live_server["data_dir"], title="E2E Borrowed Back", owned=0, location_id=hall)
    _loan(db, item)
    try:
        page.goto(f"{base}/item/{item}/edit")
        page.get_by_role("checkbox", name="Borrowed", exact=True).uncheck()
        for _ in range(2):
            with page.expect_navigation(url=f"{base}/item/{item}"):
                page.get_by_test_id("save-btn").click()
            db.execute("UPDATE items SET location_id = ? WHERE id = ?", (attic, item))
            db.commit()
            page.go_back()
            expect(page.get_by_label("Location", exact=True)).to_have_value(str(attic))
        with page.expect_navigation(url=f"{base}/item/{item}"):
            page.get_by_test_id("save-btn").click()
        assert db.execute("SELECT location_id FROM items WHERE id = ?", (item,)).fetchone()[0] == attic
    finally:
        db.execute("DELETE FROM items WHERE id = ?", (item,))
        db.commit()


@pytest.mark.parametrize("how", ["back", "other tab", "memory"])
def test_a_form_from_before_returned_opens_no_new_loan(live_server, authed_page, db, two_places, how):
    """Returned is pressed on the item's page, and the edit form of before is saved. The
    other fields keep what was typed, and a person can borrow the item again."""
    page, base = authed_page, live_server["url"]
    hall = two_places[0]
    item = insert_item(live_server["data_dir"], title="E2E Borrowed Stale", owned=0, location_id=hall)
    _loan(db, item, due=LATER)
    box = page.get_by_role("checkbox", name="Borrowed", exact=True)
    place = page.get_by_label("Location", exact=True)
    publisher = page.get_by_label("Publisher", exact=True)

    def state():
        return db.execute(
            "SELECT location_id, publisher, (SELECT COUNT(*) FROM borrowings WHERE item_id = items.id), "
            "(SELECT lender FROM borrowings WHERE item_id = items.id AND returned_on IS NULL) "
            "FROM items WHERE id = ?", (item,)).fetchone()

    def save():
        with page.expect_navigation(url=f"{base}/item/{item}"):
            page.get_by_test_id("save-btn").click()

    page.goto(f"{base}/item/{item}/edit")
    publisher.fill("E2E Typed House")
    other = page if how == "back" else attach_page_guard(page.context.new_page())
    other.goto(f"{base}/item/{item}")
    with other.expect_navigation():
        other.locator("main").get_by_test_id("borrowed-return").click()
    assert state()[0] is None
    if how == "back":
        while not page.url.endswith("/edit"):
            page.go_back()
        expect(box).not_to_be_checked()
        expect(place).to_have_value("")
        expect(page.get_by_test_id("edit-borrowed-fields")).to_be_hidden()
    elif how == "memory":
        page.evaluate("() => dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
        expect(box).to_be_checked()  # an old page does not know; the server does
    expect(publisher).to_have_value("E2E Typed House")
    save()
    assert state() == (None, "E2E Typed House", 1, None)
    told = page.get_by_text("the loan that this page showed has ended in the meantime")
    expect(told).to_have_count(0 if how == "back" else 1)

    # Somebody who ticks it now means it.
    page.goto(f"{base}/item/{item}/edit")
    box.check()
    page.get_by_label("Borrowed from").fill("Anna")
    save()
    assert state() == (None, "E2E Typed House", 2, "Anna")
    assert_page_clean(page)
    assert_page_clean(other)


def test_a_first_loan_that_was_typed_survives_back(live_server, authed_page, db):
    """No loan has ended here, so the tick can only be the person's own."""
    page, base = authed_page, live_server["url"]
    item = insert_item(live_server["data_dir"], title="E2E Borrowed First", owned=0)
    page.goto(f"{base}/item/{item}/edit")
    page.get_by_role("checkbox", name="Borrowed", exact=True).check()
    page.goto(f"{base}/borrowing")
    page.go_back()
    expect(page.get_by_role("checkbox", name="Borrowed", exact=True)).to_be_checked()
    assert_page_clean(page)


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
