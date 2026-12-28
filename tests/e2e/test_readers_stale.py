"""A raw fetch() write from a page drawn for the other person (managed readers,
diff triage claude-m4 / codex-M1, claude-m1).

The unit suite reads `withReadingAs` in `csrf.js` as text, which passes with
the header thrown away. This file is the behavioural pin. The library's owner
(Browse's bulk update is an owner's route) opens Browse for themselves in one
tab and switches to their reader in another; the first tab's bulk status
update, a raw `fetch()` and not htmx, must carry `self`, be refused with the
409 JSON body, write nothing for either person, and show the refusal's own
words. Without the header the server sees no word and the write lands on the
reader, so the mutation `return headers` at the top of `withReadingAs` turns
this red at the write, not only at the header.

Seeding is on a raw `scoped_connect` (G175) with fresh tags (G253, G34);
cleanup deletes every row naming the readers and the book (G149).
"""

import re
import uuid

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _CONSOLE_ERRORS_ATTR,
    _SERVER_ERRORS_ATTR,
    assert_page_quiet,
    attach_page_guard,
    personal_state,
    scoped_connect,
)

pytestmark = pytest.mark.e2e

DESKTOP = {"width": 1280, "height": 800}
REFUSAL = ("This page is open for another person or library. Nothing was saved. "
           "Reload the page to go on as you are now.")


def _tables_with(conn, column):
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return [t for t in tables if any(c[1] == column for c in conn.execute(f'PRAGMA table_info("{t}")'))]


@pytest.fixture
def world(live_server, setup_admin):
    """One book the library's owner (the setup admin) wants to read; removes
    the book and every reader this test names. The owner, because Browse's
    bulk update is an owner's route: a member's would be refused by its role
    gate whatever the page sent, and the test would pin nothing."""
    tag = uuid.uuid4().hex[:8]
    db_path = live_server["data_dir"] / "shelf.db"
    title = f"Readers Stale Book {tag}"
    conn = scoped_connect(db_path, household_id=1)
    try:
        owner_id = conn.execute("SELECT id FROM users WHERE username = ?",
                                (setup_admin["username"],)).fetchone()[0]
        item_id = conn.execute(
            "INSERT INTO items (title, media_type, source, household_id) VALUES (?, 'book', 'test', 1) RETURNING id",
            (title,)).fetchone()[0]
        conn.execute("INSERT INTO user_item_state (user_id, item_id, reading_status) VALUES (?, ?, 'want_to_read')",
                     (owner_id, item_id))
        conn.commit()
    finally:
        conn.close()
    w = {"tag": tag, "creds": setup_admin, "owner_id": owner_id, "item_id": item_id, "title": title,
         "reader_names": [], "data_dir": live_server["data_dir"]}
    yield w
    conn = scoped_connect(db_path, household_id=1)
    try:
        reader_ids = []
        for name in w["reader_names"]:
            reader_ids += [r[0] for r in conn.execute("SELECT id FROM users WHERE display_name = ?", (name,))]
        for uid in reader_ids:
            conn.execute("DELETE FROM reader_guardians WHERE reader_id = ?", (uid,))
            for table in _tables_with(conn, "user_id"):
                conn.execute(f'DELETE FROM "{table}" WHERE user_id = ?', (uid,))
        for table in _tables_with(conn, "item_id"):
            conn.execute(f'DELETE FROM "{table}" WHERE item_id = ?', (item_id,))
        conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        for uid in reader_ids:
            conn.execute("DELETE FROM users WHERE id = ?", (uid,))
        conn.commit()
    finally:
        conn.close()


def _sign_in(page, base, creds):
    page.goto(f"{base}/login")
    page.fill("input[name=username]", creds["username"])
    page.fill("input[name=password]", creds["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/", timeout=10_000)


def _create_reader(page, base, world, name):
    """Create a reader from the Readers card; the answer reloads the page (HX-Refresh)."""
    world["reader_names"].append(name)
    page.goto(f"{base}/library/readers")
    page.get_by_test_id("readers-create-name").fill(name)
    with page.expect_navigation():
        page.get_by_test_id("readers-create").click()
    row = page.get_by_test_id("reader").filter(
        has=page.get_by_test_id("reader-name").filter(has_text=re.compile(f"^{re.escape(name)}$")))
    expect(row).to_have_count(1)
    return int(row.get_attribute("data-reader-id"))


def _switch_to(page, base, reader_id):
    page.get_by_test_id("account-menu-button").click()
    option = page.locator(f'[data-testid="reading-as-option"][data-reader-id="{reader_id}"]')
    expect(option).to_be_visible()
    with page.expect_navigation(url=f"{base}/"):
        option.click()


def _back_to_me(page, base):
    with page.expect_navigation(url=f"{base}/"):
        page.get_by_test_id("reading-as-back").click()
    expect(page.get_by_test_id("reading-as-banner")).to_have_count(0)


def _status(world, user_id):
    return personal_state(world["data_dir"], world["item_id"], user_id)["reading_status"]


def _only_errors(page, needle):
    """The guard's own lists (G224): no 5xx, and every console error is the expected `needle` one."""
    page.wait_for_timeout(250)
    console = getattr(page, _CONSOLE_ERRORS_ATTR)
    assert getattr(page, _SERVER_ERRORS_ATTR) == []
    assert len(console) == 1 and needle in console[0], console


def test_a_bulk_update_from_a_stale_browse_page_writes_nothing_and_says_why(live_server, browser, world):
    base = live_server["url"]
    name = f"Theo {world['tag']}"
    ctx = browser.new_context(viewport=DESKTOP)
    page_b = attach_page_guard(ctx.new_page())
    page_a = attach_page_guard(ctx.new_page())
    try:
        _sign_in(page_b, base, world["creds"])
        reader_id = _create_reader(page_b, base, world, name)

        # Tab A: Browse, drawn for me, one row selected for a bulk status.
        page_a.goto(f"{base}/browse?q={world['tag']}")
        assert page_a.locator('meta[name="shelf-reading-as"]').get_attribute("content") == ""
        page_a.locator("[data-testid='view-list']").click()
        row = page_a.locator(f"tr[data-item-id='{world['item_id']}']")
        expect(row).to_be_visible()
        page_a.get_by_role("button", name="Select", exact=True).click()
        row.click()
        expect(page_a.get_by_text("1 selected", exact=True)).to_be_visible()
        page_a.locator('select[x-model="bulkStatusVal"]').select_option("read")

        # Tab B switches person; tab A is never shown again before its write.
        _switch_to(page_b, base, reader_id)

        with page_a.expect_response(
                lambda r: "/api/items/bulk-update" in r.url and r.request.method == "POST") as resp:
            page_a.locator('button[x-show="bulkStatusVal"]').click()
        assert resp.value.request.headers.get("x-shelf-reading-as") == "self"
        assert resp.value.status == 409
        assert resp.value.json() == {"ok": False, "error": REFUSAL, "message": REFUSAL}
        expect(page_a.locator("#toast-container")).to_contain_text(REFUSAL)

        # Nothing was written, for either person.
        assert _status(world, world["owner_id"]) == "want_to_read"
        assert _status(world, reader_id) is None

        _back_to_me(page_b, base)
        # The refused fetch is the one console error tab A may have (G168's converse).
        _only_errors(page_a, "409")
        assert_page_quiet(page_b)
    finally:
        ctx.close()
