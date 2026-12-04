"""The borrow-request lifecycle in a real browser (row 15, slice 2).

A viewer of library 1 (and owner of a library of their own) asks to borrow an
item; library 1's admin approves, declines, or the viewer cancels. Seeded
straight into the live server's database through `scoped_connect` (G175). The
item's title starts with `000` so it sorts first under any list (G34), and the
user, library and rows are removed child-first on a raw connection, where
foreign keys are off and nothing cascades (G149). No notify URL is set, so no
third-party call is made.
"""

import uuid

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, scoped_connect

pytestmark = pytest.mark.e2e

DESKTOP = {"viewport": {"width": 1280, "height": 800}}
MOBILE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
PASSWORD = "Borrow-e2e-pass-1"


@pytest.fixture
def lending(live_server, setup_admin):
    from app.auth import hash_password

    tag = uuid.uuid4().hex[:8]
    creds = {"username": f"borrower_{tag}", "password": PASSWORD}
    display = f"Vera {tag}"
    own_name = f"Vera Library {tag}"
    title = f"000 Borrow Request Book {tag}"
    db_path = live_server["data_dir"] / "shelf.db"
    conn = scoped_connect(db_path, household_id=1)
    try:
        user_id = conn.execute(
            "INSERT INTO users (username, password, display_name, role) VALUES (?, ?, ?, 'viewer') RETURNING id",
            (creds["username"], hash_password(PASSWORD), display)).fetchone()[0]
        own = conn.execute("INSERT INTO households (name) VALUES (?) RETURNING id", (own_name,)).fetchone()[0]
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'viewer')",
                     (user_id,))
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, 'owner')",
                     (own, user_id))
        item_id = conn.execute(
            "INSERT INTO items (title, media_type, source, owned, visibility, household_id) "
            "VALUES (?, 'book', 'test', 1, 'household', 1) RETURNING id", (title,)).fetchone()[0]
        lib1_name = conn.execute("SELECT name FROM households WHERE id = 1").fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    yield {"creds": creds, "display": display, "item_id": item_id, "title": title,
           "own": own, "lib1_name": lib1_name}
    conn = scoped_connect(db_path, household_id=1)
    try:
        conn.execute("DELETE FROM borrow_requests WHERE item_id = ?", (item_id,))
        conn.execute("DELETE FROM checkouts WHERE item_id = ?", (item_id,))
        conn.execute("DELETE FROM borrowers WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM household_members WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM item_copies WHERE item_id = ?", (item_id,))
        conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.execute("DELETE FROM households WHERE id = ?", (own,))
        conn.commit()
    finally:
        conn.close()


