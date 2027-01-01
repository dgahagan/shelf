"""Managed readers and Reading as, in a real browser (managed readers, T11).

A member of library 1 is seeded straight into the live server's database
through `scoped_connect` (G175), with one book. The member creates a reader on
`/library/readers`, switches to it from the account menu, marks the book read,
and switches back: each person's status stays their own. A tab left open
across a switch reloads when it is shown again, and a write from a page drawn
for the other person is refused and writes nothing (triage codex-R3). The
library's owner promotes a reader from the Sharing page while reading as it;
the reload that answers the promotion has no banner and lists the new account
under Members, and that account signs in to find its history. A 40-character
unbroken name never widens the page (G195, codex-R9).

The shared session server already holds what earlier files left (G253, G34),
so every name carries a fresh tag and every assertion is on this file's own
rows. Pages are checked with `assert_page_quiet` (G168), reading the guard's
own lists (G224); a page that must show an expected 409 is checked against
those same lists for exactly that one error. Cleanup deletes on a raw
connection, where foreign keys are off and nothing cascades (G149), so it
deletes every row that names the people and the book.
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

PASSWORD = "Readers-e2e-pass-1"
DESKTOP = {"width": 1280, "height": 800}
VIEWPORTS = [
    pytest.param(DESKTOP, id="desktop"),
    pytest.param({"width": 390, "height": 844}, id="mobile"),
]
REFUSAL = ("This page is open for another person or library. Nothing was saved. "
           "Reload the page to go on as you are now.")


# --- seeding and cleanup ------------------------------------------------------


def _tables_with(conn, column):
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return [t for t in tables if any(c[1] == column for c in conn.execute(f'PRAGMA table_info("{t}")'))]


@pytest.fixture
def world(live_server, setup_admin):
    """A member of library 1 and one book; removes them and every reader this test names."""
    from app.auth import hash_password

    tag = uuid.uuid4().hex[:8]
    db_path = live_server["data_dir"] / "shelf.db"
    creds = {"username": f"guardian_{tag}", "password": PASSWORD}
    display = f"Gwen {tag}"
    title = f"Readers E2E Book {tag}"
    conn = scoped_connect(db_path, household_id=1)
    try:
        member_id = conn.execute(
            "INSERT INTO users (username, password, display_name, role) VALUES (?, ?, ?, 'editor') RETURNING id",
            (creds["username"], hash_password(PASSWORD), display)).fetchone()[0]
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'member')",
                     (member_id,))
        item_id = conn.execute(
            "INSERT INTO items (title, media_type, source, household_id) VALUES (?, 'book', 'test', 1) RETURNING id",
            (title,)).fetchone()[0]
        # The member's own status, so "unchanged" has something to keep.
        conn.execute("INSERT INTO user_item_state (user_id, item_id, reading_status) VALUES (?, ?, 'want_to_read')",
                     (member_id, item_id))
        admin_id = conn.execute("SELECT id FROM users WHERE username = ?",
                                (setup_admin["username"],)).fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    w = {"tag": tag, "creds": creds, "display": display, "member_id": member_id, "admin_id": admin_id,
         "item_id": item_id, "title": title, "reader_names": [], "data_dir": live_server["data_dir"]}
    yield w
    conn = scoped_connect(db_path, household_id=1)
    try:
        user_ids = [member_id]
        for name in w["reader_names"]:
            user_ids += [r[0] for r in conn.execute("SELECT id FROM users WHERE display_name = ?", (name,))]
        for uid in user_ids:
            conn.execute("DELETE FROM reader_guardians WHERE reader_id = ? OR guardian_id = ?", (uid, uid))
            for table in _tables_with(conn, "user_id"):
                conn.execute(f'DELETE FROM "{table}" WHERE user_id = ?', (uid,))
        for table in _tables_with(conn, "item_id"):
            conn.execute(f'DELETE FROM "{table}" WHERE item_id = ?', (item_id,))
        conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        for uid in user_ids:
            conn.execute("DELETE FROM users WHERE id = ?", (uid,))
        conn.commit()
    finally:
        conn.close()


# --- browser helpers ------------------------------------------------------------


def _login(browser, base, creds, viewport=DESKTOP):
    ctx = browser.new_context(viewport=viewport)
    page = attach_page_guard(ctx.new_page())
    _sign_in(page, base, creds)
    return ctx, page


def _sign_in(page, base, creds):
    page.goto(f"{base}/login")
    page.fill("input[name=username]", creds["username"])
    page.fill("input[name=password]", creds["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/", timeout=10_000)


def _create_reader(page, base, world, name, path="/library/readers"):
    """Create a reader from the Readers card; the answer reloads the page (HX-Refresh)."""
    world["reader_names"].append(name)
    page.goto(f"{base}{path}")
    page.get_by_test_id("readers-create-name").fill(name)
    with page.expect_navigation():
        page.get_by_test_id("readers-create").click()
    row = _reader_row(page, name)
    expect(row).to_have_count(1)
    return int(row.get_attribute("data-reader-id"))


def _reader_row(page, name):
    return page.get_by_test_id("reader").filter(
        has=page.get_by_test_id("reader-name").filter(has_text=re.compile(f"^{re.escape(name)}$")))


def _switch_to(page, base, reader_id):
    """Pick a reader in the account menu: a plain form POST, 303 to Home."""
    page.get_by_test_id("account-menu-button").click()
    option = page.locator(f'[data-testid="reading-as-option"][data-reader-id="{reader_id}"]')
    expect(option).to_be_visible()
    with page.expect_navigation(url=f"{base}/"):
        option.click()


def _back_to_me(page, base):
    with page.expect_navigation(url=f"{base}/"):
        page.get_by_test_id("reading-as-back").click()
    expect(page.get_by_test_id("reading-as-banner")).to_have_count(0)


def _status_btn(page, status):
    return page.locator(f'#reading-status-section button[hx-vals=\'{{"status":"{status}"}}\']')


def _expect_active(page, status, active=True):
    """The item page's status button for `status` is drawn as the active one, or not."""
    word = {"want_to_read": "text-shelf-warning", "read": "text-shelf-success"}[status]
    pattern = re.compile(rf"(^|\s){re.escape(word)}(\s|$)")
    btn = _status_btn(page, status)
    if active:
        expect(btn).to_have_class(pattern)
    else:
        expect(btn).not_to_have_class(pattern)


