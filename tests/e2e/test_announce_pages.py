"""E2E: the item page, Settings, Stats, Trash and the menus with a screen reader:
names, states, where the focus is, and what is spoken after a save.

Speech is read as in test_announce.py. The focus is read after a key press, because
a pressed button that a swap replaces is where it gets lost.
"""
import contextlib
import re
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, insert_item
from tests.e2e.test_announce import _hears, _hears_nothing, _record

pytestmark = pytest.mark.e2e


@pytest.fixture(autouse=True)
def _spoken(browser):
    browser.speaks = True
    yield
    browser.speaks = False


@pytest.fixture
def pg(authed_page):
    _record(authed_page)
    yield authed_page
    assert_page_clean(authed_page)


@pytest.fixture
def open_item(live_server, pg):
    def open_(isbn, title, **fields):
        item = insert_item(live_server["data_dir"], isbn=isbn, title=title, **fields)
        pg.goto(f"{live_server['url']}/item/{item}")
        pg.wait_for_load_state("networkidle")
        return item
    return open_


def _bound(pg):
    """The swap has settled: its controls work and the focus is placed (G189)."""
    expect(pg.locator(".htmx-added")).to_have_count(0)


def _button(pg, name, within="body"):
    return pg.locator(within).get_by_role("button", name=name, exact=True)


# --- The item page ---

def test_a_status_is_pressed_and_keeps_the_focus(pg, open_item):
    open_item("9781780041001", "Pages Status Book")
    status = "#reading-status-section"
    for name, said in (("Want to Read", "Want to Read"), ("Reading", "Reading"),
                       ("Paused", "Paused"), ("Did not finish", "Did not finish"), ("Read", "Read")):
        button = _button(pg, name, status)
        expect(button).to_have_attribute("aria-pressed", "false")
        button.focus()
        pg.keyboard.press("Enter")
        expect(button).to_have_attribute("aria-pressed", "true")
        _bound(pg)
        expect(button).to_be_focused()
        expect(pg.locator(f"{status} button[id^='status-'][aria-pressed='true']")).to_have_count(1)
        _hears(pg, ("polite", f"Status: {said}"))


def test_clear_status_has_a_name_and_leaves_the_focus_in_the_row(pg, open_item):
    open_item("9781780041018", "Pages Clear Book", reading_status="reading")
    _button(pg, "Clear status").focus()
    pg.keyboard.press("Enter")
    expect(_button(pg, "Clear status")).to_have_count(0)
    expect(_button(pg, "Want to Read")).to_be_focused()
    _hears(pg, ("polite", "Status: Cleared"))


def test_tags_are_said_named_and_keep_the_focus(pg, open_item):
    open_item("9781780041025", "Pages Tag Book")
    field = pg.get_by_role("combobox", name="Add tag")
    field.focus()
    for tag in ("pages-a", "pages-b", "pages-c"):
        pg.keyboard.type(tag)
        pg.keyboard.press("Enter")
        expect(_button(pg, f"Remove tag: {tag}")).to_be_visible()
        _bound(pg)
        expect(field).to_be_focused()
        expect(field).to_have_value("")
        _hears(pg, ("polite", f"Tag added: {tag}"))
    # The next tag, the one before the last, and with none left the field.
    for tag, then in (("pages-b", _button(pg, "Remove tag: pages-c")),
                      ("pages-c", _button(pg, "Remove tag: pages-a")), ("pages-a", field)):
        _button(pg, f"Remove tag: {tag}").focus()
        pg.keyboard.press("Enter")
        expect(_button(pg, f"Remove tag: {tag}")).to_have_count(0)
        expect(then).to_be_focused()
        _hears(pg, ("polite", f"Tag removed: {tag}"))


def test_enter_in_an_empty_tag_field_does_nothing(pg, open_item):
    open_item(None, "Pages No Tag Book")
    asked = []
    pg.on("request", lambda r: asked.append(r.url) if r.method == "POST" else None)
    field = pg.get_by_role("combobox", name="Add tag")
    for typed in ("", "  "):
        field.fill(typed)
        field.press("Enter")
        expect(field).to_have_value("")
    _hears_nothing(pg)
    assert asked == []


