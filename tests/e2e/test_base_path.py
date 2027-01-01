"""Shelf served under a URL sub-path, behind a prefix-stripping proxy (#165).

The server runs as `tests.e2e.prefix_app:app` with SHELF_BASE_PATH set: the
wrapper strips /ingress/test like Home Assistant ingress does, and records
every request the browser makes outside the prefix and every in-prefix 404.
The contract: after each walk, both lists are empty.
"""
import re
import sqlite3
from urllib.parse import quote, urlsplit

import httpx
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    ADMIN_PASSWORD, ADMIN_USERNAME, _boot_server, _run_setup_wizard,
    assert_page_clean, assert_page_quiet, attach_page_guard, insert_item, insert_read,
    open_bulk_actions,
)
from tests.e2e.test_browse import _scroll_to_bottom
from tests.e2e.test_location_labels import ADDRESS, decode, set_address
from tests.e2e.test_music_match import assert_reload_is_a_get, bind_release, refuse_an_add
from tests.e2e.test_sign_out import (
    _cuttable, assert_device_cleared, cached, leave_more_on_the_device, open_store,
)
from tests.e2e.test_start_page import choose, forget_choice

pytestmark = pytest.mark.e2e

PREFIX = "/ingress/test"


@pytest.fixture(scope="module")
def prefixed(upc_stub, browser):
    with _boot_server(
        {"SHELF_BASE_PATH": PREFIX},
        clear_env=("SHELF_I18N",),
        upc_stub_url=upc_stub["url"],
        target="tests.e2e.prefix_app:app", mount=PREFIX,
    ) as server:
        # The setup wizard is a walk too: observe it before any per-test reset
        # erases what it requested (diff review codex M2).
        _report(server, reset=True)
        _run_setup_wizard(browser, server["url"])
        assert _report(server) == {"escaped": [], "not_found": []}
        yield server


def _report(server, reset=False):
    method = "DELETE" if reset else "GET"
    return httpx.request(method, f"{server['origin']}/__report").json()


@pytest.fixture
def server(prefixed):
    _report(prefixed, reset=True)
    yield prefixed
    # The contract every walk below shares: nothing left the prefix, nothing 404'd.
    assert _report(prefixed) == {"escaped": [], "not_found": []}


def _login(ctx, server):
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{server['url']}/login")
    pg.fill("input[name=username]", ADMIN_USERNAME)
    pg.fill("input[name=password]", ADMIN_PASSWORD)
    pg.click("button[type=submit]")
    # G84: wait for "not the login page", not for a fixed landing page.
    pg.wait_for_url(lambda u: "/login" not in u, timeout=10_000)
    assert pg.url.startswith(server["url"] + "/")
    return pg


@pytest.mark.firefox
def test_login_scopes_cookies_and_logout_clears_both_paths(server, browser):
    ctx = browser.new_context()
    pg = _login(ctx, server)
    paths = {c["name"]: c["path"] for c in ctx.cookies()}
    assert paths == {"access_token": PREFIX, "csrf_token": PREFIX}
    # A pair left at / by the same host serving Shelf at the root before.
    ctx.add_cookies([
        {"name": "access_token", "value": "legacy", "domain": "127.0.0.1", "path": "/"},
        {"name": "csrf_token", "value": "legacy", "domain": "127.0.0.1", "path": "/"},
    ])
    pg.evaluate("() => document.querySelector('form[action$=\"/logout\"]').submit()")
    pg.wait_for_url(f"{server['url']}/login", timeout=10_000)
    assert [c for c in ctx.cookies() if c["name"] == "access_token"] == []
    assert_page_clean(pg)
    ctx.close()


