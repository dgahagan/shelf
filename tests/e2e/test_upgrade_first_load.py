"""The first page after an upgrade, with the old release's worker in control.

Opening Store installs a service worker for the whole app. After an upgrade the
previous release's worker stays in control until the new one has installed, and
it answers the addresses in its list from its own cache. The main pages load
the files they share with Store from /static/live/, which no worker lists.

The server runs as `tests.e2e.upgrade_app:app`, which plays the old release
while a flag file exists.
"""
import time
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _boot_server, _run_setup_wizard, assert_page_clean, insert_item, wait_for_video_ready,
)
from tests.e2e.test_base_path import _login
from tests.e2e.test_sign_out import _cuttable
from tests.e2e.test_store_pwa import _wait_for_sw_control
from tests.e2e.upgrade_app import FLAG_ENV, MANIFEST, OLD_CACHE_PREFIX, OLD_MARK, STATIC

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def upgradable(upc_stub, browser, tmp_path_factory):
    flag = tmp_path_factory.mktemp("upgrade") / "old-release"
    with _boot_server(
        {FLAG_ENV: str(flag)},
        clear_env=("SHELF_I18N",),
        upc_stub_url=upc_stub["url"],
        target="tests.e2e.upgrade_app:app",
    ) as server:
        _run_setup_wizard(browser, server["url"])
        # Store says "1 title cached" only with a row to cache, and it caches
        # only rows that have an ISBN.
        insert_item(server["data_dir"], title="Upgrade Book", isbn="9780306406157")
        yield {**server, "flag": flag}


def _store_caches(pg):
    return pg.evaluate(
        "() => caches.keys().then(ks => ks.filter(k => k.startsWith('shelf-store-')))"
    )


def _fetch_stylesheet(pg):
    """What the worker in control answers for the address it caches."""
    return pg.evaluate("() => fetch('/static/css/app.css').then(r => r.text())")


def _cached_manifest_identity(pg, cache):
    """`start_url` and `id` of the manifest held in the named cache."""
    manifest = pg.evaluate(
        "([name, url]) => caches.open(name).then(c => c.match(url)).then(r => r.json())",
        [cache, MANIFEST],
    )
    return manifest["start_url"], manifest.get("id")


def _upgraded_under_the_old_worker(ctx, server):
    """Open Store on the old release, then upgrade the server under the page."""
    server["flag"].touch()
    pg = _login(ctx, server)
    pg.goto(f"{server['url']}/store")
    expect(pg.get_by_test_id("status-line")).to_contain_text("1 title cached", timeout=10_000)
    _wait_for_sw_control(pg)
    server["flag"].unlink()

    # The premise. A worker that never took control, or was already replaced,
    # would let every test below pass without testing anything.
    names = _store_caches(pg)
    assert len(names) == 1 and names[0].startswith(OLD_CACHE_PREFIX), names
    assert OLD_MARK in _fetch_stylesheet(pg)
    assert _cached_manifest_identity(pg, names[0]) == ("../store", None)
    return pg


@pytest.mark.parametrize("path, files", [
    ("/browse", ("css/app.css", "js/shelf-url.js")),
    ("/scan", ("css/app.css", "js/shelf-url.js", "js/scanner-engine.js")),
])
def test_first_page_after_an_upgrade_gets_the_new_files(upgradable, browser, path, files):
    """One page per browser: the first navigation also starts the worker's
    update, so a second page would no longer meet the old worker."""
    ctx = browser.new_context(locale="en-US")
    try:
        pg = _upgraded_under_the_old_worker(ctx, upgradable)
        responses = []
        pg.on("response", lambda r: responses.append(r))
        pg.goto(f"{upgradable['url']}{path}")

        # The guard may have loaded the page twice, and the collector keeps
        # every response, so count only from the last document onward.
        documents = [
            i for i, r in enumerate(responses)
            if r.request.is_navigation_request() and urlsplit(r.url).path == path
        ]
        assert documents, f"{path} was never loaded as a document"
        final = responses[documents[-1]:]

        for name in files:
            # By suffix, so the test does not depend on the address under test.
            # Exactly one: a file requested twice from one page is a fault.
            hits = [r for r in final if urlsplit(r.url).path.endswith("/" + name)]
            assert len(hits) == 1, f"{path} loaded {name} {len(hits)} times: {[r.url for r in hits]}"
            hit = hits[0]
            body = hit.body()
            got = {"from the worker": hit.from_service_worker,
                   "old release": OLD_MARK.encode() in body}
            assert got == {"from the worker": False, "old release": False}, hit.url
            assert body == (STATIC / name).read_bytes(), hit.url
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.parametrize("kwargs, video, container, other", [
    pytest.param({}, "#store-zxing-video", "#store-zxing-container", "#reader", id="desktop"),
    pytest.param({"has_touch": True}, "#reader video", "#reader", "#store-zxing-container", id="touch"),
])
def test_store_works_offline_after_an_upgrade(upgradable, browser, kwargs, video, container, other):
    """Store keeps the addresses the worker holds, so its page, its files and
    its camera are still there with no connection."""
    with _cuttable(upgradable) as (server, cut):
        ctx = browser.new_context(locale="en-US", **kwargs)
        try:
            pg = _upgraded_under_the_old_worker(ctx, server)
            pg.goto(f"{server['url']}/browse")
            pg.goto(f"{server['url']}/store")

            # The new worker has taken over once it has deleted the old cache.
            deadline = time.monotonic() + 10
            while True:
                names = _store_caches(pg)
                if len(names) == 1 and not names[0].startswith(OLD_CACHE_PREFIX):
                    break
                assert time.monotonic() < deadline, f"the new worker never took over: {names}"
                pg.wait_for_timeout(100)
            assert _cached_manifest_identity(pg, names[0]) == ("../start", "/store")

            # set_offline does not stop the worker's own requests (G243), so
            # close the hop: a file missing from the cache now fails.
            cut()
            ctx.set_offline(True)
            pg.reload()
            status = pg.get_by_test_id("status-line")
            expect(status).to_contain_text("offline", timeout=10_000)
            expect(status).to_contain_text("1 title cached")
            assert pg.evaluate("() => typeof window.createBarcodeScanner") == "function"
            # Both vendored libraries must have loaded from the cache; the
            # camera check below proves the one this device uses starts.
            assert pg.evaluate(
                "() => [typeof window.ZXingBrowser, typeof window.Html5Qrcode]"
            ) == ["object", "function"]
            # A stylesheet that failed to load stays in the list, and reading its
            # rules throws.
            rules = pg.evaluate(
                "() => [...document.styleSheets]"
                ".filter(s => s.href && s.href.endsWith('/css/app.css'))"
                ".map(s => { try { return s.cssRules.length; } catch (e) { return 0; } })"
            )
            assert len(rules) == 1 and rules[0] > 0, f"the stylesheet did not load offline: {rules}"
            assert _fetch_stylesheet(pg) == (STATIC / "css/app.css").read_text()

            # The camera starts from the cached files alone: live video, then
            # the failure text (visibility alone would pass if the decoder threw).
            pg.get_by_test_id("camera-toggle").click()
            expect(pg.locator(container)).to_be_visible()
            expect(pg.locator(other)).to_be_hidden()
            wait_for_video_ready(pg, video)
            expect(pg.locator("body")).not_to_contain_text("Camera unavailable")
            assert_page_clean(pg)
        finally:
            ctx.close()
