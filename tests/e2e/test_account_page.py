"""E2E: the Account page (Households personal state, T10, decision D15).

The menu link opens the page; display name, language, password and API tokens
each work from it, and so do the personal Hardcover token (T11) and the
personal notify URL (T12, tested against a local catcher), at desktop and phone width, with no page error, console error (CSP included) or
5xx (G168).
"""
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean

pytestmark = pytest.mark.e2e

VIEWPORTS = {
    "desktop": {"width": 1280, "height": 800},
    "mobile": {"width": 390, "height": 844},
}


def _collect(page):
    """The two channels `assert_page_clean` does not read (G168)."""
    console_errors, server_errors = [], []
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    page.on("response", lambda r: server_errors.append((r.url, r.status)) if r.status >= 500 else None)
    return console_errors, server_errors


@pytest.mark.parametrize("viewport", VIEWPORTS.values(), ids=VIEWPORTS.keys())
def test_the_menu_link_opens_a_clean_page(live_server, authed_page, viewport):
    page = authed_page
    page.set_viewport_size(viewport)
    console_errors, server_errors = _collect(page)
    page.goto(f"{live_server['url']}/browse")
    page.wait_for_load_state("networkidle")

    page.get_by_test_id("account-menu-button").click()
    with page.expect_navigation():
        page.get_by_test_id("account-menu-profile").click()

    assert page.url.endswith("/account")
    for testid in ("account-section-profile", "account-section-password", "account-section-tokens"):
        expect(page.get_by_test_id(testid)).to_be_visible()
    expect(page.locator("input[x-model='displayName']")).not_to_have_value("")
    assert console_errors == []
    assert server_errors == []
    assert_page_clean(page)


@pytest.mark.parametrize("viewport", VIEWPORTS.values(), ids=VIEWPORTS.keys())
def test_display_name_saves_from_the_page(live_server, authed_page, viewport):
    page = authed_page
    page.set_viewport_size(viewport)
    page.goto(f"{live_server['url']}/account")
    page.wait_for_load_state("networkidle")
    name = page.locator("input[x-model='displayName']")
    name.fill(name.input_value())  # the same value back exercises the endpoint
    with page.expect_response("**/api/account/display-name") as resp_info:
        page.get_by_test_id("account-section-profile").get_by_role("button", name="Save").click()
    assert resp_info.value.status == 200
    expect(page.get_by_test_id("account-name-result")).to_be_visible()


def test_a_wrong_current_password_is_refused_on_the_page(live_server, authed_page):
    page = authed_page
    page.goto(f"{live_server['url']}/account")
    page.wait_for_load_state("networkidle")
    section = page.get_by_test_id("account-section-password")
    inputs = section.locator("input[type=password]")
    inputs.nth(0).fill("definitely-not-the-password")
    inputs.nth(1).fill("a-new-password-1")
    inputs.nth(2).fill("a-new-password-1")
    with page.expect_response("**/api/account/password") as resp_info:
        section.get_by_role("button", name="Change Password").click()
    # The refusal itself, not just "some answer" (diff review codex M3): a
    # false success would also be under 500 and also show a result.
    assert resp_info.value.status == 200
    assert resp_info.value.json() == {"ok": False, "message": "Current password is incorrect"}
    expect(page.get_by_test_id("account-password-result")).to_have_text("Current password is incorrect")
    assert_page_clean(page)


def test_the_tokens_list_loads_with_the_page(live_server, authed_page, setup_admin):
    """No tab to open: a seeded token is listed as soon as the page is."""
    page = authed_page
    name = "listed-on-load"
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        uid = conn.execute("SELECT id FROM users WHERE username = ?",
                           (setup_admin["username"],)).fetchone()[0]
        conn.execute(
            "INSERT INTO api_tokens (user_id, name, token_hash, prefix) VALUES (?, ?, ?, ?)",
            (uid, name, "listed-on-load".ljust(64, "0"), "shelf_seeded"),
        )
        conn.commit()
    finally:
        conn.close()
    try:
        page.goto(f"{live_server['url']}/account")
        pane = page.get_by_test_id("api-tokens-pane")
        expect(pane.get_by_test_id("api-token-row").filter(has_text=name)).to_have_count(1)
        assert_page_clean(page)
    finally:
        conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
        try:
            conn.execute("DELETE FROM api_tokens WHERE name = ?", (name,))
            conn.commit()
        finally:
            conn.close()


