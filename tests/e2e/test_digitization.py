"""E2E: the digitization state in the browser -- item page, Browse filter, bulk bar.

Rows carry the `Digi E2E` title prefix and are removed at the end of each test,
with the places and people the file seeds: a stored state switches Browse's
filter on for every later file (G34). Assertions look only at those rows, never
at a library total or an option count. The feature-off test boots its own
server, since it turns a setting off.
"""
import contextlib
import sqlite3
import uuid

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
    keep_filters_open,
    open_bulk_actions,
    scoped_connect,
)
from tests.e2e.test_browse_stale_filters import _chips
from tests.e2e.test_disc_formats import _boot_empty, _grid_swap
from tests.e2e.test_up_next import _hold, _release, _wait_until

pytestmark = pytest.mark.e2e

PREFIX = "Digi E2E"
PASSWORD = "Digi-e2e-pass-1"
DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}
VIEWPORTS = [pytest.param(DESKTOP, id="desktop"), pytest.param(PHONE, id="phone")]
WRITE = "**/api/digitization/items/*"


def _db(data_dir):
    return sqlite3.connect(str(data_dir / "shelf.db"))


def _stored(data_dir, item_id):
    conn = _db(data_dir)
    try:
        return conn.execute(
            "SELECT digitization, digitization_note FROM items WHERE id = ?", (item_id,)
        ).fetchone()
    finally:
        conn.close()


def _cd(data_dir, name, **extra):
    return insert_item(data_dir, title=f"{PREFIX} {name}", media_type="cd", owned=1, **extra)


@pytest.fixture
def own_rows(live_server):
    """Removes this file's items, places and people when the test ends."""
    yield
    conn = _db(live_server["data_dir"])
    try:
        # Off by default on a raw connection, and the cascade needs it (G149).
        conn.execute("PRAGMA foreign_keys=ON")
        orphans = set(conn.execute("PRAGMA foreign_key_check"))
        conn.execute("DELETE FROM items WHERE title LIKE 'Digi E2E %'")
        conn.execute("DELETE FROM locations WHERE label LIKE 'Digi E2E %' AND parent_id IS NOT NULL")
        conn.execute("DELETE FROM locations WHERE label LIKE 'Digi E2E %'")
        ids = [r[0] for r in conn.execute("SELECT id FROM users WHERE username LIKE 'digi_e2e_%'")]
        for user_id in ids:
            conn.execute("DELETE FROM household_members WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
        assert set(conn.execute("PRAGMA foreign_key_check")) <= orphans
    finally:
        conn.close()


def _seed_user(data_dir, role, member_role):
    from app.auth import hash_password

    name = f"digi_e2e_{role}_{uuid.uuid4().hex[:6]}"
    conn = scoped_connect(data_dir / "shelf.db", household_id=1)
    try:
        user_id = conn.execute(
            "INSERT INTO users (username, password, display_name, role) VALUES (?, ?, ?, ?) RETURNING id",
            (name, hash_password(PASSWORD), name, role),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, ?)",
            (user_id, member_role),
        )
        conn.commit()
    finally:
        conn.close()
    return name


def _sign_in(browser, base, username, viewport=DESKTOP, **options):
    ctx = browser.new_context(viewport=viewport, **options)
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{base}/login")
    pg.fill("input[name=username]", username)
    pg.fill("input[name=password]", PASSWORD)
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{base}/", timeout=10_000)
    return ctx, pg


def _is_write(response):
    return "/api/digitization/items/" in response.url and response.request.method == "POST"


