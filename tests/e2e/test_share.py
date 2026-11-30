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
    with authed_page.expect_navigation():
        share_form.locator("button[type=submit]").click()

    authed_page.locator("button:has-text('Data')").click()
    row = authed_page.get_by_test_id("share-link-row").first
    expect(row).to_contain_text("E2E Gift List")
    token = row.locator("button[data-token]").get_attribute("data-token")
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
