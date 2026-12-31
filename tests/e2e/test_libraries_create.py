"""A server admin creates a library (Households 2a, T11).

The admin opens Settings -> Users, creates a library, copies the owner invite
link by driving the control (G164); a fresh context signs up through it and
becomes that library's owner, with an empty Browse. Console errors (CSP) and
5xx are collected (G168). Cleanup deletes children first (raw connection, FKs
off, G149).
"""

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, assert_page_quiet, attach_page_guard, scoped_connect

pytestmark = pytest.mark.e2e

NAME = "E2E Created Library"
USERNAME = "createdowner"
DESKTOP = {"viewport": {"width": 1280, "height": 800}}
MOBILE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
VIEWPORTS = [pytest.param(DESKTOP, id="desktop"), pytest.param(MOBILE, id="mobile")]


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


# --- Reissue and delete (issue 292) ----------------------------------------

REISSUE_NAME = "E2E Orphaned Library"
LONG_NAME = "W" * 100
DUP_NAME = "E2E Twin Library"
_OWN_NAMES = (REISSUE_NAME, LONG_NAME, DUP_NAME)


@pytest.fixture
def lib_cleanup(live_server):
    """Remove every library this module's tests make, tolerating one already deleted."""
    yield
    conn = scoped_connect(live_server["data_dir"] / "shelf.db", household_id=1)
    try:
        for name in _OWN_NAMES:
            for (hid,) in conn.execute(
                    "SELECT id FROM households WHERE name = ? AND id != 1", (name,)).fetchall():
                conn.execute("DELETE FROM household_invites WHERE household_id = ?", (hid,))
                conn.execute("DELETE FROM household_members WHERE household_id = ?", (hid,))
                conn.execute("DELETE FROM households WHERE id = ?", (hid,))
        conn.commit()
    finally:
        conn.close()


