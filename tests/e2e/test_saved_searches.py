"""E2E: saving, opening, renaming and deleting a Browse search.

Each case boots its own server (G34), so a search text or a filter cannot meet
a row an earlier test left, and the sort case controls every created_at. Every
swap into `#saved-searches` is waited out through `.htmx-added` before a click
or key lands in it (G189), and each request is armed before the press that
sends it (G83). Dialogs record their message (G28).
"""
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
)
from tests.e2e.test_browse_stale_filters import _change_sort, _chips, _open_filter_row
from tests.e2e.test_up_next import _hold, _release, _wait_until

pytestmark = pytest.mark.e2e

DESKTOP = {"width": 1280, "height": 800}
MOBILE = {"width": 390, "height": 844}
VIEWPORTS = [pytest.param(DESKTOP, id="desktop"), pytest.param(MOBILE, id="phone")]

VIEWER_NAME = "e2eviewer_saved"
VIEWER_PASSWORD = "viewer-password-123"


def _sign_in(browser, base, username, password, viewport):
    ctx = browser.new_context(viewport=viewport)
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{base}/login")
    pg.fill("input[name=username]", username)
    pg.fill("input[name=password]", password)
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{base}/", timeout=10_000)
    return ctx, pg


def _boot(server_factory, browser, viewport, *, viewer=False):
    """A fresh server with a book and a disc; return (server, ctx, page)."""
    server = server_factory()
    base = server["url"]
    credentials = _run_setup_wizard(browser, base)
    insert_item(server["data_dir"], title="Alpha Book", media_type="book")
    insert_item(server["data_dir"], title="Beta Disc", media_type="dvd")
    ctx, pg = _sign_in(browser, base, credentials["username"], credentials["password"], viewport)
    if viewer:
        csrf = next(c["value"] for c in ctx.cookies() if c["name"] == "csrf_token")
        made = ctx.request.post(
            f"{base}/api/users",
            form={"username": VIEWER_NAME, "password": VIEWER_PASSWORD, "role": "viewer"},
            headers={"X-CSRF-Token": csrf},
        )
        assert made.ok and made.json()["ok"]
        ctx.close()
        ctx, pg = _sign_in(browser, base, VIEWER_NAME, VIEWER_PASSWORD, viewport)
    return server, ctx, pg


def _seed_saved(server, name, query="media_type_filter=book&sort=newest"):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        user = conn.execute("SELECT MIN(id) FROM users").fetchone()[0]
        conn.execute(
            "INSERT INTO saved_searches (household_id, user_id, name, query) VALUES (1, ?, ?, ?)",
            (user, name, query),
        )
        conn.commit()
    finally:
        conn.close()


def _saved_names(server):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        return sorted(r[0] for r in conn.execute("SELECT name FROM saved_searches"))
    finally:
        conn.close()


def _finish(pg, ctx):
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()


def _settled(pg):
    expect(pg.locator(".htmx-added")).to_have_count(0)


def _button(pg):
    return pg.get_by_test_id("saved-searches-button")


def _panel(pg):
    return pg.get_by_test_id("saved-searches-panel")


def _open_panel(pg):
    if _button(pg).get_attribute("aria-expanded") != "true":
        _button(pg).click()
    expect(_panel(pg)).to_be_visible()
    _settled(pg)


def _link(pg, name):
    return pg.locator('[data-testid^="saved-search-link-"]').filter(has_text=name)


def _row_id(link):
    return link.get_attribute("data-testid").rsplit("-", 1)[1]


def _is_saved_post(response):
    return response.request.method == "POST" and response.url.endswith("/api/saved-searches")


def _save(pg, name):
    """Type a name, press Save, wait for the row; return its id."""
    _open_panel(pg)
    pg.locator("#saved-search-name").fill(name)
    with pg.expect_response(_is_saved_post):
        pg.get_by_test_id("saved-searches-save").click()
    expect(_link(pg, name)).to_be_visible()
    _settled(pg)
    return _row_id(_link(pg, name))