@contextlib.contextmanager
def _control_swap(page):
    """Runs the action inside, then waits until its answer is in and bound.

    The response can arrive while the old control is still up, and that has no
    `.htmx-added` either (G189), so listen from before the action.
    """
    page.evaluate("""() => {
        const root = document.documentElement;
        delete root.dataset.controlSettled;
        const done = (event) => {
            if (event.detail.target?.id !== 'digitization-control') return;
            document.removeEventListener('htmx:afterSettle', done);
            root.dataset.controlSettled = 'yes';
        };
        document.addEventListener('htmx:afterSettle', done);
    }""")
    yield
    expect(page.locator("html")).to_have_attribute("data-control-settled", "yes", timeout=15_000)
    expect(page.locator(".htmx-added")).to_have_count(0)


def _open_more(page):
    page.get_by_test_id("digitization-summary").click()
    expect(page.get_by_test_id("digitization-save")).to_be_visible()


def _save(page):
    with _control_swap(page), page.expect_response(_is_write) as reply:
        page.get_by_test_id("digitization-save").click()
    return reply.value


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_item_page_marks_changes_and_clears(live_server, authed_page, own_rows, viewport):
    page, data = authed_page, live_server["data_dir"]
    page.set_viewport_size(viewport)
    item = _cd(data, f"Set {viewport['width']}")
    page.goto(f"{live_server['url']}/item/{item}")
    page.wait_for_load_state("networkidle")

    # The first step by keyboard alone.
    done = page.get_by_test_id("digitization-done")
    expect(done).to_be_visible()
    expect(page.get_by_test_id("digitization-state")).to_have_count(0)
    done.focus()
    with _control_swap(page), page.expect_response(_is_write):
        page.keyboard.press("Enter")
    expect(page.get_by_test_id("digitization-state")).to_have_text("Digitized")
    expect(page.get_by_test_id("digitization-done")).to_have_count(0)
    summary = page.get_by_test_id("digitization-summary")
    expect(summary).to_have_text("Change")
    expect(summary).to_be_focused()
    assert _stored(data, item) == ("done", None)

    _open_more(page)
    page.get_by_test_id("digitization-choice").select_option("skipped")
    page.get_by_test_id("digitization-note-text").fill("Scratched, left on the shelf")
    assert _save(page).status == 200
    expect(page.get_by_test_id("digitization-state")).to_have_text("Skipped")
    expect(page.get_by_test_id("digitization-note")).to_have_text("Scratched, left on the shelf")

    page.reload()
    expect(page.get_by_test_id("digitization-state")).to_have_text("Skipped")
    expect(page.get_by_test_id("digitization-note")).to_have_text("Scratched, left on the shelf")
    assert _stored(data, item) == ("skipped", "Scratched, left on the shelf")

    # A blank note clears it; the state stays.
    _open_more(page)
    page.get_by_test_id("digitization-note-text").fill("")
    assert _save(page).status == 200
    expect(page.get_by_test_id("digitization-note")).to_have_count(0)
    expect(page.get_by_test_id("digitization-state")).to_have_text("Skipped")
    assert _stored(data, item) == ("skipped", None)
    assert_page_quiet(page)


