"""E2E: the reading journal, driven end to end at a desktop and a phone.

The item-page timeline (start a read, add a page entry, a backdated note and a
quote with a reference), a note that survives a status tap, the refusal shown
inline, edit and delete (and the read's Delete button naming the entry count
without a reload, codex-R1), the Home strip's progress line and Update dialog
(by keyboard on the desktop, by tap on the phone), the /journal page's filter
links and paging, long unbroken text at both widths (G195), and touch-sized
controls.

Every page in the run is watched for console errors, page errors and 5xx
(G168). Seeded rows are removed afterwards; the cleanup deletes entries before
their reads, since a raw connection has foreign keys off (G149).
"""
import sqlite3
from datetime import date, timedelta

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
    insert_entry,
    insert_item,
    insert_read,
)

pytestmark = pytest.mark.e2e

_DESKTOP = {"viewport": {"width": 1280, "height": 800}}
_MOBILE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
_CONTEXTS = [
    pytest.param(_DESKTOP, "desktop", id="desktop"),
    pytest.param(_MOBILE, "mobile", id="mobile"),
]

_ENTRY = '[data-testid="journal-entry"]'
_TOO_LONG = "too long"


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
    """Press a control and wait for its POST, then return the response (G83)."""
    with page.expect_response(
        lambda r: fragment in r.url and r.request.method == "POST"
    ) as resp:
        _press(locator, label)
    assert resp.value.status == 200
    return resp.value


def _bound(page):
    """Wait for htmx to bind what a swap inserted (G189)."""
    expect(page.locator(".htmx-added")).to_have_count(0)


def _btn(page, status):
    return page.locator(f'#reading-status-section button[hx-vals=\'{{"status":"{status}"}}\']')


def _db(data_dir):
    return str(data_dir / "shelf.db")


def _reads(data_dir, item_id):
    conn = sqlite3.connect(_db(data_dir))
    try:
        return conn.execute(
            "SELECT id, outcome FROM user_reads WHERE item_id = ? ORDER BY id",
            (item_id,)).fetchall()
    finally:
        conn.close()


def _entries(data_dir, item_id):
    conn = sqlite3.connect(_db(data_dir))
    try:
        return conn.execute(
            "SELECT e.id, e.body FROM reading_entries e JOIN user_reads r ON r.id = e.read_id "
            "WHERE r.item_id = ? ORDER BY e.id", (item_id,)).fetchall()
    finally:
        conn.close()


def _cleanup(data_dir, ids):
    if not ids:
        return
    conn = sqlite3.connect(_db(data_dir))
    try:
        marks = ",".join("?" for _ in ids)
        # Entries first: a raw connection has foreign keys off, so deleting the
        # read would orphan them (G149, codex-R14).
        conn.execute(
            "DELETE FROM reading_entries WHERE read_id IN "
            f"(SELECT id FROM user_reads WHERE item_id IN ({marks}))", ids)
        for table in ("user_reads", "user_item_state", "item_copies"):
            conn.execute(f"DELETE FROM {table} WHERE item_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM items WHERE id IN ({marks})", ids)
        conn.commit()
    finally:
        conn.close()


def _open_item(page, base, label, item):
    page.goto(f"{base}/item/{item}")
    _bound(page)
    _send(page, _btn(page, "reading"), label, "/reading-status")
    expect(page.locator('[data-testid="journal-form"]')).to_be_visible()
    _bound(page)