def test_series_tags_are_said_and_keep_the_focus(live_server, pg):
    insert_item(live_server["data_dir"], isbn="9781780041131", title="Pages Series Book",
                series_name="Pages Series", series_position=1, owned=1)
    pg.goto(f"{live_server['url']}/series/Pages%20Series")
    pg.wait_for_load_state("networkidle")
    expect(pg.get_by_role("heading", name="Tags for this series", exact=True)).to_be_visible()
    field = pg.locator("#series-tags").get_by_role("combobox", name="Add tag")
    field.focus()
    for tag in ("pages-s1", "pages-s2", "pages-s3"):
        pg.keyboard.type(tag)
        pg.keyboard.press("Enter")
        expect(_button(pg, f"Remove tag: {tag}")).to_be_visible()
        _bound(pg)
        expect(field).to_be_focused()
        expect(field).to_have_value("")
        _hears(pg, ("polite", f"Tag added: {tag}"))
    for tag, then in (("pages-s2", _button(pg, "Remove tag: pages-s3")),
                      ("pages-s3", _button(pg, "Remove tag: pages-s1")), ("pages-s1", field)):
        _button(pg, f"Remove tag: {tag}").focus()
        pg.keyboard.press("Enter")
        expect(_button(pg, f"Remove tag: {tag}")).to_have_count(0)
        expect(then).to_be_focused()
        _hears(pg, ("polite", f"Tag removed: {tag}"))


# Every answer of an htmx request comes 300 ms late.
_LATE = """() => { const send = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.send = function (...a) { setTimeout(() => send.apply(this, a), 300); }; }"""


@pytest.fixture(params=["item", "series"])
def tag_page(request, live_server, pg):
    """The tag field of an item or of a series, on a slow connection."""
    word = f"Quick {request.param} {datetime.now().timestamp()}"
    item = insert_item(live_server["data_dir"], isbn=None, title=word, series_name=word, owned=1)
    pg.goto(f"{live_server['url']}/item/{item}" if request.param == "item"
            else f"{live_server['url']}/series/{word.replace(' ', '%20')}")
    pg.wait_for_load_state("networkidle")
    pg.evaluate(_LATE)
    field = pg.get_by_role("combobox", name="Add tag")
    field.focus()
    return field


def _tags_on(pg):
    return [b.get_attribute("aria-label").removeprefix("Remove tag: ")
            for b in pg.locator("button[aria-label^='Remove tag: ']").all()]


def test_tags_typed_without_a_pause_lose_no_letter(pg, tag_page):
    pg.evaluate("window.__field = document.activeElement")
    options = tag_page.evaluate("f => f.list.options.length")
    for tag in ("quick-poetry", "quick-signed", "quick-gift", "quick-story"):
        pg.keyboard.type(tag, delay=130)
        pg.keyboard.press("Enter")
        expect(tag_page).to_have_value("")
    pg.keyboard.type("half", delay=130)
    expect(_button(pg, "Remove tag: quick-story")).to_be_visible()
    _bound(pg)
    assert _tags_on(pg) == ["quick-gift", "quick-poetry", "quick-signed", "quick-story"]
    expect(tag_page).to_have_value("half")
    expect(tag_page).to_be_focused()
    # The very same field, so an open list of suggestions stays too.
    assert pg.evaluate("window.__field === document.activeElement")
    assert tag_page.evaluate("f => f.list.options.length") == options


