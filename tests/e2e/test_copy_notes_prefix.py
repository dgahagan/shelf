"""Copy-note prefix walk with its own module-scoped server and test data."""

import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, insert_item
from tests.e2e.test_base_path import _login, prefixed as prefixed, server as server

pytestmark = pytest.mark.e2e


def test_copy_notes_edit_under_the_prefix(server, browser):
    from app.services.item_copies import insert_copy

    item_id = insert_item(server["data_dir"], title="Copy note under a prefix", isbn=None)
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        copy_id = insert_copy(conn, {"item_id": item_id, "copy_number": 1,
                                     "is_primary": 1, "notes": "Before"})
        conn.commit()
    finally:
        conn.close()
    ctx = browser.new_context(locale="en-US")
    try:
        pg = _login(ctx, server)
        pg.goto(f"{server['url']}/item/{item_id}")
        pg.get_by_test_id(f"edit-copy-{copy_id}").click()
        expect(pg.get_by_label("Notes", exact=True)).to_have_value("Before")
        pg.get_by_label("Notes", exact=True).fill("After\nSecond line")
        with pg.expect_response(lambda r: r.url.endswith(f"/copies/{copy_id}") and r.request.method == "POST"):
            pg.get_by_test_id("save-copy").click()
        expect(pg.locator("#item-copies")).to_contain_text("Second line")
        conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
        try:
            assert conn.execute("SELECT notes FROM item_copies WHERE id = ?", (copy_id,)).fetchone()[0] == "After\nSecond line"
        finally:
            conn.close()
        assert_page_clean(pg)
    finally:
        ctx.close()