def _add_entry(page, label, item, *, on=None, progress=None, unit=None, kind="note",
               body=None, ref=None):
    """Fill the item page's create form and save; the section comes back fresh."""
    if on:
        page.fill("#journal-date-new", on)
    if progress is not None:
        page.fill("#journal-progress-new", str(progress))
    if unit:
        page.select_option("#journal-unit-new", unit)
    if kind == "quote":
        page.check("#journal-kind-quote-new")
    if body is not None:
        page.fill("#journal-body-new", body)
    if ref is not None:
        page.fill("#journal-ref-new", ref)
    _send(page, page.locator(f"#journal-save-{item}"), label, "/api/journal/entries")
    _bound(page)


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_start_a_read_then_the_timeline_lists_entries_in_date_order(
        browser, live_server, setup_admin, context_kwargs, label):
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        item = insert_item(data_dir, title=f"E2E Journal {label} Timeline",
                           reading_status="want_to_read", page_count=300)
        ids = [item]
        page.goto(f"{base}/item/{item}")
        _bound(page)
        expect(page.get_by_test_id("journal-no-read")).to_be_visible()
        _send(page, _btn(page, "reading"), label, "/reading-status")
        expect(page.get_by_test_id("journal-form")).to_be_visible()
        _bound(page)
        expect(page.get_by_test_id("journal-empty")).to_be_visible()

        today = date.today()
        # A page entry on the default date, then a backdated note and a quote
        # with a reference, both with the default (empty) unit: a note alone
        # posts no unit (codex-R11).
        _add_entry(page, label, item, progress=150, unit="page", body="Chapter one done")
        back_note = (today - timedelta(days=2)).isoformat()
        _add_entry(page, label, item, on=back_note, body="a backdated thought")
        back_quote = (today - timedelta(days=5)).isoformat()
        _add_entry(page, label, item, on=back_quote, kind="quote",
                   body="To be or not to be", ref="Hamlet III.1")

        expect(page.locator(_ENTRY)).to_have_count(3)
        assert page.get_by_test_id("journal-entry-date").all_inner_texts() == [
            today.isoformat(), back_note, back_quote]
        assert [t.strip() for t in page.get_by_test_id("journal-entry-progress").all_inner_texts()] \
            == ["p. 150 of 300 · 50%"]
        assert [t.strip() for t in page.get_by_test_id("journal-entry-body").all_inner_texts()] == [
            "Chapter one done", "a backdated thought", "To be or not to be"]
        assert [t.strip() for t in page.get_by_test_id("journal-entry-ref").all_inner_texts()] == [
            "— Hamlet III.1"]
        assert len(_entries(data_dir, item)) == 3

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_an_unsent_note_survives_a_status_tap(
        browser, live_server, setup_admin, context_kwargs, label):
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        item = insert_item(data_dir, title=f"E2E Journal {label} Unsent",
                           reading_status="want_to_read", page_count=300)
        ids = [item]
        _open_item(page, base, label, item)

        body = page.locator("#journal-body-new")
        body.fill("a thought not yet saved")
        _send(page, page.get_by_test_id("status-paused"), label, "/reading-status")
        expect(page.get_by_test_id("status-paused")).to_have_attribute("aria-pressed", "true")
        _bound(page)
        expect(page.locator("#journal-body-new")).to_have_value("a thought not yet saved")
        _send(page, _btn(page, "reading"), label, "/reading-status")
        expect(page.get_by_test_id("status-paused")).to_have_attribute("aria-pressed", "false")
        _bound(page)
        expect(page.locator("#journal-body-new")).to_have_value("a thought not yet saved")

        _send(page, page.locator(f"#journal-save-{item}"), label, "/api/journal/entries")
        _bound(page)
        expect(page.locator(_ENTRY)).to_have_count(1)
        expect(page.get_by_test_id("journal-entry-body")).to_have_text("a thought not yet saved")

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_a_refusal_shows_inline_and_nothing_is_saved(
        browser, live_server, setup_admin, context_kwargs, label):
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        item = insert_item(data_dir, title=f"E2E Journal {label} Refusal",
                           reading_status="want_to_read", page_count=300)
        ids = [item]
        _open_item(page, base, label, item)

        # The browser would stop the typing at maxlength; lift it to reach the server.
        page.evaluate("document.getElementById('journal-body-new').removeAttribute('maxlength')")
        page.fill("#journal-body-new", "x" * 5001)
        _send(page, page.locator(f"#journal-save-{item}"), label, "/api/journal/entries")
        _bound(page)

        error = page.get_by_test_id("journal-error")
        expect(error).to_be_visible()
        expect(error).to_contain_text(_TOO_LONG)
        expect(page.locator(_ENTRY)).to_have_count(0)
        assert _entries(data_dir, item) == []
        # What was typed comes back with the refusal.
        expect(page.locator("#journal-body-new")).to_have_value("x" * 5001)

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_edit_and_delete_an_entry_and_the_read_delete_names_the_count(
        browser, live_server, setup_admin, context_kwargs, label):
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        item = insert_item(data_dir, title=f"E2E Journal {label} Edit",
                           reading_status="want_to_read", page_count=300)
        ids = [item]
        _open_item(page, base, label, item)
        read_id = _reads(data_dir, item)[0][0]
        read_delete = page.locator(f"#read-delete-{read_id}")
        assert read_delete.get_attribute("hx-confirm") == "Delete this read?"

        # codex-R1: the first entry, and the read's Delete names it with no reload.
        _add_entry(page, label, item, body="first thought")
        expect(page.locator(_ENTRY)).to_have_count(1)
        expect(read_delete).to_have_attribute(
            "hx-confirm", "Delete this read and its 1 journal entry?")
        entry_id = _entries(data_dir, item)[0][0]

        # Edit the text: listed.
        _press(page.locator(f'{_ENTRY}[data-entry-id="{entry_id}"] summary', has_text="Edit"), label)
        page.fill(f"#journal-body-{entry_id}", "first thought, edited")
        _send(page, page.locator(f"#entry-edit-{entry_id}"), label,
              f"/api/journal/entries/{entry_id}")
        _bound(page)
        expect(page.get_by_test_id("journal-entry-body")).to_have_text("first thought, edited")
        assert _entries(data_dir, item)[0][1] == "first thought, edited"

        # Delete it: the dialog is recorded (G28); the entry and the count go.
        messages: list[str] = []

        def accept(dialog):
            messages.append(dialog.message)
            dialog.accept()

        page.once("dialog", accept)
        _send(page, page.locator(f"#entry-delete-{entry_id}"), label,
              f"/api/journal/entries/{entry_id}/delete")
        _bound(page)
        assert messages == ["Delete this entry?"]
        expect(page.locator(_ENTRY)).to_have_count(0)
        expect(read_delete).to_have_attribute("hx-confirm", "Delete this read?")
        assert _entries(data_dir, item) == []

        # An entry again; deleting the read names the count, and takes it along.
        _add_entry(page, label, item, body="second thought")
        expect(read_delete).to_have_attribute(
            "hx-confirm", "Delete this read and its 1 journal entry?")
        details = page.get_by_test_id("reading-history")
        if not details.evaluate("e => e.open"):
            _press(page.get_by_test_id("reading-history-summary"), label)
        messages.clear()
        page.once("dialog", accept)
        _send(page, read_delete, label, f"/reads/{read_id}/delete")
        assert messages == ["Delete this read and its 1 journal entry?"]
        assert _reads(data_dir, item) == []
        assert _entries(data_dir, item) == []
        expect(page.locator(_ENTRY)).to_have_count(0)

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


