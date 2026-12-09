"""E2E: the read history on the item page, driven end to end at a desktop and a phone.

Re-reading (Read again starts a second read, Read closes it, the count follows),
adding / editing / deleting a past read, the refusals that stay on the page with
the dates kept, the keyboard path, touch-sized controls, and the DNF stop date.

Every page in the run is watched for console errors and 5xx (G168).
"""
import re
import sqlite3
from datetime import date

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    assert_page_quiet,
    attach_page_guard,
    insert_item,
    insert_read,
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

_HISTORY = '[data-testid="reading-history"]'
_ROW = '[data-testid="read-row"]'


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


def _send(page, locator, label, fragment):
    """Press a control and wait for its POST, then for htmx to bind the swap (G189)."""
    with page.expect_response(
        lambda r: fragment in r.url and r.request.method == "POST"
    ) as resp:
        _press(locator, label)
    assert resp.value.status == 200
    return resp.value


def _bound(page):
    expect(page.locator(".htmx-added")).to_have_count(0)


def _btn(page, status):
    return page.locator(f'#reading-status-section button[hx-vals=\'{{"status":"{status}"}}\']')


def _reads(data_dir, item_id):
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        return conn.execute(
            "SELECT id, started_at, ended_at, outcome FROM user_reads "
            "WHERE item_id = ? ORDER BY id", (item_id,)).fetchall()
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


def _open_history(page, label):
    """Open the disclosure if it is closed, and wait until it reports open."""
    details = page.locator(_HISTORY)
    expect(details).to_be_visible()
    if not details.evaluate("e => e.open"):
        _press(page.locator('[data-testid="reading-history-summary"]'), label)
    assert details.evaluate("e => e.open")


def _summary(page):
    return page.locator('[data-testid="reading-history-summary"]').inner_text().strip()


