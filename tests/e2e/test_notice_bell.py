"""E2E: the notice bell in the header.

One server of this file's own: the tests seed loans and prices, and need every
tab on for the width check. Each test starts with nothing seen.
"""
import re
import sqlite3
import time

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _boot_server,
    _get_auth_cookies,
    _run_setup_wizard,
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
)
from tests.e2e.test_base_path import PREFIX, _login, _report, prefixed as prefixed, server as server
from tests.e2e.test_shortcuts import _VIOLATION_PROBE

pytestmark = pytest.mark.e2e

OPEN = "**/api/notices/open"
FAILED = "Could not load the notices. Close this and open it again."


def _sql(server, *statements):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        for sql, params in statements:
            conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def _seed(server):
    """One overdue loan and one price drop. Neither item waits for a cover."""
    lent = insert_item(server["data_dir"], title="Lent Book", cover_review_dismissed=1)
    wanted = insert_item(server["data_dir"], title="Wanted Book", cover_review_dismissed=1, owned=0, wishlisted=True)
    _sql(server,
         ("INSERT INTO borrowers (name) VALUES ('Bo')", ()),
         ("INSERT INTO checkouts (item_id, borrower_id, due_date) "
          "SELECT ?, MAX(id), date('now', '-9 days') FROM borrowers", (lent,)),
         ("INSERT INTO price_history (item_id, price) VALUES (?, 20), (?, 10)", (wanted, wanted)))


@pytest.fixture(scope="module")
def own(upc_stub, browser):
    with _boot_server({"HARDCOVER_TOKEN": "e2e"}, clear_env=("SHELF_I18N",), upc_stub_url=upc_stub["url"]) as srv:
        # Before the first page: the header caches which integrations are set up.
        _sql(srv, ("INSERT OR REPLACE INTO settings (key, value) VALUES ('vision_provider', 'ollama')", ()))
        srv["cookies"] = _get_auth_cookies(srv, browser, _run_setup_wizard(browser, srv["url"]))
        _sql(srv,
             ("UPDATE users SET display_name = 'Maximiliane Oberhauser-Winterfeld'", ()),
             ("UPDATE households SET name = 'Familie Oberhauser-Winterfeld'", ()))
        _seed(srv)
        yield srv


@pytest.fixture
def visit(own, browser):
    """`visit(path, width, height, locale)` opens a signed-in page."""
    _sql(own, ("DELETE FROM user_settings WHERE key LIKE 'bell_seen%'", ()))
    opened = []

    def go(path="/account", width=1280, height=800, locale="en-US"):
        ctx = browser.new_context(viewport={"width": width, "height": height}, locale=locale)
        ctx.add_cookies([{"name": n, "value": v, "url": own["url"]} for n, v in own["cookies"].items()])
        pg = attach_page_guard(ctx.new_page())
        pg.add_init_script(_VIOLATION_PROBE)
        opened.append((ctx, pg))
        pg.goto(own["url"] + path)
        expect(_bell(pg)).to_be_visible()
        return pg

    yield go
    for ctx, pg in opened:
        assert_page_clean(pg)
        assert pg.evaluate("window.__cspViolations") == []
        ctx.close()


def _bell(pg):
    return pg.get_by_test_id("notice-bell-button")


def _dot(pg):
    return pg.get_by_test_id("notice-bell-dot")


def _panel(pg):
    return pg.get_by_test_id("notice-bell-panel")


def _status(pg):
    return pg.get_by_test_id("notice-bell-status")


def _notices(pg):
    return pg.get_by_test_id("notice")


def _new(pg):
    return pg.get_by_test_id("notice-new")


def _painted(pg):
    """Alpine shows an element a frame after its state changes (G286)."""
    pg.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")


def _open(pg):
    _bell(pg).click()
    expect(_notices(pg)).to_have_count(2)
    expect(_panel(pg)).to_be_visible()


def _box(locator):
    return locator.evaluate("e => { const b = e.getBoundingClientRect(); "
                            "return {left: b.left, right: b.right, top: b.top, bottom: b.bottom, height: b.height}; }")


def _tab_onto(pg, target, presses=60):
    for _ in range(presses):
        pg.keyboard.press("Tab")
        if target.evaluate("e => e === document.activeElement"):
            return
    raise AssertionError("Tab never reached it")


