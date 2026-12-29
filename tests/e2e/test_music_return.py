"""Your music: Back and reload find the page the reader left, without an htmx snapshot."""

from contextlib import closing
import sqlite3
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _boot_server, _run_setup_wizard, assert_page_clean, assert_page_quiet, attach_page_guard,
)
from tests.e2e.test_base_path import PREFIX, _login, _report

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module", params=["", PREFIX], ids=["root", "mounted"])
def music_library(request, browser, upc_stub):
    """A library of our own. No searches or bound releases to fetch from a provider."""
    from app.config import SECRET_ENV_VARS

    mount = request.param
    with _boot_server(
        {"SHELF_BASE_PATH": mount}, mount=mount,
        target="tests.e2e.prefix_app:app" if mount else "app.main:app",
        clear_env=(*SECRET_ENV_VARS.values(), "FORWARDED_ALLOW_IPS", "SHELF_I18N"),
        upc_stub_url=upc_stub["url"],
    ) as server:
        _run_setup_wizard(browser, server["url"])
        with closing(sqlite3.connect(server["data_dir"] / "shelf.db")) as db:
            insert = "INSERT INTO items(title, authors, media_type, owned) VALUES (?, 'One Band', 'cd', 1)"
            db.executemany(insert, [(f"Album {n:03d}",) for n in range(1, 251)])
            last = db.execute(insert, ("Album 251",)).lastrowid
            db.commit()
        yield server, last
        if mount:
            assert _report(server) == {"escaped": [], "not_found": []}


# Observe the real calls, including a save that might later be cleared. Never
# supply a URL here: only the application can put page two in the address bar.
_WATCH_HISTORY = """
(() => {
    window.musicChanges = [];
    for (const method of ['replaceState', 'pushState']) {
        const original = history[method];
        history[method] = function (...args) {
            const result = original.apply(this, args);
            window.musicChanges.push([method, location.href]);
            return result;
        };
    }
    window.musicSaves = 0;
    document.addEventListener('htmx:beforeHistorySave', () => window.musicSaves++);
})();
"""


def _no_htmx_history(page):
    assert page.evaluate("window.musicSaves") == 0
    assert page.evaluate("""() => !history.state?.htmx && [localStorage, sessionStorage].every(
        store => store.getItem('htmx-history-cache') === null)""")
    # A directive on an ancestor is inherited by the pager too.
    assert page.locator("#music-catalogue").evaluate("""el => {
        const directives = '[hx-push-url], [hx-replace-url], [data-hx-push-url], [data-hx-replace-url]';
        return !el.closest(directives) && !el.querySelector(directives);
    }""")


def _page_one(page, address):
    expect(page).to_have_url(address)
    expect(page.locator("#music-count")).to_have_text("1–250 of 251")
    expect(page.locator('#music-catalogue a[href*="/music/item/"]')).to_have_count(250)
    expect(page.locator("#music-artist")).to_have_value("Unfinished artist")
    assert page.evaluate("window.musicChanges") == []
    _no_htmx_history(page)


def _page_two(page, address, item):
    expect(page).to_have_url(address)
    expect(page.locator("#music-count")).to_have_text("251 of 251")
    album = page.locator('#music-catalogue a[href*="/music/item/"]')
    expect(album).to_have_count(1)
    expect(album).to_have_attribute("href", urlsplit(item).path)
    expect(album).to_contain_text("Album 251")
    expect(album).to_be_visible()
    _no_htmx_history(page)
    return album


@pytest.fixture
def music(browser, music_library):
    server, last = music_library
    address = f"{server['url']}/music"
    context = browser.new_context(locale="en-US")
    try:
        page = _login(context, server)
        context.add_init_script(_WATCH_HISTORY)
        page.goto(address)
        page.locator("#music-artist").fill("Unfinished artist")
        _page_one(page, address)
        yield page, address, f"{address}/item/{last}"
        assert_page_clean(page)
        assert_page_quiet(page)
    finally:
        context.close()


def _turn(page, address):
    with page.expect_response(lambda r: r.url == f"{address}?page=2") as sent:
        page.locator("#music-catalogue").get_by_role("link", name="Next").first.click()
    response = sent.value
    assert response.status == 200 and response.request.method == "GET"
    headers = response.request.headers
    assert headers["hx-request"] == "true" and headers["hx-target"] == "music-catalogue"
    assert headers["x-shelf-page-owner"]
    assert not {"hx-push", "hx-push-url", "hx-replace-url", "hx-redirect"}.intersection(response.headers)


