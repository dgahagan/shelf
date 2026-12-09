"""E2E: the five reading states, driven end to end at a desktop and a phone viewport.

Item page (Reading shows Pause / Did not finish, Pause and DNF move, Reading
after a DNF starts a new read with today's start, Read hides them), keyboard, the
390px layout, the edit form, and Browse (bulk set, filter, card marker).

Every page in the run is watched for console errors and 5xx (G168).
"""
import sqlite3
from datetime import date

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    assert_page_quiet,
    attach_page_guard,
    insert_item,
    personal_state,
)

pytestmark = pytest.mark.e2e

_CONTEXTS = [
    pytest.param({"viewport": {"width": 1280, "height": 800}}, "desktop", id="desktop"),
    pytest.param(
        {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True},
        "mobile",
        id="mobile",
    ),
]


def _login(live_server, ctx, setup_admin):
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{live_server['url']}/login")
    pg.fill("input[name=username]", setup_admin["username"])
    pg.fill("input[name=password]", setup_admin["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    return pg


def _press(locator, label):
    locator.tap() if label == "mobile" else locator.click()


def _set_status(page, locator, label, status):
    """Press a status button and wait for the swap, then for htmx to bind it (G189)."""
    with page.expect_response(lambda r: "/reading-status" in r.url and r.request.method == "POST") as resp:
        _press(locator, label)
    assert resp.value.status == 200
    # The swap landed for this status, before the bound check (G189).
    if status in ("paused", "dnf"):
        expect(_pressed(page, f"status-{status}")).to_have_attribute("aria-pressed", "true")
    elif status == "reading":
        expect(_pressed(page, "status-dnf")).to_have_attribute("aria-pressed", "false")
    elif status == "read":
        expect(_pressed(page, "status-paused")).to_have_count(0)
    expect(page.locator(".htmx-added")).to_have_count(0)


def _btn(page, status):
    return page.locator(f'#reading-status-section button[hx-vals=\'{{"status":"{status}"}}\']')


def _pressed(page, testid):
    return page.locator(f'[data-testid="{testid}"]')


def _db_status(data_dir, item_id):
    return personal_state(data_dir, item_id)["reading_status"]


def _read_outcomes(db_path, item_id):
    conn = sqlite3.connect(db_path)
    try:
        return [r[0] for r in conn.execute(
            "SELECT outcome FROM user_reads WHERE item_id = ? ORDER BY id", (item_id,))]
    finally:
        conn.close()


def _cleanup(db_path, ids):
    if not ids:
        return
    conn = sqlite3.connect(db_path)
    try:
        marks = ",".join("?" for _ in ids)
        # A raw connection has foreign keys off, so reads would orphan (G149).
        for table in ("user_reads", "user_item_state", "item_copies"):
            conn.execute(f"DELETE FROM {table} WHERE item_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM items WHERE id IN ({marks})", ids)
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_reading_states_end_to_end(browser, live_server, setup_admin, context_kwargs, label):
    data_dir = live_server["data_dir"]
    base = live_server["url"]
    prefix = f"E2E States {label}"
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)

        walk = insert_item(data_dir, title=f"{prefix} Walk", reading_status="want_to_read")
        keyb = insert_item(data_dir, title=f"{prefix} Keys", reading_status="reading")
        edit = insert_item(data_dir, title=f"{prefix} Edit", reading_status="reading")
        bulk_a = insert_item(data_dir, title=f"{prefix} Bulk A")
        bulk_b = insert_item(data_dir, title=f"{prefix} Bulk B")
        dnf = insert_item(data_dir, title=f"{prefix} Dnf", reading_status="dnf")
        ids = [walk, keyb, edit, bulk_a, bulk_b, dnf]

        # 1. Item page walk.
        page.goto(f"{base}/item/{walk}")
        expect(_pressed(page, "status-paused")).to_have_count(0)
        expect(_pressed(page, "status-dnf")).to_have_count(0)

        _set_status(page, _btn(page, "reading"), label, "reading")
        expect(_pressed(page, "status-paused")).to_be_visible()
        expect(_pressed(page, "status-dnf")).to_be_visible()
        expect(page.get_by_text("Started:")).to_be_visible()
        started = personal_state(data_dir, walk)["date_started"]
        assert started

        _set_status(page, _pressed(page, "status-paused"), label, "paused")
        expect(_pressed(page, "status-paused")).to_have_attribute("aria-pressed", "true")
        expect(_pressed(page, "status-dnf")).to_have_attribute("aria-pressed", "false")
        expect(page.get_by_text("Started:")).to_be_visible()
        expect(page.get_by_text("Finished:")).to_have_count(0)
        assert _db_status(data_dir, walk) == "paused"

        _set_status(page, _pressed(page, "status-dnf"), label, "dnf")
        expect(_pressed(page, "status-dnf")).to_have_attribute("aria-pressed", "true")
        expect(_pressed(page, "status-paused")).to_have_attribute("aria-pressed", "false")
        assert _db_status(data_dir, walk) == "dnf"

        _set_status(page, _btn(page, "reading"), label, "reading")
        expect(_pressed(page, "status-paused")).to_have_attribute("aria-pressed", "false")
        expect(_pressed(page, "status-dnf")).to_have_attribute("aria-pressed", "false")
        assert _db_status(data_dir, walk) == "reading"
        # No open read to resume after a DNF: a new read, started today (R5).
        assert personal_state(data_dir, walk)["date_started"] == date.today().isoformat()
        assert _read_outcomes(str(data_dir / "shelf.db"), walk) == ["dnf", None]

        _set_status(page, _btn(page, "read"), label, "read")
        expect(_pressed(page, "status-paused")).to_have_count(0)
        expect(_pressed(page, "status-dnf")).to_have_count(0)
        assert _db_status(data_dir, walk) == "read"

        # 2. Keyboard: focus Pause, Enter.
        page.goto(f"{base}/item/{keyb}")
        pause = _pressed(page, "status-paused")
        expect(pause).to_be_visible()
        expect(page.locator(".htmx-added")).to_have_count(0)
        pause.focus()
        with page.expect_response(lambda r: "/reading-status" in r.url and r.request.method == "POST"):
            page.keyboard.press("Enter")
        expect(_pressed(page, "status-paused")).to_have_attribute("aria-pressed", "true")
        expect(page.locator(".htmx-added")).to_have_count(0)
        assert _db_status(data_dir, keyb) == "paused"

        # 3. Layout: the three primary buttons share one line.
        page.goto(f"{base}/item/{dnf}")
        page.wait_for_load_state("networkidle")
        row = page.locator("#reading-status-section > div").first
        expect(_pressed(page, "status-dnf")).to_be_visible()
        ys = [
            row.locator(f'button[hx-vals=\'{{"status":"{s}"}}\']').bounding_box()["y"]
            for s in ("want_to_read", "reading", "read")
        ]
        assert len(set(ys)) == 1, ys
        expect(_pressed(page, "status-dnf")).to_have_attribute("aria-pressed", "true")

        # 4. Edit form.
        page.goto(f"{base}/item/{edit}/edit")
        page.locator("#reading_status").select_option("dnf")
        with page.expect_navigation():
            page.locator('[data-testid="save-btn"]').click()
        page.goto(f"{base}/item/{edit}")
        expect(_pressed(page, "status-dnf")).to_have_attribute("aria-pressed", "true")
        assert _db_status(data_dir, edit) == "dnf"

        # 5. Browse: bulk set (desktop, where the bulk bar is used today), filter, marker.
        if label == "desktop":
            page.goto(f"{base}/browse?q={prefix} Bulk")
            page.locator("[data-testid='view-list']").click()
            expect(page.locator(f"tr[data-item-id='{bulk_a}']")).to_be_visible()
            page.get_by_role("button", name="Select", exact=True).click()
            page.locator(f"tr[data-item-id='{bulk_a}']").click()
            page.locator(f"tr[data-item-id='{bulk_b}']").click()
            expect(page.get_by_text("2 selected", exact=True)).to_be_visible()
            page.locator('select[x-model="bulkStatusVal"]').select_option("paused")
            apply_btn = page.locator('button[x-show="bulkStatusVal"]')
            expect(apply_btn).to_be_visible()
            with page.expect_response(
                lambda r: "/api/items/bulk-update" in r.url and r.request.method == "POST"
            ):
                apply_btn.click()
        else:
            for i in (bulk_a, bulk_b):
                sc = sqlite3.connect(str(data_dir / "shelf.db"))
                try:
                    uid = sc.execute("SELECT MIN(id) FROM users").fetchone()[0]
                    sc.execute(
                        "INSERT OR REPLACE INTO user_item_state (user_id, item_id, reading_status) "
                        "VALUES (?, ?, 'paused')", (uid, i))
                    sc.commit()
                finally:
                    sc.close()
        assert _db_status(data_dir, bulk_a) == "paused"
        assert _db_status(data_dir, bulk_b) == "paused"

        page.goto(f"{base}/browse?reading_status=paused&q={prefix}")
        page.locator("[data-testid='view-grid']").click()
        for i in (bulk_a, bulk_b):
            card = page.locator(f"a[data-item-id='{i}']")
            expect(card).to_be_visible()
            expect(card.locator("div[title='Paused']")).to_have_count(1)
        expect(page.locator(f"a[data-item-id='{dnf}']")).to_have_count(0)

        page.goto(f"{base}/browse?reading_status=dnf&q={prefix}")
        page.locator("[data-testid='view-grid']").click()
        expect(page.locator(f"a[data-item-id='{dnf}'] div[title='Did not finish']")).to_have_count(1)

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(str(data_dir / "shelf.db"), ids)