def _inside(inner, outer):
    return (outer["left"] <= inner["left"] < inner["right"] <= outer["right"]
            and outer["top"] <= inner["top"] < inner["bottom"] <= outer["bottom"])


@pytest.mark.firefox
def test_the_keyboard_alone(visit):
    pg = visit()
    pg.locator("nav[data-top-bar] a").first.focus()
    for _ in range(40):
        pg.keyboard.press("Tab")
        if _bell(pg).evaluate("e => e === document.activeElement"):
            break
    expect(_bell(pg)).to_be_focused()
    expect(_bell(pg)).to_have_accessible_name("Notices, something new")
    expect(_bell(pg)).to_have_attribute("aria-expanded", "false")

    pg.keyboard.press("Enter")
    expect(_notices(pg)).to_have_count(2)
    expect(_bell(pg)).to_be_focused()
    expect(_bell(pg)).to_have_attribute("aria-expanded", "true")
    expect(_bell(pg)).to_have_accessible_name("Notices")
    pg.keyboard.press("Tab")
    expect(_notices(pg).first).to_be_focused()
    pg.keyboard.press("Escape")
    expect(_panel(pg)).to_be_hidden()
    expect(_bell(pg)).to_be_focused()

    pg.keyboard.press("Enter")
    expect(_notices(pg)).to_have_count(2)
    pg.keyboard.press("Tab")
    pg.keyboard.press("Tab")
    expect(_notices(pg).last).to_be_focused()
    expect(_panel(pg)).to_be_visible()
    pg.keyboard.press("Tab")
    expect(pg.get_by_test_id("account-menu-button")).to_be_focused()
    expect(_panel(pg)).to_be_hidden()
    assert_page_quiet(pg)


def test_the_dot_goes_when_the_bell_is_opened(visit):
    pg = visit()
    expect(_dot(pg)).to_be_visible()
    _open(pg)
    expect(_new(pg)).to_have_count(2)
    expect(_notices(pg).first).to_contain_text("1 loan is overdue.")
    expect(_notices(pg).last).to_contain_text("Wanted Book: $20.00 → $10.00")
    expect(_dot(pg)).to_be_hidden()

    # A second opening lists the same, without the word.
    pg.locator("main").click(position={"x": 5, "y": 5})
    expect(_panel(pg)).to_be_hidden()
    _open(pg)
    expect(_new(pg)).to_have_count(0)

    pg.reload()
    expect(_bell(pg)).to_have_accessible_name("Notices")
    _painted(pg)
    expect(_dot(pg)).to_be_hidden()
    assert_page_quiet(pg)


@pytest.mark.parametrize("width", [320, 390])
def test_a_failed_request_says_so_and_keeps_the_dot(visit, width):
    pg = visit(width=width)
    pg.route(OPEN, lambda route: route.fulfill(status=500, body="broken"))
    _bell(pg).click()
    expect(_status(pg)).to_have_text(FAILED)
    # Visible is not enough inside a panel that scrolls (G249).
    assert _inside(_box(_status(pg)), _box(_panel(pg)))
    _painted(pg)
    expect(_dot(pg)).to_be_visible()

    pg.unroute(OPEN)
    _bell(pg).click()
    expect(_panel(pg)).to_be_hidden()
    _open(pg)
    expect(_new(pg)).to_have_count(2)
    expect(_status(pg)).to_have_text("")
    expect(_dot(pg)).to_be_hidden()


def test_reopened_before_the_answer_it_asks_once(visit):
    """A second request would answer without the word New."""
    pg = visit()
    held = []
    pg.route(OPEN, lambda route: held.append(route))
    _bell(pg).click()
    deadline = time.monotonic() + 10
    while not held and time.monotonic() < deadline:
        pg.wait_for_timeout(100)  # never time.sleep beside a held route (G246)
    expect(_status(pg)).to_have_text("Loading…")
    _bell(pg).click()
    expect(_panel(pg)).to_be_hidden()
    _bell(pg).click()
    expect(_panel(pg)).to_be_visible()
    _painted(pg)
    held[0].continue_()
    expect(_notices(pg)).to_have_count(2)
    expect(_new(pg)).to_have_count(2)
    assert len(held) == 1
    assert_page_quiet(pg)


