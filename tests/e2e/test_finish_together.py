"""Record a finish for several people, in a real browser (shared reading sessions, T9).

A member of library 1, one reader they look after and a book are seeded into
the live server's database with fresh names (G253, G34). The member records a
finish from the item page, by pointer and by keyboard alone, is refused for
nobody ticked and for a future date, and records again for a second session.

The Stats test boots its own server, because Stats counts the whole library
(G34): a shared finish leaves an adult's goal and year bar alone until the
Count books read together box is ticked, and counts for the reader from the
start. Cleanup deletes on a raw connection, where nothing cascades (G149).
"""

import uuid
from datetime import date, timedelta

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
    scoped_connect,
)

pytestmark = pytest.mark.e2e

PASSWORD = "Finish-e2e-pass-1"
DESKTOP = {"width": 1280, "height": 800}
VIEWPORTS = [
    pytest.param(DESKTOP, id="desktop"),
    pytest.param({"width": 390, "height": 844}, id="mobile"),
]
_SHARED_URL = "**/api/stats/count-shared-reads"


# --- seeding and cleanup ------------------------------------------------------


def _query(data_dir, sql, params=()):
    conn = scoped_connect(data_dir / "shelf.db", household_id=1)
    try:
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def _add_reader(data_dir, name, guardian_id):
    """A managed reader of library 1 that `guardian_id` looks after."""
    conn = scoped_connect(data_dir / "shelf.db", household_id=1)
    try:
        reader_id = conn.execute(
            "INSERT INTO users (username, password, display_name, role, managed) "
            "VALUES (?, 'no-login', ?, 'viewer', 1) RETURNING id",
            (f"~reader-{uuid.uuid4().hex[:16]}", name)).fetchone()[0]
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'viewer')",
                     (reader_id,))
        conn.execute("INSERT INTO reader_guardians (reader_id, guardian_id, household_id) VALUES (?, ?, 1)",
                     (reader_id, guardian_id))
        conn.commit()
        return reader_id
    finally:
        conn.close()


def _reads(data_dir, item_id, user_id):
    """`(outcome, shared, ended day)` for each read, oldest first."""
    return [tuple(r) for r in _query(
        data_dir,
        "SELECT outcome, shared, substr(ended_at, 1, 10) FROM user_reads "
        "WHERE item_id = ? AND user_id = ? ORDER BY id", (item_id, user_id))]


def _delete_world(data_dir, user_ids, item_ids):
    conn = scoped_connect(data_dir / "shelf.db", household_id=1)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        columns = {t: {c[1] for c in conn.execute(f'PRAGMA table_info("{t}")')} for t in tables}
        for uid in user_ids:
            conn.execute("DELETE FROM reader_guardians WHERE reader_id = ? OR guardian_id = ?", (uid, uid))
        for column, ids in (("user_id", user_ids), ("item_id", item_ids)):
            for table in (t for t in tables if column in columns[t]):
                for value in ids:
                    conn.execute(f'DELETE FROM "{table}" WHERE {column} = ?', (value,))
        for item_id in item_ids:
            conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        for uid in user_ids:
            conn.execute("DELETE FROM users WHERE id = ?", (uid,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def make_world(live_server, setup_admin):
    """Build a member of library 1, one reader of theirs, a book and a film."""
    from app.auth import hash_password

    data_dir = live_server["data_dir"]
    made = []

    def make(reader_name=None):
        tag = uuid.uuid4().hex[:8]
        w = {"data_dir": data_dir, "creds": {"username": f"finisher_{tag}", "password": PASSWORD},
             "display": f"Fay {tag}", "reader": reader_name(tag) if reader_name else f"Remy {tag}"}
        conn = scoped_connect(data_dir / "shelf.db", household_id=1)
        try:
            w["member_id"] = conn.execute(
                "INSERT INTO users (username, password, display_name, role) "
                "VALUES (?, ?, ?, 'editor') RETURNING id",
                (w["creds"]["username"], hash_password(PASSWORD), w["display"])).fetchone()[0]
            conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'member')",
                         (w["member_id"],))
            for key, media_type in (("book_id", "book"), ("film_id", "dvd")):
                w[key] = conn.execute(
                    "INSERT INTO items (title, media_type, source, household_id) "
                    "VALUES (?, ?, 'test', 1) RETURNING id",
                    (f"Finish E2E {media_type} {tag}", media_type)).fetchone()[0]
            conn.commit()
        finally:
            conn.close()
        w["reader_id"] = _add_reader(data_dir, w["reader"], w["member_id"])
        made.append(w)
        return w

    yield make
    for w in made:
        _delete_world(data_dir, [w["member_id"], w["reader_id"]], [w["book_id"], w["film_id"]])


