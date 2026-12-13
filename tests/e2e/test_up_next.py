"""E2E coverage for the Up Next queue: the page, the item page's control, Home.

Server per test via `server_factory`, so the queue starts empty (G34). Every
list button swaps `#up-next-list` and every control press swaps the contents of
`#up-next-control`, so a step that acts inside a fresh swap waits for
`.htmx-added` to clear first (G189), and a press that sends a request arms
`expect_response` first (G83). Cleanliness is `assert_page_quiet` on the
guard's own recorders (G168, G224): the request counts below come from the
route handlers that hold a response, never from a private listener.

A held response is `route.fetch()` at hold time and `route.fulfill()` later,
so the body is the server's answer at the moment the request was made: a
release cannot quietly turn a stale answer into a fresh one.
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

pytestmark = pytest.mark.e2e

_VIEWPORTS = {
    "desktop": {"viewport": {"width": 1280, "height": 800}},
    "mobile": {
        "viewport": {"width": 390, "height": 844},
        "is_mobile": True,
        "has_touch": True,
    },
}
_CONTEXTS = [
    pytest.param(_VIEWPORTS["desktop"], "desktop", id="desktop"),
    pytest.param(_VIEWPORTS["mobile"], "mobile", id="mobile"),
]
_TITLES = ("Alpha", "Bravo", "Charlie")


def _login(browser, server, credentials, context_kwargs=None):
    ctx = browser.new_context(**(context_kwargs or {}))
    page = attach_page_guard(ctx.new_page())
    _sign_in(page, server, credentials)
    return ctx, page


def _sign_in(page, server, credentials):
    page.goto(f"{server['url']}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{server['url']}/", timeout=10_000)


def _bound(page):
    """Wait until htmx has bound what it just swapped in (G189)."""
    expect(page.locator(".htmx-added")).to_have_count(0)


def _press(locator, label):
    locator.tap() if label == "mobile" else locator.click()


def _seed_books(server, titles=_TITLES):
    """One owned book per title, ids in the order given."""
    return [
        insert_item(server["data_dir"], title=title, media_type="book",
                    isbn=f"97800004{n:05d}", owned=1)
        for n, title in enumerate(titles)
    ]


def _queue_rows(server, ids):
    """Put `ids` on the lowest-id user's queue, in that order."""
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        user = conn.execute("SELECT MIN(id) FROM users").fetchone()[0]
        for place, item_id in enumerate(ids, start=1):
            conn.execute(
                "INSERT INTO user_up_next (user_id, item_id, position) VALUES (?, ?, ?)",
                (user, item_id, place))
        conn.commit()
    finally:
        conn.close()


def _queued_ids(server):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        return [r[0] for r in conn.execute(
            "SELECT item_id FROM user_up_next ORDER BY position")]
    finally:
        conn.close()


def _titles(page):
    return page.get_by_test_id("up-next-title")


def _is_post(suffix):
    return lambda r: r.url.split("?")[0].endswith(suffix) and r.request.method == "POST"


def _is_list_post(r):
    return "/api/up-next/" in r.url and r.request.method == "POST"


def _is_control(method):
    return lambda r: (r.url.split("?")[0].endswith("/up-next") and "/api/items/" in r.url
                      and r.request.method == method)


def _press_key(page, locator, is_response):
    """Focus a button and press Enter; return once the response is in."""
    locator.focus()
    with page.expect_response(is_response) as resp:
        page.keyboard.press("Enter")
    assert resp.value.status == 200


def _wait_until(page, predicate, what, timeout_ms=10_000):
    """Poll a Python condition, letting Playwright dispatch route handlers."""
    waited = 0
    while not predicate():
        if waited >= timeout_ms:
            raise AssertionError(f"timed out waiting for {what}")
        page.wait_for_timeout(50)
        waited += 50