def _rename(pg, row, new_name, *, press_enter=False):
    form = pg.get_by_test_id(f"saved-search-rename-form-{row}")
    field = pg.get_by_test_id(f"saved-search-rename-input-{row}")
    if not field.is_visible():
        pg.get_by_test_id(f"saved-search-row-{row}").locator("summary").click()
    expect(field).to_be_visible()
    field.fill(new_name)
    with pg.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/rename")):
        if press_enter:
            field.press("Enter")
        else:
            form.get_by_role("button").click()
    expect(_link(pg, new_name)).to_be_visible()
    _settled(pg)


def _delete(pg, row, expected_prompt):
    messages = []

    def accept(dialog):
        messages.append(dialog.message)
        dialog.accept()

    pg.once("dialog", accept)
    with pg.expect_response(lambda r: r.request.method == "DELETE" and "/api/saved-searches/" in r.url):
        pg.get_by_test_id(f"saved-search-delete-{row}").click()
    expect(pg.get_by_test_id(f"saved-search-row-{row}")).to_have_count(0)
    _settled(pg)
    assert messages == [expected_prompt]


def _fresh_browse(pg, base):
    """Forget any replayed filters, so the link is the only thing that sets them."""
    pg.evaluate("() => sessionStorage.clear()")
    pg.goto(f"{base}/browse")
    expect(pg.locator("#item-grid")).to_be_visible()


def _pick_book_type(pg):
    _open_filter_row(pg)
    with pg.expect_response(lambda r: "/api/search" in r.url):
        pg.locator('select[name="media_type_filter"]').select_option("book")
    expect(_chips(pg)).to_have_count(1)
    _settled(pg)


def _expect_book_only(pg):
    expect(pg.locator('select[name="media_type_filter"]')).to_have_value("book")
    expect(_chips(pg)).to_have_count(1)
    expect(pg.locator("#item-grid")).to_contain_text("Alpha Book")
    expect(pg.locator("#item-grid")).not_to_contain_text("Beta Disc")


# 1 and 2 --------------------------------------------------------------------


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_save_open_rename_and_delete_a_search(server_factory, browser, viewport):
    server, ctx, pg = _boot(server_factory, browser, viewport)
    base = server["url"]
    pg.goto(f"{base}/browse")
    _pick_book_type(pg)
    row = _save(pg, "Books only")
    assert "media_type_filter=book" in _link(pg, "Books only").get_attribute("href")

    # Leave Browse, come back with nothing replayed, and open the link.
    pg.goto(f"{base}/")
    _fresh_browse(pg, base)
    expect(_chips(pg)).to_have_count(0)
    _open_panel(pg)
    _link(pg, "Books only").click()
    pg.wait_for_url(re.compile(r"media_type_filter=book"))
    _expect_book_only(pg)

    _open_panel(pg)
    _rename(pg, row, "Only books")
    _delete(pg, row, "Delete the saved search Only books?")
    expect(pg.get_by_test_id("saved-searches-empty")).to_be_visible()
    assert _saved_names(server) == []
    _finish(pg, ctx)


def test_a_viewer_saves_and_opens_a_search(server_factory, browser):
    server, ctx, pg = _boot(server_factory, browser, DESKTOP, viewer=True)
    base = server["url"]
    pg.goto(f"{base}/browse")
    _pick_book_type(pg)
    _save(pg, "Viewer books")
    assert _saved_names(server) == ["Viewer books"]

    _fresh_browse(pg, base)
    _open_panel(pg)
    _link(pg, "Viewer books").click()
    pg.wait_for_url(re.compile(r"media_type_filter=book"))
    _expect_book_only(pg)
    _finish(pg, ctx)


# 3 --------------------------------------------------------------------------