def _row(page, read_id):
    return page.locator(f'{_ROW}[data-read-id="{read_id}"]')


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_reread_adds_a_second_read(browser, live_server, setup_admin, context_kwargs, label):
    data_dir = live_server["data_dir"]
    base = live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        walk = insert_item(data_dir, title=f"E2E Reads {label} Reread", reading_status="want_to_read")
        ids = [walk]
        today = date.today().isoformat()

        page.goto(f"{base}/item/{walk}")
        expect(page.locator(_HISTORY)).to_have_count(0)
        _bound(page)

        _send(page, _btn(page, "reading"), label, "/reading-status")
        expect(page.locator(_ROW)).to_have_count(1)
        _bound(page)
        _send(page, _btn(page, "read"), label, "/reading-status")
        expect(page.locator(_ROW)).to_have_count(1)
        _bound(page)
        reads = _reads(data_dir, walk)
        assert [r[3] for r in reads] == ["finished"]
        assert re.search(r"\b1\b", _summary(page)), _summary(page)
        # The button that started the first read now starts the next: other word.
        assert "again" in _btn(page, "reading").inner_text().lower()

        _send(page, _btn(page, "reading"), label, "/reading-status")
        expect(page.locator(_ROW)).to_have_count(2)
        _bound(page)
        reads = _reads(data_dir, walk)
        assert [r[3] for r in reads] == ["finished", None]
        assert reads[1][1][:10] == today
        assert reads[1][2] is None
        # The open read offers a start date and no end date.
        _open_history(page, label)
        open_row = _row(page, reads[1][0])
        expect(open_row.locator('input[name="started"]')).to_have_count(1)
        expect(open_row.locator('input[name="ended"]')).to_have_count(0)

        _send(page, _btn(page, "read"), label, "/reading-status")
        expect(page.locator('[data-testid="reading-history-summary"]')).to_contain_text("2")
        _bound(page)
        assert [r[3] for r in _reads(data_dir, walk)] == ["finished", "finished"]
        assert re.search(r"\b2\b", _summary(page)), _summary(page)

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(str(data_dir / "shelf.db"), ids)


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_add_edit_delete_a_past_read(browser, live_server, setup_admin, context_kwargs, label):
    data_dir = live_server["data_dir"]
    base = live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        item = insert_item(data_dir, title=f"E2E Reads {label} Crud", reading_status="read",
                           date_started="2026-01-01", date_finished="2026-01-15")
        ids = [item]
        insert_read(data_dir, item)
        seeded = _reads(data_dir, item)
        assert len(seeded) == 1

        page.goto(f"{base}/item/{item}")
        _bound(page)
        _open_history(page, label)
        expect(page.locator(_ROW)).to_have_count(1)
        expect(page.get_by_text("Finished: 2026-01-15")).to_be_visible()

        # Add a past read with two dates: listed, summary unchanged.
        page.fill(f"#read-add-started-{item}", "2025-03-01")
        page.fill(f"#read-add-ended-{item}", "2025-03-10")
        _send(page, page.locator('[data-testid="read-add"]'), label, f"/api/items/{item}/reads")
        expect(page.locator(_ROW)).to_have_count(2)
        _bound(page)
        added = [r for r in _reads(data_dir, item) if r[0] != seeded[0][0]]
        assert len(added) == 1
        added_id = added[0][0]
        assert added[0][1][:10] == "2025-03-01" and added[0][2][:10] == "2025-03-10"
        assert added[0][3] == "finished"
        expect(_row(page, added_id)).to_contain_text("2025-03-01")
        expect(_row(page, added_id)).to_contain_text("2025-03-10")
        assert page.locator(_HISTORY).evaluate("e => e.open")
        expect(page.get_by_text("Finished: 2026-01-15")).to_be_visible()
        expect(page.get_by_text("Started: 2026-01-01")).to_be_visible()
        assert re.search(r"\b2\b", _summary(page)), _summary(page)

        # Edit its end date: listed.
        page.fill(f"#read-ended-{added_id}", "2025-03-12")
        _send(page, page.locator(f"#read-edit-{added_id}"), label, f"/reads/{added_id}")
        expect(_row(page, added_id)).to_contain_text("2025-03-12")
        _bound(page)
        assert [r[2][:10] for r in _reads(data_dir, item) if r[0] == added_id] == ["2025-03-12"]
        expect(page.get_by_text("Finished: 2026-01-15")).to_be_visible()

        # A start after the end: the error shows, the dates stay, nothing changes.
        page.fill(f"#read-ended-{added_id}", "2025-02-01")
        _send(page, page.locator(f"#read-edit-{added_id}"), label, f"/reads/{added_id}")
        expect(_row(page, added_id).locator('[data-testid="read-error"]')).to_be_visible()
        _bound(page)
        assert page.locator(_HISTORY).evaluate("e => e.open")
        expect(page.locator(f"#read-ended-{added_id}")).to_have_value("2025-02-01")
        expect(page.locator(f"#read-started-{added_id}")).to_have_value("2025-03-01")
        assert [r[1:3] for r in _reads(data_dir, item) if r[0] == added_id][0][1][:10] == "2025-03-12"

        # The add form refuses a missing end date, and keeps the start. The
        # browser would stop the empty required field first; lift it to reach the server.
        page.locator(f"#read-add-ended-{item}").evaluate("e => e.removeAttribute('required')")
        page.fill(f"#read-add-started-{item}", "2024-05-01")
        page.fill(f"#read-add-ended-{item}", "")
        _send(page, page.locator('[data-testid="read-add"]'), label, f"/api/items/{item}/reads")
        add_error = page.locator('[data-testid="read-add-form"] [data-testid="read-error"]')
        expect(add_error).to_be_visible()
        _bound(page)
        expect(page.locator(f"#read-add-started-{item}")).to_have_value("2024-05-01")
        assert len(_reads(data_dir, item)) == 2
        assert page.locator(_HISTORY).evaluate("e => e.open")

        # Delete it, accepting the confirmation (G28): gone.
        messages: list[str] = []

        def accept(dialog):
            messages.append(dialog.message)
            dialog.accept()

        page.once("dialog", accept)
        _send(page, page.locator(f"#read-delete-{added_id}"), label, f"/reads/{added_id}/delete")
        expect(_row(page, added_id)).to_have_count(0)
        _bound(page)
        assert messages == ["Delete this read?"]
        assert [r[0] for r in _reads(data_dir, item)] == [seeded[0][0]]
        # The deleted read's button is gone; focus lands on the history (G188).
        expect(page.locator('[data-testid="reading-history-summary"]')).to_be_focused()
        expect(page.get_by_text("Finished: 2026-01-15")).to_be_visible()
        assert re.search(r"\b1\b", _summary(page)), _summary(page)

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(str(data_dir / "shelf.db"), ids)


