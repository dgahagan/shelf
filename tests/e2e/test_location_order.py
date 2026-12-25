"""Product smoke test for copy-specific physical shelf ordering."""

import sqlite3
import uuid

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard

pytestmark = pytest.mark.e2e

_SAVED = "Shelf order saved."
_CHANGED_SINCE = "An earlier order was saved. The order has changed since then, so save again."
_NO_REPLY = ("No reply from Shelf, so this may not have been saved. "
             "Check your connection and try again.")
_SIGNED_OUT = ("You are signed out, so nothing was saved. "
               "Sign in in another tab, then try again here.")
_COPIES_CHANGED = ("A copy was added here or taken away since you opened this page, so nothing "
                   "was saved. Reload the page and set the order again.")


@pytest.fixture
def make_shelf(live_server):
    """Build locations holding one copy per title; remove every row afterwards.

    Foreign keys are off on this connection, so copies go first (G126)."""
    db_path = str(live_server["data_dir"] / "shelf.db")
    made = []

    def make(*titles, positions=False):
        conn = sqlite3.connect(db_path)
        try:
            name = f"Arrange {uuid.uuid4().hex[:8]}"
            location_id = conn.execute(
                "INSERT INTO locations (name, label) VALUES (?, ?)", (name, name)
            ).lastrowid
            made.append(location_id)
            copy_ids = []
            for place, title in enumerate(titles, start=1):
                item_id = conn.execute(
                    "INSERT INTO items (title, media_type, owned, location_id) "
                    "VALUES (?, 'book', 1, ?)", (title, location_id),
                ).lastrowid
                copy_ids.append(conn.execute(
                    "INSERT INTO item_copies "
                    "(item_id, copy_number, location_id, is_primary, position_order) "
                    "VALUES (?, 1, ?, 1, ?)",
                    (item_id, location_id, place if positions else None),
                ).lastrowid)
            conn.commit()
        finally:
            conn.close()
        return location_id, copy_ids

    yield make

    conn = sqlite3.connect(db_path)
    try:
        for location_id in made:
            conn.execute("DELETE FROM item_copies WHERE location_id = ?", (location_id,))
            conn.execute("DELETE FROM items WHERE location_id = ?", (location_id,))
            conn.execute("DELETE FROM locations WHERE id = ?", (location_id,))
        conn.commit()
    finally:
        conn.close()


def _open(page, live_server, location_id, count):
    page.goto(f"{live_server['url']}/locations/{location_id}/arrange")
    page.wait_for_load_state("networkidle")
    expect(page.locator("[data-copy-id]")).to_have_count(count)


def _shown(page):
    """The copy ids in the order the page shows them."""
    return [int(row.get_attribute("data-copy-id"))
            for row in page.locator("[data-copy-id]").all()]


def _stored(live_server, location_id):
    """[(copy id, position)] as the database holds them, in shelf order."""
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        return conn.execute(
            "SELECT id, position_order FROM item_copies WHERE location_id = ? "
            "ORDER BY position_order, id", (location_id,),
        ).fetchall()
    finally:
        conn.close()


def _numbered(*copy_ids):
    return [(copy_id, place) for place, copy_id in enumerate(copy_ids, start=1)]


def _row(page, copy_id):
    return page.locator(f"[data-copy-id='{copy_id}']")


def _status(page):
    return page.locator("[data-order-status]")


def _saves(page):
    return page.locator("[data-save-order]")


def _save(page):
    """The upper **Save order**; `_lower_save` is the one below the list."""
    return _saves(page).first


def _lower_save(page):
    expect(_saves(page)).to_have_count(2)
    return _saves(page).last


def _lower_status(page):
    return page.locator("[data-order-status-copy]")


def _expect_message(page, text):
    """The same words beside both **Save order** buttons."""
    expect(_status(page)).to_have_text(text)
    expect(_lower_status(page)).to_have_text(text)


def _drag_below(page, copy_id, target_id):
    """Drag a row by its handle to just under another row, with a real mouse."""
    handle = _row(page, copy_id).locator("[data-drag-handle]").bounding_box()
    target = _row(page, target_id).bounding_box()
    page.mouse.move(handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2)
    page.mouse.down()
    page.mouse.move(target["x"] + 200, target["y"] + target["height"] - 6, steps=8)
    page.mouse.up()


def _is_order_post(location_id, path="order"):
    return lambda response: (
        response.url.endswith(f"/api/locations/{location_id}/{path}")
        and response.request.method == "POST"
    )


def _move(page, copy_id, way):
    return _row(page, copy_id).locator(f"[data-move='{way}']")


def _press_move(page, copy_id, way):
    """By keyboard: Playwright will not click an `aria-disabled` button."""
    _move(page, copy_id, way).focus()
    page.keyboard.press("Enter")


def _stuck(page):
    """{(copy id, direction)} of the Move buttons that cannot act."""
    return {
        (copy_id, way)
        for copy_id in _shown(page) for way in ("up", "down")
        if _move(page, copy_id, way).get_attribute("aria-disabled") == "true"
    }


