"""E2E: an owner hides items from a library's viewers, and shows them again.

One flow, run at a desktop and at a phone viewport. The owner marks one item
private through the edit form and a second through the Browse bulk bar; a
viewer in a second browser context, and an anonymous share page, must not see
either; the owner reverts both and the viewer finds them again.

A private item's page answers the same 307 to Browse a trashed or missing id
gets (triage codex-R3/gemini-R2), so the test asserts the landing page, not a
404. The 404s are where the handlers give them: `/covers/<id>.jpg` and the
share cover. (`/api/v1/items/{id}` needs a minted token and is pinned by the
unit suite.)
"""
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, insert_item, open_bulk_actions

pytestmark = pytest.mark.e2e

VIEWPORTS = {
    "desktop": {"width": 1280, "height": 800},
    "mobile": {"width": 390, "height": 844},
}
# A 1x1 JPEG: the cover route serves a file by name and never decodes it.
_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909"
    "08 0a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c28372c30"
    "313434341f27393d38323c2e333432ffc0000b080001000101011100ffc40014000100000000"
    "000000000000000000000008ffc40014100100000000000000000000000000000000ffda0008"
    "010100003f00d2cf20ffd9".replace(" ", "")
)


def _db(data_dir, foreign_keys=False):
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    if foreign_keys:
        conn.execute("PRAGMA foreign_keys = ON")  # G149: a raw connection has it off
    return conn


def _seed_with_cover(data_dir, **kwargs) -> int:
    item_id = insert_item(data_dir, **kwargs)
    covers = data_dir / "covers"
    covers.mkdir(exist_ok=True)
    (covers / f"{item_id}.jpg").write_bytes(_JPEG)
    conn = _db(data_dir)
    try:
        conn.execute("UPDATE items SET cover_path = ? WHERE id = ?", (f"covers/{item_id}.jpg", item_id))
        conn.commit()
    finally:
        conn.close()
    return item_id


def _card(page, item_id):
    return page.locator("div.relative").filter(has=page.locator(f'a[data-item-id="{item_id}"]')).last


def _set_edit_visibility(page, base, item_id, value):
    page.goto(f"{base}/item/{item_id}/edit")
    page.locator('[data-testid="edit-visibility"]').select_option(value)
    with page.expect_navigation():
        page.locator('[data-testid="save-btn"]').click()


def _share_titles(request, base, token, pages):
    """Every title the share link serves, across all its pages."""
    seen = ""
    for n in range(1, pages + 1):
        resp = request.get(f"{base}/share/{token}?page={n}")
        assert resp.status == 200
        seen += resp.text()
    return seen


