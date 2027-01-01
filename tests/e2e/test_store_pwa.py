"""E2E: PWA store mode — offline verdicts from cached data and queue flush.

Runs against http://127.0.0.1 which is a secure context, so the service
worker registers in headless Chromium exactly as it would on a trusted
HTTPS origin.
"""
import re
import sqlite3
import time

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    assert_page_clean,
    attach_page_guard,
    insert_item,
    wait_for_video_ready,
)

pytestmark = pytest.mark.e2e


def _wait_for_sw_control(pg, timeout_ms: int = 10_000) -> None:
    """Poll for `navigator.serviceWorker.controller` from Python.

    G21: `page.wait_for_function` needs eval(), which this app's CSP
    refuses — and the suite already spends its one allowed call site
    (`test_offline_verdicts_and_queue_flush`, above) on this same wait. A
    bare `page.evaluate` expression goes through Runtime.evaluate instead
    and is unaffected, so poll with that."""
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if pg.evaluate("() => !!navigator.serviceWorker.controller"):
            return
        pg.wait_for_timeout(100)
    raise AssertionError("service worker never took control within the timeout")

OWNED_ISBN = "9789010000187"
WISHLIST_ISBN = "9789010000255"
UNKNOWN_ISBN = "9789010000323"
SYNC_NOW_ISBN = "9789010000460"


def _login(live_server, ctx, setup_admin):
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{live_server['url']}/login")
    pg.fill("input[name=username]", setup_admin["username"])
    pg.fill("input[name=password]", setup_admin["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    return pg


@pytest.mark.refuses("data.bibliotheken.nl", "openlibrary.org", "www.googleapis.com")
def test_offline_verdicts_and_queue_flush(live_server, browser, setup_admin):
    insert_item(live_server["data_dir"], title="Store Owned Book", isbn=OWNED_ISBN)
    insert_item(live_server["data_dir"], title="Store Wishlist Book", isbn=WISHLIST_ISBN, owned=0,
                wishlisted=True)

    ctx = browser.new_context()
    try:
        pg = _login(live_server, ctx, setup_admin)

        # Load store mode online: SW installs, library data lands in localStorage
        pg.goto(f"{live_server['url']}/store")
        expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)
        pg.wait_for_function(
            "navigator.serviceWorker.ready.then(r => !!navigator.serviceWorker.controller)"
        )

        # Go offline; the page must reload from the service worker cache
        ctx.set_offline(True)
        pg.reload()
        expect(pg.get_by_test_id("status-line")).to_contain_text("offline", timeout=10_000)
        expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"))

        def check(isbn):
            pg.get_by_test_id("isbn-input").fill(isbn)
            pg.get_by_test_id("check-button").click()

        check(OWNED_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("OWNED")
        expect(pg.get_by_test_id("verdict")).to_contain_text("Store Owned Book")

        check(WISHLIST_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("ON WISHLIST")
        expect(pg.get_by_test_id("verdict")).to_contain_text("Store Wishlist Book")

        check(UNKNOWN_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("NOT IN LIBRARY")
        expect(pg.get_by_test_id("queue-count")).to_have_text("1")

        # Back online, the page flushes the queue by itself, so a click on Sync
        # now would race it (every provider refused -> lookup fails -> bare
        # wishlist add; the scan must never be lost)
        with pg.expect_response("**/api/store/queue") as resp_info:
            ctx.set_offline(False)
        result = resp_info.value.json()["results"][0]
        assert result["status"] == "added_bare", result

        conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
        try:
            row = conn.execute(
                "SELECT owned, source FROM items WHERE isbn = ?", (UNKNOWN_ISBN,)
            ).fetchone()
        finally:
            conn.close()
        assert row is not None, "queued scan was not created"
        assert row[0] == 0  # wishlist

        # Queue drained in the UI
        expect(pg.get_by_test_id("queue-count")).to_have_text("0", timeout=10_000)
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.firefox
def test_sync_now_sends_a_scan_whose_own_sync_failed(live_server, browser, setup_admin):
    """The button is for this case: online, but the automatic sync did not work."""
    insert_item(live_server["data_dir"], title="Store Sync Now Shelf Mate")  # the list is not empty
    ctx = browser.new_context()
    try:
        pg = _login(live_server, ctx, setup_admin)
        pg.goto(f"{live_server['url']}/store")
        expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)

        answers = [
            {"status": 500, "body": ""},
            {"json": {"results": [{"code": SYNC_NOW_ISBN, "isbn": SYNC_NOW_ISBN, "owned": False,
                                   "status": "added_bare", "title": "Sync Now Book"}]}},
        ]
        pg.route("**/api/store/queue", lambda route: route.fulfill(**answers.pop(0)))
        with pg.expect_response("**/api/store/queue"):
            pg.get_by_test_id("isbn-input").fill(SYNC_NOW_ISBN)
            pg.get_by_test_id("check-button").click()
        expect(pg.get_by_test_id("queue-count")).to_have_text("1")

        pg.get_by_test_id("sync-now").click()
        expect(pg.get_by_test_id("queue-count")).to_have_text("0")
        assert answers == []
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_sync_now_without_a_session_says_to_sign_in(live_server, browser, setup_admin):
    """Shelf answers a signed-out request with a redirect to the sign-in page, so the
    page reads a 200 and no 401. The scan stays."""
    ctx = browser.new_context()
    try:
        pg = _login(live_server, ctx, setup_admin)
        pg.goto(f"{live_server['url']}/store")
        expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)
        ctx.clear_cookies()
        hint = pg.locator("#sync-hint")
        pg.get_by_test_id("isbn-input").fill(SYNC_NOW_ISBN)
        pg.get_by_test_id("check-button").click()
        expect(hint).to_have_text("Sign in to Shelf to sync your queued scans.")
        pg.get_by_test_id("sync-now").click()
        expect(hint).to_be_visible()
        expect(pg.get_by_test_id("queue-count")).to_have_text("1")
        assert_page_clean(pg)
    finally:
        ctx.close()


NEITHER_ISBN = "9789010000392"


def test_a_neither_item_reads_not_in_library_offline(live_server, browser, setup_admin):
    """Issue #125 T11: a row that is neither owned nor wishlisted is left out
    of the store manifest (`store.py::store_data`) exactly like an ISBN with
    no row at all, so it reads NOT IN LIBRARY offline even though the title
    is already tracked on the server. Unique ISBN — never matches any other
    seeded row, so the verdict holds no matter what else the session-scoped
    server has accumulated (G34)."""
    insert_item(
        live_server["data_dir"], title="Store Neither Book", isbn=NEITHER_ISBN, owned=0,
    )
    # The line says "titles cached" only for a list that is not empty, and this
    # test may be the first on its server.
    insert_item(live_server["data_dir"], title="Store Neither Companion")

    ctx = browser.new_context()
    try:
        pg = _login(live_server, ctx, setup_admin)

        pg.goto(f"{live_server['url']}/store")
        expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)
        _wait_for_sw_control(pg)

        ctx.set_offline(True)
        pg.reload()
        expect(pg.get_by_test_id("status-line")).to_contain_text("offline", timeout=10_000)

        pg.get_by_test_id("isbn-input").fill(NEITHER_ISBN)
        pg.get_by_test_id("check-button").click()
        expect(pg.get_by_test_id("verdict")).to_contain_text("NOT IN LIBRARY")

        assert_page_clean(pg)
    finally:
        ctx.close()


def test_install_button_appears_on_beforeinstallprompt(live_server, browser, setup_admin):
    """The install button stays hidden until the browser offers installability,
    then triggers the deferred prompt when clicked."""
    ctx = browser.new_context()
    try:
        pg = _login(live_server, ctx, setup_admin)
        pg.goto(f"{live_server['url']}/store")
        expect(pg.get_by_test_id("install-app")).to_be_hidden()

        # Playwright can't make Chromium fire the real event; dispatch a
        # synthetic one with the same shape (preventDefault + prompt()).
        pg.evaluate(
            "() => {"
            "  const e = new Event('beforeinstallprompt', { cancelable: true });"
            "  e.prompt = () => { window.__installPrompted = true; };"
            "  window.dispatchEvent(e);"
            "}"
        )
        expect(pg.get_by_test_id("install-app")).to_be_visible()

        pg.get_by_test_id("install-app").click()
        assert pg.evaluate("window.__installPrompted") is True
        expect(pg.get_by_test_id("install-app")).to_be_hidden()
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_store_page_no_csp_violations(live_server, browser, setup_admin):
    ctx = browser.new_context()
    try:
        pg = _login(live_server, ctx, setup_admin)
        pg.add_init_script(
            "window.__cspViolations = [];"
            "document.addEventListener('securitypolicyviolation', function(e) {"
            "  window.__cspViolations.push(e.violatedDirective + ' <- ' + (e.blockedURI || 'inline'));"
            "});"
        )
        pg.goto(f"{live_server['url']}/store")
        pg.wait_for_load_state("networkidle")
        violations = pg.evaluate("window.__cspViolations")
        assert violations == [], violations
        assert_page_clean(pg)
    finally:
        ctx.close()


# --- Camera engine selection -------------------------------------------------
#
# The store is the surface issue #12 exists for — a phone in a bookshop — so
# both engines are pinned here, not just the iOS one. The default path is the
# majority path and is the one toggleCamera() was rewritten around.

IOS_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
    "Mobile/15E148 Safari/604.1"
)


