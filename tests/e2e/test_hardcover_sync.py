"""E2E: Shelf and Hardcover in both directions, against the stub's `/hardcover/graphql`.

Out: marking a linked book Read sends the status, the rating and the finish
date, and the Shelf read keeps the id the stub gave it. In: Import library
brings in an entry with three reads, each with its dates.

No request leaves the machine: `SHELF_HARDCOVER_URL` points every E2E server at
the stub, and its import book has no ISBN, no `cached_image` and no edition
image, so the import's cover step has nothing to download.
"""
import re
import sqlite3
import time
from datetime import date
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, assert_page_quiet, insert_item, reset_hardcover

pytestmark = pytest.mark.e2e

_PATH = "/hardcover/graphql"
_TOKEN = "e2e-personal-token"


def _sql(live_server, sql, params=()):
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def _save_token(live_server, page):
    page.goto(f"{live_server['url']}/account")
    section = page.get_by_test_id("account-section-hardcover")
    section.get_by_test_id("account-hardcover-token").fill(_TOKEN)
    with page.expect_response("**/api/account/hardcover") as saved:
        section.get_by_test_id("account-hardcover-save").click()
    assert saved.value.status == 200
    page.goto(f"{live_server['url']}/account")  # hcPersonal is read at load


def _drop_state(live_server, item_ids):
    _sql(live_server, "DELETE FROM user_settings WHERE key IN ('hardcover_token', 'hardcover_account_id')")
    for item_id in item_ids:
        for table in ("user_reads", "user_item_state"):
            _sql(live_server, f"DELETE FROM {table} WHERE item_id = ?", (item_id,))
        _sql(live_server, "DELETE FROM items WHERE id = ?", (item_id,))


def _graphql(stub, needle):
    """The bodies the stub saw whose query text holds `needle` (G141: filter, never count)."""
    return [body for path, body in list(stub["requests"])
            if path == _PATH and needle in str(body.get("query"))]


def _poll(fn, tries=100):
    """G21: poll from Python."""
    for _ in range(tries):
        value = fn()
        if value:
            return value
        time.sleep(0.1)
    return fn()


def _nothing_left_the_machine(live_server, stub):
    """The stub saw only Hardcover calls, and the server log names no host but loopback."""
    assert {path for path, _ in list(stub["requests"]) if path.startswith("/hardcover")} <= {_PATH}
    hosts = {urlsplit(url).hostname for url in re.findall(r"https?://[^\s\"'<>)]+", live_server["output"].tail())}
    assert hosts <= {"127.0.0.1", "localhost", None}, hosts


def test_marking_read_pushes_status_rating_and_finish_to_hardcover(live_server, authed_page, upc_stub, setup_admin):
    page = authed_page
    stub = upc_stub
    reset_hardcover(stub)
    ubid, hc_book = 777001, 880001
    stub["hardcover"]["user_books"][ubid] = {
        "book_id": hc_book, "title": "000 Hardcover Push Book", "status_id": 2, "rating": None, "reads": []}
    item = insert_item(
        live_server["data_dir"], title="000 Hardcover Push Book", reading_status="reading",
        hardcover_book_id=hc_book, hardcover_user_book_id=ubid, rating=7)
    try:
        _sql(live_server,
             "INSERT OR REPLACE INTO user_settings (user_id, key, value) "
             "VALUES ((SELECT MIN(id) FROM users), 'hardcover_account_id', ?)",
             (str(stub["hardcover"]["me_id"]),))
        _save_token(live_server, page)

        page.goto(f"{live_server['url']}/item/{item}")
        done = page.locator('#reading-status-section button[hx-vals=\'{"status":"read"}\']')
        with page.expect_response(lambda r: "/reading-status" in r.url and r.request.method == "POST") as resp:
            done.click()
        assert resp.value.status == 200

        today = date.today().isoformat()
        inserted = _poll(lambda: [b for b in _graphql(stub, "insert_user_book_read")
                                  if (b.get("variables") or {}).get("read", {}).get("finished_at") == today])
        assert inserted, "no insert_user_book_read with today's finish date"
        updates = _poll(lambda: [b for b in _graphql(stub, "update_user_book(")
                                 if (b.get("variables") or {}).get("rating") == 3.5])
        assert updates, "no update_user_book with rating 3.5"
        assert "status_id: 3" in updates[0]["query"]
        assert stub["hardcover"]["user_books"][ubid]["status_id"] == 3

        stub_read = stub["hardcover"]["user_books"][ubid]["reads"][-1]["id"]
        linked = _poll(lambda: _sql(
            live_server, "SELECT hardcover_read_id FROM user_reads WHERE item_id = ? "
            "AND hardcover_read_id IS NOT NULL", (item,)))
        assert linked == [(stub_read,)]

        assert_page_quiet(page)
        assert_page_clean(page)
        _nothing_left_the_machine(live_server, stub)
    finally:
        _drop_state(live_server, [item])
        reset_hardcover(stub)


def test_import_library_brings_in_the_reads_with_their_dates(live_server, authed_page, upc_stub, setup_admin):
    page = authed_page
    stub = upc_stub
    reset_hardcover(stub)
    ubid, hc_book = 777002, 880002
    title = "000 Hardcover Reads Book"
    dates = [("2024-01-02", "2024-01-20"), ("2025-03-01", "2025-03-15"), ("2026-02-05", "2026-02-25")]
    stub["hardcover"]["user_books"][ubid] = {
        "book_id": hc_book, "title": title, "status_id": 3, "rating": 4.0,
        "reads": [{"id": 9100 + i, "started_at": s, "finished_at": f, "finished_at_precision": 1}
                  for i, (s, f) in enumerate(dates)]}
    item_ids = []
    try:
        _save_token(live_server, page)
        button = page.get_by_test_id("hc-import").get_by_role("button").first
        with page.expect_response("**/api/hardcover/import/stream*") as stream:
            button.click()
        assert stream.value.status == 200
        row = _poll(lambda: _sql(live_server, "SELECT id FROM items WHERE hardcover_book_id = ?", (hc_book,)))
        assert row, "the import added nothing"
        item = row[0][0]
        item_ids.append(item)
        _poll(lambda: len(_sql(live_server, "SELECT id FROM user_reads WHERE item_id = ?", (item,))) == 3)

        page.goto(f"{live_server['url']}/item/{item}")
        history = page.locator('[data-testid="reading-history"]')
        expect(history).to_be_visible()
        if not history.evaluate("e => e.open"):
            page.locator('[data-testid="reading-history-summary"]').click()
        expect(page.locator('[data-testid="read-row"]')).to_have_count(3)
        for started, finished in dates:
            row_loc = page.locator('[data-testid="read-row"]').filter(has_text=finished)
            expect(row_loc).to_have_count(1)
            expect(row_loc).to_contain_text(started)

        assert _graphql(stub, "user_books(")
        assert_page_quiet(page)
        assert_page_clean(page)
        _nothing_left_the_machine(live_server, stub)
    finally:
        _drop_state(live_server, item_ids)
        reset_hardcover(stub)