def test_a_keyboard_refusal_puts_focus_on_the_error(browser, live_server, setup_admin):
    """codex-D5: Enter on Save with nothing typed is refused inline, and
    keyboard focus lands on the refusal, not on <body>: the busy listener
    disabled Save before the swap, so htmx had no focused id to restore."""
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**_DESKTOP)
    try:
        page = _login(live_server, ctx, setup_admin)
        item = insert_item(data_dir, title="E2E Journal Keyboard Refusal",
                           reading_status="want_to_read", page_count=300)
        ids = [item]
        _open_item(page, base, "desktop", item)

        page.locator(f"#journal-save-{item}").focus()
        with page.expect_response(
            lambda r: r.url.endswith("/api/journal/entries") and r.request.method == "POST"
        ) as resp:
            page.keyboard.press("Enter")
        assert resp.value.status == 200
        error = page.get_by_test_id("journal-error")
        expect(error).to_have_text("Give progress, text, or both")
        _bound(page)
        expect(error).to_be_focused()
        # Shift+Tab leads straight back to Save.
        page.keyboard.press("Shift+Tab")
        expect(page.locator(f"#journal-save-{item}")).to_be_focused()
        assert _entries(data_dir, item) == []

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


def test_a_stale_tabs_read_delete_keeps_the_entry_and_asks_again(
        browser, live_server, setup_admin):
    """codex-D1: a tab drawn before another tab saved an entry still says
    "Delete this read?". Accepting it deletes nothing; the section comes back
    with the sentence, the fresh count on the focused Delete button, and the
    second, informed delete takes the read and its entry."""
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**_DESKTOP)
    try:
        old = _login(live_server, ctx, setup_admin)
        item = insert_item(data_dir, title="E2E Journal Stale Delete",
                           reading_status="want_to_read", page_count=300)
        ids = [item]
        _open_item(old, base, "desktop", item)
        read_id = _reads(data_dir, item)[0][0]
        if not old.get_by_test_id("reading-history").evaluate("e => e.open"):
            old.get_by_test_id("reading-history-summary").click()
        stale_button = old.locator(f"#read-delete-{read_id}")
        expect(stale_button).to_have_attribute("hx-confirm", "Delete this read?")

        new = attach_page_guard(ctx.new_page())
        new.goto(f"{base}/item/{item}")
        _bound(new)
        _add_entry(new, "desktop", item, body="written in the second tab")
        saved = _entries(data_dir, item)
        assert len(saved) == 1

        messages: list[str] = []

        def accept(dialog):
            messages.append(dialog.message)
            dialog.accept()

        old.once("dialog", accept)
        _send(old, stale_button, "desktop", f"/reads/{read_id}/delete")
        _bound(old)
        assert messages == ["Delete this read?"]
        assert _entries(data_dir, item) == saved
        assert len(_reads(data_dir, item)) == 1
        expect(old.get_by_test_id("read-delete-stale")).to_have_text(
            "This read's journal entries changed since you asked, so nothing was "
            "deleted. Check the count and delete again.")
        fresh = old.locator(f"#read-delete-{read_id}")
        expect(fresh).to_have_attribute("hx-confirm", "Delete this read and its 1 journal entry?")
        expect(fresh).to_be_focused()

        messages.clear()
        old.once("dialog", accept)
        _send(old, fresh, "desktop", f"/reads/{read_id}/delete")
        assert messages == ["Delete this read and its 1 journal entry?"]
        assert _reads(data_dir, item) == []
        assert _entries(data_dir, item) == []

        assert_page_quiet(old)
        assert_page_quiet(new)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