def test_a_refused_tag_comes_back_with_what_waited_behind_it(pg, tag_page):
    refuse = [True]

    def answer(route):
        if "quick-bad" in (route.request.post_data or "") and refuse:
            refuse.clear()
            route.fulfill(status=404, body="Item not found")
        else:
            route.continue_()

    pg.route("**/tags", answer)
    for tag in ("quick-good", "quick-bad", "quick-next"):
        pg.keyboard.type(tag)
        pg.keyboard.press("Enter")
    pg.keyboard.type("quick-mid")
    expect(tag_page).to_have_value("quick-bad; quick-next; quick-mid")
    assert _tags_on(pg) == ["quick-good"]
    pg.keyboard.type("dle, longer than one tag")  # the caret has not moved, and no limit stops it
    expect(tag_page).to_have_value("quick-bad; quick-next; quick-middle, longer than one tag")
    pg.keyboard.press("Enter")
    expect(_button(pg, "Remove tag: quick-middle, longer than one tag")).to_be_visible()
    assert _tags_on(pg) == ["quick-bad", "quick-good", "quick-middle, longer than one tag", "quick-next"]
    expect(tag_page).to_have_value("")
    expect(tag_page).to_have_attribute("maxlength", "40")


def test_a_lone_refused_tag_comes_back_and_one_that_is_there_is_not_called_added(pg, tag_page):
    pg.keyboard.type("quick-one")
    pg.keyboard.press("Enter")
    _hears(pg, ("polite", "Tag added: quick-one"))
    pg.keyboard.type("Quick-One")
    pg.keyboard.press("Enter")
    _hears(pg, ("polite", "This tag is there already: Quick-One"))
    pg.context.set_offline(True)
    pg.keyboard.type("quick-two")
    pg.keyboard.press("Enter")
    expect(tag_page).to_have_value("quick-two")
    pg.context.set_offline(False)
    pg.keyboard.press("Enter")
    expect(_button(pg, "Remove tag: quick-two")).to_be_visible()
    expect(tag_page).to_have_value("")


def _space_presses_nothing(pg):
    """After a mouse press the focus is on something that Space does not press."""
    _bound(pg)
    on = pg.evaluate("""() => { const a = document.activeElement;
        return [a.matches('a, button, input, select'), a.hasAttribute('data-focus-spot')]; }""")
    assert on == [False, True]
    pg.keyboard.press("Space")
    pg.wait_for_timeout(500)


def test_after_a_mouse_press_space_does_not_remove_the_next_tag(pg, tag_page):
    for tag in ("quick-a", "quick-b"):
        pg.keyboard.type(tag)
        pg.keyboard.press("Enter")
    expect(_button(pg, "Remove tag: quick-b")).to_be_visible()
    _bound(pg)
    _button(pg, "Remove tag: quick-a").click()
    expect(_button(pg, "Remove tag: quick-a")).to_have_count(0)
    _space_presses_nothing(pg)
    assert _tags_on(pg) == ["quick-b"]
    # And the last one opens no keyboard on a phone.
    _button(pg, "Remove tag: quick-b").click()
    expect(_button(pg, "Remove tag: quick-b")).to_have_count(0)
    _space_presses_nothing(pg)


def test_after_a_mouse_press_space_leaves_the_status_the_pills_and_trash_alone(live_server, pg, open_item):
    open_item("9781780041162", "Pages Mouse Book", reading_status="reading")
    _button(pg, "Clear status").click()
    expect(_button(pg, "Clear status")).to_have_count(0)
    _space_presses_nothing(pg)
    expect(_button(pg, "Want to Read")).to_have_attribute("aria-pressed", "false")

    pg.goto(f"{live_server['url']}/browse?q=Pages&owned=1")
    pg.wait_for_load_state("networkidle")
    pg.get_by_role("button", name="Remove filter: Owned", exact=True).click()
    expect(pg.locator("[data-remove-filter]")).to_have_count(1)
    expect(pg.locator("[data-focus-spot]:focus")).to_have_count(1)
    _space_presses_nothing(pg)
    expect(pg.locator("[data-remove-filter]")).to_have_count(1)

    now = datetime.now(timezone.utc) + timedelta(minutes=7)
    ids = [insert_item(live_server["data_dir"], isbn=isbn, title=f"Pages Mouse Trash {n}",
                       deleted_at=(now - timedelta(seconds=n)).strftime("%Y-%m-%d %H:%M:%S"))
           for n, isbn in enumerate(("9781780041179", "9781780041186"))]
    pg.goto(f"{live_server['url']}/trash")
    pg.wait_for_load_state("networkidle")
    pg.get_by_test_id(f"trash-restore-item-{ids[0]}").click()
    expect(pg.get_by_test_id(f"trash-item-row-{ids[1]}")).to_be_focused()
    _space_presses_nothing(pg)
    expect(pg.get_by_test_id(f"trash-item-row-{ids[1]}")).to_be_visible()