def test_text_is_saved_as_typed(server_factory, browser):
    server, ctx, pg = _boot(server_factory, browser, DESKTOP)
    base = server["url"]
    typed = 'a+b & "c" #1 50%'
    pg.goto(f"{base}/browse")
    search = pg.locator('input[name="q"]:visible')
    with pg.expect_response(lambda r: "/api/search" in r.url):
        search.press_sequentially(typed)
    _settled(pg)
    _save(pg, "Odd text")

    _fresh_browse(pg, base)
    expect(search).to_have_value("")
    _open_panel(pg)
    _link(pg, "Odd text").click()
    pg.wait_for_url(re.compile(r"/browse\?"))
    expect(pg.locator('input[name="q"]:visible')).to_have_value(typed)
    _finish(pg, ctx)


# 4 --------------------------------------------------------------------------


def test_a_saved_sort_survives_a_rename_and_a_reload(server_factory, browser):
    server, ctx, pg = _boot(server_factory, browser, DESKTOP)
    base = server["url"]
    insert_item(server["data_dir"], title="Sortcase Alpha", media_type="book",
                created_at="2026-01-01 00:00:00")
    insert_item(server["data_dir"], title="Sortcase Zulu", media_type="book",
                created_at="2026-02-01 00:00:00")

    def newest_first():
        text = pg.locator("#item-grid").inner_text()
        return text.index("Sortcase Zulu") < text.index("Sortcase Alpha")

    pg.goto(f"{base}/browse?q=Sortcase&sort=newest")
    row = _save(pg, "Recent first")
    assert "sort=newest" in _link(pg, "Recent first").get_attribute("href")

    # This device prefers Title A-Z; the saved sort must still win.
    pg.evaluate("() => localStorage.setItem('shelf-sort', 'title_asc')")
    _fresh_browse(pg, base)
    expect(pg.locator('select[name="sort"]')).to_have_value("title_asc")
    _open_panel(pg)
    _link(pg, "Recent first").click()
    pg.wait_for_url(re.compile(r"sort=newest"))
    expect(pg.locator('select[name="sort"]')).to_have_value("newest")
    expect(pg.locator("#item-grid")).to_contain_text("Sortcase Zulu")
    assert newest_first()

    # A rename swaps the panel; it must not rewrite the address.
    _open_panel(pg)
    _rename(pg, row, "Latest first")
    pg.wait_for_timeout(200)
    assert "sort=newest" in pg.url
    pg.reload()
    expect(pg.locator('select[name="sort"]')).to_have_value("newest")
    expect(pg.locator("#item-grid")).to_contain_text("Sortcase Zulu")
    assert newest_first()
    _finish(pg, ctx)


# 5 --------------------------------------------------------------------------


def test_a_search_for_a_deleted_location_still_says_so(server_factory, browser):
    server, ctx, pg = _boot(server_factory, browser, DESKTOP)
    base = server["url"]
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        location = conn.execute("INSERT INTO locations (name, sort_order) VALUES ('Doomed Shelf', 1)").lastrowid
        conn.execute("UPDATE items SET location_id = ? WHERE title = 'Alpha Book'", (location,))
        conn.commit()
    finally:
        conn.close()

    pg.goto(f"{base}/browse?location_filter={location}")
    expect(pg.locator("#item-grid")).to_contain_text("Alpha Book")
    _save(pg, "On the shelf")

    # The real route, so the item and its copy are cleared with the location.
    csrf = next(c["value"] for c in ctx.cookies() if c["name"] == "csrf_token")
    gone = ctx.request.post(f"{base}/api/locations/{location}/delete", headers={"X-CSRF-Token": csrf})
    assert gone.ok

    _fresh_browse(pg, base)
    _open_panel(pg)
    _link(pg, "On the shelf").click()
    pg.wait_for_url(re.compile(r"location_filter="))
    chip = _chips(pg).filter(has_text="no longer exists")
    expect(chip).to_have_count(1)
    expect(pg.locator("#item-grid")).not_to_contain_text("Alpha Book")

    _change_sort(pg)
    expect(chip).to_have_count(1)
    assert f"location_filter={location}" in pg.url
    _finish(pg, ctx)


