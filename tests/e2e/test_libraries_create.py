"""A server admin creates a library (Households 2a, T11).

The admin opens Settings -> Users, creates a library, copies the owner invite
link by driving the control (G164); a fresh context signs up through it and
becomes that library's owner, with an empty Browse. Console errors (CSP) and
5xx are collected (G168). Cleanup deletes children first (raw connection, FKs
off, G149).
"""

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, scoped_connect

pytestmark = pytest.mark.e2e

NAME = "E2E Created Library"
USERNAME = "createdowner"


@pytest.fixture
def cleanup(live_server):
    yield
    conn = scoped_connect(live_server["data_dir"] / "shelf.db", household_id=1)
    try:
        lib = conn.execute("SELECT id FROM households WHERE name = ?", (NAME,)).fetchone()
        uid = conn.execute("SELECT id FROM users WHERE username = ?", (USERNAME,)).fetchone()
        if lib:
            conn.execute("DELETE FROM household_invites WHERE household_id = ?", (lib[0],))
            conn.execute("DELETE FROM household_members WHERE household_id = ?", (lib[0],))
        if uid:
            conn.execute("DELETE FROM household_members WHERE user_id = ?", (uid[0],))
            conn.execute("DELETE FROM users WHERE id = ?", (uid[0],))
        if lib:
            conn.execute("DELETE FROM households WHERE id = ?", (lib[0],))
        conn.commit()
    finally:
        conn.close()


def test_server_admin_creates_a_library_and_its_owner_signs_up(live_server, browser, setup_admin, cleanup):
    base = live_server["url"]
    console_errors, server_errors = [], []

    def watch(page):
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("response", lambda r: server_errors.append((r.url, r.status)) if r.status >= 500 else None)

    admin_ctx = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
    admin = attach_page_guard(admin_ctx.new_page())
    watch(admin)
    guest_ctx = browser.new_context()
    guest = attach_page_guard(guest_ctx.new_page())
    watch(guest)
    try:
        admin.goto(f"{base}/login")
        admin.fill("input[name=username]", setup_admin["username"])
        admin.fill("input[name=password]", setup_admin["password"])
        admin.click("button[type=submit]")
        admin.wait_for_url(f"{base}/", timeout=10_000)

        admin.goto(f"{base}/settings")
        admin.get_by_test_id("tab-users").click()
        card = admin.get_by_test_id("libraries-card")
        expect(card).to_be_visible()
        # Setup named the first library.
        expect(card.get_by_test_id("libraries-row").first).to_contain_text("E2E Library")

        admin.get_by_test_id("libraries-name").fill(NAME)
        with admin.expect_response(lambda r: r.url.endswith("/api/libraries") and r.request.method == "POST"):
            admin.get_by_test_id("libraries-create").click()
        expect(card.get_by_test_id("libraries-row").filter(has_text=NAME)).to_have_count(1)
        # The Add User card's library list picks the new library up without a
        # reload (librariesPanel dispatches shelf-libraries-changed).
        expect(admin.get_by_test_id("new-user-library").locator("option", has_text=NAME)).to_have_count(1)
        link_input = admin.get_by_test_id("libraries-invite-link")
        expect(link_input).to_be_visible()
        link = link_input.input_value()
        assert link.startswith(f"{base}/join/")

        admin.get_by_test_id("libraries-copy-link").click()
        expect(admin.get_by_test_id("libraries-copied")).to_be_visible()
        assert admin.evaluate("() => navigator.clipboard.readText()") == link

        guest.goto(link)
        guest.fill("input[name=username]", USERNAME)
        guest.fill("input[name=display_name]", "Created Owner")
        guest.fill("input[name=password]", "created-password-1")
        guest.fill("input[name=password_confirm]", "created-password-1")
        with guest.expect_navigation():
            guest.click("button[type=submit]")
        assert guest.url == f"{base}/"

        conn = scoped_connect(live_server["data_dir"] / "shelf.db", household_id=1)
        try:
            role = conn.execute(
                "SELECT m.role FROM household_members m JOIN users u ON u.id = m.user_id "
                "JOIN households h ON h.id = m.household_id WHERE u.username = ? AND h.name = ?",
                (USERNAME, NAME)).fetchone()
        finally:
            conn.close()
        assert role and role[0] == "owner"

        guest.goto(f"{base}/browse")
        expect(guest.get_by_test_id("no-library")).to_have_count(0)
        expect(guest.locator("[data-testid=item-card]")).to_have_count(0)

        assert console_errors == []
        assert server_errors == []
        assert_page_clean(admin)
        assert_page_clean(guest)
    finally:
        admin_ctx.close()
        guest_ctx.close()