def test_the_sections_of_an_item_are_headings(pg, open_item):
    open_item("9781780041032", "Pages Heading Book", reading_status="reading", description="About it.")
    for name in ("Synopsis", "Tags", "Status", "Journal", "Lending"):
        heading = pg.get_by_role("heading", name=name, exact=True, level=2)
        expect(heading).to_be_visible()
    # Still as small as before.
    assert pg.get_by_role("heading", name="Lending", exact=True).evaluate(
        "h => getComputedStyle(h).fontSize") == "14px"


@pytest.fixture
def no_borrowers(live_server):
    """Other files leave borrowers on this server, so they are away for one test."""
    def move(where, to):
        with contextlib.closing(sqlite3.connect(live_server["data_dir"] / "shelf.db")) as db, db:
            db.execute("UPDATE borrowers SET household_id = ? WHERE household_id = ?", (to, where))
    move(1, -1)
    yield
    move(-1, 1)


def test_lend_without_a_borrower_says_what_to_do(no_borrowers, pg, open_item):
    open_item("9781780041049", "Pages Lend Book")
    lend = _button(pg, "Lend this item")
    expect(lend).to_have_attribute("aria-expanded", "false")
    help_text = pg.locator("main").get_by_text("Add borrowers in Settings first.")
    expect(help_text).to_be_hidden()
    for _ in range(2):  # opened again, it is said again
        lend.press("Enter")
        expect(lend).to_have_attribute("aria-expanded", "true")
        expect(help_text).to_be_visible()
        _hears(pg, ("polite", "Add borrowers in Settings first."))
        lend.press("Enter")
        expect(help_text).to_be_hidden()
        _hears_nothing(pg)


def test_lending_and_returning_say_so(live_server, pg, open_item):
    name = f"Pages Friend {datetime.now().timestamp()}"
    with contextlib.closing(sqlite3.connect(live_server["data_dir"] / "shelf.db")) as db, db:
        db.execute("INSERT INTO borrowers (name, household_id) VALUES (?, 1)", (name,))
    open_item(None, "Pages Loan Book")
    _button(pg, "Lend this item").press("Enter")
    form = pg.locator("form[action$='/checkout']")
    form.locator("select[name=borrower_id]").select_option(label=name)
    with pg.expect_navigation():
        form.get_by_role("button").press("Enter")
    expect(pg.locator("#toast-container > *")).to_have_count(1)
    _hears(pg, ("polite", f"Lent to {name}"))
    with pg.expect_navigation():
        _button(pg, "Check In").press("Enter")
    _hears(pg, ("polite", f"Returned from {name}"))


def test_delete_shows_no_raw_answer_and_browse_says_it(live_server, pg, open_item):
    open_item("9781780041056", "Pages Delete Book")
    pg.once("dialog", lambda d: d.accept())
    pg.route("**/browse", lambda route: route.fulfill(status=204))  # stay, to look at the button
    delete = _button(pg, "Delete")
    with pg.expect_response(lambda r: r.request.method == "DELETE") as answer:
        delete.press("Enter")
    assert answer.value.ok
    pg.wait_for_timeout(300)
    expect(delete).to_have_text("Delete")
    pg.unroute("**/browse")
    pg.goto(f"{live_server['url']}/browse")
    expect(pg.locator("#toast-container")).to_contain_text("Moved to Trash: Pages Delete Book")
    _hears(pg, ("polite", "Moved to Trash: Pages Delete Book"))