def _hold(page, glob, method, held, *, only_first=False):
    """Hold the answer to matching requests: fetch now, fulfil on release.

    `held` collects `[route, response]` pairs; `calls` counts every request
    that reached the handler, so a dropped press is visible as a count of one.
    """
    calls = []

    def handler(route):
        if route.request.method != method:
            route.continue_()
            return
        calls.append(route.request.url)
        if only_first and len(calls) > 1:
            route.continue_()
            return
        held.append([route, route.fetch()])

    page.route(glob, handler)
    return calls


def _release(held):
    for route, response in held:
        route.fulfill(response=response)
    held.clear()


# --- 1: add from item pages, reorder, Home ---------------------------------


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_queue_three_books_reorder_and_home(server_factory, browser, context_kwargs, label):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    ids = _seed_books(server)
    ctx, page = _login(browser, server, credentials, context_kwargs)
    try:
        for item_id in ids:
            page.goto(f"{server['url']}/item/{item_id}")
            page.wait_for_load_state("networkidle")
            toggle = page.get_by_test_id("up-next-toggle")
            expect(toggle).to_have_text("Add to Up Next")
            expect(page.get_by_test_id("up-next-link")).to_have_count(0)
            with page.expect_response(_is_control("POST")) as resp:
                _press(toggle, label)
            assert resp.value.status == 200
            expect(toggle).to_have_text("Remove from Up Next")
            expect(page.get_by_test_id("up-next-link")).to_be_visible()
            _bound(page)

        _press(page.get_by_test_id("up-next-link"), label)
        page.wait_for_url(f"{server['url']}/up-next")
        expect(_titles(page)).to_have_text(list(_TITLES))

        def move(item_id, name):
            with page.expect_response(_is_list_post) as resp:
                _press(page.get_by_test_id(f"up-next-{name}-{item_id}"), label)
            assert resp.value.status == 200
            _bound(page)

        alpha, bravo, charlie = ids
        move(charlie, "up")
        expect(_titles(page)).to_have_text(["Alpha", "Charlie", "Bravo"])
        move(charlie, "top")
        expect(_titles(page)).to_have_text(["Charlie", "Alpha", "Bravo"])
        move(charlie, "down")
        expect(_titles(page)).to_have_text(["Alpha", "Charlie", "Bravo"])
        assert _queued_ids(server) == [alpha, charlie, bravo]

        page.goto(f"{server['url']}/")
        page.wait_for_load_state("networkidle")
        strip = page.get_by_test_id("home-up-next")
        expect(strip).to_be_visible()
        text = strip.inner_text()
        assert text.index("Alpha") < text.index("Charlie") < text.index("Bravo"), text
        assert_page_quiet(page)
    finally:
        ctx.close()


# --- 2: keyboard focus on the list ------------------------------------------


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_list_keyboard_focus(server_factory, browser, context_kwargs, label):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    alpha, bravo, charlie = _seed_books(server)
    _queue_rows(server, [alpha, bravo, charlie])
    ctx, page = _login(browser, server, credentials, context_kwargs)
    try:
        page.goto(f"{server['url']}/up-next")
        page.wait_for_load_state("networkidle")
        expect(_titles(page)).to_have_text(["Alpha", "Bravo", "Charlie"])

        def press(name, item_id, order, *, end=False):
            button = page.get_by_test_id(f"up-next-{name}-{item_id}")
            _press_key(page, button, _is_list_post)
            expect(_titles(page)).to_have_text(order)
            _bound(page)
            fresh = page.get_by_test_id(f"up-next-{name}-{item_id}")
            expect(fresh).to_be_focused()
            if end:
                expect(fresh).to_have_attribute("aria-disabled", "true")
            else:
                expect(fresh).not_to_have_attribute("aria-disabled", "true")

        press("down", alpha, ["Bravo", "Alpha", "Charlie"])
        press("down", alpha, ["Bravo", "Charlie", "Alpha"], end=True)
        press("up", alpha, ["Bravo", "Alpha", "Charlie"])
        press("up", alpha, ["Alpha", "Bravo", "Charlie"], end=True)
        press("top", charlie, ["Charlie", "Alpha", "Bravo"], end=True)

        # Home shows the order the keyboard made, also after a reload.
        page.goto(f"{server['url']}/")
        page.reload()
        cards = page.get_by_test_id("home-up-next")
        expect(cards).to_be_visible()
        text = cards.inner_text()
        assert text.index("Charlie") < text.index("Alpha") < text.index("Bravo"), text
        page.goto(f"{server['url']}/up-next")
        page.wait_for_load_state("networkidle")

        # Remove: focus goes to the next row's Remove, then to the heading.
        _press_key(page, page.get_by_test_id(f"up-next-remove-{alpha}"), _is_list_post)
        expect(_titles(page)).to_have_text(["Charlie", "Bravo"])
        _bound(page)
        expect(page.get_by_test_id(f"up-next-remove-{bravo}")).to_be_focused()

        _press_key(page, page.get_by_test_id(f"up-next-remove-{bravo}"), _is_list_post)
        expect(_titles(page)).to_have_text(["Charlie"])
        _bound(page)
        expect(page.locator("#up-next-heading")).to_be_focused()
        assert _queued_ids(server) == [charlie]
        assert_page_quiet(page)
    finally:
        ctx.close()