def _press_save(page, location_id):
    _save(page).focus()
    with page.expect_response(_is_order_post(location_id)) as info:
        page.keyboard.press("Enter")
    return info.value


def _hold(page, location_id):
    """Hold the answer to the first write on this shelf: fetch now, fulfil on
    release. `calls` counts every write, held or not."""
    held, calls = [], []

    def handler(route):
        calls.append(route.request.url)
        if len(calls) > 1:
            route.continue_()
            return
        held.append([route, route.fetch()])

    page.route(f"**/api/locations/{location_id}/**", handler)
    return held, calls


def _wait_held(page, held):
    for _ in range(100):
        if held:
            return
        page.wait_for_timeout(50)
    raise AssertionError("the request was never held")


def _release(held):
    for route, response in held:
        route.fulfill(response=response)
    held.clear()


def _refuse_once(page, location_id, message):
    page.route(
        f"**/api/locations/{location_id}/**",
        lambda route: route.fulfill(status=409, json={"ok": False, "message": message}),
        times=1,
    )


def test_arrange_page_auto_orders_series(live_server, authed_page):
    db_path = live_server["data_dir"] / "shelf.db"
    conn = sqlite3.connect(str(db_path))
    try:
        location_id = conn.execute(
            "INSERT INTO locations (name, label) VALUES ('E2E Ordered Shelf', 'E2E Ordered Shelf')"
        ).lastrowid
        second_item = conn.execute(
            "INSERT INTO items (title, media_type, owned, location_id, series_name, series_position) "
            "VALUES ('Ordering Volume Two', 'book', 1, ?, 'Ordering Series', 2)",
            (location_id,),
        ).lastrowid
        first_item = conn.execute(
            "INSERT INTO items (title, media_type, owned, location_id, series_name, series_position) "
            "VALUES ('Ordering Volume One', 'book', 1, ?, 'Ordering Series', 1)",
            (location_id,),
        ).lastrowid
        second_copy = conn.execute(
            "INSERT INTO item_copies (item_id, copy_number, location_id, is_primary) "
            "VALUES (?, 1, ?, 1)",
            (second_item, location_id),
        ).lastrowid
        first_copy = conn.execute(
            "INSERT INTO item_copies (item_id, copy_number, location_id, is_primary) "
            "VALUES (?, 1, ?, 1)",
            (first_item, location_id),
        ).lastrowid
        conn.commit()
    finally:
        conn.close()

    authed_page.goto(f"{live_server['url']}/locations/{location_id}/arrange")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text("E2E Ordered Shelf")
    expect(authed_page.locator("[data-copy-id]")).to_have_count(2)

    with authed_page.expect_response(
        lambda response: f"/api/locations/{location_id}/auto-order" in response.url
        and response.request.method == "POST"
    ):
        authed_page.locator("[data-auto-order='series']").click()

    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            "SELECT id, position_order FROM item_copies WHERE id IN (?, ?) "
            "ORDER BY position_order",
            (first_copy, second_copy),
        ).fetchall()
    finally:
        conn.close()
    assert rows == [(first_copy, 1), (second_copy, 2)]


@pytest.mark.parametrize("positions", [True, False])
def test_a_dragged_order_is_saved_and_numbered(live_server, authed_page, make_shelf, positions):
    page = authed_page
    location_id, (a, b, c) = make_shelf("A", "B", "C", positions=positions)
    _open(page, live_server, location_id, 3)

    _drag_below(page, a, b)
    expect(_status(page)).to_have_text("Order changed — save when ready.")
    assert _shown(page) == [b, a, c]

    assert _press_save(page, location_id).status == 200
    expect(_status(page)).to_have_text(_SAVED)
    expect(_save(page)).to_be_focused()
    assert _stored(live_server, location_id) == _numbered(b, a, c)
    # Without a reload: `#N` is what the database now holds.
    expect(page.locator("[data-copy-position]")).to_have_text(["#1", "#2", "#3"])


def test_a_drag_during_a_save_is_not_reported_as_saved(live_server, authed_page, make_shelf):
    page = authed_page
    location_id, (a, b, c) = make_shelf("A", "B", "C")
    _open(page, live_server, location_id, 3)
    held, _calls = _hold(page, location_id)

    _save(page).click()
    _wait_held(page, held)
    _drag_below(page, a, b)
    assert _shown(page) == [b, a, c]
    _release(held)

    expect(_status(page)).to_have_text(_CHANGED_SINCE)
    assert "text-shelf-error" not in _status(page).get_attribute("class")
    # The saved positions, beside the rows as they stand now.
    expect(page.locator("[data-copy-position]")).to_have_text(["#2", "#1", "#3"])
    assert _stored(live_server, location_id) == _numbered(a, b, c)

    _press_save(page, location_id)
    expect(_status(page)).to_have_text(_SAVED)
    assert _stored(live_server, location_id) == _numbered(b, a, c)