# --- A save that opens another page ---

def test_a_saved_edit_is_said_once_and_not_after_a_reload_or_back(live_server, pg, open_item):
    item = open_item("9781780041063", "Pages Edit Book")
    pg.goto(f"{live_server['url']}/item/{item}/edit")
    pg.fill("input[name=title]", "Pages Edit Book, changed")
    with pg.expect_navigation(url=f"**/item/{item}"):
        pg.keyboard.press("Enter")
    expect(pg.locator("#toast-container")).to_contain_text("Saved")
    _hears(pg, ("polite", "Saved"))
    pg.reload()
    _hears_nothing(pg)
    pg.goto(f"{live_server['url']}/browse")
    pg.go_back()
    _hears_nothing(pg)
    expect(pg.locator("#toast-container > *")).to_have_count(0)


def test_a_refused_edit_does_not_say_saved(live_server, pg, open_item):
    item = open_item("9781780041070", "Pages Refused Book")
    pg.goto(f"{live_server['url']}/item/{item}/edit")
    pg.fill("input[name=isbn]", "9781780041071")
    pg.get_by_test_id("save-btn").press("Enter")
    expect(pg.locator("#item-edit-message")).to_contain_text("check digit")
    pg.goto(f"{live_server['url']}/item/{item}")
    pg.evaluate("window.__heard = []")
    _hears_nothing(pg)


def test_settings_say_what_was_saved(live_server, pg):
    pg.goto(f"{live_server['url']}/settings")
    name = f"Pages Shelf {datetime.now().timestamp()}"
    pg.get_by_placeholder("New location name...").fill(name)
    with pg.expect_navigation():
        pg.keyboard.press("Enter")
    _hears(pg, ("polite", "Location added"))

    pg.get_by_placeholder("New location name...").fill(name)
    with pg.expect_navigation(url="**/settings?location_error=duplicate"):
        pg.keyboard.press("Enter")
    _hears_nothing(pg)

    # A plain form that answers with a redirect. "Add" of the borrower card.
    borrower = pg.get_by_test_id("borrower-add").get_by_role("textbox")
    borrower.fill(name)
    with pg.expect_navigation():
        borrower.press("Enter")
    _hears(pg, ("polite", "Borrower added"))
    pg.on("dialog", lambda d: d.accept())
    row = pg.get_by_test_id("borrower-remove").filter(has=pg.locator("button")).and_(
        pg.locator(f'form[data-confirm*="{name}"]'))
    with pg.expect_navigation():
        row.get_by_role("button", name=f"Remove: {name}", exact=True).press("Enter")
    _hears(pg, ("polite", "Borrower removed"))

    days = pg.locator("#trash_retention_days")
    before = days.input_value()
    for value in ("90", before):
        days.fill(value)
        with pg.expect_navigation():
            pg.keyboard.press("Enter")
        expect(days).to_have_value(value)
        _hears(pg, ("polite", "Saved"))


# --- Settings ---

def test_the_chosen_settings_section_is_pressed(live_server, pg):
    pg.goto(f"{live_server['url']}/settings")
    nav = pg.get_by_role("complementary", name="Settings sections")
    pressed = nav.locator("button[aria-pressed=true]")
    for key in ("integrations", "data", "users", "features", "library"):
        button = nav.get_by_test_id(f"tab-{key}")
        button.press("Enter")
        expect(button).to_have_attribute("aria-pressed", "true")
        expect(pressed).to_have_count(1)