def _start_store_camera(live_server, ctx, setup_admin):
    pg = _login(live_server, ctx, setup_admin)
    pg.goto(f"{live_server['url']}/store")
    expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)
    pg.get_by_test_id("camera-toggle").click()
    return pg


def test_store_camera_uses_zxing_on_ios(live_server, browser, setup_admin):
    """iOS UA -> the ZXing container is the live one, and its stream starts."""
    ctx = browser.new_context(user_agent=IOS_UA)
    try:
        pg = _start_store_camera(live_server, ctx, setup_admin)

        expect(pg.locator("#store-zxing-container")).to_be_visible()
        expect(pg.locator("#reader")).to_be_hidden()

        # Liveness before the failure assertion: container visibility alone
        # would pass even if ZXing threw on its first line.
        wait_for_video_ready(pg, "#store-zxing-video")
        expect(pg.locator("body")).not_to_contain_text("Camera unavailable")
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_store_camera_uses_html5_qrcode_on_touch_devices(live_server, browser, setup_admin):
    """A non-iOS touch device -> html5-qrcode renders into #reader; ZXing stays
    hidden. (A desktop without touch gets ZXing, as iOS does.)"""
    ctx = browser.new_context(has_touch=True)
    try:
        pg = _start_store_camera(live_server, ctx, setup_admin)

        expect(pg.locator("#reader")).to_be_visible()
        expect(pg.locator("#store-zxing-container")).to_be_hidden()

        # html5-qrcode injects its own <video> into #reader once live.
        wait_for_video_ready(pg, "#reader video")
        expect(pg.locator("body")).not_to_contain_text("Camera unavailable")
        assert_page_clean(pg)
    finally:
        ctx.close()


# --- Queue flush: verdict, ISBN-10, single flight, drain ---------------------
#
# Server-side rows are seeded AFTER the manifest loads, so the device's index
# does not have them and the check goes through the queue (G83: wait on the
# response, not on a sleep). Every ISBN below is unique to this block (G34).

C1_WISHLIST_ISBN = "9789010000606"
C1_OWNED_ISBN = "9789010000705"
ISBN10_BASE = "9789010000507"
SINGLE_FLIGHT_CODES = ("9789030001003", "9789030002000", "9789030003007")


