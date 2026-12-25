"""Reading state is per user: two members of one library, two browsers
(Households 2b, T8).

A marks a book read; B's detail page, Browse status filter and stats page show
nothing for it. Each page is guarded, and each collects its own console errors
and 5xx responses, which the guard does not (G168).
"""

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import attach_page_guard, assert_page_clean, insert_item

pytestmark = pytest.mark.e2e

TITLE = "E2E Personal State Book"
B_USER = "e2e_state_member"
B_PASS = "member-password-123"


def _watch(pg):
    """Collect what the page guard does not: console errors and 5xx."""
    seen = {"console": [], "five_hundreds": []}
    pg.on("console", lambda m: seen["console"].append(m.text) if m.type == "error" else None)
    pg.on("response", lambda r: seen["five_hundreds"].append((r.url, r.status)) if r.status >= 500 else None)
    return seen


def test_a_reading_status_is_one_readers_alone(live_server, browser, authed_page):
    base = live_server["url"]
    a_seen = _watch(authed_page)

    # B joins the same library through the admin UI.
    authed_page.goto(f"{base}/settings")
    authed_page.get_by_role("button", name="Users").click()
    authed_page.get_by_test_id("new-user-form").get_by_label("Username", exact=True).fill(B_USER)
    authed_page.get_by_test_id("new-user-form").get_by_label("Password (min 8 chars)", exact=True).fill(B_PASS)
    authed_page.locator('select[x-model="newRole"]').select_option("viewer")
    authed_page.get_by_role("button", name="Add User").click()
    expect(authed_page.locator("span.text-shelf-success")).to_contain_text("created")

    item_id = insert_item(live_server["data_dir"], title=TITLE, isbn="9789070000771")

    # A marks it read.
    authed_page.goto(f"{base}/item/{item_id}")
    authed_page.wait_for_load_state("networkidle")
    with authed_page.expect_response(
        lambda r: f"/api/items/{item_id}/reading-status" in r.url and r.request.method == "POST"
    ) as done:
        authed_page.locator('#reading-status-section button[hx-vals=\'{"status":"read"}\']').click()
    assert done.value.status == 200
    expect(authed_page.locator("#reading-status-section")).to_contain_text("Finished:")

    # A's own Browse filter finds it (the control that proves the filter works).
    authed_page.goto(f"{base}/browse?reading_status=read")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.get_by_text(TITLE).first).to_be_visible()

    ctx = browser.new_context()
    try:
        b = attach_page_guard(ctx.new_page())
        b_seen = _watch(b)
        b.goto(f"{base}/login")
        b.fill("input[name=username]", B_USER)
        b.fill("input[name=password]", B_PASS)
        with b.expect_navigation():
            b.click("button[type=submit]")

        b.goto(f"{base}/item/{item_id}")
        b.wait_for_load_state("networkidle")
        expect(b.get_by_role("heading", name=TITLE).first).to_be_visible()
        expect(b.locator("#reading-status-section")).not_to_contain_text("Finished:")
        expect(b.locator('#reading-status-section button[class*="bg-shelf-success"]')).to_have_count(0)
        expect(b.locator('[data-testid="reading-history"]')).to_have_count(0)

        b.goto(f"{base}/browse?reading_status=read")
        b.wait_for_load_state("networkidle")
        expect(b.get_by_text(TITLE)).to_have_count(0)

        b.goto(f"{base}/stats")
        b.wait_for_load_state("networkidle")
        expect(b.locator('[data-testid="stats-finished-year"]')).to_contain_text("0")

        assert_page_clean(b)
        assert b_seen == {"console": [], "five_hundreds": []}
    finally:
        ctx.close()

    assert a_seen == {"console": [], "five_hundreds": []}