def test_a_new_library_says_that_its_link_is_there(live_server, pg):
    """Answered here, so that no library is left behind."""
    rows = [{"id": 991, "name": "Pages Library", "members": 0, "owners": 0}]

    def answer(route):
        if route.request.method == "GET":
            route.fulfill(json=rows)
        elif route.request.url.endswith("/delete"):
            rows.clear()
            route.fulfill(json={"ok": True})
        else:
            route.fulfill(json={"ok": True, "invite": {"token": "t"}, "library": {"id": 991, "name": "Pages Library"}})
    pg.route(re.compile(r"/api/libraries(/991/.*)?$"), answer)
    pg.goto(f"{live_server['url']}/settings")
    pg.get_by_test_id("tab-users").click()
    link = "Owner invite link for Pages Library. Copy it now: it is not shown again."
    pg.get_by_test_id("libraries-name").fill("Pages Library")
    pg.keyboard.press("Enter")
    _hears(pg, ("polite", link))
    for _ in range(2):  # a second link for the same library is said again
        pg.get_by_test_id("libraries-reissue").click()
        _hears(pg, ("polite", link))
    pg.once("dialog", lambda d: d.accept())
    pg.get_by_test_id("libraries-delete").click()
    _hears(pg, ("polite", "Library deleted"))


HELP = {
    "abs": ("Setup guide", "Connecting to Audiobookshelf"),
    "hardcover": ("Setup guide", "Connecting to Hardcover"),
    "isbndb": ("How to get a key?", "Getting an ISBNdb API Key"),
    "google-books": ("How to get a key?", "Getting a Google Books API key"),
    "tmdb": ("How to get a key?", "Getting a TMDb credential"),
    "igdb": ("How to get credentials?", "Getting IGDB Credentials"),
}


def test_the_help_boxes_in_settings_are_dialogs(live_server, pg):
    pg.goto(f"{live_server['url']}/settings")
    pg.get_by_test_id("tab-integrations").click()
    for key, (opener, title) in HELP.items():
        box = pg.get_by_test_id(f"{key}-help")
        button = box.locator("xpath=..").get_by_role("button", name=opener, exact=True)
        for leave in ("Escape", "Got it", "beside it"):
            button.press("Enter")
            expect(pg.get_by_role("dialog", name=title, exact=True)).to_be_visible()
            expect(box.locator("> div[autofocus]")).to_be_focused()
            assert box.evaluate("d => d.matches(':modal')")
            pg.keyboard.press("Tab")
            expect(box.get_by_role("button", name="Got it")).to_be_focused()
            if leave == "Escape":
                pg.keyboard.press("Escape")
            elif leave == "Got it":
                pg.keyboard.press("Enter")
            else:
                box.get_by_role("heading").click()
                expect(box).to_be_visible()
                pg.mouse.click(5, 300)
            expect(box).to_be_hidden()
            expect(button).to_be_focused()


def test_the_page_behind_a_dialog_takes_no_shortcut(live_server, pg):
    pg.goto(f"{live_server['url']}/settings")
    pg.get_by_test_id("tab-integrations").click()
    box = pg.get_by_test_id("abs-help")
    box.locator("xpath=..").get_by_role("button", name="Setup guide").click()
    expect(box).to_be_visible()
    pg.keyboard.press("?")
    pg.keyboard.press("Escape")
    expect(box).to_be_hidden()
    expect(pg.locator("#shortcut-modal")).to_be_hidden()


# --- Every page ---

def test_the_shortcut_help_is_a_named_dialog(live_server, pg):
    pg.goto(f"{live_server['url']}/account")
    pg.keyboard.press("?")
    box = pg.get_by_role("dialog", name="Keyboard Shortcuts", exact=True)
    expect(box).to_be_visible()
    close = box.get_by_role("button", name="Close", exact=True)
    expect(close).to_be_focused()
    pg.keyboard.press("Enter")
    expect(box).to_be_hidden()