# --- 3: the item page control ------------------------------------------------


def _status_button(page, status):
    return page.locator(f"#reading-status-section button[hx-vals*='\"{status}\"']")


def test_control_keyboard_and_status_changes(server_factory, browser):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    (book,) = _seed_books(server, ("Alpha",))
    ctx, page = _login(browser, server, credentials, _VIEWPORTS["desktop"])
    try:
        page.goto(f"{server['url']}/item/{book}")
        page.wait_for_load_state("networkidle")
        toggle = page.get_by_test_id("up-next-toggle")
        _press_key(page, toggle, _is_control("POST"))
        expect(toggle).to_have_text("Remove from Up Next")
        _bound(page)
        expect(toggle).to_be_focused()
        assert _queued_ids(server) == [book]

        # Reading takes the book off the list and the control offers nothing.
        with page.expect_response(_is_post("/reading-status")):
            _status_button(page, "reading").click()
        expect(toggle).to_have_count(0)
        _bound(page)
        assert _queued_ids(server) == []
        page.goto(f"{server['url']}/up-next")
        expect(page.get_by_test_id("up-next-empty")).to_be_visible()
        page.goto(f"{server['url']}/item/{book}")
        page.wait_for_load_state("networkidle")
        expect(toggle).to_have_count(0)
        expect(page.get_by_test_id("status-paused")).to_be_visible()

        # Paused brings the button back, with no reload.
        with page.expect_response(_is_post("/reading-status")):
            page.get_by_test_id("status-paused").click()
        expect(toggle).to_have_text("Add to Up Next")
        _bound(page)
        assert_page_quiet(page)
    finally:
        ctx.close()


def test_add_held_then_reading_leaves_no_button(server_factory, browser):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    (book,) = _seed_books(server, ("Alpha",))
    ctx, page = _login(browser, server, credentials, _VIEWPORTS["desktop"])
    try:
        page.goto(f"{server['url']}/item/{book}")
        page.wait_for_load_state("networkidle")
        toggle = page.get_by_test_id("up-next-toggle")
        held = []
        _hold(page, "**/api/items/*/up-next", "POST", held)
        toggle.focus()
        page.keyboard.press("Enter")
        _wait_until(page, lambda: held, "the held Add")
        assert _queued_ids(server) == [book]  # the write is done, the answer is not
        with page.expect_response(_is_post("/reading-status")):
            _status_button(page, "reading").click()
        assert _queued_ids(server) == []
        _release(held)
        # The stale answer shows a button; the queued refresh then removes it.
        expect(toggle).to_have_count(0)
        _bound(page)
        expect(page.locator("#up-next-control")).to_have_count(1)
        assert_page_quiet(page)
    finally:
        ctx.close()


