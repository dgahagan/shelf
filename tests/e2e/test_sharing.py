"""The Sharing page in a real browser (Households 2a, T10).

At desktop and phone width: the owner opens Sharing from the account menu,
creates a member invite and copies the link by driving the control (G164),
a fresh browser context signs up through it and lands on `/`, the owner's
member list shows the new member, the owner changes the role, then removes
the member (the `confirm()` is recorded and asserted, G28), and the removed
session's next navigation shows the no-library page.

`assert_page_clean` sees only uncaught page errors (G168), so console errors
(CSP violations arrive as console errors) and 5xx responses are collected
here, for both people.
"""

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, scoped_connect

pytestmark = pytest.mark.e2e

VIEWPORTS = [
    pytest.param({"width": 1280, "height": 800}, id="desktop"),
    pytest.param({"width": 390, "height": 844}, id="mobile"),
]


def _watch(page):
    console_errors, server_errors = [], []
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    page.on("response", lambda r: server_errors.append((r.url, r.status)) if r.status >= 500 else None)
    return console_errors, server_errors


@pytest.fixture
def cleanup(live_server):
    created = {"usernames": [], "labels": []}
    yield created
    conn = scoped_connect(live_server["data_dir"] / "shelf.db", household_id=1)
    try:
        for username in created["usernames"]:
            uid = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
            if uid:
                conn.execute("DELETE FROM household_members WHERE user_id = ?", (uid[0],))
                conn.execute("DELETE FROM users WHERE id = ?", (uid[0],))
        for label in created["labels"]:
            conn.execute("DELETE FROM household_invites WHERE label = ?", (label,))
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_invite_sign_up_change_role_and_remove(live_server, browser, setup_admin, cleanup, viewport):
    base = live_server["url"]
    tag = "desktop" if viewport["width"] >= 640 else "mobile"
    username, label = f"sharee_{tag}", f"E2E invite {tag}"
    cleanup["usernames"].append(username)
    cleanup["labels"].append(label)

    owner_ctx = browser.new_context(viewport=viewport, permissions=["clipboard-read", "clipboard-write"])
    owner = attach_page_guard(owner_ctx.new_page())
    owner_console, owner_server = _watch(owner)
    guest_ctx = browser.new_context(viewport=viewport)
    guest = attach_page_guard(guest_ctx.new_page())
    guest_console, guest_server = _watch(guest)
    try:
        owner.goto(f"{base}/login")
        owner.fill("input[name=username]", setup_admin["username"])
        owner.fill("input[name=password]", setup_admin["password"])
        owner.click("button[type=submit]")
        owner.wait_for_url(f"{base}/", timeout=10_000)

        # Sharing is reached from the account menu.
        owner.get_by_test_id("account-menu-button").click()
        with owner.expect_navigation():
            owner.get_by_test_id("account-menu-sharing").click()
        assert owner.url == f"{base}/library/sharing"
        # The shared session server already holds accounts earlier E2E files
        # created in this library, so assert on this test's own rows only.
        expect(owner.locator('[data-testid="sharing-member"]', has_text=setup_admin["username"]).first).to_be_visible()
        expect(owner.locator('[data-testid="sharing-member"]', has_text="Sharee Guest")).to_have_count(0)

        # Create a member invite; the link appears once.
        owner.get_by_test_id("sharing-invite-role").select_option("member")
        owner.get_by_test_id("sharing-invite-label").fill(label)
        with owner.expect_response(lambda r: r.url.endswith("/api/library/invites") and r.request.method == "POST"):
            owner.get_by_test_id("sharing-invite-create").click()
        link_input = owner.get_by_test_id("sharing-invite-link")
        expect(link_input).to_be_visible()
        link = link_input.input_value()
        assert link.startswith(f"{base}/join/") and len(link) > len(f"{base}/join/") + 20

        # The copy control puts exactly that link on the clipboard.
        owner.get_by_test_id("sharing-copy-link").click()
        expect(owner.get_by_test_id("sharing-copied")).to_be_visible()
        assert owner.evaluate("() => navigator.clipboard.readText()") == link

        # A reload no longer shows it, and the invite is listed.
        owner.reload()
        expect(owner.get_by_test_id("sharing-invite-link")).to_have_count(0)
        expect(owner.get_by_test_id("sharing-invite")).to_have_count(1)

        # A fresh context signs up through the link and lands on `/`.
        guest.goto(link)
        guest.fill("input[name=username]", username)
        guest.fill("input[name=display_name]", "Sharee Guest")
        guest.fill("input[name=password]", "sharee-password-1")
        guest.fill("input[name=password_confirm]", "sharee-password-1")
        with guest.expect_navigation():
            guest.click("button[type=submit]")
        assert guest.url == f"{base}/"

        # The owner's list shows the new member; the spent invite is gone.
        owner.reload()
        row = owner.locator('[data-testid="sharing-member"]', has_text="Sharee Guest")
        expect(row).to_have_count(1)
        expect(owner.get_by_test_id("sharing-invite")).to_have_count(0)
        expect(row.get_by_test_id("sharing-role")).to_have_value("member")

        # Change the role.
        with owner.expect_response(lambda r: "/role" in r.url and r.request.method == "POST"):
            row.get_by_test_id("sharing-role").select_option("viewer")
        row = owner.locator('[data-testid="sharing-member"]', has_text="Sharee Guest")
        expect(row.get_by_test_id("sharing-role")).to_have_value("viewer")

        # Remove, behind a confirm() that is recorded (G28).
        messages = []

        def accept(dialog):
            messages.append(dialog.message)
            dialog.accept()

        owner.once("dialog", accept)
        with owner.expect_response(lambda r: r.url.endswith("/remove") and r.request.method == "POST"):
            row.get_by_test_id("sharing-remove").click()
        assert messages == ["Remove Sharee Guest from this library?"]
        expect(owner.locator('[data-testid="sharing-member"]', has_text="Sharee Guest")).to_have_count(0)

        # The removed session's next navigation shows the no-library page.
        assert guest_console == []
        with guest.expect_response(lambda r: r.url == f"{base}/browse") as nav:
            guest.goto(f"{base}/browse")
        expect(guest.get_by_test_id("no-library")).to_be_visible()
        # The page is a 403 by design (D5), so that one navigation is the only
        # console error the guest may have.
        assert nav.value.status == 403
        assert len(guest_console) <= 1 and all("403" in m for m in guest_console)

        assert owner_console == []
        assert owner_server == [] and guest_server == []
        assert_page_clean(owner)
        assert_page_clean(guest)
    finally:
        owner_ctx.close()
        guest_ctx.close()
