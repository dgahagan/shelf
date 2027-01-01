"""E2E: plan a trip and pack, on a phone, by keyboard, on a line that loses
replies, and with two people at once.

Every test brings its own server, so the list and the library are its own (G34).

The rule under test: a box shows what the server saved, never what was pressed.
A held answer is `route.fetch()` at the press and `route.fulfill()` later, so
the press is saved and only the news of it waits. A press inside a row that was
just swapped waits for htmx to bind it first (`_bound`, G189).
"""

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
from tests.e2e.test_up_next import _bound, _login, _release, _wait_until

pytestmark = pytest.mark.e2e

WORD = "Donaudampfschifffahrtsgesellschaftskapitaensmuetzenabzeichen"  # 60 letters
OVERFLOW = "document.documentElement.scrollWidth - document.documentElement.clientWidth"
PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
CLEAR = "Clear the packing list for everyone in this library?"


# --- helpers ------------------------------------------------------------------


@pytest.fixture
def shelf(server_factory, browser):
    """A server of its own, and what a test does to its database."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    contexts = []

    class Shelf:
        url = server["url"]

        def page(self, path="/trip", **context):
            ctx, page = _login(browser, server, credentials, context)
            contexts.append(ctx)
            page.goto(self.url + path)
            return page

        def tab(self, page, path="/trip"):
            """Another tab of the same browser."""
            other = attach_page_guard(page.context.new_page())
            other.goto(self.url + path)
            return other

        def run(self, sql, *params):
            conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
            try:
                rows = conn.execute(sql, params).fetchall()
                conn.commit()
                return rows
            finally:
                conn.close()

        def books(self, *titles, listed=True, household=1):
            ids = []
            for title in titles:
                self.count += 1
                item = insert_item(server["data_dir"], title=title, media_type="book", owned=1,
                                   isbn=f"97800006{self.count:05d}")
                if household != 1:
                    self.run("UPDATE items SET household_id = ? WHERE id = ?", household, item)
                if listed:
                    self.run("INSERT INTO trip_items (item_id, household_id) VALUES (?, ?)", item, household)
                ids.append(item)
            return ids

        def packed(self):
            return dict(self.run("SELECT item_id, packed FROM trip_items"))

        count = 0

    yield Shelf()
    for ctx in contexts:
        ctx.close()


def _box(page, item):
    return page.get_by_test_id(f"trip-pack-{item}")


def _toggle(page, item):
    return page.get_by_test_id(f"trip-toggle-{item}")


def _says(page, item, packed):
    """What a person sees and hears. `to_be_checked` reads a native box's live
    state, so it also catches an <input>, which ticks itself at the press."""
    expect(_box(page, item)).to_be_checked(checked=packed)


def _count(page, text):
    expect(page.get_by_test_id("trip-progress")).to_have_text(text)


def _answer(page, item):
    return page.expect_response(f"**/api/trip/{item}")


def _tab_to(page, locator):
    """Press Tab until it has the focus, as a person would (G288)."""
    for _ in range(80):
        page.keyboard.press("Tab")
        if locator.evaluate("el => el === document.activeElement"):
            return
    raise AssertionError("Tab never reached it")


def _asked(page):
    """Accept every question from here on, and record what was asked: without
    the record, a Clear that no longer asks passes too (G28)."""
    asked = []

    def answer(dialog):
        asked.append(dialog.message)
        dialog.accept()

    page.on("dialog", answer)
    return asked


@pytest.mark.parametrize("width", [1280, 390])
def test_plan_and_pack(shelf, width):
    item, = shelf.books("Holiday Read", listed=False)
    page = shelf.page("/trip?plan=1&q=holiday", viewport={"width": width, "height": 844})
    page.get_by_test_id(f"trip-pick-{item}").check()
    page.get_by_test_id("trip-add").click()

    expect(page.get_by_test_id(f"trip-row-{item}")).to_contain_text("Holiday Read")
    _count(page, "0 of 1 packed")
    _says(page, item, False)
    with _answer(page, item):
        _box(page, item).click()
    _says(page, item, True)
    _count(page, "1 of 1 packed")
    page.reload()
    _says(page, item, True)

    asked = _asked(page)
    page.get_by_test_id("trip-clear").click()
    expect(page.get_by_test_id("trip-empty")).to_be_visible()
    assert asked == [CLEAR]
    assert_page_clean(page)


# --- on a phone ---------------------------------------------------------------


@pytest.mark.parametrize("locale, off", [("en-US", "Not on the list"), ("de-DE", "Nicht auf der Liste")])
def test_nothing_scrolls_sideways_and_the_buttons_can_be_hit(shelf, locale, off):
    listed, gone = shelf.books(f"The {WORD}", WORD)
    waiting, = shelf.books(f"A {WORD}", listed=False)
    shelf.run("UPDATE items SET authors = ?, series_name = ?, series_position = 2", WORD, WORD)
    shelf.run("INSERT INTO locations (name, label) VALUES (?, ?)", WORD, WORD)
    shelf.run("UPDATE items SET location_id = (SELECT MAX(id) FROM locations), owned = (id != ?)", gone)
    page = shelf.page(locale=locale)
    for width in (320, 390, 768, 1280):
        page.set_viewport_size({"width": width, "height": 800})
        page.goto(shelf.url + "/trip")
        expect(page.get_by_test_id(f"trip-row-{gone}").get_by_test_id("trip-note")).to_be_visible()
        expect(page.get_by_test_id(f"trip-row-{listed}")).to_contain_text(f"{WORD} #2")
        assert page.evaluate(OVERFLOW) <= 0, width
        for button in (_box(page, listed), _toggle(page, listed), page.get_by_test_id("trip-refresh"),
                       page.get_by_test_id("trip-plan"), page.get_by_test_id("trip-clear")):
            box = button.bounding_box()
            assert box["height"] >= 44 and box["width"] >= 44, (width, box)
        with _answer(page, listed):
            _toggle(page, listed).click()
        expect(page.get_by_test_id(f"trip-row-{listed}")).to_contain_text(off)
        assert page.evaluate(OVERFLOW) <= 0, width
        assert _toggle(page, listed).bounding_box()["height"] >= 44
        _bound(page)
        with _answer(page, listed):
            _toggle(page, listed).click()
        _says(page, listed, False)
        page.goto(shelf.url + "/trip?plan=1")
        expect(page.get_by_test_id(f"trip-pick-{waiting}")).to_be_visible()
        assert page.evaluate(OVERFLOW) <= 0, width
        page.goto(f"{shelf.url}/trip?plan=1&q=nosuch&item_ids={waiting}&item_ids={gone}&item_ids=99999")
        expect(page.get_by_test_id(f"trip-pick-{waiting}")).to_be_checked()
        expect(page.get_by_test_id("trip-dropped")).to_contain_text(WORD)
        expect(page.get_by_test_id("trip-gone")).to_be_visible()
        expect(page.get_by_test_id("trip-show-all")).to_be_visible()
        assert page.evaluate(OVERFLOW) <= 0, width
    shelf.run("UPDATE items SET deleted_at = datetime('now')")
    for width in (320, 390, 1280):
        page.set_viewport_size({"width": width, "height": 800})
        page.goto(shelf.url + "/trip")
        expect(page.get_by_test_id("trip-in-trash")).to_be_visible()
        assert page.evaluate(OVERFLOW) <= 0, width
    assert_page_quiet(page)


# --- a slow line --------------------------------------------------------------


def test_two_boxes_answered_in_the_other_order_show_no_tick_before_their_answer(shelf):
    first, second = shelf.books("Alpha", "Beta")
    page = shelf.page(**PHONE)
    held = {first: [], second: []}
    calls = []

    def handler(route):
        calls.append(route.request.url)
        item = int(route.request.url.rsplit("/", 1)[1])
        held[item].append([route, route.fetch()])

    page.route("**/api/trip/*", handler)
    try:
        for item in (first, second):
            _box(page, item).tap()
        _wait_until(page, lambda: held[first] and held[second], "both presses to arrive")
        # Both are saved, and the page has heard of neither.
        assert shelf.packed() == {first: 1, second: 1}
        for item in (first, second):
            _says(page, item, False)
            expect(page.get_by_test_id(f"trip-row-{item}")).to_have_css("opacity", "0.5")
        _count(page, "0 of 2 packed")
        # A second press on a waiting row is dropped, on either button.
        _box(page, first).tap()
        _toggle(page, first).tap()
        _release(held[second])
        _says(page, second, True)
        _says(page, first, False)
    finally:
        _release(held[second])
        _release(held[first])
    _says(page, first, True)
    _bound(page)
    expect(page.get_by_test_id(f"trip-row-{first}")).to_have_css("opacity", "1")
    assert len(calls) == 2
    page.unroute("**/api/trip/*")
    page.reload()
    _count(page, "2 of 2 packed")
    assert_page_quiet(page)


def test_a_lost_reply_leaves_the_box_empty_and_a_second_press_packs(shelf):
    """The press was saved and the page never heard. A tick here would be a
    guess; so would one after a press that was not saved."""
    book, = shelf.books("Alpha")
    page = shelf.page()
    lost = []

    def drop_after_saving(route):
        lost.append(route.fetch().status)
        route.abort("failed")

    def drop_before_saving(route):
        lost.append(None)
        route.abort("failed")

    for drop, saved in ((drop_before_saving, 0), (drop_after_saving, 1)):
        page.route("**/api/trip/*", drop)
        with page.expect_event("requestfailed", predicate=lambda r: r.method == "POST"):
            _box(page, book).click()
        expect(_box(page, book)).not_to_have_attribute("aria-busy", "true")
        _says(page, book, False)
        _count(page, "0 of 1 packed")
        expect(page.get_by_text("No reply from Shelf").first).to_be_visible()
        assert shelf.packed() == {book: saved}
        page.unroute("**/api/trip/*")
    assert lost == [None, 200]

    with _answer(page, book):
        _box(page, book).click()
    _says(page, book, True)
    _count(page, "1 of 1 packed")
    assert shelf.packed() == {book: 1}
    assert_page_clean(page)


# --- by keyboard --------------------------------------------------------------


def test_the_focus_stays_on_the_button(shelf):
    book, _other = shelf.books("Alpha", "Beta")
    page = shelf.page()
    box, toggle = _box(page, book), _toggle(page, book)
    expect(page.get_by_role("checkbox", name="Packed: Alpha")).to_be_visible()

    def press(key, button):
        with _answer(page, book):
            page.keyboard.press(key)
        _bound(page)
        expect(button).to_be_focused()

    _tab_to(page, box)
    press("Space", box)
    _says(page, book, True)
    press("Enter", box)
    _says(page, book, False)
    _tab_to(page, toggle)
    press("Enter", toggle)
    expect(toggle).to_have_text("Put back")
    expect(box).to_have_count(0)
    _count(page, "0 of 1 packed")
    press("Enter", toggle)
    expect(toggle).to_have_text("Remove")
    _says(page, book, False)
    _count(page, "0 of 2 packed")
    assert_page_quiet(page)


# --- choosing -----------------------------------------------------------------


def test_an_add_that_adds_nothing_keeps_the_page_and_the_ticks(shelf):
    book, = shelf.books("Alpha", listed=False)
    page = shelf.page("/trip?plan=1")
    pick, add = page.get_by_test_id(f"trip-pick-{book}"), page.get_by_test_id("trip-add")

    def refused():
        with page.expect_response("**/api/trip/add") as answer:
            add.click()
        assert answer.value.status == 400
        expect(page.get_by_text("No book was added").last).to_be_visible()
        assert page.url.endswith("/trip?plan=1")

    refused()  # nothing is ticked
    pick.check()
    shelf.run("UPDATE items SET owned = 0")  # sold since the page was opened
    refused()
    expect(pick).to_be_checked()

    page.route("**/api/trip/add", lambda route: route.abort("failed"))
    with page.expect_event("requestfailed", predicate=lambda r: r.method == "POST"):
        add.click()
    expect(add).to_be_enabled()
    expect(pick).to_be_checked()
    page.unroute("**/api/trip/add")

    shelf.run("UPDATE items SET owned = 1")
    add.click()
    page.wait_for_url(shelf.url + "/trip")
    _says(page, book, False)
    assert_page_clean(page)


@pytest.mark.parametrize("width", [390, 1280])
def test_a_book_lent_out_meanwhile_is_named_above_the_list(shelf, width):
    """The longest title an import takes, without a space (G195, G284)."""
    long = "W" * 1000
    good, lent = shelf.books("Alpha", long, listed=False)
    page = shelf.page("/trip?plan=1", viewport={"width": width, "height": 844})
    page.get_by_test_id(f"trip-pick-{good}").check()
    page.get_by_test_id(f"trip-pick-{lent}").check()
    shelf.run("INSERT INTO borrowers (name) VALUES ('Sam')")
    shelf.run("INSERT INTO checkouts (item_id, borrower_id) SELECT ?, MAX(id) FROM borrowers", lent)
    page.get_by_test_id("trip-add").click()
    line = page.get_by_test_id("trip-left-out")
    expect(line).to_be_visible()
    assert line.inner_text() == f"Not added – cannot be packed now: {long}"
    assert page.evaluate(OVERFLOW) <= 0
    rows = page.get_by_test_id("trip-rows").bounding_box()
    above = line.bounding_box()
    assert above["y"] + above["height"] <= rows["y"]
    _says(page, good, False)
    assert set(shelf.packed()) == {good}

    page.get_by_test_id("trip-refresh").click()
    expect(line).to_have_count(0)
    assert page.url == shelf.url + "/trip"
    _says(page, good, False)
    assert_page_clean(page)


@pytest.mark.parametrize("width", [390, 1280])
def test_a_very_long_title_does_not_fill_the_line_above_the_list(shelf, width):
    """Two lines for each name, and short names still share a line."""
    ids = shelf.books("W" * 1000, "Emma", "Dune", listed=False)
    shelf.run("INSERT INTO borrowers (name) VALUES ('Sam')")
    for item in ids:
        shelf.run("INSERT INTO checkouts (item_id, borrower_id) SELECT ?, MAX(id) FROM borrowers", item)
    left = ",".join(map(str, ids))
    page = shelf.page(f"/trip?left_out={left}", viewport={"width": width, "height": 844})
    for path, line in ((f"/trip?left_out={left}", "trip-left-out"),
                       (f"/trip?plan=1&item_ids={ids[0]}&item_ids={ids[1]}&item_ids={ids[2]}", "trip-dropped")):
        page.goto(shelf.url + path)
        names = page.get_by_test_id(line).locator("span")
        expect(names).to_have_count(3)
        heights = [n.bounding_box()["height"] for n in names.all()]
        assert heights[1] == heights[2] and heights[0] <= 2 * heights[1] + 1, heights
        assert names.nth(1).bounding_box()["y"] == names.nth(2).bounding_box()["y"]
        assert page.evaluate(OVERFLOW) <= 0
    assert_page_clean(page)


def test_a_search_keeps_the_ticks_and_add_takes_them_all(shelf):
    first, second, third, other = shelf.books("Alpha", "Beta", "Gamma", "Delta", listed=False)
    page = shelf.page("/trip?plan=1", **PHONE)

    def pick(item):
        return page.get_by_test_id(f"trip-pick-{item}")

    def search(words):
        page.get_by_test_id("trip-search").fill(words)
        with page.expect_navigation():
            page.get_by_test_id("trip-search").press("Enter")

    pick(first).check()
    pick(second).check()
    search("gamma")
    kept = page.get_by_test_id("trip-chosen")
    expect(kept.locator("summary")).to_have_text("Ticked before you searched: 2")
    for item in (first, second):
        expect(kept.get_by_test_id(f"trip-pick-{item}")).to_be_visible()
        expect(pick(item)).to_be_checked()
    pick(third).check()
    search("")
    expect(kept.get_by_role("checkbox")).to_have_count(3)
    expect(pick(other)).not_to_be_checked()
    # A tick taken away is gone after the next search, and the rest stay.
    pick(second).uncheck()
    search("nosuch")
    expect(pick(second)).to_have_count(0)
    expect(page.get_by_test_id("trip-nothing")).to_be_visible()
    search("beta")
    pick(second).check()
    page.get_by_test_id("trip-add").click()
    page.wait_for_url(shelf.url + "/trip")
    assert shelf.packed() == {first: 0, second: 0, third: 0}
    assert_page_quiet(page)


def test_enter_on_a_box_does_not_leave_the_page(shelf):
    """Enter on a box submits its form, which here is the search. Space ticks, and
    Enter in the search field still searches."""
    book, = shelf.books("Alpha", listed=False)
    page = shelf.page("/trip?plan=1")
    pick = page.get_by_test_id(f"trip-pick-{book}")
    page.evaluate("window.samePage = true")
    _tab_to(page, pick)
    page.keyboard.press("Space")
    expect(pick).to_be_checked()
    # What the key did, read at once: a navigation would only start after it.
    page.evaluate("document.addEventListener('keydown', e => { window.stopped = e.defaultPrevented; })")
    page.keyboard.press("Enter")
    assert page.evaluate("[window.stopped, window.samePage]") == [True, True]
    expect(pick).to_be_checked()
    expect(pick).to_be_focused()
    with page.expect_navigation():
        page.get_by_test_id("trip-search").press("Enter")
    expect(pick).to_be_checked()
    assert_page_clean(page)


def test_show_all_suggestions_goes_back_with_the_ticks(shelf):
    first, second = shelf.books("Alpha", "Beta", listed=False)
    page = shelf.page("/trip?plan=1&q=alpha", **PHONE)
    page.get_by_test_id(f"trip-pick-{first}").check()
    with page.expect_navigation():
        page.get_by_test_id("trip-show-all").click()
    expect(page.get_by_test_id("trip-search")).to_have_value("")
    expect(page.get_by_test_id(f"trip-pick-{first}")).to_be_checked()
    expect(page.get_by_test_id(f"trip-pick-{second}")).not_to_be_checked()
    expect(page.get_by_test_id("trip-show-all")).to_have_count(0)
    assert_page_quiet(page)


def test_sixty_ticks_are_folded_away_and_still_added(shelf):
    ids = shelf.books(*(f"Book {n:02}" for n in range(60)), listed=False)
    last, = shelf.books("Zeta", listed=False)
    page = shelf.page("/trip?plan=1&q=zeta&" + "&".join(f"item_ids={i}" for i in ids), **PHONE)
    summary = page.get_by_test_id("trip-chosen").locator("summary")
    expect(summary).to_have_text("Ticked before you searched: 60")
    expect(page.get_by_test_id(f"trip-pick-{ids[0]}")).to_be_hidden()
    expect(page.get_by_test_id(f"trip-pick-{last}")).to_be_in_viewport()
    summary.click()
    expect(page.get_by_test_id(f"trip-pick-{ids[0]}")).to_be_checked()
    summary.click()
    page.get_by_test_id(f"trip-pick-{last}").check()
    page.get_by_test_id("trip-add").click()
    page.wait_for_url(shelf.url + "/trip")
    assert set(shelf.packed()) == {*ids, last}
    assert_page_quiet(page)


# --- two people, two libraries ------------------------------------------------


def test_a_book_somebody_else_took_off_is_not_put_back_unasked(shelf):
    book, _other = shelf.books("Alpha", "Beta")
    mine, theirs = shelf.page(), shelf.page()
    with _answer(theirs, book):
        _toggle(theirs, book).click()
    _says(mine, book, False)  # this page has not heard of it
    with _answer(mine, book):
        _box(mine, book).click()
    row = mine.get_by_test_id(f"trip-row-{book}")
    expect(row).to_contain_text("Not on the list: Alpha")
    expect(_toggle(mine, book)).to_be_focused()
    _count(mine, "0 of 1 packed")
    assert book not in shelf.packed()

    # Clear asks first, and a No changes nothing (G28: the answer is armed first).
    answers = iter((False, True))
    asked = []

    def answer(dialog):
        asked.append(dialog.message)
        dialog.accept() if next(answers) else dialog.dismiss()

    mine.on("dialog", answer)
    mine.get_by_test_id("trip-clear").click()
    assert asked == [CLEAR]
    assert len(shelf.packed()) == 1
    mine.get_by_test_id("trip-clear").click()
    expect(mine.get_by_test_id("trip-empty")).to_be_visible()
    assert shelf.packed() == {}
    theirs.get_by_test_id("trip-refresh").click()
    expect(theirs.get_by_test_id("trip-empty")).to_be_visible()
    assert_page_quiet(mine)
    assert_page_quiet(theirs)


def test_a_page_of_the_other_library_clears_and_packs_nothing(shelf):
    """A switch in one tab moves every tab (G226). The open page stays, and says why."""
    ours, = shelf.books("Alpha")
    shelf.run("INSERT INTO households (id, name) VALUES (2, 'Second')")
    shelf.run("INSERT INTO household_members (household_id, user_id, role) "
              "SELECT 2, MIN(id), 'owner' FROM users")
    theirs, = shelf.books("Omega", household=2)
    before = {ours: 0, theirs: 0}
    stale = shelf.page()
    _says(stale, ours, False)
    other = shelf.tab(stale)
    status = other.evaluate(
        "async () => (await fetch('/api/libraries/2/switch', {method: 'POST',"
        " headers: {'X-CSRF-Token': window.csrfToken()}})).status")
    assert status == 200
    other.goto(shelf.url + "/trip")
    _says(other, theirs, False)
    expect(_box(other, ours)).to_have_count(0)

    asked = _asked(stale)
    with stale.expect_response("**/api/trip/clear") as answer:
        stale.get_by_test_id("trip-clear").click()
    assert answer.value.status == 409
    assert asked == [CLEAR]
    refused = stale.get_by_text("This page is open for another person or library. Nothing was saved.")
    expect(refused).to_be_visible()
    with _answer(stale, ours) as answer:
        _box(stale, ours).click()
    assert answer.value.status == 409
    expect(refused).to_have_count(1)
    _says(stale, ours, False)
    assert shelf.packed() == before
    assert_page_clean(stale)
    assert_page_quiet(other)