# 6 --------------------------------------------------------------------------


def test_a_refused_save_keeps_the_typed_name_and_focus(server_factory, browser):
    server, ctx, pg = _boot(server_factory, browser, DESKTOP)
    base = server["url"]
    pg.goto(f"{base}/browse?q=Alpha")
    _save(pg, "Same name")

    field = pg.locator("#saved-search-name")
    field.fill("Same name")
    with pg.expect_response(_is_saved_post):
        pg.get_by_test_id("saved-searches-save").click()
    expect(pg.get_by_test_id("saved-searches-notice")).to_have_text(
        "You already have a saved search with that name.")
    expect(field).to_have_value("Same name")
    expect(field).to_be_focused()
    assert _saved_names(server) == ["Same name"]
    _settled(pg)

    # Nothing chosen: no filter, the default sort.
    _fresh_browse(pg, base)
    _open_panel(pg)
    field = pg.locator("#saved-search-name")
    field.fill("Empty one")
    with pg.expect_response(_is_saved_post):
        pg.get_by_test_id("saved-searches-save").click()
    expect(pg.get_by_test_id("saved-searches-notice")).to_have_text(
        "Choose a filter or a sort order first.")
    expect(field).to_have_value("Empty one")
    expect(field).to_be_focused()
    assert _saved_names(server) == ["Same name"]
    _finish(pg, ctx)


def _notice_in_sight(pg):
    """`to_be_visible` passes for text scrolled out of the panel, so measure it."""
    return pg.evaluate("""() => {
        const n = document.querySelector('[data-testid="saved-searches-notice"]').getBoundingClientRect();
        const p = document.querySelector('#saved-searches-panel').getBoundingClientRect();
        return n.height > 0 && n.top >= Math.max(p.top, 0) && n.bottom <= Math.min(p.bottom, innerHeight);
    }""")


def test_a_refusal_is_in_sight_under_a_full_list(server_factory, browser):
    server, ctx, pg = _boot(server_factory, browser, MOBILE)
    for n in range(50):
        _seed_saved(server, f"Row {n:02d}")
    pg.goto(f"{server['url']}/browse?q=Alpha")
    _open_panel(pg)

    pg.locator("#saved-search-name").fill("Extra")
    with pg.expect_response(_is_saved_post):
        pg.get_by_test_id("saved-searches-save").click()
    notice = pg.get_by_test_id("saved-searches-notice")
    expect(notice).to_have_text("You have 50 saved searches here. Delete one first.")
    expect(pg.locator("#saved-search-name")).to_be_focused()
    _settled(pg)
    assert _notice_in_sight(pg)

    row = _row_id(_link(pg, "Row 49"))
    pg.get_by_test_id(f"saved-search-row-{row}").locator("summary").click()
    field = pg.get_by_test_id(f"saved-search-rename-input-{row}")
    field.fill("Row 00")
    with pg.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/rename")):
        field.press("Enter")
    expect(notice).to_have_text("You already have a saved search with that name.")
    expect(field).to_be_focused()
    _settled(pg)
    assert _notice_in_sight(pg)
    _finish(pg, ctx)


# 7 --------------------------------------------------------------------------


def test_keyboard_and_focus_through_the_panel(server_factory, browser):
    server, ctx, pg = _boot(server_factory, browser, DESKTOP)
    base = server["url"]
    pg.goto(f"{base}/browse?q=Alpha")
    _open_panel(pg)

    # Save with Enter: focus lands on the new link.
    pg.locator("#saved-search-name").fill("Keys")
    with pg.expect_response(_is_saved_post):
        pg.locator("#saved-search-name").press("Enter")
    expect(_link(pg, "Keys")).to_be_focused()
    _settled(pg)
    row = _row_id(_link(pg, "Keys"))

    # Rename with Enter: focus lands on the renamed link.
    _rename(pg, row, "Keys two", press_enter=True)
    expect(_link(pg, "Keys two")).to_be_focused()

    # Delete: focus lands on the heading.
    _delete(pg, row, "Delete the saved search Keys two?")
    expect(pg.locator("#saved-searches-heading")).to_be_focused()

    # Escape closes the panel and puts focus on its button.
    pg.keyboard.press("Escape")
    expect(_panel(pg)).to_be_hidden()
    expect(_button(pg)).to_have_attribute("aria-expanded", "false")
    expect(_button(pg)).to_be_focused()
    _finish(pg, ctx)