def _mark_read(page):
    with page.expect_response(lambda r: "/reading-status" in r.url and r.request.method == "POST") as resp:
        _status_btn(page, "read").click()
    assert resp.value.status == 200
    _expect_active(page, "read")
    expect(page.locator(".htmx-added")).to_have_count(0)  # bound before anything acts on it (G189)


def _status(world, user_id):
    return personal_state(world["data_dir"], world["item_id"], user_id)["reading_status"]


def _fits(page):
    return page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")


def _only_errors(page, needle):
    """The guard's own lists (G224): no 5xx, and every console error is the expected `needle` one."""
    page.wait_for_timeout(250)
    console = getattr(page, _CONSOLE_ERRORS_ATTR)
    assert getattr(page, _SERVER_ERRORS_ATTR) == []
    assert len(console) == 1 and needle in console[0], console


# --- tests ----------------------------------------------------------------------


def test_a_member_creates_a_reader_and_records_for_them(live_server, browser, setup_admin, world):
    base = live_server["url"]
    name = f"Rosa {world['tag']}"
    ctx, page = _login(browser, base, world["creds"])
    owner_ctx, owner = _login(browser, base, setup_admin)
    try:
        reader_id = _create_reader(page, base, world, name)
        row = _reader_row(page, name)
        guardian = row.get_by_test_id("reader-guardian")
        expect(guardian).to_have_count(1)
        expect(guardian).to_have_attribute("data-user-id", str(world["member_id"]))
        expect(guardian).to_contain_text(world["display"])
        expect(page.get_by_test_id("reading-as-banner")).to_have_count(0)

        # A reader is not a member: the owner's Members list leaves it out.
        owner.goto(f"{base}/library/sharing")
        members = owner.get_by_test_id("sharing-members-card")
        expect(members).to_contain_text(world["display"])
        expect(members).not_to_contain_text(name)

        # Straight from the reloaded Readers page, with no navigation between.
        _switch_to(page, base, reader_id)
        banner = page.get_by_test_id("reading-as-banner")
        expect(page.get_by_test_id("reading-as-name")).to_have_text(f"Reading as {name}")
        page.goto(f"{base}/browse")
        expect(banner).to_be_visible()
        page.goto(f"{base}/item/{world['item_id']}")
        expect(banner).to_be_visible()
        expect(page.get_by_test_id("reading-as-name")).to_have_text(f"Reading as {name}")
        _expect_active(page, "want_to_read", active=False)  # the reader's own, empty, status
        _mark_read(page)
        assert _status(world, reader_id) == "read"
        assert _status(world, world["member_id"]) == "want_to_read"

        # Back to me: my own status is what it was.
        _back_to_me(page, base)
        page.goto(f"{base}/item/{world['item_id']}")
        _expect_active(page, "want_to_read")
        _expect_active(page, "read", active=False)

        # Switch again: the reader's is still read.
        _switch_to(page, base, reader_id)
        page.goto(f"{base}/item/{world['item_id']}")
        expect(banner).to_be_visible()
        _expect_active(page, "read")
        _back_to_me(page, base)
        assert _status(world, reader_id) == "read"
        assert _status(world, world["member_id"]) == "want_to_read"

        assert_page_quiet(page)
        assert_page_quiet(owner)
    finally:
        ctx.close()
        owner_ctx.close()