BASELINE_ISBN = "9789010000804"


def _store_loaded(live_server, ctx, setup_admin):
    # The status line reads "titles cached" only for a non-empty library, so
    # seed one row up front; the test's own row lands after the load.
    if not _baseline_seeded(live_server):
        insert_item(live_server["data_dir"], title="Flush Baseline Book", isbn=BASELINE_ISBN)
    pg = _login(live_server, ctx, setup_admin)
    pg.goto(f"{live_server['url']}/store")
    expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)
    return pg


def _baseline_seeded(live_server):
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        return conn.execute("SELECT 1 FROM items WHERE isbn = ?", (BASELINE_ISBN,)).fetchone() is not None
    finally:
        conn.close()


def _check_via_queue(pg, code):
    pg.get_by_test_id("isbn-input").fill(code)
    with pg.expect_response("**/api/store/queue"):
        pg.get_by_test_id("check-button").click()


def test_flush_reads_wishlisted_row_as_on_wishlist(live_server, browser, setup_admin):
    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)
        insert_item(live_server["data_dir"], title="Flush Wishlist Book", isbn=C1_WISHLIST_ISBN,
                    owned=0, wishlisted=True)

        _check_via_queue(pg, C1_WISHLIST_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("ON WISHLIST")
        expect(pg.get_by_test_id("verdict")).not_to_contain_text("OWNED")
        expect(pg.get_by_test_id("queue-count")).to_have_text("0")

        # Scan again: the index now answers it, still not OWNED.
        pg.get_by_test_id("isbn-input").fill(C1_WISHLIST_ISBN)
        pg.get_by_test_id("check-button").click()
        expect(pg.get_by_test_id("verdict")).to_contain_text("ON WISHLIST")
        expect(pg.get_by_test_id("verdict")).not_to_contain_text("OWNED")
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_flush_reads_owned_row_as_owned(live_server, browser, setup_admin):
    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)
        insert_item(live_server["data_dir"], title="Flush Owned Book", isbn=C1_OWNED_ISBN)

        _check_via_queue(pg, C1_OWNED_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("OWNED")
        expect(pg.get_by_test_id("verdict")).not_to_contain_text("ON WISHLIST")
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_flush_matches_an_isbn10_scan_to_its_isbn13_row(live_server, browser, setup_admin):
    from app.services.isbn import isbn13_to_isbn10

    isbn10 = isbn13_to_isbn10(ISBN10_BASE)
    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)
        insert_item(live_server["data_dir"], title="Flush Ten Book", isbn=ISBN10_BASE)

        _check_via_queue(pg, isbn10)
        expect(pg.get_by_test_id("queue-count")).to_have_text("0")
        expect(pg.get_by_test_id("verdict")).not_to_contain_text("NOT IN LIBRARY")
        expect(pg.get_by_test_id("verdict")).to_contain_text("OWNED")
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_flush_is_single_flight_and_picks_up_mid_flight_scans(live_server, browser, setup_admin):
    a, b, c = SINGLE_FLIGHT_CODES
    bodies = []
    held = []

    def handler(route):
        body = route.request.post_data_json
        bodies.append(body)
        if len(bodies) == 1:
            held.append(route)  # unanswered until the test says so
            return
        route.fulfill(json={"results": [
            {"code": x, "isbn": x, "status": "added_bare", "title": None, "owned": False}
            for x in body["isbns"]
        ]})

    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)
        pg.route("**/api/store/queue", handler)

        def scan(code):
            pg.get_by_test_id("isbn-input").fill(code)
            pg.get_by_test_id("check-button").click()

        scan(a)
        expect(pg.get_by_test_id("queue-count")).to_have_text("1")
        scan(b)
        scan(c)
        expect(pg.get_by_test_id("queue-count")).to_have_text("3")
        assert len(bodies) == 1 and bodies[0]["isbns"] == [a], bodies
        assert len(held) == 1

        held[0].fulfill(json={"results": [
            {"code": a, "isbn": a, "status": "added_bare", "title": None, "owned": False}
        ]})
        expect(pg.get_by_test_id("queue-count")).to_have_text("0")
        assert len(bodies) == 2, bodies
        assert bodies[1]["isbns"] == [b, c], bodies
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_flush_drains_a_51_code_queue_in_two_rounds(live_server, browser, setup_admin):
    def check_digit(base):
        s = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(base))
        return base + str((10 - s % 10) % 10)

    codes = [check_digit("97890200%04d" % i) for i in range(51)]
    bodies = []

    def handler(route):
        body = route.request.post_data_json
        bodies.append(body)
        route.fulfill(json={"results": [
            {"code": x, "isbn": x, "status": "added_bare", "title": None, "owned": False}
            for x in body["isbns"]
        ]})

    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)
        pg.route("**/api/store/queue", handler)
        # G52: seed after load and reload; no add_init_script.
        pg.evaluate(
            "(codes) => localStorage.setItem('shelf-store-queue',"
            " JSON.stringify(codes.map(c => ({isbn: c, at: new Date().toISOString()}))))",
            codes,
        )
        with pg.expect_response(lambda r: _queue_post(r) and len(bodies) == 2) as info:
            pg.reload()
        assert info.value.status == 200, info.value.status
        expect(pg.get_by_test_id("queue-count")).to_have_text("0")
        assert [len(x["isbns"]) for x in bodies] == [50, 1], [len(x["isbns"]) for x in bodies]
        assert_page_clean(pg)
    finally:
        ctx.close()


# --- Per-library offline data and queue (Households 2a, T14) -----------------

MIXED_A = "9789050000002"
MIXED_B = "9789050000019"
MIXED_LEGACY = "9789050000026"
SWITCH_ISBN = "9789050000031"
OTHER_LIBRARY_BOOK = "9789050000040"
HINT = "These scans were made in another library. Switch to it to sync them."


def _queue_post(r):
    return r.url.endswith("/api/store/queue") and r.request.method == "POST"