def _admin_card(browser, base, creds, ctx_kwargs):
    ctx = browser.new_context(**ctx_kwargs)
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{base}/login")
    page.fill("input[name=username]", creds["username"])
    page.fill("input[name=password]", creds["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/", timeout=10_000)
    return ctx, page


def _open_card(page, base):
    page.goto(f"{base}/settings")
    page.get_by_test_id("tab-users").click()
    card = page.get_by_test_id("libraries-card")
    expect(card).to_be_visible()
    return card


def _create(page, card, name):
    page.get_by_test_id("libraries-name").fill(name)
    with page.expect_response(lambda r: r.url.endswith("/api/libraries") and r.request.method == "POST"):
        page.get_by_test_id("libraries-create").click()
    expect(page.get_by_test_id("libraries-invite-heading")).to_contain_text(name)
    return page.get_by_test_id("libraries-invite-link").input_value()


def _row(card, name):
    return card.get_by_test_id("libraries-row").filter(has_text=name)


@pytest.mark.parametrize("ctx_kwargs", VIEWPORTS)
def test_server_admin_reissues_an_owner_link_then_deletes_the_library(
        live_server, browser, setup_admin, lib_cleanup, ctx_kwargs):
    base = live_server["url"]
    ctx, page = _admin_card(browser, base, setup_admin, ctx_kwargs)
    guest_ctx = browser.new_context()
    try:
        card = _open_card(page, base)
        first_link = _create(page, card, REISSUE_NAME)
        assert first_link.startswith(f"{base}/join/")

        # A reload closes the panel: the token is gone, the row stays.
        card = _open_card(page, base)
        expect(page.get_by_test_id("libraries-new-invite")).to_be_hidden()
        row = _row(card, REISSUE_NAME)
        expect(row).to_have_count(1)
        reissue = row.get_by_test_id("libraries-reissue")
        delete = row.get_by_test_id("libraries-delete")
        expect(reissue).to_be_visible()
        expect(delete).to_be_visible()
        expect(reissue).to_have_accessible_name(f"New owner link {REISSUE_NAME}")
        expect(delete).to_have_accessible_name(f"Delete {REISSUE_NAME}")
        # Library 1 has members and an owner: neither control is on its row.
        first = card.locator('[data-testid=libraries-row][data-library-id="1"]')
        expect(first).to_have_count(1)
        expect(first.get_by_test_id("libraries-reissue")).to_be_hidden()
        expect(first.get_by_test_id("libraries-delete")).to_be_hidden()

        if ctx_kwargs.get("is_mobile"):
            for btn in (reissue, delete):
                assert btn.bounding_box()["height"] >= 32

        with page.expect_response(
                lambda r: r.url.endswith("/owner-invite") and r.request.method == "POST"):
            reissue.click()
        expect(page.get_by_test_id("libraries-invite-heading")).to_contain_text(REISSUE_NAME)
        link_input = page.get_by_test_id("libraries-invite-link")
        expect(link_input).to_be_visible()
        new_link = link_input.input_value()
        assert new_link.startswith(f"{base}/join/")
        assert new_link != first_link
        expect(reissue).to_be_focused()

        # The revoked link is now indistinguishable from an unknown one. An
        # expected miss is checked without a document load (G168).
        old = guest_ctx.request.get(first_link)
        assert old.status == 404
        assert 'data-testid="join-invalid"' in old.text()
        assert guest_ctx.request.get(new_link).status == 200

        messages = []

        def accept(dialog):
            messages.append(dialog.message)
            dialog.accept()

        page.once("dialog", accept)
        with page.expect_response(
                lambda r: r.url.endswith("/delete") and r.request.method == "POST"):
            delete.click()
        assert messages == [f"Delete the library {REISSUE_NAME}? This cannot be undone."]
        expect(_row(card, REISSUE_NAME)).to_have_count(0)
        expect(page.get_by_test_id("new-user-library").locator(
            "option", has_text=REISSUE_NAME)).to_have_count(0)
        # The deleted library's panel went with it.
        expect(page.get_by_test_id("libraries-new-invite")).to_be_hidden()
        expect(page.locator("#libraries-heading")).to_be_focused()

        assert_page_quiet(page)
        assert_page_clean(page)
    finally:
        guest_ctx.close()
        ctx.close()


@pytest.mark.parametrize("ctx_kwargs", VIEWPORTS)
def test_an_unbroken_100_character_name_never_widens_the_page(
        live_server, browser, setup_admin, lib_cleanup, ctx_kwargs):
    # G195: maxlength limits characters, not width.
    base = live_server["url"]
    ctx, page = _admin_card(browser, base, setup_admin, ctx_kwargs)
    try:
        card = _open_card(page, base)
        _create(page, card, LONG_NAME)
        row = _row(card, LONG_NAME)
        expect(row).to_have_count(1)
        # G42: painted before measured.
        expect(row.get_by_test_id("libraries-reissue")).to_be_visible()
        expect(row.get_by_test_id("libraries-delete")).to_be_visible()
        expect(page.get_by_test_id("libraries-invite-link")).to_be_visible()
        widths = page.evaluate(
            "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        assert widths[0] <= widths[1], widths
        assert_page_quiet(page)
        assert_page_clean(page)
    finally:
        ctx.close()


def test_deleting_one_of_two_same_name_libraries_keeps_the_other_panel(
        live_server, browser, setup_admin, lib_cleanup):
    base = live_server["url"]
    ctx, page = _admin_card(browser, base, setup_admin, DESKTOP)
    try:
        card = _open_card(page, base)
        _create(page, card, DUP_NAME)
        rows = _row(card, DUP_NAME)
        expect(rows).to_have_count(1)
        older_id = rows.first.get_attribute("data-library-id")
        second_link = _create(page, card, DUP_NAME)
        expect(rows).to_have_count(2)
        newer_id = [i for i in (r.get_attribute("data-library-id") for r in rows.all())
                    if i != older_id][0]

        # Delete the older one: the panel belongs to the newer, so it stays.
        page.once("dialog", lambda d: d.accept())
        with page.expect_response(
                lambda r: r.url.endswith("/delete") and r.request.method == "POST"):
            card.locator(
                f'[data-testid=libraries-row][data-library-id="{older_id}"]'
            ).get_by_test_id("libraries-delete").click()
        expect(rows).to_have_count(1)
        expect(card.locator(f'[data-testid=libraries-row][data-library-id="{newer_id}"]')).to_have_count(1)
        expect(page.get_by_test_id("libraries-new-invite")).to_be_visible()
        assert page.get_by_test_id("libraries-invite-link").input_value() == second_link
        assert_page_quiet(page)
        assert_page_clean(page)
    finally:
        ctx.close()