@pytest.mark.parametrize("first", ["save", "auto"])
def test_a_press_during_a_request_sends_nothing(live_server, authed_page, make_shelf, first):
    page = authed_page
    location_id, _ids = make_shelf("C", "B", "A", positions=True)
    _open(page, live_server, location_id, 3)
    held, calls = _hold(page, location_id)
    auto = page.locator("[data-auto-order='title']")
    buttons = page.locator("[data-save-order], [data-auto-order]")

    (_save(page) if first == "save" else auto).click()
    _wait_held(page, held)
    expect(page.locator("[data-save-order][aria-disabled='true'], "
                        "[data-auto-order][aria-disabled='true']")).to_have_count(buttons.count())
    for button in (_save(page), auto, page.locator("[data-auto-order='author']")):
        button.focus()
        expect(button).to_be_focused()
        page.keyboard.press("Enter")
    page.wait_for_timeout(300)

    _release(held)
    expect(_status(page)).to_have_text(_SAVED)
    expect(page.locator("[data-save-order][aria-disabled], "
                        "[data-auto-order][aria-disabled]")).to_have_count(0)
    page.wait_for_timeout(300)
    assert len(calls) == 1, calls


def test_a_refused_save_keeps_the_rows_and_focus(live_server, authed_page, make_shelf):
    page = authed_page
    location_id, (a, b, c) = make_shelf("A", "B", "C")
    _open(page, live_server, location_id, 3)
    _drag_below(page, a, b)
    assert _shown(page) == [b, a, c]
    _refuse_once(page, location_id, "Refused for the test")

    assert _press_save(page, location_id).status == 409
    expect(_status(page)).to_have_text("Refused for the test")
    expect(_save(page)).to_be_focused()
    assert _shown(page) == [b, a, c]

    assert _press_save(page, location_id).status == 200
    expect(_status(page)).to_have_text(_SAVED)
    assert _stored(live_server, location_id) == _numbered(b, a, c)


def test_a_failed_auto_order_keeps_focus(live_server, authed_page, make_shelf):
    page = authed_page
    location_id, _ids = make_shelf("A", "B")
    _open(page, live_server, location_id, 2)
    _refuse_once(page, location_id, "Refused for the test")

    auto = page.locator("[data-auto-order='title']")
    auto.focus()
    with page.expect_response(_is_order_post(location_id, "auto-order")):
        page.keyboard.press("Enter")
    expect(_status(page)).to_have_text("Refused for the test")
    expect(auto).to_be_focused()
    expect(auto).not_to_have_attribute("aria-disabled", "true")


@pytest.mark.parametrize("focus_in", ["toolbar", "row"])
def test_an_auto_order_is_shown_without_a_page_load(
        live_server, authed_page, make_shelf, focus_in):
    page = authed_page
    location_id, (c, b, a) = make_shelf("C", "B", "A", positions=True)
    _open(page, live_server, location_id, 3)
    loads = []
    page.on("framenavigated", lambda frame: loads.append(frame.url))
    held, _calls = _hold(page, location_id)

    auto = page.locator("[data-auto-order='title']")
    auto.focus()
    page.keyboard.press("Enter")
    _wait_held(page, held)
    focused = auto if focus_in == "toolbar" else _move(page, c, "down")
    focused.focus()
    _release(held)

    expect(_status(page)).to_have_text(_SAVED)
    # Long enough for a reload to show itself.
    page.wait_for_timeout(300)
    assert loads == []
    assert _shown(page) == [a, b, c]
    expect(page.locator("[data-copy-position]")).to_have_text(["#1", "#2", "#3"])
    assert _stuck(page) == {(a, "up"), (c, "down")}
    expect(focused).to_be_focused()
    assert _stored(live_server, location_id) == _numbered(a, b, c)

    _press_move(page, c, "up")
    expect(_status(page)).to_have_text("C: place 2 of 3. Order changed — save when ready.")
    assert _press_save(page, location_id).status == 200
    expect(_status(page)).to_have_text(_SAVED)
    assert _stored(live_server, location_id) == _numbered(a, c, b)


def test_an_auto_order_reloads_when_a_copy_has_gone(live_server, authed_page, make_shelf):
    page = authed_page
    location_id, (c, b, a) = make_shelf("C", "B", "A", positions=True)
    _open(page, live_server, location_id, 3)
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        conn.execute("DELETE FROM item_copies WHERE id = ?", (c,))
        conn.commit()
    finally:
        conn.close()

    # A 204 cancels the page load, as the browser's Stop button does.
    page.route("**/arrange", lambda route: route.fulfill(status=204), times=1)
    auto = page.locator("[data-auto-order='title']")
    with page.expect_response(lambda r: r.url.endswith("/arrange") and r.status == 204):
        auto.click()
    expect(page.locator("[data-copy-id]")).to_have_count(3)
    expect(page.locator("[data-save-order][aria-disabled], "
                        "[data-auto-order][aria-disabled]")).to_have_count(0)

    with page.expect_navigation():
        auto.click()
    expect(page.locator("[data-copy-id]")).to_have_count(2)
    assert _shown(page) == [a, b]


