"""E2E: what the browser still holds after sign-out, and what Back still restores.

A signed-in page is sent with `Cache-Control: no-store`. Back after sign-out
must then reach the login page, and Back from an item must still return to the
same place on Browse. Each test searches for its own title prefix, so rows from
other files are never on the page (G34).

Store Mode keeps its own copy of the library in `localStorage` and in the
worker's cache. The page after a sign-out removes both and nothing else.
"""
import contextlib
import json
import time
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, assert_page_quiet, attach_page_guard, insert_item
from tests.e2e.header_proxy import header_proxy
from tests.e2e.test_store_pwa import _queue_post, _wait_for_sw_control

pytestmark = pytest.mark.e2e

_SIZES = {
    "desktop": {"viewport": {"width": 1280, "height": 800}},
    "mobile": {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True},
}

# Three batches of Browse's 60.
_SEEDED = 150


def _is_login(url):
    """The login page, with or without a query string (G84)."""
    return urlsplit(url).path == "/login"


def _sign_in(page, server, credentials):
    page.goto(f"{server['url']}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(lambda url: not _is_login(url), timeout=10_000)


@contextlib.contextmanager
def _signed_in(browser, server, credentials, size):
    ctx = browser.new_context(**_SIZES[size])
    page = attach_page_guard(ctx.new_page())
    try:
        _sign_in(page, server, credentials)
        yield page
        assert_page_clean(page)
    finally:
        ctx.close()


def _press(page, locator, size):
    locator.tap() if size == "mobile" else locator.click()


def _poll(page, read, want, seconds=15):
    """Read page state from Python until `want` accepts it (G21); return the last read."""
    deadline = time.monotonic() + seconds
    value = read()
    while not want(value) and time.monotonic() < deadline:
        page.wait_for_timeout(100)
        value = read()
    return value


@pytest.mark.parametrize("size", _SIZES)
def test_back_after_sign_out_shows_the_login_page(live_server, setup_admin, browser, size):
    prefix = f"SignedOutBack{size}"
    title = f"{prefix} Private Title"
    insert_item(live_server["data_dir"], title=title, media_type="book")
    with _signed_in(browser, live_server, setup_admin, size) as page:
        page.goto(f"{live_server['url']}/browse?q={prefix}")
        expect(page.locator("a[data-item-id]")).to_have_count(1)
        assert title in page.content()

        _press(page, page.get_by_test_id("account-menu-button"), size)
        _press(page, page.get_by_test_id("account-menu-logout"), size)
        # The plain address: signed-out.js has then finished with the history.
        page.wait_for_url(f"{live_server['url']}/login", timeout=10_000)

        page.go_back()
        # Read the page Back landed on, before anything can move it on.
        shown = title in page.content()
        assert not shown, f"Back showed the library at {page.url}"
        assert _is_login(page.url)
        expect(page.locator("input[name=password]")).to_be_visible()


@pytest.mark.parametrize("size", _SIZES)
def test_back_from_an_item_keeps_the_place_on_browse(live_server, setup_admin, browser, size):
    """Regression: `no-store` must not cost the scroll position or the loaded cards.

    The place is the end of the list. Browse restores that one exactly; a place
    above it, past the first batch, moves to the end with or without the header.
    """
    prefix = f"BackKeepsPlace{size}"
    for n in range(_SEEDED):
        insert_item(live_server["data_dir"], title=f"{prefix} {n:03d}", media_type="book")
    with _signed_in(browser, live_server, setup_admin, size) as page:
        page.goto(f"{live_server['url']}/browse?q={prefix}")
        cards = page.locator("a[data-item-id]")
        expect(cards.first).to_be_visible()
        assert cards.count() < _SEEDED, "the first batch already holds every match"

        def _scroll_down():
            page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
            return cards.count()

        assert _poll(page, _scroll_down, lambda n: n == _SEEDED) == _SEEDED
        _scroll_down()
        page.wait_for_timeout(300)
        before = page.evaluate("() => window.scrollY")
        assert before > 0

        # The last card, pressed where it is: a scroll here would move the place.
        card = cards.last
        expect(card).to_be_in_viewport()
        _press(page, card, size)
        page.wait_for_url("**/item/*")
        page.wait_for_load_state("load")
        page.go_back()
        page.wait_for_url(lambda url: urlsplit(url).path == "/browse")

        def _place():
            return page.evaluate("() => window.scrollY"), cards.count()

        after = _poll(page, _place, lambda p: abs(p[0] - before) <= 2 and p[1] == _SEEDED)
        assert after[1] == _SEEDED, f"cards: {_SEEDED} before, {after[1]} after Back"
        assert abs(after[0] - before) <= 2, f"scroll: {before} before, {after[0]} after Back"


# --- Store Mode's copy of the library -----------------------------------------------

# One owned book for each test that opens Store: "titles cached" needs a row with
# an ISBN (G156). None of these is in another file.
_OWNED = {"desktop": "9789070000011", "mobile": "9789070000028", "expired": "9789070000035",
          "worked": "9789070000073", "absent": "9789070000080", "failed": "9789070000097"}
_QUEUED = "9789070000042"


def storage(page):
    """Every localStorage entry of the page's origin."""
    return page.evaluate("() => ({...localStorage})")


def cached(page):
    """Every address in the worker's caches, as {cache name: [url, ...]}."""
    return page.evaluate("""async () => {
        const out = {};
        for (const name of (await caches.keys()).filter(n => n.startsWith('shelf-store-'))) {
            out[name] = (await (await caches.open(name)).keys()).map(r => r.url).sort();
        }
        return out;
    }""")


def _addresses(caches_by_name):
    return [url for urls in caches_by_name.values() for url in urls]


def open_store(page, base):
    """Open Store and wait until this device holds the list, the page and its files."""
    page.goto(f"{base}/store")
    expect(page.get_by_test_id("status-line")).to_contain_text("titles cached", timeout=10_000)
    _wait_for_sw_control(page)
    held = _poll(page, lambda: cached(page), lambda c: f"{base}/store" in _addresses(c))
    assert f"{base}/store" in _addresses(held), held
    assert f"{base}/static/js/store.js" in _addresses(held), held
    assert _data_keys(page), "Store kept no list on this device"


def _data_keys(page):
    return [k for k in storage(page) if k.startswith(("shelf-store-data", "shelf-store-elsewhere"))]


def leave_more_on_the_device(page):
    """Add another user's list, a scan that was not sent, and a display preference.

    Called with Store already open: its own load drops other users' lists.
    Returns the entries a sign-out must keep.
    """
    household = int(page.locator("body").get_attribute("data-household-id"))
    kept = {
        "shelf-store-queue": json.dumps(
            [{"isbn": _QUEUED, "at": "2026-01-01T00:00:00Z", "household_id": household}]),
        "shelf-view": "list",
    }
    page.evaluate(
        "entries => Object.entries(entries).forEach(([k, v]) => localStorage.setItem(k, v))",
        {**kept, "shelf-store-data:9:9": "{}", "shelf-store-elsewhere:1:1": "[]"})
    return kept


def assert_device_cleared(page, base, before, kept):
    """The list and the Store page are gone; `kept` and the worker's files are not."""
    after = _poll(page, lambda: cached(page), lambda c: f"{base}/store" not in _addresses(c))
    assert after == {name: [u for u in urls if u != f"{base}/store"] for name, urls in before.items()}
    assert _data_keys(page) == []
    held = storage(page)
    assert {k: held.get(k) for k in kept} == kept


@contextlib.contextmanager
def _cuttable(server):
    """`server` behind a hop, as (server at the hop's address, cut()).

    `set_offline` does not stop the service worker's own requests, so a Store
    page missing from the cache would still load from the server. Closing the
    hop does stop them.
    """
    with contextlib.ExitStack() as wire:
        hop = wire.enter_context(header_proxy(server["port"], source="127.0.0.1"))
        yield {**server, "url": hop["url"]}, wire.close


@pytest.mark.parametrize("size", _SIZES)
def test_sign_out_clears_the_store_list_and_store_works_again(live_server, setup_admin, browser, size):
    isbn = _OWNED[size]
    title = f"Signed Out Store {size}"
    insert_item(live_server["data_dir"], title=title, isbn=isbn)
    sent = []

    def _queue(route):
        """Answer the sync here, so no live lookup is made."""
        codes = route.request.post_data_json["isbns"]
        sent.extend(codes)
        route.fulfill(json={"results": [
            {"code": c, "isbn": c, "status": "wishlisted", "title": "Queued Book", "owned": False}
            for c in codes]})

    with _cuttable(live_server) as (server, cut), _signed_in(browser, server, setup_admin, size) as page:
        base = server["url"]
        page.route("**/api/store/queue", _queue)
        open_store(page, base)
        kept = leave_more_on_the_device(page)
        before = cached(page)

        page.goto(f"{base}/")
        _press(page, page.get_by_test_id("account-menu-button"), size)
        _press(page, page.get_by_test_id("account-menu-logout"), size)
        page.wait_for_url(f"{base}/login", timeout=10_000)
        assert_device_cleared(page, base, before, kept)
        assert sent == []

        # The next sign-in fills the device again, and the kept scan is sent.
        _sign_in(page, server, setup_admin)
        with page.expect_response(_queue_post):
            page.goto(f"{base}/store")
        expect(page.get_by_test_id("queue-count")).to_have_text("0")
        assert sent == [_QUEUED]
        open_store(page, base)
        assert_page_clean(page)
        assert_page_quiet(page)  # before the offline reload, which logs an expected error

        cut()
        page.context.set_offline(True)
        page.reload()
        expect(page.get_by_test_id("status-line")).to_contain_text("offline", timeout=10_000)
        expect(page.get_by_test_id("status-line")).to_contain_text("titles cached")
        page.get_by_test_id("isbn-input").fill(isbn)
        _press(page, page.get_by_test_id("check-button"), size)
        expect(page.get_by_test_id("verdict")).to_contain_text("OWNED")
        expect(page.get_by_test_id("verdict")).to_contain_text(title)


def test_an_expired_session_keeps_the_offline_store(live_server, setup_admin, browser):
    """A phone in a shop: the login page it lands on must not wipe the list."""
    insert_item(live_server["data_dir"], title="Expired Session Store", isbn=_OWNED["expired"])
    with _cuttable(live_server) as (server, cut), _signed_in(browser, server, setup_admin, "mobile") as page:
        base = server["url"]
        open_store(page, base)
        leave_more_on_the_device(page)
        before = storage(page), cached(page)

        page.context.clear_cookies()
        page.goto(f"{base}/login")
        expect(page.locator("input[name=password]")).to_be_visible()
        # A removal from the cache would be asynchronous: give it time to happen.
        page.wait_for_timeout(500)
        assert (storage(page), cached(page)) == before
        assert_page_clean(page)
        assert_page_quiet(page)

        cut()
        page.context.set_offline(True)
        page.goto(f"{base}/store")
        expect(page.get_by_test_id("status-line")).to_contain_text("titles cached", timeout=10_000)
        page.get_by_test_id("isbn-input").fill(_OWNED["expired"])
        page.get_by_test_id("check-button").tap()
        expect(page.get_by_test_id("verdict")).to_contain_text("Expired Session Store")


# What the device's cache storage does during the sign-out.
_CLEANUPS = {
    "worked": None,
    "absent": "Object.defineProperty(window, 'caches', {value: undefined})",
    "failed": "caches.keys = () => Promise.reject(new Error('no storage'))",
}


@pytest.mark.parametrize("cleanup", _CLEANUPS)
def test_back_to_the_sign_out_page_keeps_the_next_sessions_list(
    live_server, setup_admin, browser, cleanup
):
    """The page after a sign-out clears the device once, not again on Back."""
    insert_item(live_server["data_dir"], title=f"Back Keeps Store {cleanup}", isbn=_OWNED[cleanup])
    with _signed_in(browser, live_server, setup_admin, "desktop") as page:
        base = live_server["url"]
        if _CLEANUPS[cleanup]:
            page.add_init_script(
                f"if (location.search === '?signed_out=1') {{ {_CLEANUPS[cleanup]}; }}")
        with page.expect_navigation(url="**/login?signed_out=1"):
            page.get_by_test_id("account-menu-button").click()
            page.get_by_test_id("account-menu-logout").click()
        page.wait_for_url(f"{base}/login", timeout=10_000)

        # Sign in on this page itself, so it stays in the history.
        page.fill("input[name=username]", setup_admin["username"])
        page.fill("input[name=password]", setup_admin["password"])
        page.click("button[type=submit]")
        page.wait_for_url(lambda url: not _is_login(url), timeout=10_000)
        open_store(page, base)
        before = storage(page), cached(page)

        page.context.clear_cookies()
        page.evaluate("() => history.go(-2)")
        page.wait_for_url(_is_login, timeout=10_000)
        expect(page.locator("input[name=password]")).to_be_visible()
        # A removal from the cache would be asynchronous: give it time to happen.
        page.wait_for_timeout(500)
        assert (storage(page), cached(page)) == before
        page.reload()
        page.wait_for_timeout(500)
        assert (storage(page), cached(page)) == before