def test_a_page_of_another_library_keeps_its_dot(visit):
    pg = visit()
    pg.get_by_test_id("notice-bell-list").evaluate("e => e.setAttribute('hx-vals', '{\"household_id\": \"99\"}')")
    _bell(pg).click()
    expect(_status(pg)).to_contain_text("You switched to another library in the meantime.")
    expect(_notices(pg)).to_have_count(0)
    _painted(pg)
    expect(_dot(pg)).to_be_visible()
    assert_page_quiet(pg)


def test_browse_keeps_its_address_and_its_saved_filters(visit):
    """Browse rewrites both after every swap that is its own (G247)."""
    pg = visit("/browse?media_type_filter=book&sort=newest")
    expect(pg.locator("#item-grid a[data-item-id]").first).to_be_visible()
    pg.evaluate("() => { sessionStorage.setItem('shelf-browse-qs', 'q=before'); "
                "sessionStorage.setItem('shelf-browse-lib', 'before'); "
                "history.replaceState(history.state, '', '/browse?owned=0&mark=1'); }")
    _open(pg)
    assert pg.evaluate("() => [location.pathname + location.search, sessionStorage.getItem('shelf-browse-qs'), "
                       "sessionStorage.getItem('shelf-browse-lib')]") == ["/browse?owned=0&mark=1", "q=before", "before"]
    assert_page_quiet(pg)


@pytest.mark.firefox
def test_escape_closes_the_bell_and_nothing_under_it(visit):
    pg = visit("/browse")
    pg.locator("button:has(span[x-text='selectModeLabel'])").click()
    cards = pg.locator("#item-grid a[data-item-id]")
    cards.first.click()
    chosen = pg.locator("#item-grid a[data-item-id] .ring-shelf-accent")
    expect(chosen).to_have_count(1)

    _open(pg)
    _notices(pg).first.focus()
    pg.keyboard.press("Escape")
    expect(_panel(pg)).to_be_hidden()
    _painted(pg)
    expect(chosen).to_have_count(1)
    pg.keyboard.press("Escape")
    expect(chosen).to_have_count(0)
    assert_page_quiet(pg)


@pytest.mark.parametrize("locale,lang", [("en-US", "en"), ("de-DE", "de")])
def test_the_header_fits(visit, locale, lang):
    """Every tab on and a long account name. That name wraps from 640 px on,
    with and without the bell, so its button is not measured."""
    pg = visit(locale=locale)
    expect(pg.locator("html")).to_have_attribute("lang", lang)
    assert pg.locator("[data-nav-menu-tab=discover], [data-nav-menu-tab=intake]").count() == 2
    launcher = pg.locator("#page-launcher-trigger")
    for width in (320, 344, 390, 640, 1024, 1060, 1279, 1280):
        pg.set_viewport_size({"width": width, "height": 800})
        _open(pg)
        _painted(pg)
        window = {"left": 0, "top": 0, "right": width, "bottom": 800}
        assert _box(launcher)["height"] <= 36, (width, "the launcher wraps")
        assert _box(_bell(pg))["height"] == 36, width
        assert _box(pg.locator("nav[data-top-bar] .h-14").first)["height"] == 56, width
        # The two halves of the bar do not meet.
        left, right = (_box(pg.locator(f"nav[data-top-bar] .h-14 > div:nth-child({n})")) for n in (1, 2))
        last = pg.evaluate("() => Math.max(...[...document.querySelectorAll('nav[data-top-bar] .h-14 > div:first-child a, "
                           "nav[data-top-bar] .h-14 > div:first-child button')].map(e => e.getBoundingClientRect().right))")
        assert max(left["right"], last) <= right["left"] and right["right"] <= width, (width, left, right)
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth"), (width, "the page scrolls sideways")
        for part in (_panel(pg), _notices(pg).first, _notices(pg).last):
            assert _inside(_box(part), window), (width, _box(part))
        # The words are there from 1280 px on, and in the name at every width.
        assert (launcher.locator("span").evaluate("e => e.offsetWidth") > 1) is (width >= 1280), width
        pg.keyboard.press("Escape")
        expect(_panel(pg)).to_be_hidden()
    expect(launcher).to_have_accessible_name({"en": "Go to page", "de": "Zur Seite springen"}[lang])
    assert_page_quiet(pg)