def test_a_drag_during_an_auto_order_survives_it(live_server, authed_page, make_shelf):
    page = authed_page
    # Three different orders: the page's old one, the sorted one (A, B, C) and
    # the one after the move (B, C, A). `#N` must come from the sorted one.
    location_id, (c, b, a) = make_shelf("C", "B", "A", positions=True)
    _open(page, live_server, location_id, 3)
    held, _calls = _hold(page, location_id)

    page.locator("[data-auto-order='title']").click()
    _wait_held(page, held)
    _drag_below(page, c, b)
    assert _shown(page) == [b, c, a]
    _release(held)

    expect(_status(page)).to_have_text(_CHANGED_SINCE)
    assert _shown(page) == [b, c, a]
    expect(page.locator("[data-copy-position]")).to_have_text(["#2", "#3", "#1"])
    assert _stored(live_server, location_id) == _numbered(a, b, c)

    _press_save(page, location_id)
    expect(_status(page)).to_have_text(_SAVED)
    assert _stored(live_server, location_id) == _numbered(b, c, a)


def test_arrange_offers_a_keyboard_way_to_move_a_copy(live_server, authed_page, make_shelf):
    page = authed_page
    location_id, _ids = make_shelf("Arr 0", "Arr 1")
    _open(page, live_server, location_id, 2)
    assert page.locator(
        "[data-copy-id] button, [data-copy-id][tabindex], [data-copy-id] [tabindex]"
    ).count() > 0


def test_a_shelf_is_arranged_and_saved_by_keyboard_alone(live_server, authed_page, make_shelf):
    page = authed_page
    location_id, (a, b, c, d) = make_shelf("A", "B", "C", "D")
    _open(page, live_server, location_id, 4)
    writes = []

    def count(route):
        writes.append(route.request.url)
        route.continue_()

    page.route("**/api/locations/**", count)

    def tab_to(key, *stops):
        """Every stop on the way, so a button Tab cannot reach fails here."""
        for stop in stops:
            page.keyboard.press(key)
            expect(stop).to_be_focused()

    def row_stops(copy_id):
        return (_row(page, copy_id).locator("[data-copy-title]"),
                _move(page, copy_id, "up"), _move(page, copy_id, "down"))

    down = _move(page, a, "down")
    _save(page).focus()
    tab_to("Tab", *row_stops(a))
    for place, order in ((2, [b, a, c, d]), (3, [b, c, a, d])):
        page.keyboard.press("Enter")
        expect(_status(page)).to_have_text(
            f"A: place {place} of 4. Order changed — save when ready.")
        expect(down).to_be_focused()
        assert _shown(page) == order
    up = _move(page, d, "up")
    tab_to("Tab", *row_stops(d)[:2])
    page.keyboard.press("Enter")
    expect(_status(page)).to_have_text("D: place 3 of 4. Order changed — save when ready.")
    expect(up).to_be_focused()
    assert _shown(page) == [b, c, d, a]
    page.wait_for_timeout(300)
    assert writes == []

    # Now B, C, D, A, with the focus on D's Move up.
    tab_to("Shift+Tab", row_stops(d)[0], *reversed(row_stops(c)),
           *reversed(row_stops(b)), _save(page))
    with page.expect_response(_is_order_post(location_id)) as info:
        page.keyboard.press("Enter")
    assert info.value.status == 200
    expect(_status(page)).to_have_text(_SAVED)
    expect(_save(page)).to_be_focused()
    assert _stored(live_server, location_id) == _numbered(b, c, d, a)


def test_a_copy_at_either_end_stays_and_says_so(live_server, authed_page, make_shelf):
    page = authed_page
    location_id, (a, b) = make_shelf("A", "B")
    _open(page, live_server, location_id, 2)

    # Reach the end by pressing, so that the script set the state.
    _press_move(page, b, "up")
    assert _shown(page) == [b, a]
    assert _stuck(page) == {(b, "up"), (a, "down")}

    page.keyboard.press("Enter")
    expect(_status(page)).to_have_text("B is already first.")
    expect(_move(page, b, "up")).to_be_focused()
    _press_move(page, a, "down")
    expect(_status(page)).to_have_text("A is already last.")
    expect(_move(page, a, "down")).to_be_focused()
    assert _shown(page) == [b, a]


def test_the_only_copy_on_a_shelf_cannot_move(live_server, authed_page, make_shelf):
    page = authed_page
    location_id, (a,) = make_shelf("Alone")
    _open(page, live_server, location_id, 1)

    for way, end in (("up", "first"), ("down", "last")):
        _press_move(page, a, way)
        expect(_status(page)).to_have_text(f"Alone is already {end}.")
        expect(_move(page, a, way)).to_be_focused()
    assert _shown(page) == [a]


def test_a_drag_updates_the_move_buttons(live_server, authed_page, make_shelf):
    page = authed_page
    location_id, (a, b, c) = make_shelf("A", "B", "C")
    _open(page, live_server, location_id, 3)
    assert _stuck(page) == {(a, "up"), (c, "down")}

    _drag_below(page, a, b)
    assert _shown(page) == [b, a, c]
    assert _stuck(page) == {(b, "up"), (c, "down")}