def _drop_personal_token(live_server, username):
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        conn.execute(
            "DELETE FROM user_settings WHERE key = 'hardcover_token' AND user_id = "
            "(SELECT id FROM users WHERE username = ?)", (username,))
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("viewport", VIEWPORTS.values(), ids=VIEWPORTS.keys())
def test_a_hardcover_token_saves_tests_and_removes_from_the_page(
        live_server, authed_page, setup_admin, viewport):
    """T11: save, Test (stubbed in the browser: E2E makes no live third-party
    call) and Remove, with no page error, console error or 5xx (G168)."""
    page = authed_page
    page.set_viewport_size(viewport)
    console_errors, server_errors = _collect(page)
    page.route("**/api/account/hardcover-test", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body='{"ok": true, "username": "stubbed-reader"}'))
    _drop_personal_token(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-hardcover")
        expect(section).to_be_visible()
        expect(section.get_by_test_id("account-hardcover-remove")).to_be_hidden()

        section.get_by_test_id("account-hardcover-token").fill("e2e-personal-token")
        with page.expect_response("**/api/account/hardcover") as saved:
            section.get_by_test_id("account-hardcover-save").click()
        assert saved.value.status == 200
        expect(section.get_by_test_id("account-hardcover-result")).to_be_visible()
        expect(section.get_by_test_id("account-hardcover-remove")).to_be_visible()
        expect(section.get_by_test_id("account-hardcover-token")).to_have_value("")
        assert "e2e-personal-token" not in page.content()

        with page.expect_response("**/api/account/hardcover-test"):
            section.get_by_test_id("account-hardcover-test").click()
        expect(section.get_by_test_id("account-hardcover-test-result")).to_contain_text("stubbed-reader")

        with page.expect_response("**/api/account/hardcover") as removed:
            section.get_by_test_id("account-hardcover-remove").click()
        assert removed.value.status == 200
        expect(section.get_by_test_id("account-hardcover-remove")).to_be_hidden()
        assert console_errors == []
        assert server_errors == []
        assert_page_clean(page)
    finally:
        _drop_personal_token(live_server, setup_admin["username"])


def test_a_dropped_hardcover_save_leaves_the_form_usable(live_server, authed_page, setup_admin):
    """Diff review B4: a rejected fetch (connection dropped) still resets the
    form — Save is enabled again, a message shows, and a retry works."""
    page = authed_page
    page_errors = []
    page.on("pageerror", lambda e: page_errors.append(str(e)))
    _drop_personal_token(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-hardcover")
        page.route("**/api/account/hardcover", lambda route: route.abort("failed"))
        section.get_by_test_id("account-hardcover-token").fill("e2e-dropped-token")
        section.get_by_test_id("account-hardcover-save").click()
        expect(section.get_by_test_id("account-hardcover-result")).to_have_text("Request failed")
        expect(section.get_by_test_id("account-hardcover-save")).to_be_enabled()
        assert page_errors == []

        page.unroute("**/api/account/hardcover")
        with page.expect_response("**/api/account/hardcover") as saved:
            section.get_by_test_id("account-hardcover-save").click()
        assert saved.value.status == 200
        expect(section.get_by_test_id("account-hardcover-remove")).to_be_visible()
    finally:
        _drop_personal_token(live_server, setup_admin["username"])


@pytest.fixture
def catcher():
    """A local notification target on 127.0.0.1 that records each POST body."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            received.append(self.rfile.read(length).decode("utf-8", "replace"))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"url": f"http://127.0.0.1:{server.server_address[1]}/e2e-topic", "received": received}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _drop_notify_url(live_server, username):
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        conn.execute(
            "DELETE FROM user_settings WHERE key IN ('notify_url', 'notify_format') AND user_id = "
            "(SELECT id FROM users WHERE username = ?)", (username,))
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("viewport", VIEWPORTS.values(), ids=VIEWPORTS.keys())
def test_a_notify_url_saves_tests_and_removes_from_the_page(
        live_server, authed_page, setup_admin, catcher, viewport):
    """T12: save a URL, Test it against a local catcher (a private address,
    which D18 allows), then Remove it — no page error, console error or 5xx."""
    page = authed_page
    page.set_viewport_size(viewport)
    console_errors, server_errors = _collect(page)
    _drop_notify_url(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-notify")
        expect(section).to_be_visible()
        expect(section.get_by_test_id("account-notify-remove")).to_be_hidden()
        expect(section.get_by_test_id("account-notify-test")).to_be_disabled()

        section.get_by_test_id("account-notify-format").select_option("webhook")
        section.get_by_test_id("account-notify-url").fill(catcher["url"])
        with page.expect_response("**/api/account/notify") as saved:
            section.get_by_test_id("account-notify-save").click()
        assert saved.value.status == 200
        expect(section.get_by_test_id("account-notify-result")).to_be_visible()
        expect(section.get_by_test_id("account-notify-remove")).to_be_visible()
        expect(section.get_by_test_id("account-notify-url")).to_have_value("")
        assert "e2e-topic" not in page.content()

        # The field is blank, so Test sends to the saved URL in the saved format.
        expect(section.get_by_test_id("account-notify-test")).to_be_enabled()
        with page.expect_response("**/api/account/notify-test") as tested:
            section.get_by_test_id("account-notify-test").click()
        assert tested.value.json()["ok"] is True
        expect(section.get_by_test_id("account-notify-test-result")).to_be_visible()
        assert len(catcher["received"]) == 1
        assert '"title"' in catcher["received"][0]  # webhook JSON, not an ntfy body

        with page.expect_response("**/api/account/notify") as removed:
            section.get_by_test_id("account-notify-remove").click()
        assert removed.value.status == 200
        expect(section.get_by_test_id("account-notify-remove")).to_be_hidden()
        expect(section.get_by_test_id("account-notify-test")).to_be_disabled()
        assert console_errors == []
        assert server_errors == []
        assert_page_clean(page)
    finally:
        _drop_notify_url(live_server, setup_admin["username"])


# --- #287: a late reply applies only to the input it was sent with -----------

_DELAY_REPLIES = """
    (() => {
      const orig = window.fetch;
      window.fetch = function (url) {
        const p = orig.apply(this, arguments);
        const u = typeof url === 'string' ? url : (url && url.url) || '';
        if (u.indexOf(%r) !== -1) {
          return p.then(r => new Promise(res => setTimeout(() => res(r), 1500)));
        }
        return p;
      };
    })();
"""


def _delay(page, path):
    """Hold back the reply to `path` in the page, so the reader can edit first."""
    page.add_init_script(_DELAY_REPLIES % path)


def test_a_late_hardcover_test_reply_is_dropped_after_an_edit(live_server, authed_page, setup_admin):
    page = authed_page
    _delay(page, "/api/account/hardcover-test")
    page.route("**/api/account/hardcover-test", lambda route: route.fulfill(
        json={"ok": True, "username": "stale-reader"}))
    _drop_personal_token(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-hardcover")
        field = section.get_by_test_id("account-hardcover-token")
        field.fill("first-token")
        with page.expect_response("**/api/account/hardcover-test"):
            section.get_by_test_id("account-hardcover-test").click()
            expect(section.get_by_test_id("account-hardcover-test")).to_be_disabled()
            field.fill("second-token")
            expect(section.get_by_test_id("account-hardcover-test")).to_be_enabled()
        page.wait_for_timeout(2000)
        expect(section.get_by_test_id("account-hardcover-test-result")).to_be_hidden()
        expect(section.get_by_test_id("account-hardcover-test")).to_be_enabled()
        expect(field).to_have_value("second-token")
    finally:
        _drop_personal_token(live_server, setup_admin["username"])


def test_a_late_hardcover_save_reply_keeps_the_edited_token(live_server, authed_page, setup_admin):
    page = authed_page
    _delay(page, "/api/account/hardcover")
    page.route("**/api/account/hardcover", lambda route: route.fulfill(
        json={"ok": True, "saved": True, "effective": True, "message": "Saved"}))
    _drop_personal_token(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-hardcover")
        field = section.get_by_test_id("account-hardcover-token")
        field.fill("first-token")
        with page.expect_response("**/api/account/hardcover"):
            section.get_by_test_id("account-hardcover-save").click()
            field.fill("second-token")
        page.wait_for_timeout(2000)
        expect(section.get_by_test_id("account-hardcover-result")).to_be_visible()
        expect(field).to_have_value("second-token")
    finally:
        _drop_personal_token(live_server, setup_admin["username"])


def test_a_late_notify_test_reply_is_dropped_after_an_edit(live_server, authed_page, setup_admin):
    page = authed_page
    _delay(page, "/api/account/notify-test")
    page.route("**/api/account/notify-test", lambda route: route.fulfill(
        json={"ok": True, "message": "stale"}))
    _drop_notify_url(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-notify")
        field = section.get_by_test_id("account-notify-url")
        field.fill("http://127.0.0.1:1/first")
        with page.expect_response("**/api/account/notify-test"):
            section.get_by_test_id("account-notify-test").click()
            expect(section.get_by_test_id("account-notify-test")).to_be_disabled()
            field.fill("http://127.0.0.1:1/second")
            expect(section.get_by_test_id("account-notify-test")).to_be_enabled()
        page.wait_for_timeout(2000)
        expect(section.get_by_test_id("account-notify-test-result")).to_be_hidden()
        expect(section.get_by_test_id("account-notify-test")).to_be_enabled()
        expect(field).to_have_value("http://127.0.0.1:1/second")
    finally:
        _drop_notify_url(live_server, setup_admin["username"])


def test_a_late_notify_save_reply_keeps_the_edited_url(live_server, authed_page, setup_admin):
    page = authed_page
    _delay(page, "/api/account/notify")
    page.route("**/api/account/notify", lambda route: route.fulfill(
        json={"ok": True, "saved": True, "format": "ntfy", "message": "Saved"}))
    _drop_notify_url(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-notify")
        field = section.get_by_test_id("account-notify-url")
        field.fill("http://127.0.0.1:1/first")
        with page.expect_response("**/api/account/notify"):
            section.get_by_test_id("account-notify-save").click()
            field.fill("http://127.0.0.1:1/second")
        page.wait_for_timeout(2000)
        expect(section.get_by_test_id("account-notify-result")).to_be_visible()
        expect(field).to_have_value("http://127.0.0.1:1/second")
    finally:
        _drop_notify_url(live_server, setup_admin["username"])


def test_a_late_notify_save_reply_keeps_the_format_the_reader_chose(
        live_server, authed_page, setup_admin):
    """Codex-R5: a format-only edit during the save keeps the reader's choice
    over the server's echo of the format that was sent."""
    page = authed_page
    _delay(page, "/api/account/notify")
    page.route("**/api/account/notify", lambda route: route.fulfill(
        json={"ok": True, "saved": True, "format": "ntfy", "message": "Saved"}))
    _drop_notify_url(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-notify")
        fmt = section.get_by_test_id("account-notify-format")
        section.get_by_test_id("account-notify-url").fill("http://127.0.0.1:1/topic")
        with page.expect_response("**/api/account/notify"):
            section.get_by_test_id("account-notify-save").click()
            fmt.select_option("webhook")
        page.wait_for_timeout(2000)
        expect(section.get_by_test_id("account-notify-result")).to_be_visible()
        expect(fmt).to_have_value("webhook")
    finally:
        _drop_notify_url(live_server, setup_admin["username"])


def test_a_late_rejected_hardcover_save_shows_no_error_beside_the_new_token(
        live_server, authed_page, setup_admin):
    """Codex-B3: a rejection belongs to the value that was sent."""
    page = authed_page
    _delay(page, "/api/account/hardcover")
    page.route("**/api/account/hardcover", lambda route: route.fulfill(
        json={"ok": False, "message": "Rejected old token"}))
    _drop_personal_token(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-hardcover")
        field = section.get_by_test_id("account-hardcover-token")
        field.fill("first-token")
        with page.expect_response("**/api/account/hardcover"):
            section.get_by_test_id("account-hardcover-save").click()
            field.fill("second-token")
        page.wait_for_timeout(2000)
        expect(section.get_by_test_id("account-hardcover-result")).to_be_hidden()
        expect(section.get_by_text("Rejected old token")).to_have_count(0)
        expect(field).to_have_value("second-token")
    finally:
        _drop_personal_token(live_server, setup_admin["username"])


def test_a_late_rejected_notify_save_shows_no_error_beside_the_new_url(
        live_server, authed_page, setup_admin):
    page = authed_page
    _delay(page, "/api/account/notify")
    page.route("**/api/account/notify", lambda route: route.fulfill(
        json={"ok": False, "message": "Rejected old url"}))
    _drop_notify_url(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-notify")
        field = section.get_by_test_id("account-notify-url")
        field.fill("http://127.0.0.1:1/first")
        with page.expect_response("**/api/account/notify"):
            section.get_by_test_id("account-notify-save").click()
            field.fill("http://127.0.0.1:1/second")
        page.wait_for_timeout(2000)
        expect(section.get_by_test_id("account-notify-result")).to_be_hidden()
        expect(section.get_by_text("Rejected old url")).to_have_count(0)
        expect(field).to_have_value("http://127.0.0.1:1/second")
    finally:
        _drop_notify_url(live_server, setup_admin["username"])


def test_a_rejected_notify_save_with_no_edit_still_shows_its_error(
        live_server, authed_page, setup_admin):
    """The guard drops only a reply for a stale value, not the save's own."""
    page = authed_page
    page.route("**/api/account/notify", lambda route: route.fulfill(
        json={"ok": False, "message": "Rejected plainly"}))
    _drop_notify_url(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-notify")
        section.get_by_test_id("account-notify-url").fill("http://127.0.0.1:1/x")
        section.get_by_test_id("account-notify-save").click()
        expect(section.get_by_test_id("account-notify-result")).to_be_visible()
        expect(section.get_by_text("Rejected plainly")).to_be_visible()
    finally:
        _drop_notify_url(live_server, setup_admin["username"])


def test_remove_while_a_blank_hardcover_test_is_pending_shows_no_success(
        live_server, authed_page, setup_admin):
    page = authed_page
    _delay(page, "/api/account/hardcover-test")
    page.route("**/api/account/hardcover-test", lambda route: route.fulfill(
        json={"ok": True, "username": "removed-reader"}))
    _drop_personal_token(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-hardcover")
        field = section.get_by_test_id("account-hardcover-token")
        field.fill("saved-token")
        section.get_by_test_id("account-hardcover-save").click()
        expect(section.get_by_test_id("account-hardcover-result")).to_be_visible()
        expect(field).to_have_value("")
        with page.expect_response("**/api/account/hardcover-test"):
            section.get_by_test_id("account-hardcover-test").click()
            expect(section.get_by_test_id("account-hardcover-test")).to_be_disabled()
            section.get_by_test_id("account-hardcover-remove").click()
        page.wait_for_timeout(2000)
        expect(section.get_by_test_id("account-hardcover-test-result")).to_be_hidden()
        expect(section.get_by_text("removed-reader")).to_have_count(0)
    finally:
        _drop_personal_token(live_server, setup_admin["username"])


def test_sharing_finished_items_saves_and_a_failed_save_puts_the_box_back(live_server, authed_page):
    page = authed_page
    page.goto(f"{live_server['url']}/account")
    page.wait_for_load_state("networkidle")
    box = page.get_by_test_id("share-finished-1")
    expect(box).not_to_be_checked()

    with page.expect_response("**/api/account/share-finished/1"):
        box.check()
    page.reload()
    page.wait_for_load_state("networkidle")
    expect(box).to_be_checked()

    # The server still shares, so the box must not say "off".
    page.route("**/api/account/share-finished/1", lambda route: route.fulfill(
        status=200, content_type="application/json", body='{"ok": false, "message": "no"}'))
    box.click()
    expect(box).to_be_enabled()
    expect(box).to_be_checked()
    page.unroute("**/api/account/share-finished/1")
    with page.expect_response("**/api/account/share-finished/1"):
        box.uncheck()
    assert_page_clean(page)