def test_held_refresh_then_reading_then_paused_shows_add(server_factory, browser):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    (book,) = _seed_books(server, ("Alpha",))
    ctx, page = _login(browser, server, credentials, _VIEWPORTS["desktop"])
    try:
        page.goto(f"{server['url']}/item/{book}")
        page.wait_for_load_state("networkidle")
        toggle = page.get_by_test_id("up-next-toggle")
        expect(toggle).to_have_text("Add to Up Next")
        held = []
        calls = _hold(page, "**/api/items/*/up-next", "GET", held, only_first=True)
        with page.expect_response(_is_post("/reading-status")):
            _status_button(page, "reading").click()
        _wait_until(page, lambda: held, "the held refresh")
        # The held answer was made while the book was reading: nothing to offer.
        assert held[0][1].text().strip() == ""
        _bound(page)
        paused = page.get_by_test_id("status-paused")
        with page.expect_response(_is_post("/reading-status")):
            paused.click()
        expect(page.get_by_test_id("status-paused")).to_have_attribute("aria-pressed", "true")
        _bound(page)
        assert len(calls) == 1  # the second refresh waits behind the held one
        _release(held)
        expect(toggle).to_have_text("Add to Up Next")
        assert len(calls) == 2
        _bound(page)
        assert_page_quiet(page)
    finally:
        ctx.close()


# --- 4: two tabs --------------------------------------------------------------


def _two_tabs(browser, server, credentials):
    ctx = browser.new_context(**_VIEWPORTS["desktop"])
    first = attach_page_guard(ctx.new_page())
    _sign_in(first, server, credentials)
    second = attach_page_guard(ctx.new_page())
    for page in (first, second):
        page.goto(f"{server['url']}/up-next")
        page.wait_for_load_state("networkidle")
    return ctx, first, second


def _list_post(page, item_id, name):
    with page.expect_response(_is_list_post) as resp:
        page.get_by_test_id(f"up-next-{name}-{item_id}").click()
    assert resp.value.status == 200
    _bound(page)


def test_stale_tab_move_writes_nothing_and_shows_the_current_order(server_factory, browser):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    alpha, bravo, charlie = _seed_books(server)
    _queue_rows(server, [alpha, bravo, charlie])
    ctx, first, second = _two_tabs(browser, server, credentials)
    try:
        for page in (first, second):
            expect(_titles(page)).to_have_text(["Alpha", "Bravo", "Charlie"])
        _list_post(first, charlie, "top")
        expect(_titles(first)).to_have_text(["Charlie", "Alpha", "Bravo"])
        # The second tab still shows the old order, and Bravo has moved since.
        expect(_titles(second)).to_have_text(["Alpha", "Bravo", "Charlie"])
        _list_post(second, bravo, "up")
        assert _queued_ids(server) == [charlie, alpha, bravo]
        expect(_titles(second)).to_have_text(["Charlie", "Alpha", "Bravo"])
        _bound(second)
        # A second press, from the list as it is now, moves Bravo once.
        _list_post(second, bravo, "up")
        expect(_titles(second)).to_have_text(["Charlie", "Bravo", "Alpha"])
        assert _queued_ids(server) == [charlie, bravo, alpha]
        second.reload()
        expect(_titles(second)).to_have_text(["Charlie", "Bravo", "Alpha"])
        assert_page_quiet(first)
        assert_page_quiet(second)
    finally:
        ctx.close()