def test_a_title_is_announced_as_typed(live_server, authed_page, make_shelf):
    page = authed_page
    title = "Cost $& {place} $'"
    location_id, (a, _b, _c) = make_shelf(title, "X", "Y")
    _open(page, live_server, location_id, 3)

    _press_move(page, a, "up")
    expect(_status(page)).to_have_text(f"{title} is already first.")
    _press_move(page, a, "down")
    expect(_status(page)).to_have_text(
        f"{title}: place 2 of 3. Order changed — save when ready.")


def test_a_button_move_during_a_save_is_not_reported_as_saved(
        live_server, authed_page, make_shelf):
    page = authed_page
    location_id, (a, b, c) = make_shelf("A", "B", "C")
    _open(page, live_server, location_id, 3)
    held, _calls = _hold(page, location_id)

    _save(page).click()
    _wait_held(page, held)
    _press_move(page, a, "down")
    assert _shown(page) == [b, a, c]
    _release(held)
    expect(_status(page)).to_have_text(_CHANGED_SINCE)

    _press_save(page, location_id)
    expect(_status(page)).to_have_text(_SAVED)
    assert _stored(live_server, location_id) == _numbered(b, a, c)


def test_a_move_away_and_back_during_a_save_reads_as_saved(
        live_server, authed_page, make_shelf):
    page = authed_page
    location_id, (a, b, c) = make_shelf("A", "B", "C")
    _open(page, live_server, location_id, 3)
    held, _calls = _hold(page, location_id)

    _save(page).click()
    _wait_held(page, held)
    _press_move(page, a, "down")
    assert _shown(page) == [b, a, c]
    _press_move(page, a, "up")
    assert _shown(page) == [a, b, c]
    _release(held)
    expect(_status(page)).to_have_text(_SAVED)
    assert _stored(live_server, location_id) == _numbered(a, b, c)


def test_a_button_move_during_an_auto_order_survives_it(live_server, authed_page, make_shelf):
    page = authed_page
    # Three different orders: the page's old one, the sorted one (A, B, C) and
    # the one after the move (B, C, A). `#N` must come from the sorted one.
    location_id, (c, b, a) = make_shelf("C", "B", "A", positions=True)
    _open(page, live_server, location_id, 3)
    held, _calls = _hold(page, location_id)

    page.locator("[data-auto-order='title']").click()
    _wait_held(page, held)
    _press_move(page, c, "down")
    _release(held)

    expect(_status(page)).to_have_text(_CHANGED_SINCE)
    assert _shown(page) == [b, c, a]
    expect(page.locator("[data-copy-position]")).to_have_text(["#2", "#3", "#1"])
    assert _stored(live_server, location_id) == _numbered(a, b, c)

    _press_save(page, location_id)
    expect(_status(page)).to_have_text(_SAVED)
    assert _stored(live_server, location_id) == _numbered(b, c, a)


_LONG_TITLE = "W" * 200
_LONG_LABELS = {"up": "Nach oben verschieben", "down": "Nach unten verschieben"}

# One row per copy, in pixels as the browser laid it out.
_GEOMETRY = """() => ({
    page: [document.documentElement.scrollWidth, document.documentElement.clientWidth],
    rows: Array.from(document.querySelectorAll('[data-copy-id]')).map(row => {
        const column = row.querySelector('[data-copy-title]').parentElement;
        const box = column.getBoundingClientRect();
        return {
            column: {width: box.width, right: box.right, bottom: box.bottom},
            buttons: Array.from(row.querySelectorAll('[data-move]')).map(button => {
                const r = button.getBoundingClientRect();
                return {left: r.left, right: r.right, top: r.top, height: r.height};
            }),
        };
    }),
})"""


def _assert_fits(page, width, labels):
    seen = page.evaluate(_GEOMETRY)
    where = f"at {width}px with {labels} labels"
    scroll, client = seen["page"]
    assert scroll <= client, f"sideways scroll {where}: {scroll} > {client}"
    assert len(seen["rows"]) == 3
    for row in seen["rows"]:
        column = row["column"]
        assert column["width"] >= 100, f"title column {column['width']}px {where}"
        assert len(row["buttons"]) == 2
        for button in row["buttons"]:
            assert button["left"] >= 0 and button["right"] <= width, (where, button)
            if width < 640:
                assert button["height"] >= 44, (where, button)
            if width < 768:
                assert button["top"] >= column["bottom"], ("not under", where, row)
            else:
                assert button["top"] < column["bottom"], ("not beside", where, row)
                assert button["left"] >= column["right"], ("not beside", where, row)


@pytest.mark.parametrize("width", [320, 390, 640, 768, 1024])
def test_arrange_fits_a_narrow_window(live_server, authed_page, make_shelf, width):
    page = authed_page
    page.set_viewport_size({"width": width, "height": 844})
    location_id, _ids = make_shelf(_LONG_TITLE, "Dune", "Emma", positions=True)
    _open(page, live_server, location_id, 3)
    expect(page.locator("[data-copy-id]").first).to_be_visible()

    _assert_fits(page, width, "English")
    # No catalogue translates the two labels yet, and a longer language is a
    # width of its own (G43).
    page.evaluate(
        """labels => document.querySelectorAll('[data-move]').forEach(
               button => { button.textContent = labels[button.dataset.move]; })""",
        _LONG_LABELS,
    )
    _assert_fits(page, width, "long")