def test_a_late_home_save_leaves_another_cards_draft_open(browser, live_server, setup_admin):
    """codex-D4: save on one card, Cancel while the reply is held, open
    another card and type. The first reply's `journal-saved` names its item,
    so the second card's dialog and its draft stay put."""
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**_DESKTOP)
    try:
        page = _login(live_server, ctx, setup_admin)
        titles = ["E2E Journal Late First", "E2E Journal Late Second"]
        for title in titles:
            item = insert_item(data_dir, title=title, reading_status="want_to_read",
                               page_count=300)
            ids.append(item)
            page.goto(f"{base}/item/{item}")
            _bound(page)
            _send(page, _btn(page, "reading"), "desktop", "/reading-status")
            expect(page.get_by_test_id("journal-form")).to_be_visible()
        first, second = ids

        page.goto(f"{base}/")
        _bound(page)
        url = f"{base}/api/journal/entries"
        held = []
        page.route(url, lambda route: held.append((route, route.fetch())))
        dialog = _home_dialog_open(page)
        note = page.get_by_test_id("journal-update-body")

        _card(page, titles[0]).get_by_test_id("home-progress-update").click()
        page.get_by_test_id("journal-update-progress").fill("30")
        note.fill("first book was saved")
        page.get_by_test_id("journal-update-save").click()
        # The handler holds the reply; it has run once `held` has it.
        for _ in range(200):
            if held:
                break
            page.wait_for_timeout(25)
        assert held and held[0][1].status == 200
        dialog.get_by_role("button", name="Cancel").click()
        expect(dialog).not_to_be_visible()
        _card(page, titles[1]).get_by_test_id("home-progress-update").click()
        expect(dialog).to_be_visible()
        note.fill("second book draft")

        route, response = held[0]
        route.fulfill(response=response)
        page.unroute(url)
        # The first card's line swaps out of band: the reply has landed.
        expect(_card(page, titles[0]).get_by_test_id("home-progress")).to_have_text(
            "p. 30 of 300 · 10%")
        _bound(page)
        expect(dialog).to_be_visible()
        expect(note).to_have_value("second book draft")
        assert len(_entries(data_dir, first)) == 1
        assert _entries(data_dir, second) == []

        # The second card's own save still closes its dialog.
        _send(page, page.get_by_test_id("journal-update-save"), "desktop", "/api/journal/entries")
        expect(dialog).not_to_be_visible()
        assert [e[1] for e in _entries(data_dir, second)] == ["second book draft"]

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


def _card(page, title):
    return page.get_by_test_id("home-in-progress-card").filter(has_text=title)


def _home_dialog_open(page):
    return page.get_by_test_id("journal-update-dialog")


def _focus_update_by_tab(page, item):
    """Walk to the card's Update button with the Tab key."""
    page.get_by_test_id("home-in-progress-card").filter(has_text=item["title"]) \
        .locator("a").first.focus()
    for _ in range(8):
        page.keyboard.press("Tab")
        if page.evaluate(
            "(id) => document.activeElement.dataset.testid === 'home-progress-update'"
            " && document.activeElement.dataset.itemId === id", str(item["id"])):
            return
    raise AssertionError("Tab never reached the Update button")


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_home_strip_shows_progress_and_update_saves_it(
        browser, live_server, setup_admin, context_kwargs, label):
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        title = f"E2E Journal {label} Home"
        item = insert_item(data_dir, title=title, reading_status="want_to_read", page_count=200)
        ids = [item]
        page.goto(f"{base}/item/{item}")
        _bound(page)
        _send(page, _btn(page, "reading"), label, "/reading-status")
        expect(page.get_by_test_id("journal-form")).to_be_visible()

        page.goto(f"{base}/")
        page.wait_for_load_state("networkidle")
        card = _card(page, title)
        expect(card).to_have_count(1)
        progress = card.get_by_test_id("home-progress")
        expect(progress).to_have_text("No progress yet")
        update = card.get_by_test_id("home-progress-update")
        dialog = _home_dialog_open(page)
        unit = page.get_by_test_id("journal-update-unit")
        number = page.get_by_test_id("journal-update-progress")

        if label == "desktop":
            _focus_update_by_tab(page, {"id": item, "title": title})
            page.keyboard.press("Enter")
        else:
            update.tap()
        expect(dialog).to_be_visible()
        if label == "desktop":
            # Centred like the app's other modals, not hugging the corner.
            box = dialog.bounding_box()
            vp = page.viewport_size
            assert abs(box["x"] + box["width"] / 2 - vp["width"] / 2) < 20, box
            assert abs(box["y"] + box["height"] / 2 - vp["height"] / 2) < 20, box
        # The unit a note alone must not post is disabled until a number is
        # typed, and an option the item lacks is disabled, not hidden (T9).
        # Playwright's is_disabled() reads a natively disabled option as
        # enabled, so read the property.
        assert unit.evaluate("e => e.disabled") is True
        options = unit.evaluate(
            "e => Object.fromEntries([...e.options].map(o => [o.value, o.disabled]))")
        assert options == {"page": False, "minute": True, "percent": False}

        if label == "desktop":
            expect(number).to_be_focused()
            page.keyboard.type("40")
            assert unit.evaluate("e => e.disabled") is False
            with page.expect_response(
                lambda r: "/api/journal/entries" in r.url and r.request.method == "POST"
            ) as resp:
                page.keyboard.press("Enter")
            assert resp.value.status == 200
            expect(progress).to_have_text("p. 40 of 200 · 20%")
        else:
            number.fill("100")
            page.get_by_test_id("journal-update-body").fill("tapped note")
            _send(page, page.get_by_test_id("journal-update-save"), label, "/api/journal/entries")
            expect(progress).to_have_text("p. 100 of 200 · 50%")
        expect(dialog).not_to_be_visible()
        _bound(page)
        saved = _entries(data_dir, item)
        assert len(saved) == 1

        # An over-long note keeps the dialog open with the refusal; the line stays.
        _press(update, label)
        expect(dialog).to_be_visible()
        page.evaluate(
            "document.querySelector('[data-testid=\"journal-update-body\"]').removeAttribute('maxlength')")
        number.fill("150")
        page.get_by_test_id("journal-update-body").fill("y" * 5001)
        _send(page, page.get_by_test_id("journal-update-save"), label, "/api/journal/entries")
        expect(page.get_by_test_id("journal-update-error")).to_contain_text(_TOO_LONG)
        expect(dialog).to_be_visible()
        expect(progress).not_to_have_text("p. 150 of 200 · 75%")
        assert _entries(data_dir, item) == saved
        _press(dialog.get_by_role("button", name="Cancel"), label)
        expect(dialog).not_to_be_visible()

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


