"""E2E: a page left open after its person was removed from the library.

The auth stage answers 403 with the `shelfRefused` event (kind `access`). htmx
raises the event itself; for a `fetch` caller the wrapper in app.js does. Either
way the page says so once, and nothing is written.

Each test has a server of its own, because it takes a membership away. Toasts
are recorded from before the first page load (G82). An expected 403 logs a
console error, so these tests end with `assert_page_clean` (G168).
"""
import json
import re
import sqlite3

import httpx
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard, assert_page_clean, attach_page_guard, insert_item,
)

pytestmark = pytest.mark.e2e

GONE = "You no longer have access here. Shelf refused this request. Reload the page to see why."
CODE = "9780000194022"
EVENT = json.dumps({"shelfRefused": {"target": "body", "kind": "access"}})

_WATCH = """
window.__toasts = [];
new MutationObserver(function (records) {
    records.forEach(function (r) {
        if (r.target.id !== 'toast-container') return;
        r.addedNodes.forEach(function (n) {
            // The first page's own hint, on a timer, is not a refusal.
            if (!/keyboard shortcuts/.test(n.textContent)) window.__toasts.push(n.textContent);
        });
    });
}).observe(document, { childList: true, subtree: true });
"""


class _Reader:
    """A member's signed-in page, on a server where the membership can go."""

    def __init__(self, server, browser):
        self.server, self.url = server, server["url"]
        admin = _run_setup_wizard(browser, self.url)
        with httpx.Client(base_url=self.url) as direct:
            direct.post("/login", data={"username": admin["username"], "password": admin["password"]})
            made = direct.post("/api/users", data={
                "username": "leaver", "password": "password123", "role": "member",
            }, headers={"X-CSRF-Token": direct.cookies["csrf_token"]})
            assert made.json()["ok"] is True, made.text
        self.ctx = browser.new_context()
        self.page = page = attach_page_guard(self.ctx.new_page())
        page.add_init_script(_WATCH)
        page.goto(f"{self.url}/login")
        page.fill("input[name=username]", "leaver")
        page.fill("input[name=password]", "password123")
        page.click("button[type=submit]")
        page.wait_for_url(f"{self.url}/", timeout=10_000)

    def sql(self, query, *args):
        conn = sqlite3.connect(str(self.server["data_dir"] / "shelf.db"))
        try:
            rows = conn.execute(query, args).fetchall()
            conn.commit()
            return rows
        finally:
            conn.close()

    def open(self, path):
        self.page.goto(self.url + path)
        self.page.wait_for_load_state("networkidle")
        self.page.evaluate("window.__toasts.length = 0")

    def lose_access(self):
        self.sql("DELETE FROM household_members WHERE user_id = "
                 "(SELECT id FROM users WHERE username = 'leaver')")

    def refused(self, path):
        return self.page.expect_response(
            lambda r: r.url.split("?")[0].endswith(path) and r.status == 403)

    def expect_toasts(self, *texts):
        for _ in range(100):
            if len(self.page.evaluate("window.__toasts")) >= len(texts):
                break
            self.page.wait_for_timeout(50)
        self.page.wait_for_timeout(300)  # a second toast would come in the same turn
        assert self.page.evaluate("window.__toasts") == list(texts)


@pytest.fixture
def reader(server_factory, browser):
    r = _Reader(server_factory(), browser)
    yield r
    assert_page_clean(r.page)
    r.ctx.close()