def test_a_tab_left_open_reloads_with_the_banner_when_shown(live_server, browser, world):
    base = live_server["url"]
    name = f"Theo {world['tag']}"
    ctx, page_b = _login(browser, base, world["creds"])
    page_a = attach_page_guard(ctx.new_page())
    try:
        reader_id = _create_reader(page_b, base, world, name)
        page_a.goto(f"{base}/browse")
        page_a.wait_for_load_state("networkidle")
        expect(page_a.get_by_test_id("reading-as-banner")).to_have_count(0)
        assert page_a.locator('meta[name="shelf-reading-as"]').get_attribute("content") == ""

        _switch_to(page_b, base, reader_id)
        expect(page_b.get_by_test_id("reading-as-banner")).to_be_visible()

        # Showing the first tab again reloads it, for the reader now named by the cookie.
        with page_a.expect_navigation(url=f"{base}/browse"):
            page_a.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        expect(page_a.get_by_test_id("reading-as-banner")).to_be_visible()
        expect(page_a.get_by_test_id("reading-as-name")).to_have_text(f"Reading as {name}")
        assert page_a.locator('meta[name="shelf-reading-as"]').get_attribute("content") == str(reader_id)
        expect(page_a.locator("#toast-container")).to_have_text(
            "“Reading as” was changed in another tab, so this page was loaded again.")

        _back_to_me(page_b, base)
        assert_page_quiet(page_a)
        assert_page_quiet(page_b)
    finally:
        ctx.close()


def test_a_changed_edit_form_is_not_loaded_again_and_saves_after_the_switch_back(live_server, browser, world):
    base = live_server["url"]
    ctx, page_b = _login(browser, base, world["creds"])
    page_a = attach_page_guard(ctx.new_page())
    shown = "() => document.dispatchEvent(new Event('visibilitychange'))"
    edit = f"{base}/item/{world['item_id']}/edit"
    try:
        reader_id = _create_reader(page_b, base, world, f"Mona {world['tag']}")
        page_a.goto(edit)
        page_a.wait_for_load_state("networkidle")
        page_a.locator("#notes").fill("Typed with care")
        _switch_to(page_b, base, reader_id)
        page_a.evaluate("window.__samePage = true")
        page_a.evaluate(shown)
        page_a.evaluate(shown)  # said once
        expect(page_a.locator("#toast-container > *")).to_have_text([
            "“Reading as” was changed in another tab. What you typed is still here. Switch back there "
            "to save it, or reload this page to go on without it."])
        expect(page_a.locator("#notes")).to_have_value("Typed with care")
        assert page_a.evaluate("window.__samePage") is True

        _back_to_me(page_b, base)
        page_a.evaluate(shown)
        with page_a.expect_navigation(url=f"{base}/item/{world['item_id']}"):
            page_a.get_by_test_id("save-btn").click()
        expect(page_a.get_by_text("Typed with care")).to_be_visible()

        # Nothing typed: the page is loaded again, as any other.
        page_a.goto(edit)
        page_a.wait_for_load_state("networkidle")
        _switch_to(page_b, base, reader_id)
        with page_a.expect_navigation():
            page_a.evaluate(shown)
        expect(page_a.get_by_test_id("reading-as-banner")).to_be_visible()
        _back_to_me(page_b, base)
        assert_page_quiet(page_a)
        assert_page_quiet(page_b)
    finally:
        ctx.close()