def _open_update(page, base, title, label):
    """Open Home's Update dialog for one card, with the note's length limit
    lifted so an over-long note reaches the server."""
    page.goto(f"{base}/")
    _bound(page)
    _press(_card(page, title).get_by_test_id("home-progress-update"), label)
    expect(_home_dialog_open(page)).to_be_visible()
    page.evaluate(
        "document.querySelector('[data-testid=\"journal-update-body\"]').removeAttribute('maxlength')")


@pytest.mark.parametrize("how", ["press", "enter_on_save", "enter_in_field"])
@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_a_home_refusal_puts_focus_where_the_reader_can_go_on(
        browser, live_server, setup_admin, context_kwargs, label, how):
    """The refusal is a 200, so the busy handler leaves focus on <body> after
    disabling Save. The dialog places it: the progress field when nothing was
    typed, else Save. Enter in a field never loses focus."""
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        title = f"E2E Journal Focus {label} {how}"
        item = insert_item(data_dir, title=title, reading_status="reading", page_count=200,
                           date_started=date.today().isoformat())  # dated: undated ones drop off a full strip
        ids.append(item)
        insert_read(data_dir, item)
        _open_update(page, base, title, label)
        dialog = _home_dialog_open(page)
        number = page.get_by_test_id("journal-update-progress")
        note = page.get_by_test_id("journal-update-body")
        save = page.get_by_test_id("journal-update-save")
        error = page.get_by_test_id("journal-update-error")

        def submit():
            # Start from an empty slot, so the text waited for is this reply's.
            error.evaluate("e => { e.textContent = ''; }")
            if how != "press":
                (save if how == "enter_on_save" else number).focus()
            with page.expect_response(
                lambda r: "/api/journal/entries" in r.url and r.request.method == "POST"
            ) as resp:
                if how == "press":
                    _press(save, label)
                else:
                    page.keyboard.press("Enter")
            assert resp.value.status == 200

        submit()
        expect(error).not_to_be_empty()
        expect(number).to_be_focused()

        note.fill("   ")
        submit()
        expect(error).not_to_be_empty()
        expect(number).to_be_focused()

        note.fill("y" * 5001)
        submit()
        expect(error).to_contain_text(_TOO_LONG)
        expect(number if how == "enter_in_field" else save).to_be_focused()
        expect(save).to_be_enabled()
        expect(note).to_have_value("y" * 5001)
        assert _entries(data_dir, item) == []

        # A save that works closes the dialog; the browser returns focus to
        # the button that opened it.
        note.fill("kept")
        submit()
        expect(dialog).not_to_be_visible()
        expect(_card(page, title).get_by_test_id("home-progress-update")).to_be_focused()
        assert [e[1] for e in _entries(data_dir, item)] == ["kept"]

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


def test_a_home_refusal_leaves_focus_the_reader_has_moved(browser, live_server, setup_admin):
    """The reader moves to the note while the reply is on its way: the refusal
    does not pull focus away from it."""
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**_DESKTOP)
    try:
        page = _login(live_server, ctx, setup_admin)
        title = "E2E Journal Focus Moved"
        item = insert_item(data_dir, title=title, reading_status="reading", page_count=200,
                           date_started=date.today().isoformat())  # dated: undated ones drop off a full strip
        ids.append(item)
        insert_read(data_dir, item)
        _open_update(page, base, title, "desktop")
        url = f"{base}/api/journal/entries"
        held = []
        page.route(url, lambda route: held.append((route, route.fetch())))
        note = page.get_by_test_id("journal-update-body")
        save = page.get_by_test_id("journal-update-save")

        save.click()
        for _ in range(200):
            if held:
                break
            page.wait_for_timeout(25)
        assert held and held[0][1].status == 200
        expect(save).to_be_disabled()
        note.focus()

        route, response = held[0]
        route.fulfill(response=response)
        page.unroute(url)
        expect(page.get_by_test_id("journal-update-error")).not_to_be_empty()
        # Enabled again: the busy handler has run. The dialog's step follows in
        # the same task, so focus is final by now.
        expect(save).to_be_enabled()
        expect(note).to_be_focused()

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


