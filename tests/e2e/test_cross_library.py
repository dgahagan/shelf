"""Cross-library search and scan insight in a real browser (row 15, slice 1).

Library 2 is seeded straight into the live server's database through
`scoped_connect` (G175), with the session's admin as a member. It holds ISBN D
and A owned, B owned but private, C wishlist-only; library 1 holds A. Every
title carries one token, so the hit set is exactly the seeded rows however many
other files ran first (G34).

Search: the toggle on Browse, its request, URL, list view, reload and restore
from another page, then Switch from a result group. Scan: Lookup and Add mode
show an "Also in" line for D and A and none for B. The client half of the
toggle is pinned only here. Cleanup deletes the children first: a raw
connection has foreign keys off, so nothing cascades (G149).
"""

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, scoped_connect

pytestmark = pytest.mark.e2e

TOKEN = "Xlibtoken"
LONG_NAME = "The Extremely Long Name Of Our Lake House"[:40]
# Valid ISBN-13s, unlikely to exist on a server other files seeded.
ISBN_A, ISBN_B, ISBN_C, ISBN_D = "9787315400015", "9787315400022", "9787315400039", "9787315400046"

MODES = [
    pytest.param({"viewport": {"width": 1280, "height": 800}}, id="desktop"),
    pytest.param({"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}, id="mobile"),
]


@pytest.fixture
def libraries(live_server, setup_admin):
    db_path = live_server["data_dir"] / "shelf.db"
    isbns = (ISBN_A, ISBN_B, ISBN_C, ISBN_D)
    conn = scoped_connect(db_path, household_id=1)
    ids = []
    try:
        lib = conn.execute("INSERT INTO households (name) VALUES (?) RETURNING id", (LONG_NAME,)).fetchone()[0]
        admin_id = conn.execute("SELECT id FROM users WHERE username = ?", (setup_admin["username"],)).fetchone()[0]
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, 'member')",
                     (lib, admin_id))
        for hid, title, isbn, owned, vis in [
            (1, f"{TOKEN} Alpha One", ISBN_A, 1, "household"),
            (lib, f"{TOKEN} Alpha Two", ISBN_A, 1, "household"),
            (lib, f"{TOKEN} Bravo", ISBN_B, 1, "private"),
            (lib, f"{TOKEN} Charlie", ISBN_C, 0, "household"),
            (lib, f"{TOKEN} Delta", ISBN_D, 1, "household"),
        ]:
            ids.append(conn.execute(
                "INSERT INTO items (title, isbn, media_type, source, owned, visibility, household_id) "
                "VALUES (?, ?, 'book', 'test', ?, ?, ?) RETURNING id",
                (title, isbn, owned, vis, hid)).fetchone()[0])
        conn.commit()
    finally:
        conn.close()
    yield lib
    marks = ",".join("?" for _ in ids)
    conn = scoped_connect(db_path, household_id=1)
    try:
        conn.execute(f"DELETE FROM scan_log WHERE isbn IN ({','.join('?' for _ in isbns)})", isbns)
        conn.execute(f"DELETE FROM item_copies WHERE item_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM items WHERE id IN ({marks})", ids)
        conn.execute("DELETE FROM household_members WHERE household_id = ?", (lib,))
        conn.execute("DELETE FROM households WHERE id = ?", (lib,))
        conn.commit()
    finally:
        conn.close()


def _login(browser, base, creds, context_options):
    ctx = browser.new_context(**context_options)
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


def _section(page):
    return page.get_by_test_id("other-libraries")


def _scan(page, mode_label, isbn):
    page.get_by_role("button", name=mode_label, exact=True).click()
    with page.expect_response(lambda r: "/api/scan" in r.url):
        page.fill("#isbn-input", isbn)
        page.press("#isbn-input", "Enter")


@pytest.mark.parametrize("opts", MODES)
def test_search_all_libraries(live_server, browser, setup_admin, libraries, opts):
    base = live_server["url"]
    ctx, page, console_errors, server_errors = _login(browser, base, setup_admin, opts)
    try:
        page.goto(f"{base}/browse")
        toggle = page.get_by_test_id("all-libraries-toggle")
        expect(toggle).to_be_visible()
        box = toggle.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= opts["viewport"]["width"]
        search = page.locator("[data-testid='search-input']:visible")
        with page.expect_response(lambda r: "/api/search" in r.url):
            search.press_sequentially(TOKEN)
        expect(_section(page)).to_have_count(0)

        requests = []
        page.on("request", lambda r: requests.append(r.url) if "/api/search" in r.url else None)
        with page.expect_response(lambda r: "/api/search" in r.url and "all_libraries=1" in r.url):
            toggle.check()
        expect(_section(page)).to_be_visible()
        matching = [u for u in requests if "all_libraries=1" in u]
        assert len(matching) == 1
        assert matching[0].count("all_libraries=1") == 1  # one value, not a doubled parameter
        expect(page).to_have_url(re.compile(r"all_libraries=1"))

        group = page.get_by_test_id("other-library-group")
        expect(group).to_have_count(1)
        expect(group).to_contain_text(LONG_NAME)
        rows = group.get_by_test_id("other-library-row")
        expect(rows).to_have_count(2)
        expect(group).to_contain_text("Alpha Two")
        expect(group).to_contain_text("Delta")
        expect(group).not_to_contain_text("Bravo")
        expect(group).not_to_contain_text("Charlie")
        expect(_section(page).locator('a[href*="/item/"]')).to_have_count(0)

        with page.expect_response(lambda r: "/api/search" in r.url):
            page.get_by_test_id("view-list").click()
        expect(_section(page)).to_be_visible()

        page.reload()
        expect(page.get_by_test_id("all-libraries-toggle")).to_be_checked()
        expect(_section(page)).to_be_visible()

        page.goto(f"{base}/series")
        page.goto(f"{base}/browse")
        expect(page.get_by_test_id("all-libraries-toggle")).to_be_checked()
        expect(_section(page)).to_be_visible()
        expect(_section(page).get_by_test_id("other-library-row")).to_have_count(2)

        expect(page.locator(".htmx-added")).to_have_count(0)
        switch = _section(page).get_by_test_id("other-library-switch")
        expect(switch).to_be_visible()
        sbox = switch.bounding_box()
        assert sbox and sbox["x"] + sbox["width"] <= opts["viewport"]["width"]
        with page.expect_navigation():
            switch.click()
        assert page.url == f"{base}/"
        page.get_by_test_id("account-menu-button").click()
        expect(page.get_by_test_id("account-menu-active-library")).to_contain_text(LONG_NAME)

        assert console_errors == []
        assert server_errors == []
        assert_page_clean(page)
    finally:
        ctx.close()