def _seed_queue(pg, entries, posts=None):
    """Seed the queue and reload. With `posts` (the stub's bodies list and the
    number of POSTs the flush makes), wait on the last one rather than a clock."""
    # G52: seed after load and reload; no add_init_script.
    pg.evaluate("(q) => localStorage.setItem('shelf-store-queue', JSON.stringify(q))", entries)
    if posts is None:
        pg.reload()
        return
    bodies, n = posts
    # The stub picks each answer (200 or 409), so the wait is on arrival only.
    with pg.expect_response(lambda r: _queue_post(r) and len(bodies) == n):
        pg.reload()


def test_mixed_queue_files_each_library_under_its_own_id(live_server, browser, setup_admin):
    """gemini-R12: batches group by household_id, a 409 for one library's batch
    leaves the other library's entries syncing, the refused ones stay queued,
    and the same ISBN queued in two libraries is two entries. An entry with no
    household_id (queued before libraries) is adopted by the current library."""
    bodies = []

    def handler(route):
        body = route.request.post_data_json
        bodies.append(body)
        if body.get("household_id") != 1:
            route.fulfill(status=409, json={"error": "library_mismatch"})
            return
        route.fulfill(json={"results": [
            {"code": x, "isbn": x, "status": "added_bare", "title": None, "owned": False}
            for x in body["isbns"]
        ]})

    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)
        household = int(pg.evaluate("() => document.body.getAttribute('data-household-id')"))
        assert household == 1
        pg.route("**/api/store/queue", handler)
        now = "2026-01-01T00:00:00.000Z"
        _seed_queue(pg, [
            {"isbn": MIXED_B, "at": now, "household_id": 2},
            {"isbn": MIXED_A, "at": now, "household_id": 1},
            {"isbn": MIXED_A, "at": now, "household_id": 2},
            {"isbn": MIXED_LEGACY, "at": now},
        ], posts=(bodies, 2))
        expect(pg.get_by_test_id("queue-count")).to_have_text("2")
        expect(pg.locator("#sync-hint")).to_have_text(HINT)
        assert {(b["household_id"], tuple(b["isbns"])) for b in bodies} == {
            (1, (MIXED_A, MIXED_LEGACY)), (2, (MIXED_B, MIXED_A))}, bodies
        left = pg.evaluate("() => JSON.parse(localStorage.getItem('shelf-store-queue'))")
        assert sorted((e["household_id"], e["isbn"]) for e in left) == [(2, MIXED_A), (2, MIXED_B)]
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.refuses("data.bibliotheken.nl", "openlibrary.org", "www.googleapis.com")
def test_switching_library_keeps_the_scan_and_the_dataset_per_library(live_server, browser, setup_admin):
    db_path = str(live_server["data_dir"] / "shelf.db")
    conn = sqlite3.connect(db_path)
    try:
        user_id = conn.execute("SELECT id FROM users WHERE username = ?",
                               (setup_admin["username"],)).fetchone()[0]
        conn.execute("INSERT OR IGNORE INTO households (id, name) VALUES (2, 'Second')")
        conn.execute("INSERT OR IGNORE INTO household_members (household_id, user_id, role) "
                     "VALUES (2, ?, 'owner')", (user_id,))
        conn.commit()
    finally:
        conn.close()
    # G156: library B needs a row for "titles cached".
    insert_item(live_server["data_dir"], title="Library B Book", isbn=OTHER_LIBRARY_BOOK,
                household_id=2)

    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)  # library A (id 1)
        elsewhere_keys = ("() => Object.keys(localStorage)"
                          ".filter(k => k.indexOf('shelf-store-elsewhere') === 0)")
        assert pg.evaluate(elsewhere_keys) == [f"shelf-store-elsewhere:1:{user_id}"]
        # Another user's note left on this device: the next load sweeps it.
        pg.evaluate("() => localStorage.setItem('shelf-store-elsewhere:9:9', '[]')")
        # A reload in library A would sync the scan, so switch before the reload.
        pg.evaluate(
            "(q) => localStorage.setItem('shelf-store-queue', JSON.stringify(q))",
            [{"isbn": SWITCH_ISBN, "at": "2026-01-01T00:00:00.000Z", "household_id": 1}])
        pg.evaluate("() => { document.cookie = 'shelf_library=2; path=/'; }")
        with pg.expect_response(_queue_post) as info:
            pg.reload()
        assert info.value.status == 409, info.value.status
        expect(pg.locator("#sync-hint")).to_have_text(HINT)
        expect(pg.get_by_test_id("queue-count")).to_have_text("1")
        expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)
        keys = pg.evaluate(
            "() => Object.keys(localStorage).filter(k => k.indexOf('shelf-store-data') === 0)")
        assert len(keys) == 1 and keys[0].startswith("shelf-store-data:2:"), keys
        # gemini F3: library 1's codes are the note now, under library 2's key;
        # the seeded foreign key and library 1's own note key are swept.
        assert pg.evaluate(elsewhere_keys) == [f"shelf-store-elsewhere:2:{user_id}"]

        conn = sqlite3.connect(db_path)
        try:
            assert conn.execute("SELECT COUNT(*) FROM items WHERE isbn = ?",
                                (SWITCH_ISBN,)).fetchone()[0] == 0
        finally:
            conn.close()

        # Back in library A the same scan syncs.
        pg.evaluate("() => { document.cookie = 'shelf_library=1; path=/'; }")
        with pg.expect_response(_queue_post) as info:
            pg.reload()
        assert info.value.ok, info.value.status
        expect(pg.get_by_test_id("queue-count")).to_have_text("0")
        conn = sqlite3.connect(db_path)
        try:
            row = conn.execute("SELECT household_id FROM items WHERE isbn = ?",
                               (SWITCH_ISBN,)).fetchone()
        finally:
            conn.close()
        assert row is not None and row[0] == 1
        expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)
        keys = pg.evaluate(
            "() => Object.keys(localStorage).filter(k => k.indexOf('shelf-store-data') === 0)")
        assert len(keys) == 1 and keys[0].startswith("shelf-store-data:1:"), keys
        assert pg.evaluate(elsewhere_keys) == [f"shelf-store-elsewhere:1:{user_id}"]
        assert_page_clean(pg)
    finally:
        ctx.close()
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("DELETE FROM items WHERE household_id = 2")
            conn.execute("DELETE FROM household_members WHERE household_id = 2")
            conn.execute("DELETE FROM households WHERE id = 2")
            conn.commit()
        finally:
            conn.close()


