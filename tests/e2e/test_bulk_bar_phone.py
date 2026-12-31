"""E2E: selecting cards on a phone, and the short bulk bar with its Actions button.

The fault these tests hold off: the first tap opened a bar over the lower half of
the window, and a quick tap on the next card landed on it. So the rule is that
nothing appears and nothing moves on the first tap after Select.

The taps that prove it are raw (`_tap`), at positions read once, before the first
tap. `locator.tap()` waits and scrolls until the card can be hit, which hides the
fault.
"""
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
    open_bulk_actions,
)

pytestmark = pytest.mark.e2e

MANY = "BulkPhone Many"
ONE = "BulkPhone Lonely"
COUNT = {MANY: 24, ONE: 1}
PHONES = [(390, 844), (320, 568), (844, 390)]

# By its binding, not by its text: the label is translated.
SELECT = "button:has(span[x-text='selectModeLabel'])"
SELECT_ALL = "button[\\@click='selectAll()']"
DESELECT_ALL = "button[\\@click='deselectAll()']"
HELP = "#shortcut-help-trigger"

# The part of each card that can be seen: above the bar when it shows, else above
# the window's edge. 60px at the top is the page header.
_AIM = """() => {
    const bar = document.querySelector('[data-testid=bulk-bar]');
    const edge = bar.getClientRects().length ? bar.getBoundingClientRect().top : innerHeight;
    return [...document.querySelectorAll('a[data-item-id]')].map(card => {
        const box = card.getBoundingClientRect();
        const top = Math.max(box.top, 60), bottom = Math.min(box.bottom, edge);
        return {id: card.dataset.itemId, x: box.left + box.width * 0.6,
                y: (top + bottom) / 2, shown: bottom - top};
    }).filter(card => card.shown >= 12);
}"""

# Leaves a 24px slice of a later row at the bottom of what can be seen.
_SCROLL_TO_SLICE = """() => {
    const bar = document.querySelector('[data-testid=bulk-bar]');
    const edge = bar.getClientRects().length ? bar.getBoundingClientRect().top : innerHeight;
    const card = document.querySelectorAll('a[data-item-id]')[8];
    scrollBy(0, card.getBoundingClientRect().top - (edge - 24));
}"""

_BOX = """(selector) => {
    const box = document.querySelector(selector).getBoundingClientRect();
    return [box.left, box.top, box.width, box.height].map(n => Math.round(n * 10) / 10);
}"""


@pytest.fixture(scope="module")
def books(live_server):
    """A long list and a list of one, removed at the end: the server is shared (G34)."""
    data = live_server["data_dir"]
    for prefix, count in COUNT.items():
        for n in range(count):
            insert_item(data, title=f"{prefix} {n:02d}", media_type="book")
    yield
    conn = sqlite3.connect(str(data / "shelf.db"))
    try:
        # Off by default on a raw connection, and the cascade needs it (G149).
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("DELETE FROM items WHERE title LIKE 'BulkPhone %'")
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def browse(browser, live_server, setup_admin, books):
    """Opens a signed-in Browse page at a size, with Select pressed."""
    opened = []

    def _open(width, height, query=MANY, locale="en-US", touch=True):
        ctx = browser.new_context(
            viewport={"width": width, "height": height}, locale=locale,
            has_touch=touch, is_mobile=touch and width < 1024,
        )
        pg = attach_page_guard(ctx.new_page())
        opened.append((ctx, pg))
        pg.goto(f"{live_server['url']}/login")
        pg.fill("input[name=username]", setup_admin["username"])
        pg.fill("input[name=password]", setup_admin["password"])
        pg.click("button[type=submit]")
        pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
        _start(pg, live_server, query)
        return pg

    yield _open
    for ctx, pg in opened:
        assert_page_quiet(pg)
        assert_page_clean(pg)
        ctx.close()


def _start(pg, server, query=MANY):
    pg.goto(f"{server['url']}/browse?q={query.replace(' ', '+')}")
    pg.wait_for_load_state("networkidle")
    expect(_cards(pg)).to_have_count(COUNT[query])
    _press(pg.locator(SELECT))
    expect(pg.locator(SELECT_ALL)).to_be_visible()
    _painted(pg)


