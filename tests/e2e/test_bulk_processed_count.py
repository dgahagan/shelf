"""Real authenticated bulk receipts follow the unchanged scoped write target set."""

import sqlite3

import pytest

from tests.e2e.conftest import (
    _csrf_headers,
    _run_setup_wizard,
    assert_page_clean,
    attach_page_guard,
    insert_item,
)

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize("updates", [{"language": "en"}, {"reading_status": "read"},
                                     {"language": "en", "reading_status": "read"}])
def test_browser_receipt_counts_native_live_and_trash_targets_not_duplicate_or_foreign_ids(
    server_factory, browser, updates,
):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    own = insert_item(server["data_dir"], title="Counted live item", isbn=None)
    trash = insert_item(server["data_dir"], title="Counted Trash item", isbn=None,
                        deleted_at="2020-01-01 00:00:00")
    with sqlite3.connect(server["data_dir"] / "shelf.db") as db:
        other_library = db.execute("INSERT INTO households (name) VALUES ('Other library')").lastrowid
    foreign = insert_item(server["data_dir"], title="Unselected library item", isbn=None,
                          household_id=other_library)
    context = browser.new_context()
    try:
        page = attach_page_guard(context.new_page())
        page.goto(server["url"] + "/login")
        page.fill("input[name=username]", credentials["username"])
        page.fill("input[name=password]", credentials["password"])
        page.click("button[type=submit]")
        page.wait_for_url(server["url"] + "/", timeout=10_000)
        page.goto(server["url"] + "/browse")
        headers = _csrf_headers(page)
        for _ in range(2):
            response = context.request.post(server["url"] + "/api/items/bulk-update", headers=headers,
                                            data={"item_ids": [own, own, trash, trash, foreign, 999999999],
                                                  "updates": updates})
            assert response.ok
            assert response.json() == {"ok": True, "updated": 2}
        with sqlite3.connect(server["data_dir"] / "shelf.db") as db:
            assert db.execute("SELECT language FROM items WHERE id = ?", (foreign,)).fetchone()[0] is None
            assert db.execute("SELECT deleted_at FROM items WHERE id = ?", (trash,)).fetchone()[0] == "2020-01-01 00:00:00"
            assert db.execute("SELECT COUNT(*) FROM user_item_state WHERE item_id = ?", (foreign,)).fetchone()[0] == 0
            if "language" in updates:
                assert db.execute("SELECT language FROM items WHERE id = ?", (own,)).fetchone()[0] == "en"
            if "reading_status" in updates:
                assert db.execute("SELECT reading_status FROM user_item_state WHERE item_id = ?", (own,)).fetchone()[0] == "read"
        assert_page_clean(page)
    finally:
        context.close()