def test_escape_closes_the_panel_and_keeps_a_selection(server_factory, browser):
    server, ctx, pg = _boot(server_factory, browser, DESKTOP)
    base = server["url"]
    pg.goto(f"{base}/browse")
    pg.get_by_role("button", name="Select", exact=True).click()
    pg.locator("a[data-item-id]").first.click()
    selected = pg.get_by_text("1 selected", exact=True)
    expect(selected).to_be_visible()

    for start in ("button", "field"):
        _button(pg).focus()
        pg.keyboard.press("Enter")
        expect(_panel(pg)).to_be_visible()
        if start == "field":
            pg.locator("#saved-search-name").focus()
        pg.keyboard.press("Escape")
        expect(_panel(pg)).to_be_hidden()
        expect(_button(pg)).to_be_focused()
        expect(selected).to_be_visible()

    # With the panel closed, Escape leaves Select mode as before.
    pg.locator("h1").click()
    pg.keyboard.press("Escape")
    expect(selected).to_have_count(0)
    _finish(pg, ctx)


# 8 --------------------------------------------------------------------------


def test_a_second_delete_while_the_first_is_pending_is_dropped(server_factory, browser):
    server, ctx, pg = _boot(server_factory, browser, DESKTOP)
    base = server["url"]
    _seed_saved(server, "First one")
    _seed_saved(server, "Second one")
    pg.goto(f"{base}/browse")
    _open_panel(pg)
    first = _row_id(_link(pg, "First one"))
    second = _row_id(_link(pg, "Second one"))

    messages = []

    def accept(dialog):
        messages.append(dialog.message)
        dialog.accept()

    pg.on("dialog", accept)
    held = []
    calls = _hold(pg, "**/api/saved-searches/*", "DELETE", held)
    pg.get_by_test_id(f"saved-search-delete-{first}").click()
    _wait_until(pg, lambda: len(held) == 1, "the first DELETE")
    pg.get_by_test_id(f"saved-search-delete-{second}").click()
    pg.wait_for_timeout(400)
    assert messages == ["Delete the saved search First one?"]
    assert len(calls) == 1

    _release(held)
    expect(pg.get_by_test_id(f"saved-search-row-{first}")).to_have_count(0)
    expect(pg.get_by_test_id(f"saved-search-row-{second}")).to_have_count(1)
    _settled(pg)
    assert _saved_names(server) == ["Second one"]
    _finish(pg, ctx)


# 9 --------------------------------------------------------------------------


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_an_unbroken_name_fits_the_panel_and_the_page(server_factory, browser, viewport):
    server, ctx, pg = _boot(server_factory, browser, viewport)
    base = server["url"]
    name = "W" * 60
    _seed_saved(server, name)
    pg.goto(f"{base}/browse")
    _open_panel(pg)
    link = _link(pg, name)
    expect(link).to_be_visible()
    pg.get_by_test_id(f"saved-search-row-{_row_id(link)}").locator("summary").click()
    expect(pg.get_by_test_id(f"saved-search-rename-input-{_row_id(link)}")).to_be_visible()

    page_fits = pg.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")
    panel_fits = pg.evaluate(
        "() => { const p = document.querySelector('#saved-searches-panel');"
        " return p.scrollWidth <= p.clientWidth; }"
    )
    assert page_fits, "the page scrolls sideways"
    assert panel_fits, "the panel scrolls sideways"
    _finish(pg, ctx)