def _press(control):
    """A tap, or a click in a window that has no touch screen."""
    if control.evaluate("() => matchMedia('(pointer: coarse)').matches"):
        control.tap()
    else:
        control.click()


def _painted(pg):
    """Two frames: Alpine shows and hides a frame after the state changes (G286)."""
    pg.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")


def _cards(pg):
    return pg.locator("a[data-item-id]")


def _bar(pg):
    return pg.get_by_test_id("bulk-bar")


def _actions(pg):
    return pg.get_by_test_id("bulk-actions")


def _panel(pg):
    return pg.locator("#bulk-panel")


def _box(pg, selector):
    return pg.evaluate(_BOX, selector)


def _expect_count(pg, count):
    expect(_bar(pg).locator("[x-text='selectedLabel']")).to_have_text(f"{count} selected")


def _expect_closed(pg):
    _painted(pg)
    expect(_actions(pg)).to_have_attribute("aria-expanded", "false")
    expect(_panel(pg)).to_be_hidden()


def _tap(pg, spot):
    pg.touchscreen.tap(spot["x"], spot["y"])


def _show_cards(pg):
    """The list starts below the fold on a short window: put its second card mid-window."""
    pg.evaluate("""() => {
        const box = document.querySelectorAll('a[data-item-id]')[1].getBoundingClientRect();
        if (box.top + 40 > innerHeight / 2) scrollBy(0, box.top + 40 - innerHeight / 2);
    }""")
    _painted(pg)


def _has_focus(pg, selector):
    return pg.evaluate("(selector) => document.activeElement.matches(selector)", selector)


# --- 1. Quick taps -----------------------------------------------------------


@pytest.mark.parametrize("second", ["neighbour", "slice"])
@pytest.mark.parametrize("width, height", PHONES)
def test_two_quick_taps_select_both_cards(browse, width, height, second):
    pg = browse(width, height)
    if second == "slice":
        pg.evaluate(_SCROLL_TO_SLICE)
        _painted(pg)
    else:
        _show_cards(pg)
    aim = pg.evaluate(_AIM)
    assert len(aim) >= 2, aim
    first, other = aim[0], aim[-1] if second == "slice" else aim[1]
    if second == "slice":
        assert 20 <= other["shown"] <= 28, other

    _tap(pg, first)
    pg.wait_for_timeout(100)
    _tap(pg, other)

    _expect_count(pg, 2)
    for spot in (first, other):
        expect(pg.locator(f"a[data-item-id='{spot['id']}'] .ring-shelf-accent")).to_have_count(1)


# --- 2. Nothing moves --------------------------------------------------------


@pytest.mark.parametrize("width", [320, 390, 639, 640, 932, 1023, 1024, 1280])
def test_the_first_tap_moves_nothing(browse, width):
    pg = browse(width, 800)
    _show_cards(pg)
    watched = ["a[data-item-id]"]
    if width < 1024:
        watched += ["[data-testid=bulk-bar]", "[data-testid=bulk-actions]"]
    before = {selector: _box(pg, selector) for selector in watched}
    assert all(box[2] and box[3] for box in before.values()), before

    _tap(pg, pg.evaluate(_AIM)[0])
    _expect_count(pg, 1)
    _painted(pg)

    assert {selector: _box(pg, selector) for selector in watched} == before


@pytest.mark.parametrize("locale", ["en-US", "de-DE"])
@pytest.mark.parametrize("width", [320, 390, 639, 640])
def test_the_first_use_tip_does_not_widen_the_page(browse, width, locale):
    """Past the edge it made a phone lay the page out wider while it showed, so the
    cards moved when it went: at the first tap, if it was still there."""
    pg = browse(width, 800, locale=locale)
    pg.evaluate("localStorage.removeItem('shelf-select-used')")
    pg.mouse.move(0, 0)
    pg.locator(SELECT).hover()
    tip = pg.get_by_test_id("select-tip")
    expect(tip).to_be_visible()
    expect(tip).to_have_css("transform", "none")  # grown to its full size
    assert pg.evaluate("() => [innerWidth, document.documentElement.scrollWidth]") == [width, width]
    left, _top, wide, _high = _box(pg, "[data-testid=select-tip]")
    assert wide >= 100 and left >= 0 and left + wide <= width, (left, wide)