def _login(browser, base, creds, options):
    ctx = browser.new_context(**options)
    page = attach_page_guard(ctx.new_page())
    console_errors, server_errors = [], []
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    page.on("response", lambda r: server_errors.append((r.url, r.status)) if r.status >= 500 else None)
    page.goto(f"{base}/login")
    page.fill("input[name=username]", creds["username"])
    page.fill("input[name=password]", creds["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/", timeout=10_000)
    return ctx, page, console_errors, server_errors


def _request(page, base, item_id, note):
    page.goto(f"{base}/item/{item_id}")
    form = page.get_by_test_id("borrow-request-form")
    expect(form).to_be_visible()
    form.locator("input[name=note]").fill(note)
    with page.expect_navigation():
        form.get_by_role("button", name="Request to borrow").click()
    expect(page.get_by_test_id("borrow-request-asked")).to_be_visible()


def _admin_row(admin_page, base, title):
    admin_page.goto(f"{base}/borrow-requests")
    row = admin_page.get_by_test_id("borrow-request-row").filter(has_text=title)
    expect(row).to_have_count(1)
    return row


def _open_menu(page):
    page.get_by_test_id("account-menu-button").click()


def _switch_to(page, base, library_id):
    _open_menu(page)
    button = page.locator(f'[data-testid="account-menu-switch"][data-library-id="{library_id}"]')
    expect(button).to_be_visible()
    with page.expect_navigation():
        button.click()


def _go_borrowing(page):
    _open_menu(page)
    link = page.get_by_test_id("account-menu-borrowing")
    expect(link).to_be_visible()
    with page.expect_navigation():
        link.click()
    expect(page.get_by_test_id("borrowing-page")).to_be_visible()


def test_request_approve_and_return(live_server, browser, setup_admin, lending):
    base = live_server["url"]
    title, note = lending["title"], "Could I have it for the weekend?"
    v_ctx, viewer, v_console, v_server = _login(browser, base, lending["creds"], DESKTOP)
    a_ctx, admin, a_console, a_server = _login(browser, base, setup_admin, DESKTOP)
    try:
        _request(viewer, base, lending["item_id"], note)

        admin.goto(f"{base}/borrow-requests")
        _open_menu(admin)
        expect(admin.get_by_test_id("borrow-requests-count")).to_have_text("1")
        row = _admin_row(admin, base, title)
        expect(row.get_by_test_id("borrow-request-note")).to_have_text(note)
        with admin.expect_navigation():
            row.get_by_test_id("borrow-request-approve").click()
        expect(admin.get_by_test_id("borrow-requests-notice")).to_have_attribute("data-notice", "approved")

        admin.goto(f"{base}/item/{lending['item_id']}")
        expect(admin.get_by_text(f"Lent to {lending['display']}")).to_be_visible()

        _switch_to(viewer, base, lending["own"])
        _go_borrowing(viewer)
        section = viewer.locator('[data-testid="borrowing-library"][data-library-id="1"]')
        expect(section.get_by_test_id("borrowing-library-name")).to_have_text(lending["lib1_name"])
        loan = section.get_by_test_id("borrowing-loan").filter(has_text=title)
        expect(loan).to_have_count(1)
        expect(loan).to_contain_text("due 20")
        expect(section.get_by_test_id("borrowing-request").filter(has_text=title)).to_contain_text("on loan")

        admin.goto(f"{base}/item/{lending['item_id']}")
        with admin.expect_navigation():
            admin.get_by_role("button", name="Check In").click()
        viewer.goto(f"{base}/borrowing")
        request = viewer.get_by_test_id("borrowing-request").filter(has_text=title)
        expect(request).to_have_attribute("data-loan-state", "returned")
        expect(request).to_contain_text("Returned")
        expect(viewer.get_by_test_id("borrowing-loan").filter(has_text=title)).to_have_count(0)

        for page in (viewer, admin):
            assert_page_clean(page)
        assert v_console == [] and a_console == [], (v_console, a_console)
        assert v_server == [] and a_server == [], (v_server, a_server)
    finally:
        v_ctx.close()
        a_ctx.close()


def test_decline_with_a_reply(live_server, browser, setup_admin, lending):
    base = live_server["url"]
    title, reply = lending["title"], "Away until spring, ask again then."
    v_ctx, viewer, _, _ = _login(browser, base, lending["creds"], DESKTOP)
    a_ctx, admin, _, _ = _login(browser, base, setup_admin, DESKTOP)
    try:
        _request(viewer, base, lending["item_id"], "")
        row = _admin_row(admin, base, title)
        row.locator("input[name=reply]").fill(reply)
        with admin.expect_navigation():
            row.get_by_test_id("borrow-request-decline").click()
        expect(admin.get_by_test_id("borrow-requests-notice")).to_have_attribute("data-notice", "declined")

        viewer.goto(f"{base}/borrowing")
        request = viewer.get_by_test_id("borrowing-request").filter(has_text=title)
        expect(request).to_have_attribute("data-status", "declined")
        expect(request.get_by_test_id("borrowing-status")).to_contain_text("Declined")
        expect(request.get_by_test_id("borrowing-reply")).to_have_text(reply)
    finally:
        v_ctx.close()
        a_ctx.close()


def test_cancel_from_borrowing(live_server, browser, setup_admin, lending):
    base = live_server["url"]
    title = lending["title"]
    v_ctx, viewer, _, _ = _login(browser, base, lending["creds"], DESKTOP)
    a_ctx, admin, _, _ = _login(browser, base, setup_admin, DESKTOP)
    try:
        _request(viewer, base, lending["item_id"], "")
        _admin_row(admin, base, title)

        viewer.goto(f"{base}/borrowing")
        request = viewer.get_by_test_id("borrowing-request").filter(has_text=title)
        with viewer.expect_navigation():
            request.get_by_test_id("borrowing-cancel").click()
        expect(viewer.get_by_test_id("borrowing-notice")).to_have_attribute("data-notice", "cancelled")
        expect(viewer.get_by_test_id("borrowing-request").filter(has_text=title)).to_have_attribute(
            "data-status", "cancelled")

        admin.goto(f"{base}/borrow-requests")
        expect(admin.get_by_test_id("borrow-request-row").filter(has_text=title)).to_have_count(0)
    finally:
        v_ctx.close()
        a_ctx.close()


def test_mobile_menu_entry_and_borrowing_page(live_server, browser, lending):
    base = live_server["url"]
    ctx, page, console_errors, server_errors = _login(browser, base, lending["creds"], MOBILE)
    try:
        _request(page, base, lending["item_id"], "")
        page.goto(f"{base}/")
        _go_borrowing(page)
        request = page.get_by_test_id("borrowing-request").filter(has_text=lending["title"])
        expect(request).to_be_visible()
        box = page.get_by_test_id("borrowing-page").bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= MOBILE["viewport"]["width"]
        scroll = page.evaluate("document.documentElement.scrollWidth")
        assert scroll <= MOBILE["viewport"]["width"], scroll
        assert console_errors == [] and server_errors == [], (console_errors, server_errors)
    finally:
        ctx.close()


def _fits(page, base, path, testid, value):
    """At 390 and 1280 px, `path` shows `value` in `testid` and the document
    is no wider than the viewport."""
    for width in (390, 1280):
        page.set_viewport_size({"width": width, "height": 844})
        page.goto(f"{base}{path}")
        expect(page.get_by_test_id(testid).filter(has_text=value[:40])).to_have_count(1)
        scroll, client = page.evaluate(
            "[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        assert scroll <= client, (path, testid, width, scroll, client)


def test_an_unbroken_500_character_note_and_reply_never_widen_the_page(
        live_server, browser, setup_admin, lending):
    """codex-B2: a valid note or reply with no space wraps on both pages, the
    owner's decided history included, at phone and desktop widths."""
    base = live_server["url"]
    title, note, reply = lending["title"], "N" * 500, "R" * 500
    v_ctx, viewer, _, _ = _login(browser, base, lending["creds"], DESKTOP)
    a_ctx, admin, _, _ = _login(browser, base, setup_admin, DESKTOP)
    try:
        _request(viewer, base, lending["item_id"], note)
        _fits(admin, base, "/borrow-requests", "borrow-request-note", note)

        row = _admin_row(admin, base, title)
        row.locator("input[name=reply]").fill(reply)
        with admin.expect_navigation():
            row.get_by_test_id("borrow-request-decline").click()
        expect(admin.get_by_test_id("borrow-requests-notice")).to_have_attribute("data-notice", "declined")

        _fits(admin, base, "/borrow-requests", "borrow-request-reply", reply)
        _fits(viewer, base, "/borrowing", "borrowing-reply", reply)
    finally:
        v_ctx.close()
        a_ctx.close()
