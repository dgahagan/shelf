"""Gift ideas in a real browser (gift wishlists, T11).

The owner allows two viewers of library 1 to see gift ideas on the Sharing
page. Gifter A claims a wishlisted item by keyboard, and focus stays on the
row's control after the swap (G188); gifter B sees who claimed it and cannot
release it; the owner sees no claim and gets a 404 on `/gifts`. A
display name of 100 unbroken characters, shown to B while A's claim is held,
never widens the page (G195). A releases, and B sees the item unclaimed.

Seeded straight into the live server's database through `scoped_connect`
(G175). The item's title starts with `000` so it sorts first (G34). Everything
seeded is removed child-first on a raw connection, where foreign keys are off
and nothing cascades (G149).
"""

import uuid

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, assert_page_quiet, attach_page_guard, scoped_connect

pytestmark = pytest.mark.e2e

DESKTOP = {"viewport": {"width": 1280, "height": 800}}
PASSWORD = "Gifts-e2e-pass-1"


@pytest.fixture
def gifting(live_server, setup_admin):
    from app.auth import hash_password

    tag = uuid.uuid4().hex[:8]
    gifters = {
        key: {"username": f"gifter{key}_{tag}", "password": PASSWORD, "display": f"Gifter {key.upper()} {tag}"}
        for key in ("a", "b")
    }
    title = f"000 Gift Idea Book {tag}"
    db_path = live_server["data_dir"] / "shelf.db"
    conn = scoped_connect(db_path, household_id=1)
    try:
        for g in gifters.values():
            g["id"] = conn.execute(
                "INSERT INTO users (username, password, display_name, role) "
                "VALUES (?, ?, ?, 'viewer') RETURNING id",
                (g["username"], hash_password(PASSWORD), g["display"])).fetchone()[0]
            conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'viewer')",
                         (g["id"],))
        item_id = conn.execute(
            "INSERT INTO items (title, media_type, source, owned, visibility, household_id) "
            "VALUES (?, 'book', 'test', 0, 'household', 1) RETURNING id", (title,)).fetchone()[0]
        conn.execute("INSERT INTO list_items (list_id, item_id) SELECT id, ? FROM lists WHERE slug = 'wishlist'",
                     (item_id,))
        conn.commit()
    finally:
        conn.close()
    yield {"a": gifters["a"], "b": gifters["b"], "item_id": item_id, "title": title, "db_path": db_path}
    ids = [g["id"] for g in gifters.values()]
    conn = scoped_connect(db_path, household_id=1)
    try:
        conn.execute("DELETE FROM wishlist_claims WHERE item_id = ?", (item_id,))
        conn.execute("DELETE FROM wishlist_claims WHERE claimed_by IN (?, ?)", ids)
        conn.execute("DELETE FROM household_members WHERE user_id IN (?, ?)", ids)
        conn.execute("DELETE FROM user_settings WHERE user_id IN (?, ?)", ids)
        conn.execute("DELETE FROM list_items WHERE item_id = ?", (item_id,))
        conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        conn.execute("DELETE FROM users WHERE id IN (?, ?)", ids)
        conn.commit()
    finally:
        conn.close()