def test_second_press_after_a_lost_move_reply_moves_once(server_factory, browser):
    """The server commits the move and the browser never hears: the page keeps
    the old order and the button stays enabled. Pressing the same button again
    sends the same place, which the item has left, so nothing is written and
    the answer shows the order the first press made. The lost reply is a
    console error, so this ends with `assert_page_clean` (G168)."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    alpha, bravo, charlie = _seed_books(server)
    _queue_rows(server, [alpha, bravo, charlie])
    ctx, page = _login(browser, server, credentials, _VIEWPORTS["desktop"])
    try:
        page.goto(server["url"] + "/up-next")
        page.wait_for_load_state("networkidle")
        committed = []

        def drop_reply_after_commit(route):
            committed.append(route.fetch().status)
            route.abort("failed")

        route = f"**/api/up-next/{charlie}/move"
        page.route(route, drop_reply_after_commit)
        button = page.get_by_test_id(f"up-next-up-{charlie}")
        with page.expect_event("requestfailed", predicate=lambda r: r.method == "POST"):
            button.click()
        expect(button).not_to_have_attribute("aria-busy", "true")
        assert committed == [200]
        assert _queued_ids(server) == [alpha, charlie, bravo]
        expect(_titles(page)).to_have_text(["Alpha", "Bravo", "Charlie"])

        page.unroute(route)
        with page.expect_response(_is_list_post) as response:
            button.click()
        assert response.value.status == 200
        _bound(page)
        assert _queued_ids(server) == [alpha, charlie, bravo]
        expect(_titles(page)).to_have_text(["Alpha", "Charlie", "Bravo"])
        assert_page_clean(page)
    finally:
        ctx.close()


def test_stale_tab_press_on_a_removed_row_says_so(server_factory, browser):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    alpha, bravo, charlie = _seed_books(server)
    _queue_rows(server, [alpha, bravo, charlie])
    ctx, first, second = _two_tabs(browser, server, credentials)
    try:
        _list_post(first, bravo, "remove")
        expect(_titles(first)).to_have_text(["Alpha", "Charlie"])
        expect(_titles(second)).to_have_text(["Alpha", "Bravo", "Charlie"])
        second.get_by_test_id(f"up-next-up-{bravo}").focus()
        with second.expect_response(_is_list_post) as resp:
            second.keyboard.press("Enter")
        assert resp.value.status == 200
        expect(second.get_by_test_id("up-next-gone")).to_be_visible()
        _bound(second)
        expect(_titles(second)).to_have_text(["Alpha", "Charlie"])
        expect(second.locator("#up-next-heading")).to_be_focused()
        assert_page_quiet(first)
        assert_page_quiet(second)
    finally:
        ctx.close()


def test_second_remove_during_a_held_remove_is_dropped(server_factory, browser):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    alpha, bravo, charlie = _seed_books(server)
    _queue_rows(server, [alpha, bravo, charlie])
    ctx, page = _login(browser, server, credentials, _VIEWPORTS["desktop"])
    try:
        page.goto(f"{server['url']}/up-next")
        page.wait_for_load_state("networkidle")
        held = []
        calls = _hold(page, "**/api/up-next/*/remove", "POST", held)
        page.get_by_test_id(f"up-next-remove-{alpha}").click()
        _wait_until(page, lambda: held, "the held Remove")
        page.get_by_test_id(f"up-next-remove-{charlie}").click()
        # The second press was refused by the list's own sync, not by the server.
        assert len(calls) == 1
        _release(held)
        expect(_titles(page)).to_have_text(["Bravo", "Charlie"])
        _bound(page)
        assert _queued_ids(server) == [bravo, charlie]
        page.reload()
        expect(_titles(page)).to_have_text(["Bravo", "Charlie"])
        # After the swap the list works again.
        page.unroute("**/api/up-next/*/remove")
        _list_post(page, charlie, "remove")
        expect(_titles(page)).to_have_text(["Bravo"])
        assert _queued_ids(server) == [bravo]
        assert_page_quiet(page)
    finally:
        ctx.close()


def test_second_remove_works_after_the_swap_without_reload(server_factory, browser):
    """The press after a held Remove lands must work on the swapped list."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    alpha, bravo, charlie = _seed_books(server)
    _queue_rows(server, [alpha, bravo, charlie])
    ctx, page = _login(browser, server, credentials, _VIEWPORTS["desktop"])
    try:
        page.goto(f"{server['url']}/up-next")
        page.wait_for_load_state("networkidle")
        held = []
        calls = _hold(page, "**/api/up-next/*/remove", "POST", held, only_first=True)
        page.get_by_test_id(f"up-next-remove-{alpha}").click()
        _wait_until(page, lambda: held, "the held Remove")
        page.get_by_test_id(f"up-next-remove-{charlie}").click()
        assert len(calls) == 1
        _release(held)
        expect(_titles(page)).to_have_text(["Bravo", "Charlie"])
        _bound(page)
        _list_post(page, charlie, "remove")
        expect(_titles(page)).to_have_text(["Bravo"])
        assert len(calls) == 2
        assert _queued_ids(server) == [bravo]
        assert_page_quiet(page)
    finally:
        ctx.close()