def test_keyboard_saves_a_read_edit(browser, live_server, setup_admin):
    data_dir = live_server["data_dir"]
    base = live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    try:
        page = _login(live_server, ctx, setup_admin)
        item = insert_item(data_dir, title="E2E Reads Keyboard", reading_status="read",
                           date_started="2026-01-01", date_finished="2026-01-15")
        ids = [item]
        insert_read(data_dir, item)
        read_id = _reads(data_dir, item)[0][0]

        page.goto(f"{base}/item/{item}")
        _bound(page)
        _open_history(page, "desktop")
        ended = page.locator(f"#read-ended-{read_id}")
        ended.focus()
        ended.fill("2026-01-10")
        # A date input holds three segments; Tab walks them, then leaves for Save.
        for _ in range(6):
            page.keyboard.press("Tab")
            if page.evaluate("document.activeElement.id") == f"read-edit-{read_id}":
                break
        assert page.evaluate("document.activeElement.id") == f"read-edit-{read_id}"
        with page.expect_response(
            lambda r: f"/reads/{read_id}" in r.url and r.request.method == "POST"
        ) as resp:
            page.keyboard.press("Enter")
        assert resp.value.status == 200
        expect(_row(page, read_id)).to_contain_text("2026-01-10")
        _bound(page)
        assert _reads(data_dir, item)[0][2][:10] == "2026-01-10"
        # G188 (codex-M1): focus is back on Save after the swap, not on <body>.
        expect(page.locator(f"#read-edit-{read_id}")).to_be_focused()

        # Delete by keyboard: the button is gone with its read, so focus lands
        # on the surviving summary (the add disclosure's, with no read left).
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator(f"#read-delete-{read_id}").focus()
        with page.expect_response(
            lambda r: f"/reads/{read_id}/delete" in r.url and r.request.method == "POST"
        ) as resp:
            page.keyboard.press("Enter")
        assert resp.value.status == 200
        expect(_row(page, read_id)).to_have_count(0)
        _bound(page)
        assert _reads(data_dir, item) == []
        expect(page.locator('[data-testid="read-add-summary"]')).to_be_focused()

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(str(data_dir / "shelf.db"), ids)


def test_history_controls_are_touch_sized(browser, live_server, setup_admin):
    data_dir = live_server["data_dir"]
    base = live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    try:
        page = _login(live_server, ctx, setup_admin)
        item = insert_item(data_dir, title="E2E Reads Touch", reading_status="read",
                           date_started="2026-01-01", date_finished="2026-01-15")
        ids = [item]
        insert_read(data_dir, item)
        read_id = _reads(data_dir, item)[0][0]

        page.goto(f"{base}/item/{item}")
        _bound(page)
        _open_history(page, "mobile")
        controls = {
            "summary": page.locator('[data-testid="reading-history-summary"]'),
            "edit started": page.locator(f"#read-started-{read_id}"),
            "edit ended": page.locator(f"#read-ended-{read_id}"),
            "save": page.locator(f"#read-edit-{read_id}"),
            "delete": page.locator(f"#read-delete-{read_id}"),
            "add started": page.locator(f"#read-add-started-{item}"),
            "add ended": page.locator(f"#read-add-ended-{item}"),
            "add": page.locator(f"#read-add-{item}"),
        }
        short = {}
        for name, loc in controls.items():
            expect(loc).to_be_visible()
            box = loc.bounding_box()
            if box["height"] < 32:
                short[name] = box["height"]
            # Nothing runs off the 390px screen.
            assert box["x"] >= 0 and box["x"] + box["width"] <= 390, (name, box)
        assert not short, f"controls under 32px high: {short}"

        # Tapping works: the edit saves.
        page.fill(f"#read-ended-{read_id}", "2026-01-20")
        _send(page, page.locator(f"#read-edit-{read_id}"), "mobile", f"/reads/{read_id}")
        expect(_row(page, read_id)).to_contain_text("2026-01-20")
        _bound(page)

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(str(data_dir / "shelf.db"), ids)


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_dnf_stamps_an_end_date_and_no_finish(browser, live_server, setup_admin, context_kwargs, label):
    data_dir = live_server["data_dir"]
    base = live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        item = insert_item(data_dir, title=f"E2E Reads {label} Dnf", reading_status="want_to_read")
        ids = [item]
        today = date.today().isoformat()

        page.goto(f"{base}/item/{item}")
        _bound(page)
        _send(page, _btn(page, "reading"), label, "/reading-status")
        dnf = page.locator('[data-testid="status-dnf"]')
        expect(dnf).to_be_visible()
        _bound(page)
        _send(page, dnf, label, "/reading-status")
        expect(page.locator('[data-testid="status-dnf"]')).to_have_attribute("aria-pressed", "true")
        _bound(page)

        reads = _reads(data_dir, item)
        assert [r[3] for r in reads] == ["dnf"]
        assert reads[0][2][:10] == today
        _open_history(page, label)
        expect(_row(page, reads[0][0])).to_contain_text(today)
        expect(page.locator(f"#read-ended-{reads[0][0]}")).to_have_value(today)
        # A book not finished has no finish in the summary.
        expect(page.get_by_text("Finished:")).to_have_count(0)
        expect(page.get_by_text("Started:")).to_be_visible()

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(str(data_dir / "shelf.db"), ids)