@pytest.mark.parametrize("label", ["desktop", "mobile"])
def test_owner_hides_and_reveals_items_for_viewers(live_server, browser, authed_page, label):
    base = live_server["url"]
    data_dir = live_server["data_dir"]
    owner = authed_page
    owner.set_viewport_size(VIEWPORTS[label])
    prefix = f"E2E Visibility {label}"
    token = f"e2e-visibility-{label}"
    username = f"e2eviewer_vis_{label}"
    password = "viewer-password-123"
    isbn_base = {"desktop": "97890700105", "mobile": "97890700106"}[label]  # G34: key unique fields on the variant

    # The viewer, through the same admin UI a library would use.
    owner.goto(f"{base}/settings")
    owner.get_by_role("button", name="Users").click()
    owner.get_by_test_id("new-user-form").get_by_label("Username", exact=True).fill(username)
    owner.get_by_test_id("new-user-form").get_by_label("Password (min 8 chars)", exact=True).fill(password)
    owner.locator('select[x-model="newRole"]').select_option("viewer")
    owner.get_by_role("button", name="Add User").click()
    expect(owner.locator("span.text-shelf-success")).to_contain_text("created")

    item_a = _seed_with_cover(data_dir, title=f"{prefix} A edit form", isbn=isbn_base + "1" + "0")
    item_b = _seed_with_cover(data_dir, title=f"{prefix} B bulk", isbn=isbn_base + "2" + "0")
    control = _seed_with_cover(data_dir, title=f"{prefix} C control", isbn=isbn_base + "3" + "0")
    conn = _db(data_dir)
    try:
        conn.execute("INSERT INTO share_links (token, scope) VALUES (?, 'collection')", (token,))
        total = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    share_pages = max(1, -(-total // 500))

    ctx = browser.new_context(viewport=VIEWPORTS[label])
    anon = browser.new_context()
    try:
        # 1. The owner marks A private through the edit form; the item page badges it.
        _set_edit_visibility(owner, base, item_a, "private")
        owner.goto(f"{base}/item/{item_a}")
        expect(owner.locator('[data-testid="private-badge"]')).to_be_visible()

        # 2. The owner marks B private through the Browse bulk bar; the card badges it.
        owner.goto(f"{base}/browse?q={prefix}")
        expect(_card(owner, item_b)).to_be_visible()
        expect(_card(owner, item_b).locator('[data-testid="private-badge"]')).to_have_count(0)
        owner.get_by_role("button", name="Select", exact=True).click()
        _card(owner, item_b).locator(f'a[data-item-id="{item_b}"]').click()
        expect(owner.get_by_text("1 selected", exact=True)).to_be_visible()
        open_bulk_actions(owner)
        group = owner.locator('[data-testid="bulk-visibility"]')
        expect(group).to_be_visible()
        owner.locator("#bulk-visibility-select").select_option("private")
        apply_button = owner.locator('[data-testid="bulk-visibility-apply"]')
        expect(apply_button).to_be_visible()
        if label == "mobile":
            # The panel scrolls inside itself, so bring the group into view first.
            group.scroll_into_view_if_needed()
            # G42: measured only once painted. The group and its button must sit in the viewport.
            expect(group).to_be_in_viewport()
            expect(apply_button).to_be_in_viewport()
        with owner.expect_response(
            lambda r: r.url.split("?")[0].endswith("/api/items/bulk-visibility") and r.request.method == "POST"
        ) as resp:
            apply_button.click()
        assert resp.value.status == 200
        expect(_card(owner, item_b).locator('[data-testid="private-badge"]')).to_be_visible()
        expect(_card(owner, item_a).locator('[data-testid="private-badge"]')).to_be_visible()
        expect(_card(owner, control).locator('[data-testid="private-badge"]')).to_have_count(0)

        # 3. The viewer, in a second context.
        page = attach_page_guard(ctx.new_page())
        console_errors, server_errors = [], []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("response", lambda r: server_errors.append((r.url, r.status)) if r.status >= 500 else None)
        page.goto(f"{base}/login")
        page.fill("input[name=username]", username)
        page.fill("input[name=password]", password)
        page.click("button[type=submit]")
        page.wait_for_url(f"{base}/", timeout=10_000)

        page.goto(f"{base}/browse?q={prefix}")
        expect(_card(page, control)).to_be_visible()
        expect(page.locator(f'a[data-item-id="{item_a}"]')).to_have_count(0)
        expect(page.locator(f'a[data-item-id="{item_b}"]')).to_have_count(0)
        expect(page.locator('[data-testid="private-badge"]')).to_have_count(0)
        # An item's URL lands on Browse without rendering the item, as for a missing id.
        for hidden_id, title in ((item_a, f"{prefix} A edit form"), (item_b, f"{prefix} B bulk")):
            page.goto(f"{base}/item/{hidden_id}")
            page.wait_for_url(f"{base}/browse", timeout=10_000)
            expect(page.locator("body")).not_to_contain_text(title)
            assert ctx.request.get(f"{base}/covers/{hidden_id}.jpg").status == 404
        assert ctx.request.get(f"{base}/covers/{control}.jpg").status == 200
        page.goto(f"{base}/item/{control}")
        expect(page.locator("h1")).to_contain_text(f"{prefix} C control")
        assert_page_clean(page)
        assert console_errors == []
        assert server_errors == []

        # 4. The share page omits both, on every page; the share cover answers 404.
        shared = _share_titles(anon.request, base, token, share_pages)
        assert f"{prefix} C control" in shared
        assert f"{prefix} A edit form" not in shared
        assert f"{prefix} B bulk" not in shared
        assert anon.request.get(f"{base}/share/{token}/cover/{item_a}").status == 404
        assert anon.request.get(f"{base}/share/{token}/cover/{item_b}").status == 404
        assert anon.request.get(f"{base}/share/{token}/cover/{control}").status == 200

        # 5. The owner reverts both; the badge goes and the viewer finds both.
        _set_edit_visibility(owner, base, item_a, "household")
        owner.goto(f"{base}/item/{item_a}")
        expect(owner.get_by_role("heading", level=1)).to_contain_text(f"{prefix} A edit form")
        expect(owner.locator('[data-testid="private-badge"]')).to_have_count(0)
        owner.goto(f"{base}/browse?q={prefix}")
        expect(_card(owner, item_b)).to_be_visible()
        owner.get_by_role("button", name="Select", exact=True).click()
        _card(owner, item_b).locator(f'a[data-item-id="{item_b}"]').click()
        expect(owner.get_by_text("1 selected", exact=True)).to_be_visible()
        open_bulk_actions(owner)
        owner.locator("#bulk-visibility-select").select_option("household")
        with owner.expect_response(
            lambda r: r.url.split("?")[0].endswith("/api/items/bulk-visibility") and r.request.method == "POST"
        ) as resp:
            owner.locator('[data-testid="bulk-visibility-apply"]').click()
        assert resp.value.status == 200
        expect(_card(owner, item_b)).to_be_visible()
        expect(owner.locator('[data-testid="private-badge"]')).to_have_count(0)

        page.goto(f"{base}/browse?q={prefix}")
        expect(_card(page, item_a)).to_be_visible()
        expect(_card(page, item_b)).to_be_visible()
        assert ctx.request.get(f"{base}/covers/{item_a}.jpg").status == 200
        assert ctx.request.get(f"{base}/covers/{item_b}.jpg").status == 200
        assert anon.request.get(f"{base}/share/{token}/cover/{item_a}").status == 200
        assert_page_clean(page)
        assert_page_clean(owner)
    finally:
        ctx.close()
        anon.close()
        conn = _db(data_dir, foreign_keys=True)
        try:
            ids = (item_a, item_b, control)
            marks = ",".join("?" for _ in ids)
            conn.execute(f"DELETE FROM item_copies WHERE item_id IN ({marks})", ids)
            conn.execute(f"DELETE FROM items WHERE id IN ({marks})", ids)
            conn.execute("DELETE FROM share_links WHERE token = ?", (token,))
            conn.execute("DELETE FROM users WHERE username = ?", (username,))
            conn.commit()
        finally:
            conn.close()
        for i in (item_a, item_b, control):
            (data_dir / "covers" / f"{i}.jpg").unlink(missing_ok=True)