def test_a_typed_tag_is_not_lost_when_the_person_changes_in_another_tab(live_server, browser, world):
    base = live_server["url"]
    ctx, page_b = _login(browser, base, world["creds"])
    page_a = attach_page_guard(ctx.new_page())
    shown = "() => document.dispatchEvent(new Event('visibilitychange'))"
    try:
        reader_id = _create_reader(page_b, base, world, f"Tilda {world['tag']}")
        page_a.goto(f"{base}/item/{world['item_id']}")
        page_a.wait_for_load_state("networkidle")
        field = page_a.locator("#item-tag-name")
        field.fill("Half a tag")
        _switch_to(page_b, base, reader_id)
        page_a.evaluate("window.__samePage = true")
        page_a.evaluate(shown)
        page_a.evaluate(shown)  # said once
        expect(page_a.locator("#toast-container > *")).to_have_text([
            "“Reading as” was changed in another tab. What you typed is still here. Switch back there "
            "to save it, or reload this page to go on without it."])
        expect(field).to_have_value("Half a tag")
        assert page_a.evaluate("window.__samePage") is True

        # Switched back, the tag is saved as typed.
        _back_to_me(page_b, base)
        page_a.evaluate(shown)
        field.press("Enter")
        expect(page_a.locator("#item-tag-list")).to_contain_text("Half a tag")
        expect(field).to_have_value("")

        # Nothing typed: the page is loaded again, as any other.
        _switch_to(page_b, base, reader_id)
        with page_a.expect_navigation():
            page_a.evaluate(shown)
        expect(page_a.get_by_test_id("reading-as-banner")).to_be_visible()
        _back_to_me(page_b, base)
        assert_page_quiet(page_a)
        assert_page_quiet(page_b)
    finally:
        ctx.close()


def test_an_edit_form_left_open_across_a_switch_saves_nothing(live_server, browser, world):
    base = live_server["url"]
    name = f"Ines {world['tag']}"
    ctx, page_b = _login(browser, base, world["creds"])
    page_a = attach_page_guard(ctx.new_page())
    try:
        reader_id = _create_reader(page_b, base, world, name)
        page_a.goto(f"{base}/item/{world['item_id']}/edit")
        form = page_a.locator("#item-edit-form")
        expect(form).to_have_attribute("action", re.compile(r"\?reading_as=self$"))

        # Tab B switches person; tab A, drawn for me, is never shown again before its save.
        _switch_to(page_b, base, reader_id)
        page_a.locator("#reading_status").select_option("reading")
        page_a.locator("#notes").fill(f"must not land {world['tag']}")
        with page_a.expect_response(
                lambda r: r.url.endswith(f"/api/items/{world['item_id']}?reading_as=self")) as resp:
            page_a.get_by_test_id("save-btn").click()
        assert resp.value.status == 409
        # The page stays, with the text and the reason.
        expect(page_a.locator("#toast-container")).to_contain_text(REFUSAL)
        assert page_a.url == f"{base}/item/{world['item_id']}/edit"
        expect(page_a.locator("#notes")).to_have_value(f"must not land {world['tag']}")
        expect(page_a.locator("#reading_status")).to_have_value("reading")

        # Nothing was written, for either person.
        assert _status(world, world["member_id"]) == "want_to_read"
        assert _status(world, reader_id) is None
        conn = scoped_connect(world["data_dir"] / "shelf.db", household_id=1)
        try:
            notes = conn.execute("SELECT notes FROM items WHERE id = ?", (world["item_id"],)).fetchone()[0]
        finally:
            conn.close()
        assert not notes

        _back_to_me(page_b, base)
        # The refused save is the one console error tab A may have (G168's converse).
        _only_errors(page_a, "409")
        assert_page_quiet(page_b)
    finally:
        ctx.close()