# --- 3. The panel ------------------------------------------------------------


@pytest.mark.parametrize("query", [MANY, ONE])
@pytest.mark.parametrize("width, height", [(390, 844), (320, 568), (568, 320), (844, 390)])
def test_actions_opens_the_panel_above_itself(browse, width, height, query):
    pg = browse(width, height, query)
    _cards(pg).first.tap()
    _expect_count(pg, 1)
    _expect_closed(pg)
    expect(_actions(pg)).to_have_attribute("aria-controls", "bulk-panel")
    place = _box(pg, "[data-testid=bulk-actions]")
    card = _box(pg, "a[data-item-id]")

    _actions(pg).tap()
    expect(_actions(pg)).to_have_attribute("aria-expanded", "true")
    expect(_panel(pg)).to_be_visible()
    _painted(pg)
    assert _box(pg, "[data-testid=bulk-actions]") == place
    assert _box(pg, "a[data-item-id]") == card
    assert _bar(pg).bounding_box()["height"] <= height / 2 + 0.5
    # Delete is last. The click scrolls the panel to it and checks nothing covers it.
    _panel(pg).locator("button").last.click(trial=True)

    _actions(pg).tap()
    _expect_closed(pg)
    assert _box(pg, "[data-testid=bulk-actions]") == place


# --- 4. Closed again at zero -------------------------------------------------


@pytest.mark.parametrize("how", ["deselect all", "last card off", "done"])
def test_the_panel_does_not_open_by_itself_after_the_selection_was_empty(browse, how):
    pg = browse(390, 844)
    _cards(pg).first.tap()
    _expect_count(pg, 1)
    open_bulk_actions(pg)
    expect(_panel(pg)).to_be_visible()

    if how == "deselect all":
        pg.locator(DESELECT_ALL).tap()
    elif how == "last card off":
        _cards(pg).first.tap()
    else:
        pg.locator(SELECT).tap()
        expect(_bar(pg)).to_be_hidden()
        pg.locator(SELECT).tap()
    _expect_count(pg, 0)

    _cards(pg).first.tap()
    _expect_count(pg, 1)
    _expect_closed(pg)


# --- 5. Escape ---------------------------------------------------------------


def _open_panel(browse, width=390, height=844, touch=True):
    pg = browse(width, height, touch=touch)
    _press(_cards(pg).first)
    _expect_count(pg, 1)
    open_bulk_actions(pg)
    expect(_panel(pg)).to_be_visible()
    return pg


def test_escape_closes_the_panel_and_then_leaves_select_mode(browse):
    pg = _open_panel(browse)
    pg.keyboard.press("Escape")
    _expect_closed(pg)
    expect(_actions(pg)).to_be_focused()
    _expect_count(pg, 1)

    pg.keyboard.press("Escape")
    expect(_bar(pg)).to_be_hidden()
    expect(pg.locator(SELECT)).to_have_text("Select")


def test_escape_in_a_panel_field_only_leaves_the_field(browse):
    pg = _open_panel(browse)
    field = pg.locator("#bulk-series")
    field.tap()
    expect(field).to_be_focused()
    pg.keyboard.press("Escape")
    expect(field).not_to_be_focused()
    _painted(pg)
    expect(_panel(pg)).to_be_visible()
    _expect_count(pg, 1)

    pg.keyboard.press("Escape")
    _expect_closed(pg)
    _expect_count(pg, 1)