OVERFLOW_TOKEN = "Xoverflowtoken"
OVERFLOW_NAME = "L" * 100  # a library name has no space to break at
OVERFLOW_TITLE = OVERFLOW_TOKEN + "T" * 100
ISBN_E = "9787315400053"


@pytest.fixture
def overflow_library(live_server, setup_admin):
    """One library with an unbroken 100-character name, and 7 owned items whose
    title and author are unbroken too (so the "and N more" line shows)."""
    db_path = live_server["data_dir"] / "shelf.db"
    conn = scoped_connect(db_path, household_id=1)
    ids = []
    try:
        lib = conn.execute("INSERT INTO households (name) VALUES (?) RETURNING id", (OVERFLOW_NAME,)).fetchone()[0]
        admin_id = conn.execute("SELECT id FROM users WHERE username = ?", (setup_admin["username"],)).fetchone()[0]
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, 'member')",
                     (lib, admin_id))
        for n in range(7):
            ids.append(conn.execute(
                "INSERT INTO items (title, authors, isbn, media_type, source, owned, visibility, household_id) "
                "VALUES (?, ?, ?, 'book', 'test', 1, 'household', ?) RETURNING id",
                (f"{OVERFLOW_TITLE}{n}", "A" * 100, ISBN_E if n == 0 else None, lib)).fetchone()[0])
        conn.commit()
    finally:
        conn.close()
    yield lib
    marks = ",".join("?" for _ in ids)
    conn = scoped_connect(db_path, household_id=1)
    try:
        conn.execute("DELETE FROM scan_log WHERE isbn = ?", (ISBN_E,))
        conn.execute(f"DELETE FROM item_copies WHERE item_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM items WHERE id IN ({marks})", ids)
        conn.execute("DELETE FROM household_members WHERE household_id = ?", (lib,))
        conn.execute("DELETE FROM households WHERE id = ?", (lib,))
        conn.commit()
    finally:
        conn.close()


def test_unbroken_long_text_does_not_overflow_390px(live_server, browser, setup_admin, overflow_library):
    opts = MODES[1].values[0]
    base = live_server["url"]
    ctx, page, console_errors, server_errors = _login(browser, base, setup_admin, opts)
    # Not `innerWidth`: under mobile emulation the layout viewport grows to fit
    # the overflowing content, so it always equals `scrollWidth`.
    width = lambda: page.evaluate("document.documentElement.scrollWidth") <= opts["viewport"]["width"]  # noqa: E731
    try:
        page.goto(f"{base}/browse?q={OVERFLOW_TOKEN}&all_libraries=1")
        group = page.get_by_test_id("other-library-group")
        expect(group).to_have_count(1)
        expect(group.get_by_test_id("other-library-row")).to_have_count(5)
        expect(group).to_contain_text("and 2 more in")
        assert width(), "Browse section overflows 390 px"

        page.goto(f"{base}/scan")
        page.get_by_role("button", name="Lookup", exact=True).click()
        with page.expect_response(lambda r: "/api/scan" in r.url):
            page.fill("#isbn-input", ISBN_E)
            page.press("#isbn-input", "Enter")
        expect(page.locator('[data-scan-status="not_owned"]').first.get_by_test_id("scan-also-in")).to_be_visible()
        assert width(), "scan card overflows 390 px"
        assert console_errors == [] and server_errors == []
    finally:
        ctx.close()


@pytest.mark.parametrize("opts", MODES)
def test_scan_also_in(live_server, browser, setup_admin, libraries, opts):
    base = live_server["url"]
    ctx, page, console_errors, server_errors = _login(browser, base, setup_admin, opts)
    try:
        page.goto(f"{base}/scan")
        card = lambda status: page.locator(f'[data-scan-status="{status}"]').first  # noqa: E731

        _scan(page, "Lookup", ISBN_D)
        expect(card("not_owned")).to_be_visible()
        expect(card("not_owned").get_by_test_id("scan-also-in")).to_contain_text(LONG_NAME)

        _scan(page, "Lookup", ISBN_B)
        # A mode switch clears the card list, so B's card is the only one.
        expect(page.locator('[data-scan-status="not_owned"]')).to_have_count(1)
        expect(card("not_owned")).to_contain_text(ISBN_B)
        expect(card("not_owned").get_by_test_id("scan-also-in")).to_have_count(0)

        _scan(page, "Add", ISBN_A)
        expect(card("duplicate")).to_be_visible()
        expect(card("duplicate").get_by_test_id("scan-also-in")).to_contain_text(LONG_NAME)

        assert console_errors == []
        assert server_errors == []
        assert_page_clean(page)
    finally:
        ctx.close()