def test_a_star_a_saved_order_and_a_scan_each_say_it_once(reader):
    page, data = reader.page, reader.server["data_dir"]
    star_item = insert_item(data, title="Star Me")
    reader.sql("INSERT INTO locations (name) VALUES ('Leaver Shelf')")
    [(shelf,)] = reader.sql("SELECT id FROM locations WHERE name = 'Leaver Shelf'")
    for title in ("Order One", "Order Two"):
        item = insert_item(data, title=title, location_id=shelf)
        reader.sql("INSERT INTO item_copies (item_id, copy_number, location_id, is_primary) "
                   "VALUES (?, 1, ?, 1)", item, shelf)
    [(leaver,)] = reader.sql("SELECT id FROM users WHERE username = 'leaver'")
    [membership] = reader.sql("SELECT household_id, user_id, role FROM household_members WHERE user_id = ?", leaver)

    def give_back():
        reader.sql("INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, ?)", *membership)

    # htmx, on the item page.
    reader.open(f"/item/{star_item}")
    reader.lose_access()
    with reader.refused(f"/api/items/{star_item}/rating"):
        page.locator(f"#rating-{star_item}-8").first.press("Enter")
    reader.expect_toasts(GONE)
    assert reader.sql("SELECT rating FROM user_item_state WHERE item_id = ? AND rating IS NOT NULL", star_item) == []

    # A `fetch` caller. Its own message shows too.
    give_back()
    reader.open(f"/locations/{shelf}/arrange")
    reader.lose_access()
    with reader.refused(f"/api/locations/{shelf}/order"):
        page.locator("[data-save-order]").first.press("Enter")
    reader.expect_toasts(GONE)
    expect(page.locator("[data-order-status]")).to_have_text("Could not save shelf order")
    assert reader.sql("SELECT DISTINCT position_order FROM item_copies WHERE location_id = ?", shelf) == [(None,)]

    # A typed scan: no "Scan failed" beside it.
    give_back()
    reader.open("/scan")
    before = reader.sql("SELECT COUNT(*) FROM items")
    reader.lose_access()
    page.fill("#isbn-input", CODE)
    with reader.refused("/api/scan"):
        page.press("#isbn-input", "Enter")
    reader.expect_toasts(GONE)
    assert reader.sql("SELECT COUNT(*) FROM items") == before


def test_a_camera_scan_says_it_once(reader):
    reader.open("/scan")
    reader.lose_access()
    with reader.refused("/api/scan"):
        reader.page.evaluate(
            """async (code) => {
                const data = Alpine.$data(document.querySelector('[x-data="scanPage"]'));
                data.cameraActive = true;
                await data.onScan(code);
            }""", CODE)
    toasts = reader.page.evaluate("window.__toasts")
    assert toasts.count(GONE) == 1, toasts
    assert reader.sql("SELECT COUNT(*) FROM items") == [(0,)]


def test_many_refusals_together_are_one_toast(reader):
    page = reader.page
    reader.open("/browse")
    reader.lose_access()
    statuses = page.evaluate("""async () => {
        const all = await Promise.all(Array.from({length: 10}, () => fetch('/api/items/suggest?q=x')));
        return all.map(r => r.status);
    }""")
    assert statuses == [403] * 10
    reader.expect_toasts(GONE)

    reader.sql("INSERT INTO household_members (household_id, user_id, role) "
               "SELECT 1, id, 'member' FROM users WHERE username = 'leaver'")
    reader.open("/browse")
    page.evaluate("""(detail) => {
        for (let i = 0; i < 10; i++) {
            document.body.dispatchEvent(new CustomEvent('shelfRefused', {detail: detail}));
        }
    }""", json.loads(EVENT)["shelfRefused"])
    reader.expect_toasts(GONE)


def test_a_fetch_caller_gets_its_answer_unread_and_only_the_event_speaks(reader):
    page = reader.page
    reader.open("/browse")
    answers = {
        "plain": {"status": 403, "body": "plain no"},
        "broken": {"status": 403, "body": "broken no", "headers": {"HX-Trigger": "showToast"}},
        "null": {"status": 403, "body": "null no", "headers": {"HX-Trigger": "null"}},
        "rate": {"status": 429, "body": "slow", "headers": {"HX-Trigger": EVENT}},
    }
    page.route(re.compile(r"/api/probe/"),
               lambda route: route.fulfill(**answers[route.request.url.rsplit("/", 1)[1]]))
    read = "async (url) => { const r = await fetch(url); return [r.status, r.bodyUsed, await r.text()]; }"
    for name, answer in answers.items():
        assert page.evaluate(read, f"/api/probe/{name}") == [answer["status"], False, answer["body"]]
    page.wait_for_timeout(300)
    assert page.evaluate("window.__toasts") == []

    reader.lose_access()
    assert page.evaluate(read, "/api/items/suggest?q=x") == [403, False, "No library membership"]
    reader.expect_toasts(GONE)