# --- browser helpers ----------------------------------------------------------


def _login(browser, base, creds, viewport):
    ctx = browser.new_context(viewport=viewport)
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{base}/login")
    page.fill("input[name=username]", creds["username"])
    page.fill("input[name=password]", creds["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/", timeout=10_000)
    return ctx, page


def _bound(page):
    """htmx has bound what it just swapped in (G189)."""
    expect(page.locator(".htmx-added")).to_have_count(0)


def _fits(page):
    return page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")


def _is_finish(r):
    return r.url.split("?")[0].endswith("/finish") and r.request.method == "POST"


def _submit(page, act):
    """Run `act`, which sends the form, and wait for the new section to be bound."""
    page.get_by_test_id("finish-form").evaluate("node => node.setAttribute('data-sent', '')")
    with page.expect_response(_is_finish) as resp:
        act()
    assert resp.value.status == 200
    # The old form is gone, so what is read next is the reply's.
    expect(page.locator('[data-testid="finish-form"][data-sent]')).to_have_count(0)
    _bound(page)


def _record(page):
    _submit(page, lambda: page.get_by_test_id("finish-submit").click())


def _open_panel(page):
    page.get_by_test_id("finish-summary").click()
    expect(page.get_by_test_id("finish-form")).to_be_visible()


def _box(page, w, who):
    return page.locator(f"#finish-who-{w['book_id']}-{w[who]}")


def _toast(page):
    return page.locator("#toast-container")


def _expect_recorded(page, w, sessions):
    """The reply to a success: the toast, the panel closed with its summary
    focused, and the history open with a Together mark on each read."""
    toast = _toast(page).get_by_text("Finish recorded for").last
    expect(toast).to_contain_text(w["reader"])
    expect(toast).to_contain_text(w["display"])
    expect(page.get_by_test_id("finish-panel")).not_to_have_attribute("open", "")
    expect(page.get_by_test_id("finish-summary")).to_be_focused()
    expect(page.get_by_test_id("finish-error")).to_have_count(0)
    expect(page.get_by_test_id("reading-history")).to_have_attribute("open", "")
    expect(page.get_by_test_id("read-row")).to_have_count(sessions)
    expect(page.get_by_test_id("read-together")).to_have_count(sessions)
    expect(page.get_by_test_id("read-together").first).to_be_visible()
    expect(page.get_by_test_id("read-together").first).to_have_text("Together")


def _expect_stored(w, sessions, day=None):
    day = day or date.today().isoformat()
    for who in ("member_id", "reader_id"):
        assert _reads(w["data_dir"], w["book_id"], w[who]) == [("finished", 1, day)] * sessions


def _tab_to(page, element_id):
    for _ in range(120):
        page.keyboard.press("Tab")
        if page.evaluate("() => document.activeElement && document.activeElement.id") == element_id:
            return
    raise AssertionError(f"Tab never reached #{element_id}")


# --- the item page ------------------------------------------------------------


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_a_finish_for_both_records_twice_for_two_sessions(live_server, browser, make_world, viewport):
    base = live_server["url"]
    w = make_world()
    ctx, page = _login(browser, base, w["creds"], viewport)
    try:
        page.goto(f"{base}/item/{w['book_id']}")
        _open_panel(page)
        # The person and their only reader start ticked, read together, today.
        expect(_box(page, w, "member_id")).to_be_checked()
        expect(_box(page, w, "reader_id")).to_be_checked()
        expect(page.locator(f"#finish-how-together-{w['book_id']}")).to_be_checked()
        expect(page.locator(f"#finish-ended-{w['book_id']}")).to_have_value(date.today().isoformat())
        assert _fits(page)

        _record(page)
        _expect_recorded(page, w, 1)
        _expect_stored(w, 1)
        assert _fits(page)

        _open_panel(page)
        _record(page)
        _expect_recorded(page, w, 2)
        _expect_stored(w, 2)
        assert_page_quiet(page)
    finally:
        ctx.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_a_finish_recorded_by_keyboard_alone(live_server, browser, make_world, viewport):
    base = live_server["url"]
    w = make_world()
    item = w["book_id"]
    ctx, page = _login(browser, base, w["creds"], viewport)
    try:
        page.goto(f"{base}/item/{item}")
        page.wait_for_load_state("networkidle")
        _tab_to(page, f"finish-summary-{item}")
        page.keyboard.press("Enter")
        expect(page.get_by_test_id("finish-form")).to_be_visible()

        reader_box = _box(page, w, "reader_id")
        _tab_to(page, f"finish-who-{item}-{w['reader_id']}")
        page.keyboard.press("Space")
        expect(reader_box).not_to_be_checked()
        page.keyboard.press("Space")
        expect(reader_box).to_be_checked()

        _tab_to(page, f"finish-how-together-{item}")
        page.keyboard.press("ArrowRight")
        expect(page.locator(f"#finish-how-own-{item}")).to_be_checked()
        page.keyboard.press("ArrowLeft")
        expect(page.locator(f"#finish-how-together-{item}")).to_be_checked()

        _tab_to(page, f"finish-submit-{item}")
        _submit(page, lambda: page.keyboard.press("Enter"))
        _expect_recorded(page, w, 1)

        # Focus is on the summary, so the second session needs no pointer either.
        page.keyboard.press("Enter")
        expect(page.get_by_test_id("finish-form")).to_be_visible()
        _tab_to(page, f"finish-submit-{item}")
        _submit(page, lambda: page.keyboard.press("Space"))
        _expect_recorded(page, w, 2)
        _expect_stored(w, 2)
        assert_page_quiet(page)
    finally:
        ctx.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_a_refusal_keeps_the_choices_and_correcting_it_records(live_server, browser, make_world, viewport):
    base = live_server["url"]
    w = make_world()
    item = w["book_id"]
    today = date.today()
    ctx, page = _login(browser, base, w["creds"], viewport)
    try:
        page.goto(f"{base}/item/{item}")
        _open_panel(page)
        member_box, reader_box = _box(page, w, "member_id"), _box(page, w, "reader_id")
        own = page.locator(f"#finish-how-own-{item}")
        ended = page.locator(f"#finish-ended-{item}")
        error = page.get_by_test_id("finish-error")

        # Nobody ticked.
        member_box.uncheck()
        reader_box.uncheck()
        own.check()
        _record(page)
        expect(error).to_have_text("Tick at least one person")
        expect(page.locator("fieldset").filter(has=member_box).get_by_test_id("finish-error")).to_be_visible()
        expect(page.get_by_test_id("finish-panel")).to_have_attribute("open", "")
        expect(member_box).not_to_be_checked()
        expect(reader_box).not_to_be_checked()
        expect(own).to_be_checked()
        expect(member_box).to_be_focused()

        # A future date, typed key by key (G270).
        member_box.check()
        reader_box.check()
        page.locator(f"#finish-how-together-{item}").check()
        tomorrow = today + timedelta(days=1)
        ended.focus()
        page.keyboard.type(tomorrow.strftime("%m%d%Y"))
        expect(ended).to_have_value(tomorrow.isoformat())
        _record(page)
        expect(error).to_have_text("The date cannot be in the future")
        expect(ended).to_have_attribute("aria-invalid", "true")
        expect(ended).to_have_attribute("aria-describedby", f"finish-error-{item}")
        expect(ended).to_be_focused()
        expect(ended).to_have_value(tomorrow.isoformat())
        expect(member_box).to_be_checked()
        expect(reader_box).to_be_checked()
        assert _fits(page)
        for who in ("member_id", "reader_id"):
            assert _reads(w["data_dir"], item, w[who]) == []

        # Corrected, it records.
        yesterday = today - timedelta(days=1)
        ended.focus()
        page.keyboard.type(yesterday.strftime("%m%d%Y"))
        expect(ended).to_have_value(yesterday.isoformat())
        _record(page)
        _expect_recorded(page, w, 1)
        _expect_stored(w, 1, yesterday.isoformat())
        assert_page_quiet(page)
    finally:
        ctx.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_a_long_nickname_does_not_widen_the_page(live_server, browser, make_world, viewport):
    base = live_server["url"]
    w = make_world(lambda tag: "W" * 32 + tag)
    assert len(w["reader"]) == 40
    ctx, page = _login(browser, base, w["creds"], viewport)
    try:
        page.goto(f"{base}/item/{w['book_id']}")
        _open_panel(page)
        expect(page.get_by_test_id("finish-form")).to_contain_text(w["reader"])
        assert _fits(page)
        _record(page)
        _expect_recorded(page, w, 1)
        assert _fits(page)
        assert_page_quiet(page)
    finally:
        ctx.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_a_film_offers_no_panel(live_server, browser, make_world, viewport):
    base = live_server["url"]
    w = make_world()
    ctx, page = _login(browser, base, w["creds"], viewport)
    try:
        # The same person is offered it on a book.
        page.goto(f"{base}/item/{w['book_id']}")
        expect(page.get_by_test_id("finish-panel")).to_have_count(1)
        page.goto(f"{base}/item/{w['film_id']}")
        expect(page.locator("#reading-status-section")).to_be_visible()
        expect(page.get_by_test_id("finish-panel")).to_have_count(0)
        assert_page_quiet(page)
    finally:
        ctx.close()


# --- Stats --------------------------------------------------------------------


def _expect_counted(page, count):
    """The goal card, the year's bar and the Finished in tile all say `count`."""
    year = date.today().year
    expect(page.get_by_test_id("reading-goal-progress")).to_have_text(f"{count} of 5 books in {year}")
    expect(page.locator('[data-testid="chart-read"] svg title')).to_have_text(f"{year}: {count}")
    expect(page.get_by_test_id("stats-finished-year")).to_contain_text(f"{count} read")


def _set_goal(page):
    page.locator("#reading-goal-input").fill("5")
    with page.expect_response(
            lambda r: r.url.endswith("/api/stats/reading-goal") and r.request.method == "POST"):
        page.locator("#reading-goal-save").click()
    expect(page.get_by_test_id("reading-goal-progress")).to_be_visible()
    _bound(page)


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_the_switch_moves_the_goal_and_the_bar_together(server_factory, browser, viewport):
    server = server_factory()
    base, data_dir = server["url"], server["data_dir"]
    credentials = _run_setup_wizard(browser, base)
    admin_id = _query(data_dir, "SELECT id FROM users WHERE username = ?", (credentials["username"],))[0][0]
    reader_id = _add_reader(data_dir, "Stats Reader", admin_id)
    alone = insert_item(data_dir, title="Read Alone", isbn=None, owned=1)
    together = insert_item(data_dir, title="Read Together", isbn=None, owned=1)
    ctx, page = _login(browser, base, credentials, viewport)
    try:
        # One book the adult finished alone, so there is a number to leave alone.
        page.goto(f"{base}/item/{alone}")
        with page.expect_response(lambda r: "/reading-status" in r.url and r.request.method == "POST"):
            page.locator('#reading-status-section button[hx-vals=\'{"status":"read"}\']').click()
        _bound(page)
        page.goto(f"{base}/stats")
        _set_goal(page)
        _expect_counted(page, 1)
        box = page.get_by_test_id("reading-goal-shared")
        expect(box).to_have_count(0)  # no shared read yet, nothing to choose

        page.goto(f"{base}/item/{together}")
        _open_panel(page)
        _record(page)
        expect(page.get_by_test_id("read-together")).to_have_count(1)

        page.goto(f"{base}/stats")
        expect(box).not_to_be_checked()
        _expect_counted(page, 1)

        # Ticking reloads the page: goal and bar both rise by one.
        # By keyboard, so the box must have the focus again after it.
        page.locator("#reading-goal-save").focus()
        for _ in range(4):
            page.keyboard.press("Tab")
            if page.evaluate("document.activeElement.id") == "reading-goal-shared":
                break
        expect(box).to_be_focused()
        with page.expect_navigation():
            page.keyboard.press("Space")
        expect(_toast(page)).to_contain_text("Setting saved")
        expect(box).to_be_checked()
        expect(box).to_be_focused()
        _expect_counted(page, 2)
        # Once only: the next reload moves no focus.
        page.reload()
        page.wait_for_load_state("networkidle")
        assert page.evaluate("document.activeElement.tagName") == "BODY"
        assert _fits(page)

        with page.expect_navigation():
            box.click()
        expect(box).not_to_be_checked()
        _expect_counted(page, 1)

        # Changed twice with the first request held: the newest choice wins (G261).
        held = []

        def hold_first(route):
            if held:
                route.continue_()
            else:
                held.append(route)

        page.route(_SHARED_URL, hold_first)
        box.click()
        expect(box).to_be_checked()
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(50)
        assert held, "the first change sent nothing"
        with page.expect_navigation():
            box.click()
        page.unroute(_SHARED_URL)
        expect(box).not_to_be_checked()
        _expect_counted(page, 1)

        # The reader counts it from the start, with the box already ticked.
        page.goto(f"{base}/")
        page.get_by_test_id("account-menu-button").click()
        with page.expect_navigation(url=f"{base}/"):
            page.locator(f'[data-testid="reading-as-option"][data-reader-id="{reader_id}"]').click()
        page.goto(f"{base}/stats")
        expect(page.get_by_test_id("reading-as-banner")).to_be_visible()
        expect(box).to_be_checked()
        _set_goal(page)
        _expect_counted(page, 1)
        assert_page_quiet(page)
    finally:
        ctx.close()