ADOPT_UNKNOWN = "9789050000057"


def test_a_switch_without_reload_adopts_the_servers_library(live_server, browser, setup_admin):
    """gemini F2: a /store page left open across a library switch (another
    tab, or an offline copy) must not file the new library's dataset under the
    old library's key. The page adopts the library the dataset names: one
    cached dataset, keyed by it; its titles shown; new scans queued under it."""
    db_path = str(live_server["data_dir"] / "shelf.db")
    conn = sqlite3.connect(db_path)
    try:
        user_id = conn.execute("SELECT id FROM users WHERE username = ?",
                               (setup_admin["username"],)).fetchone()[0]
        conn.execute("INSERT OR IGNORE INTO households (id, name) VALUES (2, 'Second')")
        conn.execute("INSERT OR IGNORE INTO household_members (household_id, user_id, role) "
                     "VALUES (2, ?, 'owner')", (user_id,))
        conn.commit()
    finally:
        conn.close()
    insert_item(live_server["data_dir"], title="Library B Book", isbn=OTHER_LIBRARY_BOOK,
                household_id=2)
    bodies = []

    def handler(route):
        body = route.request.post_data_json
        bodies.append(body)
        route.fulfill(json={"results": [
            {"code": x, "isbn": x, "status": "added_bare", "title": None, "owned": False}
            for x in body["isbns"]
        ]})

    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)  # library 1
        data_keys = ("() => Object.keys(localStorage)"
                     ".filter(k => k.indexOf('shelf-store-data') === 0)")
        assert pg.evaluate(data_keys) == [f"shelf-store-data:1:{user_id}"]
        elsewhere_keys = ("() => Object.keys(localStorage)"
                          ".filter(k => k.indexOf('shelf-store-elsewhere') === 0)")
        assert pg.evaluate(elsewhere_keys) == [f"shelf-store-elsewhere:1:{user_id}"]

        # Switch library without reloading this page, then let it refresh.
        pg.evaluate("() => { document.cookie = 'shelf_library=2; path=/'; }")
        with pg.expect_response("**/api/store/data"):
            pg.evaluate("() => window.dispatchEvent(new Event('online'))")
        expect(pg.locator("body")).to_have_attribute("data-household-id", "2", timeout=10_000)

        assert pg.evaluate(data_keys) == [f"shelf-store-data:2:{user_id}"]
        # gemini F3: the note moves to library 2's key, library 1's is dropped.
        assert pg.evaluate(elsewhere_keys) == [f"shelf-store-elsewhere:2:{user_id}"]
        stored = pg.evaluate(f"() => JSON.parse(localStorage.getItem('shelf-store-data:2:{user_id}'))")
        assert stored["household_id"] == 2

        # The verdicts are library 2's.
        pg.get_by_test_id("isbn-input").fill(OTHER_LIBRARY_BOOK)
        pg.get_by_test_id("check-button").click()
        expect(pg.locator("#verdict-title")).to_have_text("Library B Book")

        # A new scan is filed under library 2.
        pg.route("**/api/store/queue", handler)
        _check_via_queue(pg, ADOPT_UNKNOWN)
        assert [b["household_id"] for b in bodies] == [2], bodies
        assert_page_clean(pg)
    finally:
        ctx.close()
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("DELETE FROM items WHERE household_id = 2")
            conn.execute("DELETE FROM household_members WHERE household_id = 2")
            conn.execute("DELETE FROM households WHERE id = 2")
            conn.commit()
        finally:
            conn.close()


STUCK_ISBN = "9789050000064"
DRAINS_ISBN = "9789050000071"


def test_a_round_that_removes_nothing_does_not_loop(live_server, browser, setup_admin):
    """gemini F3: a 200 that answers none of the batch blocks that library for
    the rest of the flush — one request, not an unbounded loop — and the next
    library's batch still drains."""
    bodies = []

    def handler(route):
        body = route.request.post_data_json
        bodies.append(body)
        if len(bodies) > 10:  # a regression: stop the loop, let the assert say so
            route.abort()
            return
        if body.get("household_id") == 1:
            route.fulfill(json={"results": []})
            return
        route.fulfill(json={"results": [
            {"code": x, "isbn": x, "status": "added_bare", "title": None, "owned": False}
            for x in body["isbns"]
        ]})

    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)
        pg.route("**/api/store/queue", handler)
        now = "2026-01-01T00:00:00.000Z"
        _seed_queue(pg, [
            {"isbn": STUCK_ISBN, "at": now, "household_id": 1},
            {"isbn": DRAINS_ISBN, "at": now, "household_id": 2},
        ], posts=(bodies, 2))
        expect(pg.get_by_test_id("queue-count")).to_have_text("1")
        pg.wait_for_timeout(1000)  # room for a looping flush to show itself
        assert [b["household_id"] for b in bodies] == [1, 2], bodies
        left = pg.evaluate("() => JSON.parse(localStorage.getItem('shelf-store-queue'))")
        assert [(e["household_id"], e["isbn"]) for e in left] == [(1, STUCK_ISBN)]
        assert_page_clean(pg)
    finally:
        ctx.close()


# --- Offline "Also in <library>" note ----------------------------------------