def test_under_a_sub_path(server, browser):
    _seed(server)
    ctx = browser.new_context(locale="en-US")
    try:
        pg = _login(ctx, server)
        _open(pg)
        _notices(pg).last.click()
        pg.wait_for_url(re.compile(re.escape(server["url"]) + r"/item/\d+$"))
        expect(pg.locator("h1")).to_contain_text("Wanted Book")
        assert_page_quiet(pg)
    finally:
        ctx.close()


@pytest.fixture(scope="module", params=["", PREFIX], ids=["root", "sub-path"])
def seven(request, upc_stub, browser):
    """A server with seven price drops and nothing else to list. Its own: the other
    tests count two notices."""
    mount = {"target": "tests.e2e.prefix_app:app", "mount": PREFIX} if request.param else {}
    with _boot_server({"SHELF_BASE_PATH": request.param} if request.param else {}, clear_env=("SHELF_I18N",),
                      upc_stub_url=upc_stub["url"], **mount) as srv:
        _run_setup_wizard(browser, srv["url"])
        srv["items"] = []
        for n in range(7):
            item = insert_item(srv["data_dir"], title=f"Drop {n}", cover_review_dismissed=1, owned=0, wishlisted=True)
            _sql(srv, ("INSERT INTO price_history (item_id, price) VALUES (?, 20), (?, 10)", (item, item)))
            srv["items"].append(item)
        yield srv
        if request.param:
            assert _report(srv) == {"escaped": [], "not_found": []}


# The focus frame's outer edges, and those of the panel inside its border.
_FRAME = """e => {
    const s = getComputedStyle(e), b = e.getBoundingClientRect();
    const out = parseFloat(s.outlineWidth) + parseFloat(s.outlineOffset);
    const p = document.getElementById('notice-bell-panel'), q = p.getBoundingClientRect();
    return {style: s.outlineStyle, width: parseFloat(s.outlineWidth),
            frame: {left: b.left - out, right: b.right + out, top: b.top - out, bottom: b.bottom + out},
            panel: {left: q.left + p.clientLeft, right: q.left + p.clientLeft + p.clientWidth,
                    top: q.top + p.clientTop, bottom: q.top + p.clientTop + p.clientHeight}};
}"""


def _assert_framed(target, where):
    seen = target.evaluate(_FRAME)
    assert seen["style"] != "none" and seen["width"] >= 1, (where, seen)
    assert _inside(seen["frame"], seen["panel"]), (where, seen)


@pytest.mark.parametrize("width", [390, pytest.param(1280, marks=pytest.mark.firefox)])
def test_the_rest_of_the_price_drops_open_in_the_panel(seven, browser, width):
    _sql(seven, ("DELETE FROM user_settings WHERE key LIKE 'bell_seen%'", ()))
    ctx = browser.new_context(locale="en-US", viewport={"width": width, "height": 800})
    try:
        pg = _login(ctx, seven)
        _tab_onto(pg, _bell(pg))
        pg.keyboard.press("Enter")
        more = pg.get_by_test_id("notice-more")
        expect(more).to_be_visible()
        expect(pg.locator(".htmx-added")).to_have_count(0)
        expect(more).to_contain_text(re.compile(r"^\s*and 2 more price drops"))
        links = _notices(pg)
        expect(links.filter(visible=True)).to_have_count(5)

        pg.keyboard.press("Tab")
        expect(links.first).to_be_focused()
        _assert_framed(links.first, "first")
        for _ in range(5):
            pg.keyboard.press("Tab")
        expect(more).to_be_focused()
        _assert_framed(more, "the line that opens")

        pg.keyboard.press("Enter")
        expect(links.filter(visible=True)).to_have_count(7)
        expect(_new(pg)).to_have_count(8)  # the seven, and the line itself
        for n in (5, 6):
            pg.keyboard.press("Tab")
            expect(links.nth(n)).to_be_focused()
        expect(_panel(pg)).to_be_visible()
        _assert_framed(links.last, "last")

        # The pointer closes and opens it too, and the panel stays.
        more.click()
        expect(links.filter(visible=True)).to_have_count(5)
        more.click()
        expect(links.filter(visible=True)).to_have_count(7)
        expect(_panel(pg)).to_be_visible()
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")

        links.last.focus()
        pg.keyboard.press("Enter")
        pg.wait_for_url(f"{seven['url']}/item/{seven['items'][0]}")
        expect(pg.locator("h1")).to_contain_text("Drop 0")
        assert_page_clean(pg)
    finally:
        ctx.close()