def _no_sideways_scroll(page):
    scroll, client = page.evaluate(
        "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    assert scroll <= client, f"sideways scroll: {scroll} > {client}"


@pytest.mark.parametrize("width", [390, 1280])
def test_a_long_title_in_the_status_line_does_not_widen_the_page(
        live_server, authed_page, make_shelf, width):
    page = authed_page
    page.set_viewport_size({"width": width, "height": 844})
    location_id, (a, _b) = make_shelf(_LONG_TITLE, "Dune", positions=True)
    _open(page, live_server, location_id, 2)

    for way, said in (
            ("up", f"{_LONG_TITLE} is already first."),
            ("down", f"{_LONG_TITLE}: place 2 of 2. Order changed — save when ready.")):
        _press_move(page, a, way)
        # The whole text first: a shortened title would fit too (G284).
        _expect_message(page, said)
        _no_sideways_scroll(page)
        for line in (_status(page), _lower_status(page)):
            # A line that ends its row grows to the left, where nothing scrolls.
            left, right = line.evaluate(
                "line => { const r = line.getBoundingClientRect(); return [r.left, r.right]; }")
            assert left >= 0 and right <= width, (left, right)


@pytest.mark.parametrize("width", [390, 768])
def test_a_long_barcode_stays_inside_the_title_column(
        live_server, authed_page, make_shelf, width):
    page = authed_page
    page.set_viewport_size({"width": width, "height": 844})
    location_id, (_a, b) = make_shelf("Dune", "Emma", positions=True)
    barcode = uuid.uuid4().hex + uuid.uuid4().hex
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        conn.execute("UPDATE item_copies SET copy_barcode = ? WHERE id = ?", (barcode, b))
        conn.commit()
    finally:
        conn.close()
    _open(page, live_server, location_id, 2)
    expect(_row(page, b)).to_contain_text(barcode)

    scroll, client = _row(page, b).locator("[data-copy-title]").evaluate(
        "link => [link.parentElement.scrollWidth, link.parentElement.clientWidth]")
    assert scroll <= client, f"barcode overflows its column: {scroll} > {client}"


# Where a button is, and whether a press there would reach it. The left point
# is the one the round "?" button at the bottom left can cover.
_REACHABLE = """button => {
    const r = button.getBoundingClientRect();
    const bar = document.querySelector('nav.sticky').getBoundingClientRect();
    const hits = (x, y) => button.contains(document.elementFromPoint(x, y));
    return {
        inside_window: r.top >= 0 && r.left >= 0
            && r.bottom <= window.innerHeight && r.right <= window.innerWidth,
        below_bar: r.top >= bar.bottom,
        centre: hits(r.left + r.width / 2, r.top + r.height / 2),
        left_edge: hits(r.left + 4, r.top + r.height / 2),
    };
}"""


def _assert_reachable(button, where):
    seen = button.evaluate(_REACHABLE)
    assert all(seen.values()), f"{where}: {seen}"


@pytest.mark.parametrize("width,height", [(390, 844), (1280, 800)])
def test_the_pressed_button_stays_in_view(
        live_server, authed_page, make_shelf, width, height):
    page = authed_page
    page.set_viewport_size({"width": width, "height": height})
    location_id, ids = make_shelf(*[f"T{n:02d}" for n in range(30)])
    _open(page, live_server, location_id, 30)
    expect(page.locator("#shortcut-help-trigger")).to_be_visible()
    first = ids[0]
    up, down = _move(page, first, "up"), _move(page, first, "down")

    def said(place):
        return f"T00: place {place} of 30. Order changed — save when ready."

    down.focus()
    for place in range(2, 27):
        page.keyboard.press("Enter")
        expect(_status(page)).to_have_text(said(place))
        expect(down).to_be_focused()
        _assert_reachable(down, f"Move down, place {place}")
        if width == 390:
            _assert_reachable(up, f"Move up beside it, place {place}")

    page.keyboard.press("Shift+Tab")
    expect(up).to_be_focused()
    for place in range(25, 0, -1):
        page.keyboard.press("Enter")
        expect(_status(page)).to_have_text(said(place))
        expect(up).to_be_focused()
        _assert_reachable(up, f"Move up, place {place}")


def test_a_press_at_the_end_keeps_the_button_in_view(live_server, authed_page, make_shelf):
    """The message repeats the long title, so it pushes the list down."""
    page = authed_page
    page.set_viewport_size({"width": 390, "height": 844})
    location_id, ids = make_shelf(
        _LONG_TITLE, *[f"T{n:02d}" for n in range(25)], positions=True)
    _open(page, live_server, location_id, 26)
    up = _move(page, ids[0], "up")
    up.focus()
    page.evaluate("() => window.scrollTo(0, 60)")
    assert page.evaluate("() => window.scrollY") == 60
    _assert_reachable(up, "before the press")

    page.keyboard.press("Enter")
    expect(_status(page)).to_have_text(f"{_LONG_TITLE} is already first.")
    expect(up).to_be_focused()
    _assert_reachable(up, "after the press")


def test_the_help_button_leaves_the_last_move_up_clear(
        live_server, authed_page, make_shelf):
    page = authed_page
    page.set_viewport_size({"width": 390, "height": 844})
    location_id, ids = make_shelf(*[f"T{n:02d}" for n in range(12)])
    _open(page, live_server, location_id, 12)
    expect(page.locator("#shortcut-help-trigger")).to_be_visible()
    copy_id = ids[-3]

    _move(page, copy_id, "down").focus()
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    assert _shown(page)[-1] == copy_id
    page.keyboard.press("Shift+Tab")
    up = _move(page, copy_id, "up")
    expect(up).to_be_focused()

    corner = """button => {
        const r = button.getBoundingClientRect();
        return button.contains(document.elementFromPoint(r.left + 4, r.bottom - 4));
    }"""
    assert up.evaluate(corner), "covered after the presses"
    # And with the page scrolled as far as it goes.
    page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
    assert up.evaluate(corner), "covered at the end of the page"


def test_the_lower_button_saves_and_both_are_busy_together(
        live_server, authed_page, make_shelf):
    page = authed_page
    location_id, (a, b, c) = make_shelf("A", "B", "C")
    _open(page, live_server, location_id, 3)
    lower = _lower_save(page)
    _press_move(page, a, "down")
    held, calls = _hold(page, location_id)

    # On from the last row, by Tab (G288).
    _move(page, c, "down").focus()
    page.keyboard.press("Tab")
    expect(lower).to_be_focused()
    page.keyboard.press("Enter")
    _wait_held(page, held)
    _expect_message(page, "Saving…")
    for button in (_save(page), lower):
        expect(button).to_have_attribute("aria-disabled", "true")
        button.focus()
        page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    assert len(calls) == 1, calls
    _release(held)

    _expect_message(page, _SAVED)
    expect(lower).to_be_focused()
    expect(page.locator("[data-save-order][aria-disabled]")).to_have_count(0)
    assert _stored(live_server, location_id) == _numbered(b, a, c)


def _press(page, button):
    button.focus()
    page.keyboard.press("Enter")


@pytest.mark.parametrize("press", ["upper", "lower", "auto"])
@pytest.mark.parametrize("case", ["no reply", "unreadable reply"])
def test_no_reply_says_so_and_keeps_the_order(
        live_server, authed_page, make_shelf, press, case):
    page = authed_page
    location_id, (b, a, c) = make_shelf("B", "A", "C", positions=True)
    _open(page, live_server, location_id, 3)
    _press_move(page, c, "up")
    assert _shown(page) == [b, c, a]
    button = {"upper": _save(page), "lower": _lower_save(page),
              "auto": page.locator("[data-auto-order='title']")}[press]
    page.route(
        f"**/api/locations/{location_id}/**",
        lambda route: (route.abort("internetdisconnected") if case == "no reply"
                       else route.fulfill(status=200, body="cut off")),
        times=1,
    )

    _press(page, button)
    _expect_message(page, _NO_REPLY)
    for line in (_status(page), _lower_status(page)):
        assert "text-shelf-error" in line.get_attribute("class")
    expect(button).to_be_focused()
    assert _shown(page) == [b, c, a]
    assert _stored(live_server, location_id) == _numbered(b, a, c)

    _press(page, button)
    _expect_message(page, _SAVED)
    for line in (_status(page), _lower_status(page)):
        assert "text-shelf-error" not in line.get_attribute("class")
    assert _stored(live_server, location_id) == (
        _numbered(a, b, c) if press == "auto" else _numbered(b, c, a))


@pytest.mark.parametrize("press", ["lower", "auto"])
def test_signed_out_says_so_and_a_second_press_saves(
        live_server, authed_page, setup_admin, make_shelf, press):
    page = authed_page
    location_id, (b, a, c) = make_shelf("B", "A", "C", positions=True)
    _open(page, live_server, location_id, 3)
    _press_move(page, c, "up")
    button = _lower_save(page) if press == "lower" else page.locator("[data-auto-order='title']")
    page.context.clear_cookies()

    _press(page, button)
    _expect_message(page, _SIGNED_OUT)
    expect(button).to_be_focused()
    assert _shown(page) == [b, c, a]
    assert _stored(live_server, location_id) == _numbered(b, a, c)

    other = attach_page_guard(page.context.new_page())
    other.goto(f"{live_server['url']}/login")
    other.fill("input[name=username]", setup_admin["username"])
    other.fill("input[name=password]", setup_admin["password"])
    with other.expect_navigation():
        other.click("button[type=submit]")
    assert not other.url.endswith("/login")
    assert_page_clean(other)
    other.close()

    _press(page, button)
    _expect_message(page, _SAVED)
    assert _stored(live_server, location_id) == (
        _numbered(a, b, c) if press == "auto" else _numbered(b, c, a))


def test_a_401_reads_as_signed_out(live_server, authed_page, make_shelf):
    page = authed_page
    location_id, _ids = make_shelf("A", "B")
    _open(page, live_server, location_id, 2)
    page.route(f"**/api/locations/{location_id}/**",
               lambda route: route.fulfill(status=401, json={"detail": "Not authenticated"}),
               times=1)
    _press(page, _save(page))
    _expect_message(page, _SIGNED_OUT)


@pytest.mark.parametrize("which", ["upper", "lower"])
def test_a_copy_added_elsewhere_says_what_to_do(live_server, authed_page, make_shelf, which):
    page = authed_page
    location_id, (a, b) = make_shelf("A", "B", positions=True)
    _open(page, live_server, location_id, 2)
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        conn.execute(
            "INSERT INTO item_copies (item_id, copy_number, location_id, is_primary) "
            "SELECT item_id, 2, location_id, 0 FROM item_copies WHERE id = ?", (a,))
        conn.commit()
    finally:
        conn.close()
    before = _stored(live_server, location_id)

    button = _save(page) if which == "upper" else _lower_save(page)
    button.focus()
    with page.expect_response(_is_order_post(location_id)) as info:
        page.keyboard.press("Enter")
    assert info.value.status == 409
    _expect_message(page, _COPIES_CHANGED)
    expect(button).to_be_focused()
    assert _shown(page) == [a, b]
    assert _stored(live_server, location_id) == before


def test_a_refused_sort_shows_its_reason_at_both_places(live_server, authed_page, make_shelf):
    """A sort meets a changed shelf only in a race, so its answer is routed."""
    page = authed_page
    location_id, _ids = make_shelf("A", "B")
    _open(page, live_server, location_id, 2)
    page.route(f"**/api/locations/{location_id}/auto-order",
               lambda route: route.fulfill(
                   status=400, json={"ok": False, "message": _COPIES_CHANGED}),
               times=1)
    _press(page, page.locator("[data-auto-order='title']"))
    _expect_message(page, _COPIES_CHANGED)


# All four corners: the round "?" button comes from below, at the left.
_CORNERS = """button => {
    const r = button.getBoundingClientRect();
    return [[r.left + 4, r.top + 4], [r.right - 4, r.top + 4],
            [r.left + 4, r.bottom - 4], [r.right - 4, r.bottom - 4]].every(
        ([x, y]) => button.contains(document.elementFromPoint(x, y)));
}"""


@pytest.mark.parametrize("width", [320, 390, 640, 768, 1023, 1024, 1280])
def test_the_end_of_the_page_is_clear_of_the_help_button(
        live_server, authed_page, make_shelf, width):
    page = authed_page
    page.set_viewport_size({"width": width, "height": 800})
    location_id, ids = make_shelf(*[f"T{n:02d}" for n in range(12)])
    _open(page, live_server, location_id, 12)
    expect(page.locator("#shortcut-help-trigger")).to_be_visible()
    lower = _lower_save(page)
    page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
    for name, button in (("Save order", lower),
                         ("Move up", _move(page, ids[-1], "up")),
                         ("Move down", _move(page, ids[-1], "down"))):
        assert button.evaluate(_CORNERS), f"{name} is covered at {width}px"
    # A message as wide as the row starts where "?" stands, so the row must end
    # above it or start to the right of it.
    clear = lower.evaluate("""button => {
        const row = button.parentElement.getBoundingClientRect();
        const help = document.getElementById('shortcut-help-trigger').getBoundingClientRect();
        return button.getBoundingClientRect().bottom <= help.top || row.left >= help.right;
    }""")
    assert clear, f"a full-width message is covered at {width}px"
    _no_sideways_scroll(page)


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("answer", ["saved", "refused"])
def test_the_lower_button_and_its_message_stay_in_view(
        live_server, authed_page, make_shelf, width, answer):
    page = authed_page
    page.set_viewport_size({"width": width, "height": 800})
    location_id, _ids = make_shelf(*[f"T{n:02d}" for n in range(12)])
    _open(page, live_server, location_id, 12)
    lower = _lower_save(page)
    lower.focus()
    page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
    if answer == "refused":
        _refuse_once(page, location_id, " ".join([_COPIES_CHANGED] * 3))

    page.keyboard.press("Enter")
    said = _SAVED if answer == "saved" else " ".join([_COPIES_CHANGED] * 3)
    _expect_message(page, said)
    expect(lower).to_be_focused()
    _assert_reachable(lower, f"Save order at {width}px")
    line = _lower_status(page).evaluate("""line => {
        const r = line.getBoundingClientRect();
        const bar = document.querySelector('nav.sticky').getBoundingClientRect();
        return [r.top, bar.bottom, r.bottom, window.innerHeight];
    }""")
    assert line[1] <= line[0] and line[2] <= line[3], line


def test_only_one_status_line_is_read_aloud(live_server, authed_page, make_shelf):
    page = authed_page
    location_id, _ids = make_shelf("A", "B")
    _open(page, live_server, location_id, 2)
    expect(_lower_status(page)).to_have_count(1)
    expect(page.locator("[data-location-order] [aria-live]")).to_have_count(1)
    expect(_status(page)).to_have_attribute("aria-live", "polite")