@pytest.mark.parametrize("width,opener,panel", [
    (1280, "[data-nav-group-button]", "[data-nav-group-panel]"),
    (1280, "[data-testid=account-menu-button]", "[data-testid=account-menu-panel]"),
    (800, "[data-testid=nav-menu-button]", "[data-testid=nav-menu-panel]"),
])
def test_escape_in_a_menu_gives_the_focus_back(live_server, pg, width, opener, panel):
    pg.set_viewport_size({"width": width, "height": 800})
    pg.goto(f"{live_server['url']}/account")
    button, menu = pg.locator(opener).first, pg.locator(panel).first
    button.press("Enter")
    expect(menu).to_be_visible()
    expect(button).to_have_attribute("aria-expanded", "true")
    pg.keyboard.press("Tab")
    assert menu.evaluate("m => m.contains(document.activeElement)")
    pg.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(button).to_be_focused()

    # Focus that is elsewhere stays there.
    button.click()
    name = pg.locator("input[x-model='displayName']")
    name.focus()
    pg.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(name).to_be_focused()


def test_a_feature_switch_and_a_new_user_are_said(live_server, pg):
    pg.goto(f"{live_server['url']}/settings?tab=features")
    pg.wait_for_load_state("networkidle")
    pg.on("dialog", lambda d: d.accept())
    pg.get_by_test_id("tab-features").click()
    switch = pg.get_by_test_id("feature-toggle-gifts")
    for _ in range(2):
        before = switch.inner_text()
        switch.press("Enter")
        expect(switch).not_to_have_text(before)
        expect(switch).not_to_have_text("Saving…")
        expect(switch).to_be_focused()
        _hears(pg, ("polite", "Saved"))

    pg.get_by_test_id("tab-users").click()
    name = f"said{int(datetime.now().timestamp())}"
    pg.locator("#new-user-name").fill(name)
    pg.locator("#new-user-password").fill("long-enough-1")
    pg.locator("#new-user-password").press("Enter")
    _hears(pg, ("polite", f"User '{name}' created"))


# --- Trash ---

def test_a_restore_leaves_the_focus_on_the_next_row(live_server, pg):
    now = datetime.now(timezone.utc) + timedelta(minutes=5)  # above what other files left
    ids = [insert_item(live_server["data_dir"], isbn=isbn, title=f"Pages Trash Book {n}",
                       deleted_at=(now - timedelta(seconds=n)).strftime("%Y-%m-%d %H:%M:%S"))
           for n, isbn in enumerate(("9781780041087", "9781780041094", "9781780041100"))]
    pg.goto(f"{live_server['url']}/trash")
    pg.wait_for_load_state("networkidle")
    for gone, then in ((ids[1], ids[2]), (ids[0], ids[2])):
        pg.get_by_test_id(f"trash-restore-item-{gone}").press("Enter")
        expect(pg.get_by_test_id(f"trash-item-row-{gone}")).to_have_count(0)
        expect(pg.get_by_test_id(f"trash-restore-item-{then}")).to_be_focused()
        _hears(pg, ("polite", "Restored 1 item."))
    pg.get_by_test_id(f"trash-select-item-{ids[2]}").check()
    pg.get_by_test_id("trash-restore-selected").press("Enter")
    expect(pg.get_by_test_id(f"trash-item-row-{ids[2]}")).to_have_count(0)
    _hears(pg, ("polite", "Restored 1 item."))
    assert pg.evaluate("document.getElementById('trash-list').contains(document.activeElement)")


def test_delete_permanently_is_said_and_leaves_the_focus_on_the_next_row(live_server, pg):
    # Far above the rows of the other tests: one dated 7 minutes ahead by a test that ran
    # a minute earlier would lie between these two, and would rightly get the focus.
    now = datetime.now(timezone.utc) + timedelta(hours=2)
    ids = [insert_item(live_server["data_dir"], isbn=isbn, title=f"Pages Purge Book {n}",
                       deleted_at=(now - timedelta(seconds=n)).strftime("%Y-%m-%d %H:%M:%S"))
           for n, isbn in enumerate(("9781780041148", "9781780041155"))]
    pg.goto(f"{live_server['url']}/trash")
    pg.wait_for_load_state("networkidle")
    pg.on("dialog", lambda d: d.accept())
    pg.get_by_test_id(f"trash-delete-item-{ids[0]}").press("Enter")
    expect(pg.get_by_test_id(f"trash-item-row-{ids[0]}")).to_have_count(0)
    expect(pg.get_by_test_id(f"trash-restore-item-{ids[1]}")).to_be_focused()
    _hears(pg, ("polite", "Permanently deleted 1 row."))
    pg.get_by_test_id(f"trash-delete-item-{ids[1]}").press("Enter")
    expect(pg.get_by_test_id(f"trash-item-row-{ids[1]}")).to_have_count(0)
    _hears(pg, ("polite", "Permanently deleted 1 row."))
    assert pg.evaluate("document.getElementById('trash-list').contains(document.activeElement)")