def _seed_home_cards(data_dir, ids, *titles):
    """One book with an open read per title. Dated, so a full strip keeps them."""
    for title in titles:
        item = insert_item(data_dir, title=title, reading_status="reading", page_count=200,
                           date_started=date.today().isoformat())
        ids.append(item)
        # Open, not the helper's finished read: the progress line reads open ones only.
        insert_read(data_dir, item, outcome=None, ended=None)


def _save_and_hold(page, base, label):
    """Press Save in the Update dialog and hold the server's reply. Returns a
    function that lets the reply through."""
    url = f"{base}/api/journal/entries"
    held = []
    page.route(url, lambda route: held.append((route, route.fetch())))
    _press(page.get_by_test_id("journal-update-save"), label)
    for _ in range(200):
        if held:
            break
        page.wait_for_timeout(25)
    assert held and held[0][1].status == 200
    expect(page.get_by_test_id("journal-update-save")).to_be_disabled()

    def release():
        route, response = held[0]
        route.fulfill(response=response)
        page.unroute(url)
    return release


def _reopen_update(page, title, label):
    """Escape the open dialog, then open it from a card without a page load."""
    dialog = _home_dialog_open(page)
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    _press(_card(page, title).get_by_test_id("home-progress-update"), label)
    expect(dialog).to_be_visible()


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_a_late_home_refusal_stays_out_of_another_cards_draft(
        browser, live_server, setup_admin, context_kwargs, label):
    """The first card's refusal lands after the reader went on to the second:
    it shows nothing there and takes neither text nor focus. The second card's
    own refusal still shows."""
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        titles = [f"E2E Journal Refused {label} First", f"E2E Journal Refused {label} Second"]
        _seed_home_cards(data_dir, ids, *titles)
        _open_update(page, base, titles[0], label)
        dialog = _home_dialog_open(page)
        note = page.get_by_test_id("journal-update-body")
        save = page.get_by_test_id("journal-update-save")
        error = page.get_by_test_id("journal-update-error")

        note.fill("y" * 5001)
        release = _save_and_hold(page, base, label)
        _reopen_update(page, titles[1], label)
        note.fill("second book draft")
        release()
        # Enabled again: the reply has landed, and any swap came before this.
        expect(save).to_be_enabled()
        _bound(page)
        assert error.text_content() == ""
        expect(dialog).to_be_visible()
        expect(note).to_have_value("second book draft")
        expect(note).to_be_focused()

        # A refusal of the draft on screen is still shown.
        note.fill("z" * 5001)
        _send(page, save, label, "/api/journal/entries")
        expect(error).to_contain_text(_TOO_LONG)
        _bound(page)
        expect(save).to_be_focused()
        assert [_entries(data_dir, i) for i in ids] == [[], []]

        assert_page_quiet(page)
        assert_page_clean(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_a_late_home_refusal_takes_no_focus_from_the_body(
        browser, live_server, setup_admin, context_kwargs, label):
    """The same late refusal with focus on <body>, the one place from which
    refused() would move it: focus stays there."""
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        titles = [f"E2E Journal Body {label} First", f"E2E Journal Body {label} Second"]
        _seed_home_cards(data_dir, ids, *titles)
        _open_update(page, base, titles[0], label)
        note = page.get_by_test_id("journal-update-body")

        note.fill("y" * 5001)
        release = _save_and_hold(page, base, label)
        _reopen_update(page, titles[1], label)
        note.fill("second book draft")
        page.evaluate("document.activeElement.blur()")
        active = "document.activeElement.dataset.testid || document.activeElement.tagName"
        assert page.evaluate(active) == "BODY"
        release()
        expect(page.get_by_test_id("journal-update-save")).to_be_enabled()
        _bound(page)
        assert page.evaluate(active) == "BODY"
        assert page.get_by_test_id("journal-update-error").text_content() == ""
        expect(_home_dialog_open(page)).to_be_visible()
        expect(note).to_have_value("second book draft")

        assert_page_quiet(page)
        assert_page_clean(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


@pytest.mark.parametrize("how", ["gone", "lost"])
@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_a_late_home_failure_takes_no_focus_from_the_body(
        browser, live_server, setup_admin, context_kwargs, label, how):
    """A failed reply: the busy handler puts focus back on Save, which by then
    is the second card's, so Enter would save that draft early."""
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        titles = [f"E2E Journal Failed {label} {how} First", f"E2E Journal Failed {label} {how} Second"]
        _seed_home_cards(data_dir, ids, *titles)
        _open_update(page, base, titles[0], label)
        note = page.get_by_test_id("journal-update-body")
        url = f"{base}/api/journal/entries"
        held = []
        page.route(url, lambda route: held.append(route))
        note.fill("first book note")
        _press(page.get_by_test_id("journal-update-save"), label)
        for _ in range(200):
            if held:
                break
            page.wait_for_timeout(25)
        assert held
        _reopen_update(page, titles[1], label)
        note.fill("second book draft")
        page.evaluate("document.activeElement.blur()")
        if how == "gone":
            held[0].fulfill(status=404, body="")
        else:
            held[0].abort("failed")
        page.unroute(url)
        expect(page.get_by_test_id("journal-update-save")).to_be_enabled()
        _bound(page)
        assert page.evaluate("document.activeElement.tagName") == "BODY"
        page.keyboard.press("Enter")
        page.wait_for_timeout(300)
        expect(_home_dialog_open(page)).to_be_visible()
        expect(note).to_have_value("second book draft")
        assert [_entries(data_dir, i) for i in ids] == [[], []]

        assert_page_clean(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_a_late_home_save_leaves_a_new_draft_for_the_same_card_open(
        browser, live_server, setup_admin, context_kwargs, label):
    """Save, Escape, then reopen the same card: the first save names this item
    too, but came from an earlier opening. Its progress line lands and the new
    draft stays."""
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        title = f"E2E Journal Reopened {label}"
        _seed_home_cards(data_dir, ids, title)
        _open_update(page, base, title, label)
        dialog = _home_dialog_open(page)
        note = page.get_by_test_id("journal-update-body")
        save = page.get_by_test_id("journal-update-save")

        page.get_by_test_id("journal-update-progress").fill("30")
        note.fill("first note")
        release = _save_and_hold(page, base, label)
        _reopen_update(page, title, label)
        note.fill("second note")
        release()
        # The line changes only when the save's reply is swapped.
        expect(_card(page, title).get_by_test_id("home-progress")).to_have_text(
            "p. 30 of 200 · 15%")
        _bound(page)
        expect(save).to_be_enabled()
        expect(note).to_be_focused()
        expect(dialog).to_be_visible()
        expect(note).to_have_value("second note")
        assert [e[1] for e in _entries(data_dir, ids[0])] == ["first note"]

        # The new draft's own save still closes the dialog.
        _send(page, save, label, "/api/journal/entries")
        expect(dialog).not_to_be_visible()
        _bound(page)
        assert [e[1] for e in _entries(data_dir, ids[0])] == ["first note", "second note"]

        assert_page_quiet(page)
        assert_page_clean(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


def _journal_rows(page):
    return page.get_by_test_id("journal-row")


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_journal_page_filters_and_pages(browser, live_server, setup_admin, context_kwargs, label):
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**context_kwargs)
    try:
        page = _login(live_server, ctx, setup_admin)
        item = insert_item(data_dir, title=f"E2E Journal {label} Page", reading_status="reading",
                           page_count=300)
        ids = [item]
        insert_read(data_dir, item)
        read_id = _reads(data_dir, item)[0][0]
        # Far-future dates sort ahead of anything else the shared server holds.
        start = date(2990, 1, 1)
        for n in range(31):
            insert_entry(data_dir, read_id, entered_on=(start + timedelta(days=n)).isoformat(),
                         body=f"{label} note {n}")
        insert_entry(data_dir, read_id, entered_on=(start - timedelta(days=1)).isoformat(),
                     kind="quote", body=f"{label} the quote", quote_ref="p. 9")
        conn = sqlite3.connect(_db(data_dir))
        try:
            total = conn.execute("SELECT COUNT(*) FROM reading_entries").fetchone()[0]
        finally:
            conn.close()
        assert total >= 32

        page.goto(f"{base}/journal")
        page.wait_for_load_state("networkidle")
        expect(_journal_rows(page)).to_have_count(30)
        # Newest first.
        assert page.get_by_test_id("journal-row-date").first.inner_text() == "2990-01-31"

        with page.expect_navigation():
            _press(page.get_by_test_id("journal-next"), label)
        assert "page=2" in page.url
        expect(_journal_rows(page)).to_have_count(total - 30)
        with page.expect_navigation():
            _press(page.get_by_test_id("journal-prev"), label)
        expect(_journal_rows(page)).to_have_count(30)

        with page.expect_navigation():
            _press(page.get_by_test_id("journal-filter-quote"), label)
        assert "kind=quote" in page.url
        expect(page.get_by_test_id("journal-filter-quote")).to_have_attribute("aria-current", "page")
        rows = _journal_rows(page)
        expect(rows.filter(has_text=f"{label} the quote")).to_have_count(1)
        expect(rows.filter(has_text=f"{label} note")).to_have_count(0)
        with page.expect_navigation():
            _press(page.get_by_test_id("journal-filter-note"), label)
        assert "kind=note" in page.url
        expect(_journal_rows(page).filter(has_text=f"{label} the quote")).to_have_count(0)
        expect(_journal_rows(page).filter(has_text=f"{label} note 30")).to_have_count(1)
        with page.expect_navigation():
            _press(page.get_by_test_id("journal-filter-all"), label)
        expect(_journal_rows(page)).to_have_count(30)

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


def test_a_5000_character_unbroken_entry_never_widens_the_page(browser, live_server, setup_admin):
    """G195: the longest body and reference wrap on the item page and on
    /journal, at phone and desktop widths."""
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    body, ref = "W" * 5000, "R" * 200
    ctx = browser.new_context(**_DESKTOP)
    try:
        page = _login(live_server, ctx, setup_admin)
        item = insert_item(data_dir, title="E2E Journal Wrap", reading_status="reading",
                           page_count=300)
        ids = [item]
        insert_read(data_dir, item)
        read_id = _reads(data_dir, item)[0][0]
        insert_entry(data_dir, read_id, entered_on="2990-06-01", kind="quote", body=body,
                     quote_ref=ref)
        for width in (390, 1280):
            page.set_viewport_size({"width": width, "height": 844})
            for path, body_id, ref_id in (
                    (f"/item/{item}", "journal-entry-body", "journal-entry-ref"),
                    ("/journal", "journal-row-body", "journal-row-ref")):
                page.goto(f"{base}{path}")
                page.wait_for_load_state("networkidle")
                page.evaluate("document.querySelectorAll('[data-testid=\"journal-read\"]')"
                              ".forEach(d => { d.open = true })")
                expect(page.get_by_test_id(body_id).filter(has_text=body[:40])).to_have_count(1)
                expect(page.get_by_test_id(ref_id).filter(has_text=ref[:40])).to_have_count(1)
                scroll, client = page.evaluate(
                    "[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
                assert scroll <= client, (path, width, scroll, client)
        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)


def test_new_journal_controls_are_touch_sized_on_a_phone(browser, live_server, setup_admin):
    """Every new control is at least 32 px high where a thumb presses it."""
    data_dir, base = live_server["data_dir"], live_server["url"]
    ids: list[int] = []
    ctx = browser.new_context(**_MOBILE)
    try:
        page = _login(live_server, ctx, setup_admin)
        title = "E2E Journal Touch"
        item = insert_item(data_dir, title=title, reading_status="reading", page_count=300)
        ids = [item]
        insert_read(data_dir, item, outcome="finished")
        read_id = _reads(data_dir, item)[0][0]
        insert_entry(data_dir, read_id, entered_on="2990-07-01", body="a note")

        def too_short(page, selectors):
            """Each selector must match a rendered element (codex-D6): a
            selector that finds nothing, or nothing with a box, is a
            control this test no longer measures, not a pass."""
            short = {}
            for sel in selectors:
                loc = page.locator(sel)
                boxes = [loc.nth(i).bounding_box() for i in range(loc.count())]
                assert any(box is not None for box in boxes), f"nothing rendered for {sel}"
                for i, box in enumerate(boxes):
                    if box is not None and box["height"] < 32:
                        short[f"{sel}[{i}]"] = round(box["height"], 1)
            return short

        # Item page: form controls, the entry's Edit / Save / Delete.
        page.goto(f"{base}/item/{item}")
        page.wait_for_load_state("networkidle")
        page.evaluate("document.querySelectorAll('[data-testid=\"journal-read\"], "
                      "[data-testid=\"journal-entry-edit\"]').forEach(d => { d.open = true })")
        item_page = too_short(page, [
            "#journal-date-new", "#journal-progress-new", "#journal-unit-new",
            "#journal-body-new", "#journal-ref-new", '[data-testid="journal-save"]',
            '[data-testid="journal-entry-edit"] summary', '[data-testid="journal-entry-save"]',
            '[data-testid="journal-entry-delete"]'])
        # Home: the Update button and the dialog's controls.
        page.goto(f"{base}/")
        page.wait_for_load_state("networkidle")
        update = _card(page, title).get_by_test_id("home-progress-update")
        home = too_short(page, [f'[data-testid="home-progress-update"][data-item-id="{item}"]'])
        update.tap()
        expect(_home_dialog_open(page)).to_be_visible()
        home.update(too_short(page, [
            '[data-testid="journal-update-progress"]', '[data-testid="journal-update-unit"]',
            '[data-testid="journal-update-body"]', '[data-testid="journal-update-save"]',
            '[data-testid="journal-update-cancel"]']))
        # /journal: filter links.
        page.goto(f"{base}/journal")
        page.wait_for_load_state("networkidle")
        journal = too_short(page, ['[data-testid^="journal-filter-"]'])
        assert (item_page, home, journal) == ({}, {}, {})

        assert_page_quiet(page)
    finally:
        ctx.close()
        _cleanup(data_dir, ids)