def test_a_status_click_from_a_stale_page_writes_nothing_and_stays(live_server, browser, world):
    base = live_server["url"]
    name = f"Otto {world['tag']}"
    ctx, page_b = _login(browser, base, world["creds"])
    page_a = attach_page_guard(ctx.new_page())
    try:
        reader_id = _create_reader(page_b, base, world, name)
        page_a.goto(f"{base}/item/{world['item_id']}")
        _expect_active(page_a, "want_to_read")

        _switch_to(page_b, base, reader_id)

        # The htmx write carries `self`; the server refuses it, and the page stays
        # as it was drawn, for me, and says why.
        page_a.evaluate("window.__samePage = true")
        with page_a.expect_response(lambda r: "/reading-status" in r.url and r.request.method == "POST") as resp:
            _status_btn(page_a, "read").click()
        assert resp.value.status == 409
        assert resp.value.request.headers.get("x-shelf-reading-as") == "self"
        expect(page_a.locator("#toast-container")).to_contain_text(REFUSAL)
        assert page_a.evaluate("window.__samePage") is True
        expect(page_a.get_by_test_id("reading-as-banner")).to_have_count(0)
        _expect_active(page_a, "want_to_read")
        _expect_active(page_a, "read", active=False)
        assert _status(world, world["member_id"]) == "want_to_read"
        assert _status(world, reader_id) is None

        _back_to_me(page_b, base)
        _only_errors(page_a, "409")
        assert_page_quiet(page_b)
    finally:
        ctx.close()


def test_promoting_a_reader_ends_reading_as_and_keeps_their_history(live_server, browser, setup_admin, world):
    base = live_server["url"]
    name = f"Pia {world['tag']}"
    username = f"pia_{world['tag']}"
    ctx, page = _login(browser, base, setup_admin)
    new_ctx = browser.new_context(viewport=DESKTOP)
    new_page = attach_page_guard(new_ctx.new_page())
    try:
        # The owner's Sharing page holds both the Readers card and Members.
        reader_id = _create_reader(page, base, world, name, path="/library/sharing")
        _switch_to(page, base, reader_id)
        page.goto(f"{base}/item/{world['item_id']}")
        _mark_read(page)
        assert _status(world, reader_id) == "read"

        page.goto(f"{base}/library/sharing")
        expect(page.get_by_test_id("reading-as-banner")).to_be_visible()
        members = page.get_by_test_id("sharing-members-card")
        expect(members).not_to_contain_text(name)

        row = _reader_row(page, name)
        details = row.get_by_test_id("reader-promote-details")
        details.locator("summary").click()
        row.get_by_test_id("reader-promote-username").fill(username)
        row.get_by_test_id("reader-promote-password").fill(PASSWORD)
        messages = []

        def accept(dialog):
            messages.append(dialog.message)
            dialog.accept()

        page.once("dialog", accept)
        with page.expect_navigation(url=f"{base}/library/sharing"):
            row.get_by_test_id("reader-promote").click()
        assert messages == [f"Give {name} their own sign-in? Guardians will no longer read as them."]

        # Straight after the promotion, with no navigation written here: the
        # reload has no banner, and the new account is a member.
        expect(page.get_by_test_id("reading-as-banner")).to_have_count(0)
        expect(page.get_by_test_id("sharing-members-card")).to_contain_text(name)
        expect(_reader_row(page, name)).to_have_count(0)
        assert page.locator('meta[name="shelf-reading-as"]').get_attribute("content") == ""

        # The new account signs in and finds its history.
        _sign_in(new_page, base, {"username": username, "password": PASSWORD})
        new_page.goto(f"{base}/item/{world['item_id']}")
        _expect_active(new_page, "read")
        expect(new_page.get_by_test_id("reading-as-banner")).to_have_count(0)
        assert _status(world, reader_id) == "read"

        assert_page_quiet(page)
        assert_page_quiet(new_page)
    finally:
        ctx.close()
        new_ctx.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_a_long_reader_name_never_widens_the_page(live_server, browser, world, viewport):
    base = live_server["url"]
    label = "desktop" if viewport["width"] >= 640 else "mobile"
    name = _wide_name(label, world)
    assert len(name) == 40 and " " not in name
    ctx, page = _login(browser, base, world["creds"], viewport)
    try:
        reader_id = _create_reader(page, base, world, name)
        expect(_reader_row(page, name)).to_be_visible()
        assert _fits(page)

        page.get_by_test_id("account-menu-button").click()
        option = page.locator(f'[data-testid="reading-as-option"][data-reader-id="{reader_id}"]')
        expect(option).to_be_visible()
        assert _fits(page)
        box = option.bounding_box()
        assert box is not None and box["x"] >= 0 and box["x"] + box["width"] <= viewport["width"]
        page.keyboard.press("Escape")

        _switch_to(page, base, reader_id)
        expect(page.get_by_test_id("reading-as-name")).to_have_text(f"Reading as {name}")
        assert _fits(page)
        page.goto(f"{base}/library/readers")
        expect(page.get_by_test_id("reading-as-banner")).to_be_visible()
        assert _fits(page)

        _back_to_me(page, base)

        _assert_promote_fits(page, base, name, "/library/readers", viewport)
        assert_page_quiet(page)
    finally:
        ctx.close()