def test_redirect_and_refresh_headers(server):
    resp = httpx.get(f"{server['url']}/browse", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == f"{PREFIX}/login"
    resp = httpx.get(f"{server['url']}/browse?q=a", follow_redirects=False,
                     headers={"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "cross-site"})
    assert resp.headers["refresh"] == f"0;url={PREFIX}/browse?q=a"


def test_account_menu_shortcut_help_under_the_prefix(server, browser):
    ctx = browser.new_context(locale="en-US")
    try:
        pg = _login(ctx, server)
        pg.goto(f"{server['url']}/browse")
        opener = pg.get_by_test_id("account-menu-button")
        opener.click()
        pg.get_by_test_id("account-menu-shortcuts").click()
        expect(pg.locator("#shortcut-modal")).to_be_visible()
        expect(pg.get_by_test_id("account-menu-panel")).to_be_hidden()
        pg.keyboard.press("Escape")
        expect(pg.locator("#shortcut-modal")).to_be_hidden()
        expect(opener).to_be_focused()
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_translated_interface_is_on_under_the_prefix(server):
    """The fixture clears SHELF_I18N, so a shell exporting `off` cannot hide
    the Language picker from this walk (diff review codex M1)."""
    resp = httpx.get(f"{server['url']}/login", headers={"Accept-Language": "it"})
    assert '<html lang="it"' in resp.text


def test_trailing_slash_stays_inside_the_prefix(server, browser):
    """Starlette's slash redirect is absolute and prefix-free (diff review F4)."""
    ctx = browser.new_context()
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/browse/")
    assert pg.url == f"{server['url']}/browse"
    assert_page_clean(pg)
    ctx.close()


def test_browse_add_clears_mobile_results_and_opens_add_mode(server, browser):
    for i in range(8):
        insert_item(server["data_dir"], title=f"Mobile Browse Add {i}")
    ctx = browser.new_context(viewport={"width": 320, "height": 640}, locale="en-US")
    try:
        pg = _login(ctx, server)
        pg.goto(f"{server['url']}/browse?q=Mobile+Browse+Add")
        add = pg.get_by_test_id("browse-add")
        cards = pg.get_by_test_id("item-grid").locator("[data-item-id]")
        expect(add).to_be_visible()
        expect(cards).to_have_count(8)

        pg.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        assert cards.last.evaluate("card => card.getBoundingClientRect().bottom") < add.bounding_box()["y"]

        pg.get_by_role("button", name="Select", exact=True).click()
        expect(add).to_be_hidden()
        cards.first.click()
        open_bulk_actions(pg)
        expect(pg.get_by_role("button", name="Delete Selected")).to_be_visible()
        pg.get_by_role("button", name="Done", exact=True).click()
        expect(add).to_be_visible()

        pg.evaluate("localStorage.setItem('shelf_scan_mode', 'lookup')")
        add.click()
        expect(pg).to_have_url(f"{server['url']}/scan?mode=add")
        expect(pg.get_by_role("heading", name="Add Items")).to_be_visible()
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.firefox
def test_browse_filter_and_second_page(server, browser):
    for i in range(65):
        insert_item(server["data_dir"], title=f"Prefix Book {i:02d}", isbn=f"97800000{i:05d}")
    ctx = browser.new_context()
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/browse?q=Prefix+Book")
    cards = pg.locator("[data-item-id]")
    expect(cards.first).to_be_visible(timeout=10_000)
    _scroll_to_bottom(pg)  # in steps: Firefox scrolls one screen for one turn of the wheel
    expect(cards).to_have_count(65, timeout=10_000)
    search = pg.locator("input[name=q]:visible").first
    with pg.expect_response(lambda r: f"{PREFIX}/api/search" in r.url):
        search.fill("Prefix Book 07")
    expect(cards).to_have_count(1, timeout=10_000)
    assert PREFIX + "/browse" in pg.url
    assert_page_clean(pg)
    ctx.close()


def _seed_cover(data_dir, item):
    """A real image on disk, so the page requests and decodes a cover (F5).

    The app's own PNG icon, not one drawn here: Pillow is not a project
    dependency, and CI has none (the browser sniffs the bytes, not the name).
    """
    from tests.e2e.conftest import APP_DIR
    image = (APP_DIR / "static" / "icons" / "icon-192.png").read_bytes()
    (data_dir / "covers").mkdir(exist_ok=True)
    (data_dir / "covers" / f"{item}.jpg").write_bytes(image)
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        conn.execute("UPDATE items SET cover_path = ? WHERE id = ?", (f"covers/{item}.jpg", item))
        conn.commit()
    finally:
        conn.close()


@pytest.mark.firefox
def test_item_detail_edit_and_save(server, browser):
    item = insert_item(server["data_dir"], title="Edit Me Under A Prefix", isbn="9780000099999")
    _seed_cover(server["data_dir"], item)
    ctx = browser.new_context()
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/item/{item}")
    cover = pg.locator(f'img[src*="/covers/{item}.jpg"]').first
    expect(cover).to_be_visible(timeout=10_000)
    assert cover.get_attribute("src").startswith(f"{PREFIX}/covers/")
    # G21: evaluate, not wait_for_function — decode() settles once the bytes arrive.
    assert cover.evaluate("(img) => img.decode().then(() => img.naturalWidth)") > 0
    pg.click(f'a[href="{PREFIX}/item/{item}/edit"]')
    pg.wait_for_url(f"{server['url']}/item/{item}/edit")
    pg.fill("input[name=title]", "Edited Under A Prefix")
    # The action carries the page's reading-as word (managed readers, T10).
    pg.locator(f"form[action='{PREFIX}/api/items/{item}?reading_as=self'] button[type=submit]").first.click()
    pg.wait_for_url(lambda u: u.rstrip("/").endswith(f"/item/{item}"), timeout=10_000)
    expect(pg.locator("h1")).to_contain_text("Edited Under A Prefix")
    assert_page_clean(pg)
    ctx.close()


def test_the_contents_of_an_issue_under_the_prefix(server, browser):
    item = insert_item(server["data_dir"], title="Issue Under A Prefix", isbn=None, media_type="magazine")
    ctx = browser.new_context()
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/item/{item}")
    pg.get_by_role("button", name="Add contents").click()
    section = pg.get_by_test_id("item-contents")
    pg.locator("#contents-add-title").fill("Prefixed article")
    pg.keyboard.press("Enter")
    section.get_by_role("button", name="Edit: Prefixed article").click()
    section.locator("form[data-contents-form] [name=pages]").fill("1-2")
    section.get_by_role("button", name="Save").click()
    expect(section.get_by_role("listitem")).to_contain_text("1-2")
    section.get_by_text("Paste a list of articles").click()
    section.get_by_label("One article on each line").fill("Another - Eve")
    section.get_by_role("button", name="Read the list").click()
    section.get_by_role("button", name="Add these articles").click()
    expect(section.get_by_role("listitem")).to_have_count(2)
    pg.once("dialog", lambda d: d.accept())
    section.get_by_role("button", name="Delete all").click()
    expect(section.get_by_role("listitem")).to_have_count(0)
    assert_page_clean(pg)
    ctx.close()


@pytest.mark.firefox
def test_scan_reaches_the_scan_route(server, browser):
    ctx = browser.new_context()
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/scan")
    pg.fill("#isbn-input", "999999999999")
    pg.press("#isbn-input", "Enter")
    expect(pg.locator(".scan-result").first).to_contain_text("not found", timeout=20_000)
    assert_page_clean(pg)
    ctx.close()


@pytest.mark.firefox
def test_settings_event_stream(server, browser):
    ctx = browser.new_context()
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/settings")
    # Drive the app's own EventSource, not one the test builds (diff review F5).
    # An unsaved key enables the button; the stream reads the saved key, finds
    # none, and answers one error frame without calling ISBNdb.
    key = pg.locator('input[x-model="apiKey"]')
    key.evaluate("(el) => { el.value = 'unsaved'; el.dispatchEvent(new Event('input')); }")
    with pg.expect_request(lambda r: "/api/valuate/stream" in r.url) as req:
        pg.locator('[data-testid="valuation-run"]').dispatch_event("click")
    owner = pg.locator('meta[name="shelf-page-owner"]').get_attribute("content")
    assert req.value.url == f"{server['url']}/api/valuate/stream?page_owner={quote(owner, safe='')}"
    assert_page_clean(pg)
    ctx.close()


@pytest.mark.parametrize("name", ["access_token", "csrf_token"])
def test_foreign_root_cookie_does_not_shadow_the_session(server, browser, name):
    """Another app on the host left a same-name cookie at Path=/ (diff review F1).

    The browser sends the scoped cookie first; the server must read that one.
    """
    ctx = browser.new_context()
    ctx.add_cookies([{"name": name, "value": "another-app", "domain": "127.0.0.1", "path": "/"}])
    pg = _login(ctx, server)
    assert pg.url.startswith(server["url"] + "/") and "/login" not in pg.url
    status = pg.evaluate("""async () => (await fetch(shelfUrl('/api/settings/trash'), {method: 'POST',
        headers: {'X-CSRF-Token': window.csrfToken()}})).status""")
    assert status == 200
    assert_page_clean(pg)
    ctx.close()


def test_the_message_of_a_save_is_taken_away_under_the_prefix(server, browser):
    """Its cookie stands under the prefix, and app.js has to delete it there."""
    ctx = browser.new_context()
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/settings")
    with pg.expect_navigation():
        pg.locator("#trash-save").click()
    expect(pg.locator("#toast-container")).to_contain_text("Saved")
    assert "shelf_next_page_says" not in pg.evaluate("document.cookie")
    assert_page_clean(pg)
    ctx.close()


def test_share_link_copy_and_open(server, browser):
    ctx = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
    pg = _login(ctx, server)
    created = pg.evaluate("""async () => {
        const r = await fetch(shelfUrl('/api/share'), {method: 'POST',
            headers: {'X-CSRF-Token': window.csrfToken()}, body: new URLSearchParams({scope: 'wishlist'})});
        return r.ok;
    }""")
    assert created
    pg.goto(f"{server['url']}/settings")
    button = pg.locator("button[data-token]").first
    token = button.get_attribute("data-token")
    button.dispatch_event("click")
    pg.wait_for_timeout(300)
    copied = pg.evaluate("() => navigator.clipboard.readText()")
    assert copied == f"{server['origin']}{PREFIX}/share/{token}"
    anon = browser.new_context()
    sp = attach_page_guard(anon.new_page())
    sp.goto(copied)
    expect(sp.locator("h1")).to_have_text("Wishlist")
    css = sp.evaluate("() => [...document.styleSheets].map(s => s.href)")
    assert f"{server['url']}/static/live/css/app.css" in css[0]
    assert_page_clean(sp)
    anon.close()
    assert_page_clean(pg)
    ctx.close()


def test_store_mode_offline_and_foreign_cache_survives(server, browser):
    insert_item(server["data_dir"], title="Offline Probe", isbn="9780000088888")  # G156
    ctx = browser.new_context()
    pg = _login(ctx, server)
    pg.evaluate("() => caches.open('other-app').then(c => c.put('/x', new Response('keep')))")
    pg.goto(f"{server['url']}/store")
    # Bounded: a worker whose install fails never becomes ready, and an
    # unbounded wait turns that red into a hang.
    scope = pg.evaluate("""() => Promise.race([
        navigator.serviceWorker.ready.then(r => r.scope),
        new Promise(resolve => setTimeout(() => resolve('not ready'), 10000)),
    ])""")
    assert scope == f"{server['url']}/"
    for _ in range(50):
        if pg.evaluate("() => !!navigator.serviceWorker.controller"):
            break
        pg.reload()
        pg.wait_for_timeout(200)
    assert pg.evaluate("() => !!navigator.serviceWorker.controller")
    names = pg.evaluate("() => caches.keys()")
    assert "other-app" in names
    assert any(n.startswith("shelf-store-") for n in names)
    ctx.set_offline(True)
    pg.reload()
    expect(pg.locator("body")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)
    expect(pg.locator("body")).to_contain_text("offline")
    ctx.set_offline(False)
    assert_page_clean(pg)
    ctx.close()


def test_sign_out_clears_only_its_own_store_page(server, browser):
    insert_item(server["data_dir"], title="Signed Out Under A Prefix", isbn="9789070000059")  # G156
    ctx = browser.new_context()
    pg = _login(ctx, server)
    open_store(pg, server["url"])
    kept = leave_more_on_the_device(pg)
    # Another Shelf at the root of the same host, with its own Store page.
    pg.evaluate("() => caches.open('shelf-store-root').then(c => c.put('/store', new Response('keep')))")
    before = cached(pg)
    assert before["shelf-store-root"] == [f"{server['origin']}/store"]

    pg.goto(f"{server['url']}/")
    pg.get_by_test_id("account-menu-button").click()
    pg.get_by_test_id("account-menu-logout").click()
    pg.wait_for_url(f"{server['url']}/login", timeout=10_000)
    assert_device_cleared(pg, server["url"], before, kept)
    assert_page_clean(pg)
    assert_page_quiet(pg)
    ctx.close()


def test_the_installed_app_launch_stays_under_the_prefix_offline(server, browser):
    insert_item(server["data_dir"], title="Launch Under A Prefix", isbn="9789070000110")  # G156
    try:
        with _cuttable(server) as (hop, cut):
            # The hop answers at its own root: the prefix goes on after it.
            at = {**hop, "url": hop["url"] + PREFIX}
            ctx = browser.new_context()
            pg = _login(ctx, at)
            choose(pg, at["url"], "browse")
            open_store(pg, at["url"])

            pg.goto(f"{at['url']}/start")
            pg.wait_for_url(f"{at['url']}/browse")
            assert_page_clean(pg)
            assert_page_quiet(pg)  # before the cut, which logs expected errors

            cut()
            ctx.set_offline(True)
            pg.goto(f"{at['url']}/start")
            pg.wait_for_url(f"{at['url']}/store")
            expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)
            ctx.close()
    finally:
        forget_choice(server["data_dir"])


def test_wrapup_fonts_and_komga_action(server, browser):
    ctx = browser.new_context()
    pg = _login(ctx, server)
    item = insert_item(server["data_dir"], title="Finished Under A Prefix", isbn="9780000077777")
    requests = []
    pg.on("request", lambda r: requests.append(r.url))
    pg.goto(f"{server['url']}/item/{item}")
    assert pg.locator('script[src$="/static/js/komga-item.js"]').count() == 1
    with pg.expect_response(lambda r: f"{PREFIX}/api/komga/items/{item}/action" in r.url) as resp:
        pg.reload()
    assert resp.value.status == 200
    insert_read(server["data_dir"], item)
    pg.goto(f"{server['url']}/stats/wrapup?period=2026")
    # wrapup.js loads two fonts by shelfUrl before drawing; the canvas records
    # which stack it drew in, so a font URL that left the prefix reads "fallback".
    expect(pg.locator("canvas[data-font]")).to_have_attribute("data-font", "inter", timeout=10_000)
    assert_page_clean(pg)
    ctx.close()


def test_location_page_links_and_sign_in_return_stay_under_the_prefix(server, browser):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        parent = conn.execute(
            "INSERT INTO locations (name, label) VALUES ('Prefix Room', 'Prefix Room')").lastrowid
        child = conn.execute(
            "INSERT INTO locations (name, label, parent_id) VALUES ('Prefix Shelf', 'Prefix Shelf', ?)",
            (parent,)).lastrowid
        conn.commit()
    finally:
        conn.close()
    try:
        ctx = browser.new_context()
        pg = _login(ctx, server)
        page = f"{server['url']}/location/{parent}"
        pg.goto(page)
        expect(pg.get_by_test_id("location-title")).to_have_text("Prefix Room")
        pg.get_by_test_id(f"location-child-{child}").click()
        pg.wait_for_url(f"{server['url']}/location/{child}")
        expect(pg.get_by_test_id("location-title")).to_have_text("Prefix Shelf")

        pg.get_by_test_id("location-shelf-fill").click()
        pg.wait_for_url(f"{server['url']}/shelf-fill")
        expect(pg.locator("#shelf-fill-location")).to_have_value(str(child))
        pg.goto(f"{server['url']}/location/{child}")
        pg.get_by_test_id("location-audit").click()
        pg.wait_for_url(f"{server['url']}/scan")
        expect(pg.locator("#location")).to_have_value(str(child))
        assert_page_clean(pg)
        assert_page_quiet(pg)
        ctx.close()

        # Signed out: the sign-in ends on the location, inside the prefix.
        anon = browser.new_context()
        ap = attach_page_guard(anon.new_page())
        ap.goto(page)
        ap.wait_for_url(f"{server['url']}/login?next=location-{parent}")
        ap.fill("input[name=username]", ADMIN_USERNAME)
        ap.fill("input[name=password]", ADMIN_PASSWORD)
        ap.click("button[type=submit]")
        ap.wait_for_url(page, timeout=10_000)
        expect(ap.get_by_test_id("location-title")).to_have_text("Prefix Room")
        assert_page_clean(ap)
        assert_page_quiet(ap)
        anon.close()
    finally:
        conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
        try:
            conn.execute("DELETE FROM locations WHERE id IN (?, ?)", (child, parent))
            conn.commit()
        finally:
            conn.close()


def test_a_location_label_holds_the_prefixed_address_and_it_opens_the_page(server, browser):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        # A fixed id and address: the picture does not depend on the server's
        # port or on the tests that ran before on this shared server.
        room = 9001
        conn.execute(
            "INSERT INTO locations (id, name, label) VALUES (?, 'Label Room', 'Label Room')",
            (room,))
        conn.commit()
    finally:
        conn.close()
    set_address(server, ADDRESS)
    try:
        ctx = browser.new_context(device_scale_factor=2)
        pg = _login(ctx, server)
        pg.goto(f"{server['url']}/location/{room}/labels")
        code = pg.locator(f'[data-label="{room}"] [data-qr]')
        expect(code).to_be_visible()
        address = decode(pg, server["url"], code)
        assert address == f"{ADDRESS}{PREFIX}/location/{room}"
        pg.goto(server["origin"] + urlsplit(address).path)
        expect(pg.get_by_test_id("location-title")).to_have_text("Label Room")
        assert_page_clean(pg)
        assert_page_quiet(pg)
        ctx.close()
    finally:
        conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
        try:
            conn.execute("DELETE FROM locations WHERE id = ?", (room,))
            conn.execute("DELETE FROM settings WHERE key = 'public_address'")
            conn.commit()
        finally:
            conn.close()


def test_the_update_check_stays_under_the_prefix(server, browser):
    ctx = browser.new_context(locale="en-US")
    pg = _login(ctx, server)

    def press(testid):
        with pg.expect_navigation():
            pg.get_by_test_id(testid).click()

    page_url = f"{server['url']}/settings/version"
    pg.goto(page_url)
    try:
        pg.get_by_test_id("updates-box").check()
        press("updates-save")
        assert pg.url == f"{page_url}#updates"
        press("updates-check-now")
        assert pg.url == f"{page_url}#updates"
        expect(pg.get_by_test_id("updates-notice")).to_contain_text("Shelf 999.0.0 is available.")
        pg.goto(f"{server['url']}/")
        with pg.expect_navigation():
            pg.get_by_test_id("home-update-card").get_by_role("link", name="What is new").click()
        assert pg.url == f"{page_url}#updates"
        pg.goto(f"{server['url']}/")
        press("home-update-dismiss")
        assert pg.url == f"{server['url']}/"
        expect(pg.get_by_test_id("home-summary")).to_be_visible()
        expect(pg.get_by_test_id("home-update-card")).to_have_count(0)
    finally:
        # The file shares this server.
        pg.goto(page_url)
        pg.get_by_test_id("updates-box").uncheck()
        press("updates-save")
        expect(pg.get_by_test_id("updates-box")).not_to_be_checked()
        expect(pg.get_by_test_id("updates-once")).to_be_visible()
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()


def test_an_audiobookshelf_save_loads_settings_under_the_prefix(server, browser):
    """As the vision card below: refused in place, then loaded again under the prefix."""
    ctx = browser.new_context()
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/settings")
    pg.get_by_test_id("tab-integrations").click()
    pg.fill("#abs_public_url", "foo")
    pg.click("#abs-save")
    expect(pg.get_by_test_id("abs-public-url-error")).to_be_visible()
    assert pg.url == f"{server['url']}/settings"
    pg.fill("#abs_public_url", "https://audio.example.test")
    with pg.expect_navigation(url=f"{server['url']}/settings"):
        pg.click("#abs-save")
    expect(pg.locator("#abs_public_url")).to_have_value("https://audio.example.test")
    # The file shares this server.
    pg.get_by_test_id("tab-integrations").click()
    pg.fill("#abs_public_url", "")
    with pg.expect_navigation(url=f"{server['url']}/settings"):
        pg.click("#abs-save")
    assert_page_clean(pg)
    ctx.close()


def test_a_trash_window_save_loads_settings_under_the_prefix(server, browser):
    """One of the five cards that share their answer; as the card above."""
    ctx = browser.new_context()
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/settings?tab=library")
    days = pg.locator("#trash_retention_days")
    was = days.input_value()
    days.fill("5.0")
    pg.click("#trash-save")
    expect(pg.locator("#trash-message").get_by_role("alert")).to_be_visible()
    expect(days).to_have_value("5.0")
    # The file shares this server, so the last save puts the old value back.
    for value in ("90", was):
        days.fill(value)
        with pg.expect_navigation(url=f"{server['url']}/settings"):
            pg.click("#trash-save")
        pg.get_by_test_id("tab-library").click()
        expect(days).to_have_value(value)
    assert_page_clean(pg)
    ctx.close()


def test_a_vision_save_loads_settings_under_the_prefix(server, browser):
    """The save answers htmx with a redirect header, which carries the prefix."""
    ctx = browser.new_context()
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/settings")
    pg.get_by_test_id("tab-integrations").click()
    form = pg.locator('form[action$="/api/settings/vision"]')
    form.locator("#vision_provider").select_option("ollama")
    form.locator("#ollama_ingest_long_edge").fill("7")
    form.get_by_role("button", name="Save").click()
    expect(form.get_by_test_id("vision-size-error")).to_be_visible()
    form.locator("#ollama_ingest_long_edge").fill("896")
    with pg.expect_navigation(url=f"{server['url']}/settings"):
        form.get_by_role("button", name="Save").click()
    expect(form.locator("#ollama_ingest_long_edge")).to_have_value("896")
    assert_page_clean(pg)
    ctx.close()


def test_the_trip_list_under_the_prefix(server, browser):
    """Both redirects are followed, and no press leaves the prefix."""
    book = insert_item(server["data_dir"], title="Prefix Trip", media_type="book",
                       isbn="9780000700001", owned=1)
    ctx = browser.new_context(locale="en-US")
    try:
        pg = _login(ctx, server)
        pg.goto(f"{server['url']}/trip")
        pg.get_by_test_id("trip-plan").click()
        pg.get_by_test_id(f"trip-pick-{book}").check()
        pg.get_by_test_id("trip-add").click()
        pg.wait_for_url(f"{server['url']}/trip")
        box = pg.get_by_test_id(f"trip-pack-{book}")
        with pg.expect_response(f"{server['url']}/api/trip/{book}"):
            box.click()
        expect(box).to_be_checked()
        asked = []

        def accept(dialog):
            asked.append(dialog.message)
            dialog.accept()
        pg.once("dialog", accept)
        with pg.expect_navigation(url=f"{server['url']}/trip"):
            pg.get_by_test_id("trip-clear").click()
        assert asked == ["Clear the packing list for everyone in this library?"]
        expect(pg.get_by_test_id("trip-empty")).to_be_visible()
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_the_series_lookup_streams_under_the_prefix(server, browser):
    """No token is saved here, so the stream answers one sentence and asks nobody."""
    ctx = browser.new_context(locale="en-US")
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/settings?tab=data")
    panel = pg.get_by_test_id("series-backfill")
    stream = f"{PREFIX}/api/hardcover/series-backfill/stream"
    with pg.expect_request(lambda r: urlsplit(r.url).path == stream):
        panel.get_by_role("button", name="Fetch Missing Series").click()
    expect(panel.get_by_role("status")).to_contain_text("Shelf has no Hardcover token.")
    assert_page_clean(pg)
    ctx.close()


def test_a_refused_refresh_leaves_the_items_address_under_the_prefix(server, browser):
    item = insert_item(server["data_dir"], title="Refused under a prefix", media_type="cd")
    bind_release(server["data_dir"], item)
    ctx = browser.new_context()
    pg = _login(ctx, server)
    address = f"{server['url']}/music/item/{item}"
    pg.goto(address)
    with pg.expect_navigation():
        pg.get_by_role("button", name="Refresh metadata").click()
    assert_reload_is_a_get(pg, address, pg.get_by_test_id("music-refusal"))
    assert_page_clean(pg)
    ctx.close()


def test_a_refused_add_leaves_the_music_address_under_the_prefix(server, browser):
    ctx = browser.new_context()
    pg = _login(ctx, server)
    refuse_an_add(pg, server["url"], server["data_dir"])
    assert_reload_is_a_get(pg, f"{server['url']}/music", pg.get_by_test_id("music-error"))
    assert_page_clean(pg)
    ctx.close()


def test_the_sharing_switch_posts_under_the_prefix(server, browser):
    ctx = browser.new_context()
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/account")
    pg.wait_for_load_state("networkidle")
    box = pg.get_by_test_id("share-finished-1")
    for ticked in (True, False):  # off again: the file shares this server
        with pg.expect_response("**/api/account/share-finished/1") as answer:
            box.set_checked(ticked)
        assert answer.value.url == f"{server['origin']}{PREFIX}/api/account/share-finished/1"
        assert answer.value.json()["ok"] is True
        expect(box).to_be_enabled()
    assert_page_clean(pg)
    ctx.close()