@pytest.mark.parametrize("opened_narrow", [False, True])
def test_one_escape_leaves_select_mode_in_a_wide_window(browse, opened_narrow):
    if opened_narrow:
        pg = _open_panel(browse)
        pg.set_viewport_size({"width": 1280, "height": 800})
    else:
        pg = browse(1280, 800)
        _cards(pg).first.tap()
    _expect_count(pg, 1)
    expect(_bar(pg)).to_be_visible()
    expect(_actions(pg)).to_be_hidden()

    pg.keyboard.press("Escape")
    expect(_bar(pg)).to_be_hidden()
    expect(pg.locator(SELECT)).to_have_text("Select")


@pytest.mark.parametrize("focus", ["close button", "plain text clicked"])
@pytest.mark.parametrize("width, panel_open", [(390, True), (390, False), (1280, True)])
def test_escape_in_the_keyboard_help_closes_only_the_help(browse, width, panel_open, focus):
    """A click on plain text in the help leaves the focus on the page's body, so the
    key does not come from inside the help. With a mouse, because a touch screen
    has no button for the help."""
    pg = _open_panel(browse, width, 844, touch=False)
    if not panel_open:
        _press(_actions(pg))
        _expect_closed(pg)
    modal = pg.locator("#shortcut-modal")
    pg.locator(HELP).focus()
    pg.keyboard.press("Enter")
    expect(modal).to_be_visible()
    expect(pg.locator("#shortcut-modal-close")).to_be_focused()
    if focus == "plain text clicked":
        modal.locator("h3").click()
        expect(pg.locator("body")).to_be_focused()

    pg.keyboard.press("Escape")
    expect(modal).to_be_hidden()
    _painted(pg)
    expect(pg.locator(HELP)).to_be_focused()
    if panel_open:
        expect(_panel(pg).locator("button").last).to_be_visible()
    else:
        _expect_closed(pg)
    _expect_count(pg, 1)

    pg.keyboard.press("Escape")
    if width < 1024 and panel_open:
        _expect_closed(pg)
        expect(_actions(pg)).to_be_focused()
        _expect_count(pg, 1)
    else:
        expect(_bar(pg)).to_be_hidden()


# --- 6. Keyboard -------------------------------------------------------------


def _tab_to_select_all(pg):
    pg.locator(SELECT).focus()
    for _ in range(4):
        pg.keyboard.press("Tab")
        if _has_focus(pg, SELECT_ALL):
            return
    raise AssertionError("Tab never reached Select All")


def test_nothing_can_be_pressed_for_an_empty_selection(browse):
    pg = browse(390, 844)
    _expect_count(pg, 0)
    expect(_actions(pg)).to_be_disabled()
    _tab_to_select_all(pg)
    pg.keyboard.press("Tab")
    assert not _has_focus(pg, DESELECT_ALL)

    _cards(pg).first.tap()
    _expect_count(pg, 1)
    expect(_actions(pg)).to_be_enabled()
    expect(pg.locator(DESELECT_ALL)).to_be_visible()
    _tab_to_select_all(pg)
    pg.keyboard.press("Tab")
    assert _has_focus(pg, DESELECT_ALL)


def test_tab_goes_from_actions_into_the_panel(browse):
    pg = browse(390, 844)
    _cards(pg).first.tap()
    _expect_count(pg, 1)
    expect(_actions(pg)).to_be_enabled()
    # The first control after the bar in the page. The closed panel is stepped over.
    pg.get_by_test_id("view-grid").focus()
    pg.keyboard.press("Shift+Tab")
    expect(_actions(pg)).to_be_focused()
    pg.keyboard.press("Enter")
    expect(_panel(pg)).to_be_visible()
    expect(_actions(pg)).to_be_focused()
    pg.keyboard.press("Tab")
    expect(_panel(pg).locator("select").first).to_be_focused()


# --- 7. The narrowest window -------------------------------------------------