def _wide_name(label, world):
    # Wide glyphs, so a missing wrap-anywhere overflows (lowercase "x" fits anyway).
    return (f"W{label[0].upper()}{world['tag'].upper()}" + "W" * 40)[:40]


def _assert_promote_fits(page, base, name, path, viewport):
    """The promote disclosure carries the name in its summary: the page and the
    Readers card fit with it closed and open."""
    page.goto(f"{base}{path}")
    details = _reader_row(page, name).get_by_test_id("reader-promote-details")
    expect(details).to_be_visible()
    for opened in (False, True):
        if opened:
            details.locator("summary").click()
            expect(details).to_have_attribute("open", "")
        assert _fits(page), (path, opened)
        card = page.get_by_test_id("sharing-readers-card").bounding_box()
        assert card is not None and card["x"] + card["width"] <= viewport["width"], (path, opened)


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_a_long_reader_name_fits_the_sharing_page_too(live_server, browser, setup_admin, world, viewport):
    base = live_server["url"]
    label = "desktop" if viewport["width"] >= 640 else "mobile"
    name = _wide_name(label + "s", world)
    ctx, page = _login(browser, base, setup_admin, viewport)
    try:
        _create_reader(page, base, world, name, path="/library/sharing")
        _assert_promote_fits(page, base, name, "/library/sharing", viewport)
        assert_page_quiet(page)
    finally:
        ctx.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_sign_out_stays_reachable_with_a_reader_listed(live_server, browser, setup_admin, world, viewport):
    base = live_server["url"]
    # The owner: the menu is longest for them (Readers and Sharing entries).
    ctx, page = _login(browser, base, setup_admin, viewport)
    try:
        _create_reader(page, base, world, f"Menu reader A {world['tag']}")
        _create_reader(page, base, world, f"Menu reader B {world['tag']}")
        # One active, so the menu also carries the reading-as block.
        page.get_by_test_id("account-menu-button").click()
        options = page.locator('[data-testid="reading-as-option"]')
        expect(options.first).to_be_visible()
        with page.expect_navigation(url=f"{base}/"):
            options.first.click()

        page.get_by_test_id("account-menu-button").click()
        logout = page.get_by_test_id("account-menu-logout")
        expect(logout).to_be_visible()
        # Playwright scrolls the page to meet a click, and the bar is sticky, so
        # reachable means inside the viewport once the panel is scrolled, not merely clickable.
        logout.scroll_into_view_if_needed()  # the panel may scroll; the page must not have to
        box = logout.bounding_box()
        assert box is not None and box["y"] >= 0 and box["y"] + box["height"] <= viewport["height"], box
        logout.click(trial=True)  # raises if it is off-screen or covered
        page.keyboard.press("Escape")
        _back_to_me(page, base)
    finally:
        ctx.close()