def test_next_replaces_the_address_and_back_and_reload_keep_page_two(music):
    page, address, item = music
    second = f"{address}?page=2"
    length = page.evaluate("history.length")
    _turn(page, address)
    album = _page_two(page, second, item)
    expect(page.locator("#music-catalogue-title")).to_be_focused()
    expect(page.locator("#music-artist")).to_have_value("Unfinished artist")
    assert page.evaluate("window.musicChanges") == [["replaceState", second]]
    assert page.evaluate("history.length") == length

    album.click()
    expect(page).to_have_url(item)
    expect(page.locator("h1")).to_have_text("Album 251")
    expect(page.get_by_test_id("music-owned")).to_be_visible()
    page.go_back()
    _page_two(page, second, item)
    response = page.reload()
    assert response.status == 200 and response.url == second and response.request.method == "GET"
    _page_two(page, second, item)


def test_modified_next_opens_a_native_tab_and_leaves_the_parent_alone(music):
    page, address, item = music
    second = f"{address}?page=2"
    destination = f"{second}#music-catalogue-title"
    link = page.locator("#music-catalogue").get_by_role("link", name="Next").last
    assert link.evaluate("el => el.href") == destination
    length = page.evaluate("history.length")
    page.evaluate("""() => window.addEventListener('click', e => { window.musicClick = e; },
        {capture: true, once: true})""")
    # Listen on the context before the click: the tab's initial request can
    # precede the page event. A second request from the parent must fail too.
    requests = []
    page.context.on("request", lambda request: requests.append(request))
    page.context.once("page", attach_page_guard)
    with page.context.expect_page() as opened:
        link.click(modifiers=["ControlOrMeta"])
    tab = opened.value
    _page_two(tab, destination, item)
    tab.wait_for_load_state("load")
    expect(tab.locator("#music-artist")).to_have_value("")
    assert_page_clean(tab)
    assert_page_quiet(tab)
    [request] = [r for r in requests if r.url.partition("?")[0] == address]
    assert request.url.partition("#")[0] == second
    assert request.is_navigation_request() and request.method == "GET" and "hx-request" not in request.headers
    assert page.evaluate("""() => {
        const e = window.musicClick;
        return e.isTrusted && (e.ctrlKey || e.metaKey) && !e.defaultPrevented && e.target.isConnected;
    }""")
    _page_one(page, address)
    assert page.evaluate("history.length") == length
    tab.close()


def test_a_cancelled_catalogue_swap_keeps_the_old_address(music):
    """Even a real 200 is not a page turn until the catalogue changes."""
    page, address, _ = music
    catalogue = page.locator("#music-catalogue")
    catalogue.evaluate("""el => el.addEventListener('htmx:beforeSwap', e => {
        e.preventDefault();
        el.dataset.cancelled = 'yes';
    }, {once: true})""")
    _turn(page, address)
    expect(catalogue).to_have_attribute("data-cancelled", "yes")
    _page_one(page, address)


def test_last_page_disappears_before_next_is_pressed(server_factory, browser):
    # This server belongs to this test alone. The reader still sees a Next link
    # when the last release moves out of the music catalogue in another tab.
    server = server_factory()
    _run_setup_wizard(browser, server["url"])
    address = f"{server['url']}/music"
    context = browser.new_context(locale="en-US")
    try:
        with closing(sqlite3.connect(server["data_dir"] / "shelf.db")) as db:
            db.executemany("INSERT INTO items(title, media_type) VALUES (?, 'cd')",
                           [(f"Album {n:03d}",) for n in range(1, 252)])
            db.commit()
            page = _login(context, server)
            context.add_init_script(_WATCH_HISTORY)
            page.goto(address)
            expect(page.locator("#music-count")).to_have_text("1–250 of 251")
            changed = db.execute("UPDATE items SET media_type='book' WHERE title='Album 251' AND media_type='cd'")
            assert changed.rowcount == 1
            db.commit()
        _turn(page, address)
        expect(page.locator("#music-count")).to_have_text("250 shown")
        expect(page.locator("#music-catalogue-title")).to_be_focused()
        expect(page).to_have_url(f"{address}?page=1")
        assert page.evaluate("window.musicChanges") == [["replaceState", f"{address}?page=1"]]
        _no_htmx_history(page)
        assert_page_clean(page)
        assert_page_quiet(page)
    finally:
        context.close()