LONG_LIBRARY_NAME = "W" * 60 + "$&WW"  # G195: one unbroken word at length; G206: a literal $&
ELSEWHERE_ISBN = "9789050000086"
PRIVATE_ELSEWHERE_ISBN = "9789050000093"
FRESH_OWN_ISBN = "9789050000109"


def _join_library_two(db_path, username, name):
    conn = sqlite3.connect(db_path)
    try:
        user_id = conn.execute("SELECT id FROM users WHERE username = ?",
                               (username,)).fetchone()[0]
        conn.execute("INSERT OR IGNORE INTO households (id, name) VALUES (2, ?)", (name,))
        conn.execute("INSERT OR IGNORE INTO household_members (household_id, user_id, role) "
                     "VALUES (2, ?, 'owner')", (user_id,))
        conn.commit()
    finally:
        conn.close()


def _drop_library_two(db_path):
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DELETE FROM items WHERE household_id = 2")
        conn.execute("DELETE FROM household_members WHERE household_id = 2")
        conn.execute("DELETE FROM households WHERE id = 2")
        conn.commit()
    finally:
        conn.close()


def _scan(pg, code):
    pg.get_by_test_id("isbn-input").fill(code)
    pg.get_by_test_id("check-button").click()


def test_offline_miss_names_the_other_library_that_owns_it(live_server, browser, setup_admin):
    db_path = str(live_server["data_dir"] / "shelf.db")
    _join_library_two(db_path, setup_admin["username"], LONG_LIBRARY_NAME)
    insert_item(live_server["data_dir"], title="Elsewhere Book", isbn=ELSEWHERE_ISBN,
                household_id=2)
    insert_item(live_server["data_dir"], title="Elsewhere Private Book",
                isbn=PRIVATE_ELSEWHERE_ISBN, household_id=2, visibility="private")

    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)  # library 1
        _wait_for_sw_control(pg)

        ctx.set_offline(True)
        pg.reload()
        expect(pg.get_by_test_id("status-line")).to_contain_text("offline", timeout=10_000)
        expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"))

        also_in = pg.get_by_test_id("verdict-also-in")
        _scan(pg, ELSEWHERE_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("NOT IN LIBRARY")
        expect(also_in).to_have_text(f"Also in {LONG_LIBRARY_NAME}")
        expect(also_in).to_be_visible()
        expect(pg.get_by_test_id("queue-count")).to_have_text("1")

        # G195: the unbroken name must not widen the page, phone or desktop.
        for width, height in ((390, 844), (1280, 800)):
            pg.set_viewport_size({"width": width, "height": height})
            expect(also_in).to_be_visible()
            assert pg.evaluate(
                "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"
            ), f"page scrolls sideways at {width}px"

        _scan(pg, BASELINE_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("OWNED")
        expect(also_in).to_be_hidden()

        _scan(pg, PRIVATE_ELSEWHERE_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("NOT IN LIBRARY")
        expect(also_in).to_be_hidden()
        assert_page_clean(pg)
    finally:
        ctx.close()
        _drop_library_two(db_path)


def test_a_full_storage_drops_only_the_other_libraries_codes(live_server, browser, setup_admin):
    db_path = str(live_server["data_dir"] / "shelf.db")
    _join_library_two(db_path, setup_admin["username"], "Second")
    insert_item(live_server["data_dir"], title="Elsewhere Book", isbn=ELSEWHERE_ISBN,
                household_id=2)

    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)  # library 1
        _wait_for_sw_control(pg)
        keys_js = ("(p) => Object.keys(localStorage).filter(k => k.indexOf(p) === 0)")
        assert len(pg.evaluate(keys_js, "shelf-store-elsewhere")) == 1
        before_count = int(
            re.search(r"(\d+) titles? cached", pg.get_by_test_id("status-line").inner_text()).group(1))

        insert_item(live_server["data_dir"], title="Fresh Own Book", isbn=FRESH_OWN_ISBN)
        pg.evaluate(
            "() => { const orig = Storage.prototype.setItem;"
            " Storage.prototype.setItem = function (k, v) {"
            "   if (k.indexOf('shelf-store-elsewhere') === 0) throw new Error('quota');"
            "   return orig.call(this, k, v); }; }")
        with pg.expect_response("**/api/store/data"):
            pg.evaluate("() => window.dispatchEvent(new Event('online'))")
        # The write happens in a later .then: wait on the DOM, not the response.
        expect(pg.get_by_test_id("status-line")).to_contain_text(
            f"{before_count + 1} titles cached", timeout=10_000)
        assert pg.evaluate(keys_js, "shelf-store-elsewhere") == []
        assert len(pg.evaluate(keys_js, "shelf-store-data")) == 1

        ctx.set_offline(True)
        pg.reload()
        expect(pg.get_by_test_id("status-line")).to_contain_text("offline", timeout=10_000)
        also_in = pg.get_by_test_id("verdict-also-in")
        _scan(pg, FRESH_OWN_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("OWNED")
        _scan(pg, ELSEWHERE_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("NOT IN LIBRARY")
        expect(also_in).to_be_hidden()
        assert_page_clean(pg)
    finally:
        ctx.close()
        _drop_library_two(db_path)


QUOTA_OWN_ISBN = "9789050000116"
QUOTA_ELSEWHERE_ISBNS = ("9789050000123", "9789050000130", "9789050000147", "9789050000154",
                         "9789050000161", "9789050000178", "9789050000185", "9789050000208",
                         "9789050000215", "9789050000222")


def test_a_stored_note_never_blocks_the_own_dataset_under_a_shared_quota(
        live_server, browser, setup_admin):
    """gemini F1, G207: the quota is one budget for the whole origin. A note
    stored by an earlier visit must not make the own dataset's next write
    fail for good — the note's bytes are the ones given up."""
    db_path = str(live_server["data_dir"] / "shelf.db")
    _join_library_two(db_path, setup_admin["username"], "Second")
    for n, code in enumerate(QUOTA_ELSEWHERE_ISBNS):
        insert_item(live_server["data_dir"], title=f"Quota Elsewhere {n}", isbn=code,
                    household_id=2)

    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)  # library 1
        _wait_for_sw_control(pg)
        keys_js = ("(p) => Object.keys(localStorage).filter(k => k.indexOf(p) === 0)")
        assert len(pg.evaluate(keys_js, "shelf-store-elsewhere")) == 1
        before_count = int(
            re.search(r"(\d+) titles? cached", pg.get_by_test_id("status-line").inner_text()).group(1))

        # A budget of exactly what is stored now: the grown own dataset fits
        # only once the note's bytes are freed (the note outweighs one title).
        insert_item(live_server["data_dir"], title="Quota Own Book", isbn=QUOTA_OWN_ISBN)
        pg.evaluate(
            "() => { const size = (k, v) => k.length + v.length;"
            " let budget = 0;"
            " for (let i = 0; i < localStorage.length; i++) {"
            "   const k = localStorage.key(i); budget += size(k, localStorage.getItem(k)); }"
            " const orig = Storage.prototype.setItem;"
            " Storage.prototype.setItem = function (k, v) {"
            "   let total = size(k, String(v));"
            "   for (let i = 0; i < this.length; i++) {"
            "     const o = this.key(i); if (o !== k) total += size(o, this.getItem(o)); }"
            "   if (total > budget) throw new DOMException('quota', 'QuotaExceededError');"
            "   return orig.call(this, k, v); }; }")
        with pg.expect_response("**/api/store/data"):
            pg.evaluate("() => window.dispatchEvent(new Event('online'))")
        # G205: the write happens in a later .then; wait on the DOM.
        expect(pg.get_by_test_id("status-line")).to_contain_text(
            f"{before_count + 1} titles cached", timeout=10_000)
        assert pg.evaluate(keys_js, "shelf-store-elsewhere") == []
        assert len(pg.evaluate(keys_js, "shelf-store-data")) == 1

        ctx.set_offline(True)
        pg.reload()
        expect(pg.get_by_test_id("status-line")).to_contain_text("offline", timeout=10_000)
        expect(pg.get_by_test_id("status-line")).to_contain_text(f"{before_count + 1} titles cached")
        _scan(pg, QUOTA_OWN_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("OWNED")
        assert_page_clean(pg)
    finally:
        ctx.close()
        _drop_library_two(db_path)


# --- Storage that refuses a write --------------------------------------------
#
# Every test here that posts an unknown code routes the queue: the real route
# would look the ISBN up at Open Library.

REVIEW_ISBN = "9789010009999"
FULL_ONLINE_ISBN = "9789060000015"
FULL_OFFLINE_ISBN = "9789060000022"
FREED_ISBN = "9789060000039"
BLOCKED_OWN_ISBN = "9789060000046"
BLOCKED_UNKNOWN_ISBN = "9789060000053"
LEGACY_ISBN = "9789060000060"
LEGACY_OWN_ISBN = "9789060000077"
AGAIN_ISBNS = ("9789060000084", "9789060000091")
FREED_ELSEWHERE_ISBNS = tuple("97890600001%02d" % n for n in range(8))


def _answer_queue(pg):
    """Stub the queue route: every code comes back as wishlisted. Returns the
    posted bodies."""
    bodies = []

    def handler(route):
        body = route.request.post_data_json
        bodies.append(body)
        route.fulfill(json={"results": [
            {"code": x, "isbn": x, "status": "wishlisted", "title": "Server Title", "owned": False}
            for x in body["isbns"]
        ]})

    pg.route("**/api/store/queue", handler)
    return bodies


def _fill_storage(pg):
    """G207: one budget over all keys, set to exactly what is stored now.
    `window.__budget = Infinity` makes room again."""
    pg.evaluate(
        "() => { const size = (k, v) => k.length + v.length;"
        " window.__budget = 0;"
        " for (let i = 0; i < localStorage.length; i++) {"
        "   const k = localStorage.key(i); window.__budget += size(k, localStorage.getItem(k)); }"
        " const orig = Storage.prototype.setItem;"
        " Storage.prototype.setItem = function (k, v) {"
        "   let total = size(k, String(v));"
        "   for (let i = 0; i < this.length; i++) {"
        "     const o = this.key(i); if (o !== k) total += size(o, this.getItem(o)); }"
        "   if (total > window.__budget) throw new DOMException('quota', 'QuotaExceededError');"
        "   return orig.call(this, k, v); }; }")


def _stored_queue(pg):
    return pg.evaluate(
        "() => (JSON.parse(localStorage.getItem('shelf-store-queue')) || []).map(e => e.isbn)")


HIDDEN = re.compile(r"(^|\s)hidden(\s|$)")


def test_store_scan_is_not_lost_when_storage_is_full(live_server, browser, setup_admin):
    ctx = browser.new_context()
    try:
        page = _login(live_server, ctx, setup_admin)
        _answer_queue(page)
        posts = []
        page.on("request", lambda r: posts.append(r.url) if r.url.endswith("/api/store/queue") else None)
        page.goto(live_server["url"] + "/store")
        page.wait_for_load_state("networkidle")
        page.evaluate("()=>{let c='x'.repeat(1<<20),i=0;while(c.length){try{localStorage.setItem('pad'+(i++),c)}catch(e){c=c.slice(0,c.length>>1)}}}")
        page.get_by_test_id("isbn-input").fill(REVIEW_ISBN)
        page.get_by_test_id("check-button").click()
        page.wait_for_timeout(800)
        said = page.locator("#verdict-note").inner_text().strip()
        assert posts or said, "the scan was neither sent nor reported as unsaved"
        assert_page_clean(page)
    finally:
        ctx.close()


def test_a_scan_with_storage_full_is_posted_and_answered(live_server, browser, setup_admin):
    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)
        bodies = _answer_queue(pg)
        _fill_storage(pg)
        _check_via_queue(pg, FULL_ONLINE_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("ON WISHLIST")
        expect(pg.get_by_test_id("verdict")).to_contain_text("Server Title")
        expect(pg.get_by_test_id("queue-count")).to_have_text("0")
        assert [b["isbns"] for b in bodies] == [[FULL_ONLINE_ISBN]], bodies
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_an_offline_scan_with_storage_full_says_so_and_syncs(live_server, browser, setup_admin):
    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)
        bodies = _answer_queue(pg)
        _fill_storage(pg)
        ctx.set_offline(True)
        _scan(pg, FULL_OFFLINE_ISBN)
        expect(pg.get_by_test_id("queue-count")).to_have_text("1")
        expect(pg.get_by_test_id("queue-unsaved")).to_be_visible()
        assert _stored_queue(pg) == []

        ctx.set_offline(False)
        expect(pg.get_by_test_id("queue-count")).to_have_text("0")
        expect(pg.get_by_test_id("queue-unsaved")).to_have_class(HIDDEN)
        assert [b["isbns"] for b in bodies] == [[FULL_OFFLINE_ISBN]], bodies
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_a_full_storage_frees_the_other_libraries_codes_for_a_scan(live_server, browser, setup_admin):
    db_path = str(live_server["data_dir"] / "shelf.db")
    _join_library_two(db_path, setup_admin["username"], "Second")
    for n, code in enumerate(FREED_ELSEWHERE_ISBNS):
        insert_item(live_server["data_dir"], title=f"Freed Elsewhere {n}", isbn=code,
                    household_id=2)

    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)  # library 1
        note_js = ("() => Object.keys(localStorage)"
                   ".filter(k => k.indexOf('shelf-store-elsewhere') === 0)"
                   ".map(k => localStorage.getItem(k).length)")
        expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"))
        # The note must outweigh the queue entry it makes room for.
        assert pg.evaluate(note_js)[0] > 150
        _fill_storage(pg)
        ctx.set_offline(True)
        _scan(pg, FREED_ISBN)
        expect(pg.get_by_test_id("queue-count")).to_have_text("1")
        assert _stored_queue(pg) == [FREED_ISBN]
        assert pg.evaluate(note_js) == []
        expect(pg.get_by_test_id("queue-unsaved")).to_be_hidden()
        assert_page_clean(pg)
    finally:
        ctx.close()
        _drop_library_two(db_path)


# Storage blocked outright, two ways a browser does it.
BLOCKED_STORAGE = {
    "writes-throw":
        "Storage.prototype.setItem = Storage.prototype.removeItem ="
        " function () { throw new DOMException('blocked', 'SecurityError'); };",
    "no-localStorage":
        "Object.defineProperty(window, 'localStorage', { get: () => null });",
}


@pytest.mark.parametrize("how", sorted(BLOCKED_STORAGE))
def test_blocked_storage_still_reads_the_library_and_posts(live_server, browser, setup_admin, how):
    ctx = browser.new_context()
    try:
        if not _baseline_seeded(live_server):
            insert_item(live_server["data_dir"], title="Flush Baseline Book", isbn=BASELINE_ISBN)
        pg = _login(live_server, ctx, setup_admin)
        bodies = _answer_queue(pg)
        # G52: this context has its own login, so an init script is safe.
        pg.add_init_script(BLOCKED_STORAGE[how])
        pg.goto(f"{live_server['url']}/store")
        expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)

        _scan(pg, BASELINE_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("OWNED")
        _check_via_queue(pg, BLOCKED_UNKNOWN_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("Server Title")
        expect(pg.get_by_test_id("queue-count")).to_have_text("0")
        assert [b["isbns"] for b in bodies] == [[BLOCKED_UNKNOWN_ISBN]], bodies
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_a_legacy_queue_entry_with_writes_refused_does_not_stop_the_page(
        live_server, browser, setup_admin):
    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)
        # The queue stays: the flush fails.
        pg.route("**/api/store/queue", lambda route: route.fulfill(status=500, body=""))
        pg.evaluate(
            "(q) => localStorage.setItem('shelf-store-queue', JSON.stringify(q))",
            [{"isbn": LEGACY_ISBN, "at": "2026-01-01T00:00:00.000Z"}])
        # Not in the dataset cached by the first load: OWNED proves a fresh one.
        insert_item(live_server["data_dir"], title="Legacy Own Book", isbn=LEGACY_OWN_ISBN)
        pg.add_init_script(
            "Storage.prototype.setItem ="
            " function () { throw new DOMException('quota', 'QuotaExceededError'); };")
        with pg.expect_response("**/api/store/data"):
            pg.reload()
        expect(pg.get_by_test_id("queue-count")).to_have_text("1")
        _scan(pg, LEGACY_OWN_ISBN)
        expect(pg.get_by_test_id("verdict")).to_contain_text("OWNED")
        # The entry is still in storage, without its library: not unsaved.
        expect(pg.get_by_test_id("queue-unsaved")).to_be_hidden()
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_unsaved_scans_are_stored_once_there_is_room(live_server, browser, setup_admin):
    first, second = AGAIN_ISBNS
    ctx = browser.new_context()
    try:
        pg = _store_loaded(live_server, ctx, setup_admin)
        _answer_queue(pg)
        _fill_storage(pg)
        ctx.set_offline(True)
        _scan(pg, first)
        expect(pg.get_by_test_id("queue-unsaved")).to_be_visible()
        pg.evaluate("() => { window.__budget = Infinity; }")
        _scan(pg, second)
        expect(pg.get_by_test_id("queue-count")).to_have_text("2")
        expect(pg.get_by_test_id("queue-unsaved")).to_be_hidden()
        assert _stored_queue(pg) == [first, second]
        assert_page_clean(pg)
    finally:
        ctx.close()