@pytest.mark.parametrize("touch", [True, False])
@pytest.mark.parametrize("locale, lang", [("en-US", "en"), ("de-DE", "de")])
def test_the_row_fits_at_320_px(browse, locale, lang, touch):
    """Element boxes, not only the page width (G43). Only a window with a mouse has
    the round help button, which the row must clear."""
    pg = browse(320, 568, locale=locale, touch=touch)
    if touch:
        expect(pg.locator(HELP)).to_be_hidden()
    expect(pg.locator("html")).to_have_attribute("lang", lang)
    label = _bar(pg).locator("[x-text='selectedLabel']")
    everything = COUNT[MANY]
    hidden = everything - 1
    long_text = {
        "en": f"{everything} selected, {hidden} not in the list",
        "de": f"{everything} ausgewählt, {hidden} nicht in der Liste",
    }[lang]
    button_width = _box(pg, "[data-testid=bulk-actions]")[2]
    for state in ("nothing", "all", "all but one hidden"):
        if state == "all":
            _press(pg.locator(SELECT_ALL))
            expect(label).to_contain_text(str(everything))
        elif state == "all but one hidden":
            # "BulkPhone Many" to "BulkPhone Many 01": one card stays.
            search = pg.locator("input[name=q]:visible")
            search.press("End")
            search.press_sequentially(" 01")
            expect(_cards(pg)).to_have_count(1)
            expect(label).to_have_text(long_text)
        else:
            expect(label).to_contain_text("0")
        _painted(pg)
        assert _box(pg, "[data-testid=bulk-actions]")[2] == button_width, state
        boxes = {
            "count": _box(pg, "[x-text='selectedLabel']"),
            "actions": _box(pg, "[data-testid=bulk-actions]"),
        }
        if not touch:
            boxes["help"] = _box(pg, HELP)
        for name, (left, top, width, height) in boxes.items():
            assert width and height, boxes
            assert left >= 0 and left + width <= 320, (name, boxes)
            assert top >= 0 and top + height <= 568, (name, boxes)
        in_order = [boxes[name] for name in ("help", "count", "actions") if name in boxes]
        for one, following in zip(in_order, in_order[1:]):
            assert one[0] + one[2] <= following[0], boxes
        assert pg.evaluate(
            "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"
        )


# --- 8. A wide window --------------------------------------------------------


def test_a_wide_window_shows_the_whole_bar_once_something_is_selected(browse):
    pg = browse(1280, 800)
    expect(_bar(pg)).to_be_hidden()
    expect(_actions(pg)).to_be_hidden()

    _cards(pg).first.tap()
    _expect_count(pg, 1)
    expect(_bar(pg)).to_be_visible()
    expect(_actions(pg)).to_be_hidden()
    expect(_panel(pg).locator("button").last).to_be_visible()


# --- 9. Messages while the bar is open ---------------------------------------


def _toast_and_bar(pg, text):
    """Raise a message; its bottom edge and the bar's top edge."""
    pg.evaluate("(text) => showToast(text, 'success')", text)
    toast = pg.locator("#toast-container > div").filter(has_text=text)
    expect(toast).to_be_visible()
    _painted(pg)
    box = toast.bounding_box()
    assert box["y"] >= 0
    return box["y"] + box["height"], pg.get_by_test_id("bulk-bar").bounding_box()["y"]


@pytest.mark.parametrize("query", [MANY, ONE])
@pytest.mark.parametrize("width, height, touch", [(390, 844, True), (1280, 800, False)], ids=["phone", "desktop"])
def test_a_message_shows_above_the_open_bar(browse, width, height, touch, query):
    """The bar stays open after an edit, so its fields must stay in view."""
    pg = browse(width, height, touch=touch, query=query)
    _press(_cards(pg).first)
    _expect_count(pg, 1)
    _painted(pg)
    toast, bar = _toast_and_bar(pg, "First edit")
    assert toast <= bar
    if touch:
        # The same message moves up when the panel opens under it.
        open_bulk_actions(pg)
        _painted(pg)
        toast, bar = _toast_and_bar(pg, "Second edit")
        assert toast <= bar

    _press(pg.locator(SELECT))
    expect(_bar(pg)).to_be_hidden()
    _painted(pg)
    assert pg.evaluate("document.getElementById('toast-container').style.bottom") == ""