# --- 5: widths ---------------------------------------------------------------

_WIDTHS = (320, 390, 640, 768, 1024)
_LONG = "W" * 200

_FIT = """
(function (selectors) {
    var docEl = document.documentElement;
    var limit = docEl.clientWidth;
    var out = {scrollWidth: docEl.scrollWidth, clientWidth: limit, outside: [], buttons: 0};
    selectors.forEach(function (sel) {
        document.querySelectorAll(sel + ' button').forEach(function (b) {
            var r = b.getBoundingClientRect();
            if (r.width === 0 || r.height === 0) return;
            out.buttons += 1;
            if (r.left < 0 || r.right > limit + 1) {
                out.outside.push((b.id || b.textContent.trim()) + ' ' + Math.round(r.left) + '..' + Math.round(r.right));
            }
        });
    });
    return out;
})
"""


def _assert_fits(page, width, where, selectors):
    m = page.evaluate(f"({_FIT})({selectors!r})")
    assert m["buttons"] > 0, f"{where}: no button measured at {width}px"
    assert m["scrollWidth"] <= m["clientWidth"] + 1, (
        f"{where} at {width}px: scrollWidth {m['scrollWidth']} > clientWidth {m['clientWidth']}")
    assert not m["outside"], f"{where} at {width}px: buttons outside the viewport {m['outside']}"


def test_no_overflow_with_long_titles_and_names(server_factory, browser):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    long_book = insert_item(server["data_dir"], title=_LONG, authors=_LONG, media_type="book",
                            isbn="9780000500001", owned=1)
    fillers = [
        insert_item(server["data_dir"], title=f"Filler {n}", media_type="book",
                    isbn=f"97800005{n + 10:05d}", owned=1)
        for n in range(19)
    ]
    other = insert_item(server["data_dir"], title=_LONG + "X", authors=_LONG, media_type="book",
                        isbn="9780000500002", owned=1)
    _queue_rows(server, [long_book, *fillers])  # 20: the list is full
    ctx, page = _login(browser, server, credentials, {"viewport": {"width": 1280, "height": 800}})
    try:
        for width in _WIDTHS:
            page.set_viewport_size({"width": width, "height": 800})

            page.goto(f"{server['url']}/up-next")
            page.wait_for_load_state("networkidle")
            expect(_titles(page).first).to_have_text(_LONG)
            _assert_fits(page, width, "/up-next", ["#up-next-list"])

            page.goto(f"{server['url']}/item/{long_book}")
            page.wait_for_load_state("networkidle")
            expect(page.get_by_test_id("up-next-toggle")).to_have_text("Remove from Up Next")
            _assert_fits(page, width, "item page (queued)", ["#up-next-control"])

            page.goto(f"{server['url']}/")
            page.wait_for_load_state("networkidle")
            strip = page.get_by_test_id("home-up-next")
            expect(strip).to_be_visible()
            m = page.evaluate(f"({_FIT})(['[data-testid=home-up-next]'])")
            assert m["scrollWidth"] <= m["clientWidth"] + 1, f"home at {width}px: {m}"

            page.goto(f"{server['url']}/item/{other}")
            page.wait_for_load_state("networkidle")
            with page.expect_response(_is_control("POST")) as resp:
                page.get_by_test_id("up-next-toggle").click()
            assert resp.value.status == 200
            expect(page.get_by_test_id("up-next-refusal")).to_contain_text("(20 items)")
            _bound(page)
            _assert_fits(page, width, "item page (full)", ["#up-next-control"])
        assert _queued_ids(server)[0] == long_book
        assert len(_queued_ids(server)) == 20
        assert_page_quiet(page)
    finally:
        ctx.close()