# --- Stats ---

def test_a_chart_is_a_named_list_of_its_numbers(live_server, pg):
    insert_item(live_server["data_dir"], isbn="9781780041117", title="Pages Chart Book",
                authors="Pages Chart Author", rating=8)
    pg.goto(f"{live_server['url']}/stats")
    ratings = pg.get_by_test_id("chart-rating")
    expect(ratings.get_by_role("list", name="Your Ratings")).to_be_attached()
    expect(ratings.get_by_role("listitem")).to_have_count(10)
    expect(ratings.get_by_role("listitem").filter(has_text=re.compile(r"^4: [1-9]"))).to_have_count(1)
    expect(pg.get_by_test_id("chart-growth").get_by_role("list", name="Collection Growth")).to_be_attached()
    expect(pg.get_by_test_id("chart-authors").get_by_role("list", name="Top Authors")).to_be_attached()
    # No picture without a name is left.
    expect(pg.locator("main").get_by_role("img")).to_have_count(0)


def test_a_revoked_token_and_a_deleted_user_are_said(live_server, pg):
    """Answered here, so that nothing is left behind."""
    pg.once("dialog", lambda d: d.accept())
    tokens = [{"id": 992, "name": "Pages token", "prefix": "shelf_x", "created_at": None,
               "last_used_at": None, "household_name": "Home"}]
    users = [{"id": 993, "username": "pages", "display_name": "Pages Person", "memberships": [],
              "managed": False, "is_server_admin": False}]

    def answer(rows, listed):
        def _answer(route):
            if route.request.method == "DELETE":
                rows.clear()
                route.fulfill(json={"ok": True})
            else:
                route.fulfill(json=listed(rows))
        return _answer
    pg.route(re.compile(r"/api/tokens(/992)?$"), answer(tokens, lambda r: {"ok": True, "tokens": r}))
    pg.route(re.compile(r"/api/users(/993)?$"), answer(users, lambda r: r))
    pg.goto(f"{live_server['url']}/account")
    pg.get_by_test_id("api-token-revoke").click()
    _hears(pg, ("polite", "Token revoked"))
    expect(pg.locator("#api-tokens-heading")).to_be_focused()

    pg.goto(f"{live_server['url']}/settings")
    pg.get_by_test_id("tab-users").click()
    delete = pg.get_by_test_id("user-delete")
    expect(delete).to_have_accessible_name("Delete Pages Person")
    expect(pg.get_by_test_id("user-server-admin")).to_have_accessible_name("Server admin Pages Person")
    pg.once("dialog", lambda d: d.accept())
    delete.click()
    _hears(pg, ("polite", "User deleted"))
    expect(pg.locator("#users-heading")).to_be_focused()


def test_tick_all_boxes_is_said(live_server, pg):
    """The button of a music release's review form, put on a page that has no form."""
    pg.goto(f"{live_server['url']}/account")
    pg.evaluate("""() => {
        const form = document.createElement('form');
        form.innerHTML = '<input type="checkbox" name="fields"><input type="checkbox" name="fields">' +
            '<button type="button" data-check-all="fields">All</button>';
        document.querySelector('main').prepend(form);
    }""")
    pg.locator("[data-check-all]").click()
    _hears(pg, ("polite", "All boxes ticked"))
    expect(pg.locator('input[name="fields"]:checked')).to_have_count(2)
