"""Exercise real HTTP provider dispatch against local synthetic journal data."""

import http.server
import json
import re
import sqlite3
import threading

import httpx
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    ADMIN_PASSWORD, ADMIN_USERNAME, _boot_server, _run_setup_wizard,
    assert_page_clean, attach_page_guard,
)

pytestmark = pytest.mark.e2e
CODE = "977228014790460066"


@pytest.fixture
def journal_stub():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.server.requests.append(self.path)
            if self.path == "/crossref/2280-1472":
                status, body = 200, {"status": "ok", "message-type": "journal", "message": {
                    "ISSN": ["2280-1472"], "title": "Synthetic Journal", "publisher": "Test Press",
                    "URL": "https://never-followed.invalid/", "issue": "99",
                }}
            else:
                status, body = 404, {}
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.requests = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"url": f"http://127.0.0.1:{server.server_address[1]}", "requests": server.requests}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def login(page, server):
    page.goto(server["url"] + "/login")
    page.fill("input[name=username]", ADMIN_USERNAME)
    page.fill("input[name=password]", ADMIN_PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(server["url"] + "/")


@pytest.mark.parametrize("prefix", ["", "/ingress/test"])
def test_local_fallback_preserves_identity_and_requires_native_confirmation(browser, upc_stub, journal_stub, prefix):
    env = {"SHELF_BASE_PATH": prefix, "SHELF_ISSN_PORTAL_URL": journal_stub["url"] + "/issn/{issn}",
           "SHELF_CROSSREF_JOURNAL_URL": journal_stub["url"] + "/crossref/{issn}"}
    with _boot_server(env, clear_env=("SHELF_I18N",), upc_stub_url=upc_stub["url"], mount=prefix,
                      target="tests.e2e.prefix_app:app" if prefix else "app.main:app") as server:
        _run_setup_wizard(browser, server["url"])
        ctx = browser.new_context(locale="en-US")
        try:
            page = attach_page_guard(ctx.new_page())
            login(page, server)
            page.goto(server["url"] + "/scan")
            with page.expect_response(lambda r: prefix + "/api/scan" in r.url):
                page.fill("#isbn-input", CODE)
                page.press("#isbn-input", "Enter")
            card = page.locator('[data-scan-status="periodical_confirm"]')
            expect(card.locator('[name="publication_title"]')).to_have_value("Synthetic Journal")
            expect(card.locator('[name="publication_issn"]')).to_have_value("2280-1472")
            expect(card.locator('[name="issue_number"]')).to_have_value("")
            expect(card.locator('[name="issue_date"]')).to_have_value("")
            expect(card).to_contain_text("60066")
            with sqlite3.connect(str(server["data_dir"] / "shelf.db")) as db:
                for table in ("items", "item_copies", "periodical_publications", "periodical_issues", "item_links"):
                    assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
            card.locator('[name="issue_number"]').fill("7")
            with page.expect_response(lambda r: prefix + "/api/periodicals/confirm" in r.url):
                card.get_by_role("button", name="Add confirmed issue", exact=True).click()
            added = page.locator('#scan-results [data-scan-status="added"]')
            expect(added.locator('[data-testid="scan-publication"]')).to_have_attribute(
                "href", re.compile(f"^{prefix}/periodicals/[0-9]+$"))
            assert page.url == server["url"] + "/scan"
            with sqlite3.connect(str(server["data_dir"] / "shelf.db")) as db:
                assert db.execute("SELECT barcode_ean, barcode_supplement, issue_number FROM periodical_issues").fetchall() == [
                    (CODE[:13], "60066", "7")]
            assert journal_stub["requests"] == ["/issn/2280-1472?format=json", "/crossref/2280-1472"]
            if prefix:
                assert httpx.get(server["origin"] + "/__report").json() == {"escaped": [], "not_found": []}
            assert_page_clean(page)
        finally:
            ctx.close()


@pytest.mark.parametrize("prefix", ["", "/ingress/test"])
def test_fixed_default_stub_applies_to_every_server_even_when_env_is_cleared(browser, upc_stub, prefix):
    start = len(upc_stub["requests"])
    with _boot_server({"SHELF_BASE_PATH": prefix}, clear_env=("SHELF_I18N", "SHELF_CROSSREF_JOURNAL_URL"),
                      upc_stub_url=upc_stub["url"], mount=prefix,
                      target="tests.e2e.prefix_app:app" if prefix else "app.main:app") as server:
        _run_setup_wizard(browser, server["url"])
        ctx = browser.new_context(locale="en-US")
        try:
            page = attach_page_guard(ctx.new_page())
            login(page, server)
            page.goto(server["url"] + "/scan")
            with page.expect_response(lambda r: prefix + "/api/scan" in r.url):
                page.fill("#isbn-input", CODE)
                page.press("#isbn-input", "Enter")
            expect(page.locator('[data-scan-status="periodical_confirm"]')).to_be_visible()
            assert upc_stub["requests"][start:] == [("/issn/2280-1472", ""), ("/crossref/2280-1472", "")]
            assert_page_clean(page)
        finally:
            ctx.close()
