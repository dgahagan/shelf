"""E2E: share links — create in settings, view logged-out, revoke."""
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, insert_item

pytestmark = pytest.mark.e2e


def test_share_link_full_lifecycle(live_server, browser, authed_page):
    item = insert_item(live_server["data_dir"], title="Share Me", isbn="9789050000192", owned=0,
                       wishlisted=True)
    # A decodable image (codex-R1: not test_archive's _JPEG, which does not decode).
    from tests.e2e.test_base_path import _seed_cover
    _seed_cover(live_server["data_dir"], item)

    # Create a wishlist link on the settings Data tab
    authed_page.goto(f"{live_server['url']}/settings")
    authed_page.wait_for_load_state("networkidle")
    authed_page.locator("button:has-text('Data')").click()
    share_form = authed_page.locator("form[action='/api/share']")
    share_form.locator("select[name=scope]").select_option("wishlist")
    share_form.locator("input[name=label]").fill("E2E Gift List")
    share_form.locator("select[name=expires_in]").select_option("30")
    with authed_page.expect_navigation():
        share_form.locator("button[type=submit]").click()

    authed_page.locator("button:has-text('Data')").click()
    row = authed_page.get_by_test_id("share-link-row").first
    expect(row).to_contain_text("E2E Gift List")
    token = row.locator("button[data-token]").get_attribute("data-token")
    # The date shown is the row's own expires_at, read back from the database.
    import sqlite3
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        stored = conn.execute("SELECT expires_at FROM share_links WHERE token = ?",
                              (token,)).fetchone()[0]
    finally:
        conn.close()
    expect(row).to_contain_text(f"Expires {stored[:10]}")
    share_url = f"{live_server['url']}/share/{token}"

    # A completely unauthenticated browser context can view it
    ctx = browser.new_context()
    try:
        page = attach_page_guard(ctx.new_page())
        # G168: assert_page_clean sees page errors only, so collect these here.
        responses, console_errors = [], []
        page.on("response", lambda r: responses.append((r.url, r.status)))
        page.on("console", lambda m: m.type == "error" and console_errors.append(m.text))
        page.add_init_script(
            "window.__cspViolations = [];"
            "document.addEventListener('securitypolicyviolation', function(e) {"
            "  window.__cspViolations.push(e.violatedDirective);"
            "});"
        )
        resp = page.goto(share_url)
        assert resp.status == 200
        expect(page.locator("body")).to_contain_text("E2E Gift List")
        expect(page.locator("body")).to_contain_text("Share Me")
        assert page.evaluate("window.__cspViolations") == []

        # SR-covers: the page's own <img> (G164) loads the cover through the
        # link-scoped route, not /covers/.
        cover = page.locator(f'img[src$="/share/{token}/cover/{item}"]')
        expect(cover).to_be_visible(timeout=10_000)
        # G21: evaluate, not wait_for_function — decode() settles once the bytes arrive.
        assert cover.evaluate("(img) => img.decode().then(() => img.naturalWidth)") > 0
        cover_hits = [s for u, s in responses if u.endswith(f"/share/{token}/cover/{item}")]
        assert cover_hits and all(s == 200 for s in cover_hits)
        assert not [u for u, s in responses if s >= 500]
        assert not [u for u, _ in responses if "/covers/" in u]
        assert console_errors == []

        # The raw file stays behind a session (SR-covers T7).
        raw = page.request.get(f"{live_server['url']}/covers/{item}.jpg", max_redirects=0)
        assert raw.status == 303

        # Revoke in the admin session; public access dies
        with authed_page.expect_navigation():
            authed_page.get_by_test_id("share-link-row").first.locator(
                "button:has-text('Revoke')").click()
        resp = page.goto(share_url)
        assert resp.status == 404
        assert_page_clean(page)
    finally:
        ctx.close()


def _db(live_server):
    import sqlite3
    return sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))


def _seed_link(live_server, token, expires="datetime('now','-1 day')", created_by=None):
    conn = _db(live_server)
    try:
        conn.execute(
            f"INSERT INTO share_links (household_id, token, scope, label, expires_at, created_by) "
            f"VALUES (1, ?, 'wishlist', ?, {expires}, ?)", (token, token, created_by))
        conn.commit()
    finally:
        conn.close()


def _unseed_link(live_server, token):
    conn = _db(live_server)
    try:
        conn.execute("DELETE FROM share_links WHERE token = ?", (token,))
        conn.commit()
    finally:
        conn.close()


def _open_data(page, live_server):
    page.goto(f"{live_server['url']}/settings")
    page.wait_for_load_state("networkidle")
    page.locator("button:has-text('Data')").click()


def test_an_expired_link_is_listed_and_revocable(live_server, browser, authed_page):
    """Listed as Expired, 404 to the public, and Revoke still removes it (G168 channels too)."""
    token = "e2eexpiredtoken0001"
    _seed_link(live_server, token)
    console_errors, bad = [], []
    authed_page.on("console", lambda m: m.type == "error" and console_errors.append(m.text))
    authed_page.on("response", lambda r: r.status >= 500 and bad.append((r.url, r.status)))
    ctx = browser.new_context()
    try:
        _open_data(authed_page, live_server)
        row = authed_page.get_by_test_id("share-link-row").filter(has_text=token)
        expect(row.get_by_test_id("share-link-expired")).to_be_visible()

        # codex-R3: a request, not a navigation, so no expected-404 console error.
        assert ctx.request.get(f"{live_server['url']}/share/{token}").status == 404

        with authed_page.expect_navigation():
            row.locator("button:has-text('Revoke')").click()
        authed_page.locator("button:has-text('Data')").click()
        expect(authed_page.get_by_test_id("share-link-row").filter(has_text=token)).to_have_count(0)
        assert console_errors == []
        assert bad == []
    finally:
        _unseed_link(live_server, token)
        ctx.close()


@pytest.mark.parametrize("size", [(390, 844), (1280, 800)])
def test_an_unbroken_100_character_creator_name_never_widens_the_page(
        live_server, authed_page, setup_admin, size):
    """G195 pin: the display name is free text, so the creator span must wrap anywhere."""
    token = "e2ecreatortoken0001"
    conn = _db(live_server)
    try:
        uid, old_name = conn.execute(
            "SELECT id, display_name FROM users WHERE username = ?",
            (setup_admin["username"],)).fetchone()
        conn.execute("UPDATE users SET display_name = ? WHERE id = ?", ("W" * 100, uid))
        conn.commit()
    finally:
        conn.close()
    _seed_link(live_server, token, expires="NULL", created_by=uid)
    try:
        authed_page.set_viewport_size({"width": size[0], "height": size[1]})
        _open_data(authed_page, live_server)
        # G42: visible first; the Data panel is x-show-hidden until a frame after $nextTick.
        creator = authed_page.get_by_test_id("share-link-creator").first
        expect(creator).to_be_visible()
        widths = authed_page.evaluate(
            "[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        assert widths[0] <= widths[1], widths
    finally:
        _unseed_link(live_server, token)
        conn = _db(live_server)
        try:
            conn.execute("UPDATE users SET display_name = ? WHERE id = ?", (old_name, uid))
            conn.commit()
        finally:
            conn.close()