def test_a_second_press_while_the_first_is_held_sends_one_request(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    item = _cd(data, "Held")
    page.goto(f"{live_server['url']}/item/{item}")
    page.wait_for_load_state("networkidle")
    held = []
    calls = _hold(page, WRITE, "POST", held)
    button = page.get_by_test_id("digitization-done")
    button.click()
    _wait_until(page, lambda: len(held) == 1, "the first request to be held")
    # Still enabled, so this press reaches htmx, which drops it (hx-sync).
    expect(button).to_be_enabled()
    button.click()
    page.wait_for_timeout(400)  # G246: the sync API runs the route handler only inside a call
    assert len(calls) == 1
    with _control_swap(page):
        _release(held)
    expect(page.get_by_test_id("digitization-state")).to_have_text("Digitized")
    assert len(calls) == 1
    assert _stored(data, item) == ("done", None)
    page.unroute(WRITE)
    assert_page_quiet(page)


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_an_unbroken_500_character_note_never_widens_the_page(live_server, authed_page, own_rows, viewport):
    page, data = authed_page, live_server["data_dir"]
    page.set_viewport_size(viewport)
    item = _cd(data, f"Wide {viewport['width']}")
    page.goto(f"{live_server['url']}/item/{item}")
    page.wait_for_load_state("networkidle")
    word = "W" * 500
    _open_more(page)
    page.get_by_test_id("digitization-note-text").fill(word)
    assert _save(page).status == 200
    page.reload()
    note = page.get_by_test_id("digitization-note")
    expect(note).to_have_text(word)
    expect(page.get_by_test_id("digitization-note-text")).to_be_hidden()  # the shown note, not the field
    widths = page.evaluate(
        "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
    )
    assert widths[0] <= widths[1], widths
    box = note.bounding_box()
    assert box["x"] + box["width"] <= viewport["width"] + 1, box
    assert _stored(data, item)[1] == word
    assert_page_quiet(page)


@pytest.fixture
def long_name(live_server):
    """The signed-in person shares what they finished in library 1, under a
    100-letter name with no space. Both go back (G253)."""
    conn = _db(live_server["data_dir"])
    try:
        user, name = conn.execute("SELECT id, display_name FROM users ORDER BY id LIMIT 1").fetchone()

        def put(display_name, on):
            conn.execute("UPDATE users SET display_name = ? WHERE id = ?", (display_name, user))
            conn.execute("UPDATE household_members SET share_finished = ? "
                         "WHERE household_id = 1 AND user_id = ?", (on, user))
            conn.commit()
        put("N" * 100, 1)
        yield "N" * 100
        put(name, 0)
    finally:
        conn.close()


@pytest.mark.parametrize("width", [320, 390, 768, 1280])
def test_a_long_name_in_the_finished_by_line_never_widens_the_page(
        live_server, authed_page, own_rows, long_name, width):
    page = authed_page
    page.set_viewport_size({"width": width, "height": 800})
    item = insert_item(live_server["data_dir"], title=f"{PREFIX} Finished {width}", owned=1,
                       reading_status="read")
    page.goto(f"{live_server['url']}/item/{item}")
    line = page.get_by_test_id("finished-by")
    expect(line).to_be_visible()
    expect(line).to_have_text(f"Finished by {long_name}")
    page.wait_for_load_state("networkidle")
    widths = page.evaluate(
        "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
    )
    assert widths[0] <= widths[1], widths
    assert_page_quiet(page)


def test_a_note_over_500_characters_is_refused_each_time_and_kept(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    item = _cd(data, "Long")
    page.goto(f"{live_server['url']}/item/{item}")
    page.wait_for_load_state("networkidle")
    _open_more(page)
    field = page.get_by_test_id("digitization-note-text")
    page.get_by_test_id("digitization-choice").select_option("verified")
    field.fill("z" * 502)
    expect(field).to_have_value("z" * 502)  # the browser cuts nothing
    assert _save(page).status == 200
    error = page.get_by_test_id("digitization-error")
    expect(error).to_contain_text("The note is too long (500 characters at most). Nothing was saved.")
    expect(page.get_by_test_id("digitization-more")).to_have_attribute("open", "")
    expect(field).to_have_value("z" * 502)
    expect(page.get_by_test_id("digitization-choice")).to_have_value("verified")
    expect(page.get_by_test_id("digitization-save")).to_be_focused()
    assert _stored(data, item) == (None, None)

    # Edited by hand while still too long, and sent again: a request goes out and
    # the refusal shows again. The edit is a real keystroke, since the browser
    # judges only a value the user changed (G270).
    field.focus()
    page.keyboard.press("End")
    page.keyboard.press("Backspace")
    expect(field).to_have_value("z" * 501)
    assert _save(page).status == 200
    expect(page.get_by_test_id("digitization-error")).to_be_visible()
    expect(page.get_by_test_id("digitization-note-text")).to_have_value("z" * 501)
    assert _stored(data, item) == (None, None)

    # Cut to the limit, it saves.
    page.get_by_test_id("digitization-note-text").fill("z" * 500)
    assert _save(page).status == 200
    expect(page.get_by_test_id("digitization-error")).to_have_count(0)
    expect(page.get_by_test_id("digitization-state")).to_have_text("Digitized and checked")
    assert _stored(data, item) == ("verified", "z" * 500)
    assert_page_quiet(page)


def test_a_500_character_note_ending_in_an_emoji_is_kept_whole(live_server, authed_page, own_rows):
    """A browser's own limit counts the emoji as two and would cut the last letter."""
    page, data = authed_page, live_server["data_dir"]
    item = _cd(data, "Emoji")
    page.goto(f"{live_server['url']}/item/{item}")
    page.wait_for_load_state("networkidle")
    note = "n" * 498 + "\N{OPTICAL DISC}Z"
    _open_more(page)
    page.get_by_test_id("digitization-note-text").fill(note)
    assert _save(page).status == 200
    page.reload()
    expect(page.get_by_test_id("digitization-note")).to_have_text(note)
    assert _stored(data, item) == (None, note)
    assert_page_quiet(page)


@pytest.mark.parametrize("first", ["digitization-done", "digitization-save"])
def test_the_fields_are_locked_while_a_request_is_in_flight(live_server, authed_page, own_rows, first):
    """The reply replaces both fields, so nothing may be typed into them before it."""
    page, data = authed_page, live_server["data_dir"]
    item = _cd(data, f"Locked {first}")
    page.goto(f"{live_server['url']}/item/{item}")
    page.wait_for_load_state("networkidle")
    choice = page.get_by_test_id("digitization-choice")
    note = page.get_by_test_id("digitization-note-text")
    held = []
    _hold(page, WRITE, "POST", held)
    if first == "digitization-save":
        _open_more(page)
        choice.select_option("done")
        note.fill("First")
    page.get_by_test_id(first).click()
    _wait_until(page, lambda: len(held) == 1, "the first request to be held")
    if first == "digitization-done":
        _open_more(page)
    expect(choice).to_be_disabled()
    expect(note).to_be_disabled()
    with _control_swap(page):
        _release(held)
    page.unroute(WRITE)
    expect(page.get_by_test_id("digitization-state")).to_have_text("Digitized")
    assert _stored(data, item) == ("done", "First" if first == "digitization-save" else None)

    _open_more(page)
    expect(choice).to_be_enabled()
    choice.select_option("verified")
    note.fill("Second")
    assert _save(page).status == 200
    assert _stored(data, item) == ("verified", "Second")
    assert_page_quiet(page)


def test_a_failed_save_gives_the_typed_note_back(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    item = _cd(data, "Failed")
    page.goto(f"{live_server['url']}/item/{item}")
    page.wait_for_load_state("networkidle")
    _open_more(page)
    note = page.get_by_test_id("digitization-note-text")
    note.fill("Keep me")
    page.route(WRITE, lambda route: route.abort())
    with page.expect_event("requestfailed"):
        page.get_by_test_id("digitization-save").click()
    page.unroute(WRITE)
    expect(note).to_be_enabled()
    expect(note).to_have_value("Keep me")
    assert _save(page).status == 200
    assert _stored(data, item) == (None, "Keep me")


def test_the_one_tap_row_is_hidden_while_the_form_is_open_and_returns(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    item = _cd(data, "Row", digitization_note="Ripped twice")
    page.goto(f"{live_server['url']}/item/{item}")
    page.wait_for_load_state("networkidle")
    done = page.get_by_test_id("digitization-done")
    expect(done).to_be_visible()
    expect(page.get_by_test_id("digitization-summary")).to_have_text("Change")

    page.get_by_test_id("digitization-summary").click()
    expect(page.get_by_test_id("digitization-save")).to_be_visible()
    expect(done).to_be_hidden()
    page.get_by_test_id("digitization-note-text").fill("Typed, not sent")

    page.get_by_test_id("digitization-summary").click()
    expect(page.get_by_test_id("digitization-save")).to_be_hidden()
    expect(done).to_be_visible()
    assert _stored(data, item) == (None, "Ripped twice")
    assert_page_quiet(page)


def test_a_viewer_sees_the_words_and_no_control(live_server, browser, authed_page, own_rows):
    data, base = live_server["data_dir"], live_server["url"]
    marked = _cd(data, "Viewer marked", digitization="done", digitization_note="On the server")
    blank = _cd(data, "Viewer blank")
    book = insert_item(data, title=f"{PREFIX} Viewer book", media_type="book", owned=1)
    ctx, page = _sign_in(browser, base, _seed_user(data, "viewer", "viewer"))
    try:
        page.goto(f"{base}/item/{marked}")
        expect(page.get_by_test_id("digitization-section")).to_be_visible()
        expect(page.get_by_test_id("digitization-state")).to_have_text("Digitized")
        expect(page.get_by_test_id("digitization-note")).to_have_text("On the server")
        for testid in ("digitization-done", "digitization-summary", "digitization-more", "digitization-save"):
            expect(page.get_by_test_id(testid)).to_have_count(0)
        page.goto(f"{base}/item/{blank}")
        expect(page.get_by_role("heading", name=f"{PREFIX} Viewer blank")).to_be_visible()
        expect(page.get_by_test_id("digitization-section")).to_have_count(0)
        page.goto(f"{base}/item/{book}")
        expect(page.get_by_role("heading", name=f"{PREFIX} Viewer book")).to_be_visible()
        expect(page.get_by_test_id("digitization-section")).to_have_count(0)
        assert_page_quiet(page)
        assert_page_clean(page)
    finally:
        ctx.close()


def _places(data_dir):
    """Digi E2E Garage, with a Bin inside it. Returns their ids."""
    conn = _db(data_dir)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        garage = conn.execute(
            "INSERT INTO locations (name, label) VALUES (?, ?)", (f"{PREFIX} Garage",) * 2
        ).lastrowid
        shelf = conn.execute(
            "INSERT INTO locations (name, label, parent_id) VALUES (?, ?, ?)",
            (f"{PREFIX} Garage / {PREFIX} Bin", f"{PREFIX} Bin", garage),
        ).lastrowid
        conn.commit()
        return garage, shelf
    finally:
        conn.close()


def _put(data_dir, item, place):
    conn = _db(data_dir)
    try:
        conn.execute(
            "INSERT INTO item_copies (item_id, copy_number, location_id) VALUES (?, 1, ?)", (item, place)
        )
        conn.commit()
    finally:
        conn.close()


def test_browse_filters_by_digitization_inside_a_place_and_clears(live_server, authed_page, own_rows):
    page, data = authed_page, live_server["data_dir"]
    garage, bin_ = _places(data)
    marked = _cd(data, "Filter marked", digitization="done")
    left = _cd(data, "Filter left")
    skipped = _cd(data, "Filter skipped", digitization="skipped")
    for item in (marked, skipped):
        _put(data, item, bin_)
    _put(data, left, garage)

    keep_filters_open(page)
    page.goto(f"{live_server['url']}/browse?q=Digi+E2E+Filter")
    page.wait_for_load_state("networkidle")
    grid = page.locator("#item-grid")
    expect(grid).to_contain_text(f"{PREFIX} Filter marked")
    with _grid_swap(page):
        page.locator("#location-filter").select_option(str(garage))
    with _grid_swap(page):
        page.get_by_test_id("include-sublocations").check()
    select = page.locator("#digitization-filter")
    expect(select).to_be_visible()
    expect(select).to_have_value("")

    with _grid_swap(page):
        select.select_option("todo")
    expect(grid).to_contain_text(f"{PREFIX} Filter left")
    expect(grid).not_to_contain_text(f"{PREFIX} Filter marked")
    expect(grid).not_to_contain_text(f"{PREFIX} Filter skipped")
    # The option holds the same words as the chip, so scope to the chip (G231).
    expect(_chips(page).filter(has_text="Digitization: Not digitized")).to_have_count(1)

    # Straight to another value, without clearing between.
    with _grid_swap(page):
        select.select_option("done")
    expect(grid).to_contain_text(f"{PREFIX} Filter marked")
    expect(grid).not_to_contain_text(f"{PREFIX} Filter left")
    expect(_chips(page).filter(has_text="Digitization: Digitized")).to_have_count(1)
    expect(_chips(page).filter(has_text="Not digitized")).to_have_count(0)

    with _grid_swap(page):
        _chips(page).filter(has_text="Digitization: Digitized").locator("button").click()
    expect(_chips(page).filter(has_text="Digitization")).to_have_count(0)
    expect(page.locator("#digitization-filter")).to_have_value("")
    expect(grid).to_contain_text(f"{PREFIX} Filter left")
    assert "digitization" not in page.url
    assert_page_quiet(page)


def _pick_rows(page, *item_ids):
    """Selects list rows. Waits for this feature's own group: the disc-format group is admin-only."""
    page.locator("[data-testid='view-list']").click()
    for item_id in item_ids:
        expect(page.locator(f"tr[data-item-id='{item_id}']")).to_be_visible()
    # Not found by the English "Select": the label is translated.
    page.locator("button:has(span[x-text='selectModeLabel'])").click()
    for item_id in item_ids:
        page.locator(f"tr[data-item-id='{item_id}']").click()
    open_bulk_actions(page)
    expect(page.get_by_test_id("bulk-digitization")).to_be_visible()


def _bulk_apply(page, label):
    page.get_by_test_id("bulk-digitization").locator("select").select_option(label=label)
    with page.expect_response(lambda r: r.url.endswith("/api/digitization/bulk")) as reply:
        page.get_by_test_id("bulk-digitization-apply").click()
    return reply.value


def test_a_member_marks_a_selection_and_reads_both_numbers(live_server, browser, authed_page, own_rows):
    data, base = live_server["data_dir"], live_server["url"]
    cd = _cd(data, "Bulk disc")
    book = insert_item(data, title=f"{PREFIX} Bulk book", media_type="book", owned=1)
    ctx, page = _sign_in(browser, base, _seed_user(data, "editor", "member"))
    try:
        page.goto(f"{base}/browse?q=Digi+E2E+Bulk")
        page.wait_for_load_state("networkidle")
        _pick_rows(page, cd, book)
        expect(page.get_by_test_id("bulk-digitization")).to_be_visible()
        reply = _bulk_apply(page, "Digitized")
        assert reply.status == 200
        toast = page.locator("#toast-container")
        expect(toast).to_contain_text(
            "Updated 1 item. 1 was left alone: only owned DVDs, CDs, vinyl and cassettes take this.",
            timeout=10_000,
        )
        assert _stored(data, cd) == ("done", None)
        assert _stored(data, book) == (None, None)
        assert_page_quiet(page)
        assert_page_clean(page)
    finally:
        ctx.close()


@pytest.mark.parametrize("locale", ["en", "de"])
@pytest.mark.parametrize("width, height", [(320, 640), (390, 800)])
def test_bulk_digitization_group_stays_in_viewport(live_server, authed_page, own_rows, width, height, locale):
    """Element boxes, not only scrollWidth (G43); the bar is sticky and the group is the longest."""
    item = _cd(live_server["data_dir"], f"Geometry {width} {locale}")
    page = authed_page
    if locale != "en":
        page.set_extra_http_headers({"Accept-Language": locale})
    page.set_viewport_size({"width": width, "height": height})
    page.goto(f"{live_server['url']}/browse?q=Digi+E2E+Geometry+{width}+{locale}")
    page.wait_for_load_state("networkidle")
    _pick_rows(page, item)
    group = page.get_by_test_id("bulk-digitization")
    expect(group).to_be_visible()  # painted before any rect is read (G42)
    # The bar scrolls inside itself past half the screen, so bring the group into view first.
    group.scroll_into_view_if_needed()
    select = group.locator("select")
    select.select_option(index=len(select.locator("option").all()) - 1)
    apply = page.get_by_test_id("bulk-digitization-apply")
    expect(apply).to_be_visible()
    expect(group).to_be_in_viewport()
    expect(apply).to_be_in_viewport()
    rights = page.evaluate(
        """() => [...document.querySelectorAll(
            "[data-testid='bulk-digitization'], [data-testid='bulk-digitization'] *")]
            .map(e => [e.getAttribute('data-testid') || e.tagName, e.getBoundingClientRect().right,
                       window.innerWidth])"""
    )
    for name, right, inner in rights:
        assert right <= inner, (name, right, inner)
    bar = page.get_by_test_id("bulk-bar")
    assert bar.bounding_box()["height"] <= height / 2 + 1
    bar.locator("button").last.click(trial=True)  # Delete is last; its label is translated
    assert_page_quiet(page)


def test_feature_off_removes_the_controls_and_keeps_a_bookmarked_filter(server_factory, browser):
    server, base, ctx, page = _boot_empty(server_factory, browser)
    data = server["data_dir"]
    marked = _cd(data, "Off marked", digitization="done", digitization_note="Kept")
    left = _cd(data, "Off left")
    page.on("dialog", lambda dialog: dialog.accept())

    keep_filters_open(page)
    page.goto(f"{base}/item/{marked}")
    expect(page.get_by_test_id("digitization-section")).to_be_visible()
    page.goto(f"{base}/browse?q=Digi+E2E+Off")
    expect(page.locator("#digitization-filter")).to_be_visible()
    assert page.locator("[data-testid='bulk-digitization']").count() == 1

    page.goto(f"{base}/settings")
    page.click('[data-testid="tab-features"]')
    off = page.locator('[data-testid="feature-row-digitization"] [data-feature-state="off"]')
    page.click('[data-testid="feature-toggle-digitization"]')
    expect(off).to_be_visible()

    page.goto(f"{base}/item/{marked}")
    expect(page.get_by_role("heading", name=f"{PREFIX} Off marked")).to_be_visible()
    expect(page.get_by_test_id("digitization-section")).to_have_count(0)
    page.goto(f"{base}/browse?q=Digi+E2E+Off")
    page.wait_for_load_state("networkidle")
    expect(page.locator("[data-testid='bulk-digitization']")).to_have_count(0)
    expect(page.locator("#digitization-filter")).to_have_count(0)

    # A bookmark made while it was on still filters, and shows its control.
    page.goto(f"{base}/browse?q=Digi+E2E+Off&digitization=todo")
    grid = page.locator("#item-grid")
    expect(grid).to_contain_text(f"{PREFIX} Off left")
    expect(grid).not_to_contain_text(f"{PREFIX} Off marked")
    expect(page.locator("#digitization-filter")).to_have_value("todo")
    expect(_chips(page).filter(has_text="Digitization: Not digitized")).to_have_count(1)

    page.goto(f"{base}/settings")
    page.click('[data-testid="tab-features"]')
    page.click('[data-testid="feature-toggle-digitization"]')
    expect(page.locator('[data-testid="feature-row-digitization"] [data-feature-state="on"]')).to_be_visible()
    page.goto(f"{base}/item/{marked}")
    expect(page.get_by_test_id("digitization-state")).to_have_text("Digitized")
    expect(page.get_by_test_id("digitization-note")).to_have_text("Kept")
    assert _stored(data, marked) == ("done", "Kept")
    assert _stored(data, left) == (None, None)
    assert_page_quiet(page)
    assert_page_clean(page)
    ctx.close()