def _login(browser, base, creds):
    ctx = browser.new_context(**DESKTOP)
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{base}/login")
    page.fill("input[name=username]", creds["username"])
    page.fill("input[name=password]", creds["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/", timeout=10_000)
    return ctx, page


def _bound(page):
    """The swapped content is processed, so its controls answer a click (G189)."""
    expect(page.locator(".htmx-added")).to_have_count(0)


def _grant(page, user_id):
    """Tick the gift box on one viewer row and wait for the members card to
    settle: both boxes share the `#sharing-members` target (G189)."""
    box = page.locator(f'[data-testid="sharing-member"][data-user-id="{user_id}"]').get_by_test_id("sharing-gifts")
    expect(box).not_to_be_checked()
    with page.expect_response(lambda r: r.url.endswith(f"/api/library/members/{user_id}/wishlist")):
        box.check()
    expect(page.locator(f'[data-testid="sharing-member"][data-user-id="{user_id}"]')
           .get_by_test_id("sharing-gifts")).to_be_checked()
    _bound(page)


def _row(page, item_id):
    return page.locator(f"#gift-{item_id}")


def _fits(page, base, item_id, name):
    """At 390 and 1280 px, `/gifts` shows `name`'s claim and is no wider than
    the viewport (G195)."""
    for size in ({"width": 390, "height": 844}, {"width": 1280, "height": 800}):
        page.set_viewport_size(size)
        page.goto(f"{base}/gifts")
        state = _row(page, item_id).get_by_test_id("gift-state")
        expect(state).to_be_visible()
        expect(state).to_have_text(f"Claimed by {name}")
        scroll, client = page.evaluate(
            "[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        assert scroll <= client, (size, scroll, client)


def test_grant_claim_and_the_owner_sees_nothing(live_server, browser, setup_admin, gifting):
    base = live_server["url"]
    item_id, a, b = gifting["item_id"], gifting["a"], gifting["b"]
    o_ctx, owner = _login(browser, base, setup_admin)
    a_ctx = b_ctx = None
    try:
        # 1. The owner allows both gifters; the boxes stay checked on reload.
        owner.goto(f"{base}/library/sharing")
        _grant(owner, a["id"])
        _grant(owner, b["id"])
        owner.reload()
        for g in (a, b):
            expect(owner.locator(f'[data-testid="sharing-member"][data-user-id="{g["id"]}"]')
                   .get_by_test_id("sharing-gifts")).to_be_checked()

        # 2. A sees the nav entry, opens the page and claims the item.
        a_ctx, gifter_a = _login(browser, base, a)
        expect(gifter_a.locator('[data-nav-tab="gifts"]')).to_have_text("Gift ideas")
        gifter_a.goto(f"{base}/gifts")
        row = _row(gifter_a, item_id)
        expect(row).to_contain_text(gifting["title"])
        expect(row.get_by_test_id("gift-state")).to_have_attribute("data-state", "unclaimed")
        # By keyboard: focus survives the row's self-swap and lands on the
        # Release button that replaced Claim (codex-M2, G188).
        row.get_by_test_id("gift-claim").focus()
        with gifter_a.expect_response(lambda r: r.url.endswith(f"/api/gifts/{item_id}/claim")):
            gifter_a.keyboard.press("Enter")
        expect(row.get_by_test_id("gift-state")).to_have_text("Claimed by you")
        _bound(gifter_a)
        expect(row.get_by_test_id("gift-release")).to_be_focused()

        # 3. B sees who claimed it, and no Release button.
        b_ctx, gifter_b = _login(browser, base, b)
        gifter_b.goto(f"{base}/gifts")
        b_row = _row(gifter_b, item_id)
        expect(b_row.get_by_test_id("gift-state")).to_have_attribute("data-state", "other")
        expect(b_row.get_by_test_id("gift-state")).to_have_text(f"Claimed by {a['display']}")
        expect(b_row.get_by_test_id("gift-release")).to_have_count(0)
        expect(b_row.get_by_test_id("gift-claim")).to_have_count(0)

        # 4. The owner: no claim on Browse or the item page; /gifts is a 404.
        for path in ("/browse", f"/item/{item_id}"):
            owner.goto(f"{base}{path}")
            expect(owner.get_by_text(gifting["title"]).first).to_be_visible()
            body = owner.content()
            assert "Claimed by" not in body and a["display"] not in body, path
        assert owner.request.get(f"{base}/gifts").status == 404

        # 6. While A's claim is held, a 100-character unbroken name never
        # widens B's page (codex-R13, G195).
        long_name = "W" * 100
        conn = scoped_connect(gifting["db_path"], household_id=1)
        try:
            conn.execute("UPDATE users SET display_name = ? WHERE id = ?", (long_name, a["id"]))
            conn.commit()
            _fits(gifter_b, base, item_id, long_name)
        finally:
            conn.execute("UPDATE users SET display_name = ? WHERE id = ?", (a["display"], a["id"]))
            conn.commit()
            conn.close()

        # 5. A releases; B, reloaded, sees the item unclaimed.
        with gifter_a.expect_response(lambda r: r.url.endswith(f"/api/gifts/{item_id}/release")):
            row.get_by_test_id("gift-release").click()
        expect(row.get_by_test_id("gift-state")).to_have_text("Unclaimed")
        _bound(gifter_a)
        gifter_b.reload()
        expect(_row(gifter_b, item_id).get_by_test_id("gift-state")).to_have_text("Unclaimed")
        expect(_row(gifter_b, item_id).get_by_test_id("gift-claim")).to_be_visible()

        # 7. No uncaught error, console error, CSP violation or 5xx (G168).
        for page in (gifter_a, gifter_b, owner):
            assert_page_clean(page)
        for page in (gifter_a, gifter_b):
            assert_page_quiet(page)
    finally:
        for ctx in (o_ctx, a_ctx, b_ctx):
            if ctx:
                ctx.close()


def test_release_from_the_gone_list_moves_the_row_to_the_live_list(live_server, browser, setup_admin, gifting):
    """#282: claim, owner takes the item off the wishlist, gifter reloads,
    owner re-adds it, gifter releases from the gone list. The item lands in
    the live section with a working Claim, and the gone section is empty."""
    base = live_server["url"]
    item_id, a = gifting["item_id"], gifting["a"]
    conn = scoped_connect(gifting["db_path"], household_id=1)
    try:
        conn.execute("UPDATE household_members SET can_see_wishlist = 1 WHERE user_id = ?", (a["id"],))
        conn.commit()
    finally:
        conn.close()
    a_ctx, gifter = _login(browser, base, a)
    try:
        gifter.goto(f"{base}/gifts")
        row = _row(gifter, item_id)
        _bound(gifter)
        with gifter.expect_response(lambda r: r.url.endswith(f"/api/gifts/{item_id}/claim")):
            row.get_by_test_id("gift-claim").click()
        expect(row.get_by_test_id("gift-state")).to_have_text("Claimed by you")

        # The owner takes it off the wishlist; the gifter reloads and sees it gone.
        conn = scoped_connect(gifting["db_path"], household_id=1)
        try:
            conn.execute("DELETE FROM list_items WHERE item_id = ?", (item_id,))
            conn.commit()
        finally:
            conn.close()
        gifter.reload()
        expect(gifter.locator("#gift-gone-section").get_by_test_id("gift-gone-row")).to_have_count(1)
        # This item's row only: the session server's wishlist can hold other
        # tests' items, so the section need not be empty.
        expect(gifter.locator(f"#gift-live-section #gift-{item_id}")).to_have_count(0)

        # The owner puts it back.
        conn = scoped_connect(gifting["db_path"], household_id=1)
        try:
            conn.execute("INSERT INTO list_items (list_id, item_id) SELECT id, ? FROM lists WHERE slug = 'wishlist'",
                         (item_id,))
            conn.commit()
        finally:
            conn.close()

        _bound(gifter)
        with gifter.expect_response(lambda r: r.url.endswith(f"/api/gifts/{item_id}/release")):
            gifter.locator("#gift-gone-section").get_by_test_id("gift-release").click()
        live_row = gifter.locator("#gift-live-section").locator(f"#gift-{item_id}")
        expect(live_row.get_by_test_id("gift-claim")).to_be_visible()
        expect(gifter.locator("#gift-gone-section").get_by_test_id("gift-gone-row")).to_have_count(0)
        expect(gifter.locator("#gift-gone-section #gift-" + str(item_id))).to_have_count(0)

        # The moved row works: Claim answers and the row says so (G189, G83).
        _bound(gifter)
        with gifter.expect_response(lambda r: r.url.endswith(f"/api/gifts/{item_id}/claim")):
            live_row.get_by_test_id("gift-claim").click()
        expect(live_row.get_by_test_id("gift-state")).to_have_text("Claimed by you")

        assert_page_clean(gifter)
        assert_page_quiet(gifter)
    finally:
        a_ctx.close()
