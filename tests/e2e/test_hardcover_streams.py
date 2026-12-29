"""E2E: a Hardcover import or export that ends `session_ended` sends the page to sign-in (#283).

The stream is stubbed in the browser (E2E makes no live third-party call): the
route answers one `session_ended` frame, as the server does when the reader is
deleted mid-run. The route also clears the auth cookie, as a deleted reader's
browser would hold none that works; otherwise `/login` 303s a signed-in user
to `/`.
"""
import json
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, assert_page_quiet

pytestmark = pytest.mark.e2e

FRAME = 'data: {"type":"session_ended"}\n\n'


def _drop_personal_token(live_server, username):
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        conn.execute(
            "DELETE FROM user_settings WHERE key = 'hardcover_token' AND user_id = "
            "(SELECT id FROM users WHERE username = ?)", (username,))
        conn.commit()
    finally:
        conn.close()


def _poll_path(page, path, tries=100):
    """G21: poll from Python; `wait_for_function` needs eval, which the CSP refuses."""
    for _ in range(tries):
        if page.evaluate("() => window.location.pathname") == path:
            return True
        page.wait_for_timeout(100)
    return False


def _run(live_server, authed_page, setup_admin, stream, testid):
    page = authed_page
    _drop_personal_token(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-hardcover")
        section.get_by_test_id("account-hardcover-token").fill("e2e-personal-token")
        with page.expect_response("**/api/account/hardcover") as saved:
            section.get_by_test_id("account-hardcover-save").click()
        assert saved.value.status == 200
        page.goto(f"{live_server['url']}/account")  # hcPersonal is read at load

        def answer(route):
            page.context.clear_cookies(name="access_token")
            route.fulfill(status=200, content_type="text/event-stream", body=FRAME)

        page.route(f"**/api/hardcover/{stream}/stream*", answer)
        button = page.get_by_test_id(testid).get_by_role("button").first
        # G83: arm the wait on the landing page before the click.
        with page.expect_navigation(url="**/login*", timeout=10_000):
            button.click()
        assert _poll_path(page, "/login")
        assert_page_quiet(page)
        assert_page_clean(page)
    finally:
        _drop_personal_token(live_server, setup_admin["username"])


def test_an_import_that_ends_session_ended_lands_on_sign_in(live_server, authed_page, setup_admin):
    _run(live_server, authed_page, setup_admin, "import", "hc-import")


def test_an_export_that_ends_session_ended_lands_on_sign_in(live_server, authed_page, setup_admin):
    _run(live_server, authed_page, setup_admin, "export", "hc-export")


def test_clearing_every_status_disables_import(live_server, authed_page, setup_admin):
    page = authed_page
    _drop_personal_token(live_server, setup_admin["username"])
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-hardcover")
        section.get_by_test_id("account-hardcover-token").fill("e2e-personal-token")
        with page.expect_response("**/api/account/hardcover") as saved:
            section.get_by_test_id("account-hardcover-save").click()
        assert saved.value.status == 200
        page.goto(f"{live_server['url']}/account")  # hcPersonal is read at load

        panel = page.get_by_test_id("hc-import")
        button = panel.get_by_role("button").first
        line = panel.get_by_test_id("hc-import-choose")
        boxes = panel.locator("input[type=checkbox]")
        expect(button).to_be_enabled()
        expect(line).to_be_hidden()
        for i in range(5):
            boxes.nth(i).uncheck()
        expect(button).to_be_disabled()
        expect(line).to_be_visible()
        boxes.nth(2).check()
        expect(button).to_be_enabled()
        expect(line).to_be_hidden()
        assert_page_clean(page)
    finally:
        _drop_personal_token(live_server, setup_admin["username"])


def test_a_covers_line_is_muted_and_an_error_line_is_red(live_server, authed_page, setup_admin):
    page = authed_page
    _drop_personal_token(live_server, setup_admin["username"])
    frames = [
        {"type": "progress", "current": n, "total": 1, "title": title, "status": status}
        for n, title, status in ((1, "New Book", "added"), (1, "Cover Book", "covers"),
                                 (1, "Bad Book", "error: broken"))
    ] + [{"type": "done", "added": 1, "updated": 0, "skipped": 0, "errors": 1}]
    stream = "".join(f"data: {json.dumps(frame)}\n\n" for frame in frames)
    try:
        page.goto(f"{live_server['url']}/account")
        section = page.get_by_test_id("account-section-hardcover")
        section.get_by_test_id("account-hardcover-token").fill("e2e-personal-token")
        with page.expect_response("**/api/account/hardcover") as saved:
            section.get_by_test_id("account-hardcover-save").click()
        assert saved.value.status == 200
        page.goto(f"{live_server['url']}/account")  # hcPersonal is read at load
        page.route("**/api/hardcover/import/stream*", lambda route: route.fulfill(
            status=200, content_type="text/event-stream", body=stream))

        panel = page.get_by_test_id("hc-import")
        panel.get_by_role("button").first.click()
        panel.locator("button", has_text=re.compile("details", re.I)).click()

        def word(title):
            line = panel.locator("div.flex.gap-2").filter(has_text=title)
            expect(line).to_be_visible()
            return line.locator("span").first

        expect(word("Cover Book")).to_have_class(re.compile(r"\btext-shelf-muted\b"))
        expect(word("Cover Book")).not_to_have_class(re.compile(r"\btext-shelf-error\b"))
        expect(word("Bad Book")).to_have_class(re.compile(r"\btext-shelf-error\b"))
        assert_page_quiet(page)
        assert_page_clean(page)
    finally:
        _drop_personal_token(live_server, setup_admin["username"])
