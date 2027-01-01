"""E2E tests: scan page loads and mode switching."""
import base64
import sqlite3
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from app import household
from app.config import READING_STATUSES
from app.database import get_db
from app.services.lists import WISHLISTED_SQL
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _boot_server,
    _run_setup_wizard,
    assert_page_clean,
    attach_page_guard,
    insert_item,
    personal_state,
    template_env,
    wait_for_video_ready,
)

pytestmark = pytest.mark.e2e


def _insert_location(data_dir: Path, name: str) -> int:
    """Insert a location row directly into the E2E SQLite DB; return its id
    (mirrors conftest.insert_item — there's no shared locations helper)."""
    db_path = data_dir / "shelf.db"
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.execute("INSERT INTO locations (name) VALUES (?)", (name,))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _insert_borrower(data_dir: Path, name: str) -> int:
    """Insert a borrower row directly into the E2E SQLite DB; return its id
    (mirrors _insert_location above — there's no shared borrowers helper)."""
    db_path = data_dir / "shelf.db"
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.execute("INSERT INTO borrowers (name) VALUES (?)", (name,))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def test_scan_page_loads(live_server, authed_page):
    """The scan page renders for an authenticated editor/admin."""
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text("Scan")


def test_scan_page_has_isbn_input(live_server, authed_page):
    """Scan page has an ISBN/barcode input field."""
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")
    isbn_input = authed_page.locator(
        "input[name=isbn], input[name=barcode], input[name=upc], "
        "input[placeholder*='ISBN'], input[placeholder*='barcode']"
    ).first
    expect(isbn_input).to_be_visible()


@pytest.mark.parametrize("history_load", ["initial", "mode_switch"])
def test_pending_history_does_not_erase_new_scan(live_server, authed_page, history_load):
    pg = authed_page
    if history_load == "mode_switch":
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")

    pending = []
    pg.route("**/api/recent-scans?*", lambda route: pending.append(route))
    pg.route("**/api/scan", lambda route: route.fulfill(
        content_type="text/html",
        body='<div class="scan-result" data-scan-status="added">'
             '<a href="/item/42" data-scan-title>New scanned book</a></div>',
    ))
    with pg.expect_request(lambda r: "/api/recent-scans" in r.url):
        if history_load == "initial":
            pg.goto(f"{live_server['url']}/scan", wait_until="domcontentloaded")
        else:
            pg.get_by_role("button", name="Add", exact=True).click()

    pg.fill("#isbn-input", "9780000450012")
    pg.press("#isbn-input", "Enter")
    expect(pg.locator("#scan-results")).to_contain_text("New scanned book")
    pending[0].fulfill(content_type="text/html", body="<p>Older history</p>")
    pg.wait_for_load_state("networkidle")
    expect(pg.locator("#scan-results")).to_contain_text("New scanned book")
    expect(pg.locator("#scan-results")).not_to_contain_text("Older history")
    assert_page_clean(pg)


def test_latest_scan_mode_history_wins(live_server, authed_page):
    pg = authed_page
    pg.goto(f"{live_server['url']}/scan")
    pg.wait_for_load_state("networkidle")
    pending = []
    pg.route("**/api/recent-scans?*", lambda route: pending.append(route))
    for mode in ("Wishlist", "Add"):
        with pg.expect_request(lambda r: "/api/recent-scans" in r.url):
            pg.get_by_role("button", name=mode, exact=True).click()
    pending[1].fulfill(content_type="text/html", body="<p>Latest Add history</p>")
    expect(pg.locator("#scan-results")).to_contain_text("Latest Add history")
    pending[0].fulfill(content_type="text/html", body="<p>Outdated Wishlist history</p>")
    pg.wait_for_load_state("networkidle")
    expect(pg.locator("#scan-results")).to_contain_text("Latest Add history")
    assert_page_clean(pg)


def test_scan_mode_switching(live_server, authed_page):
    """Each mode button changes the heading and the mode a scan is sent with."""
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    for label, heading, mode in (("Wishlist", "Add to Wishlist", "wishlist"),
                                 ("Lookup", "Lookup", "lookup"),
                                 ("Add", "Add Items", "add")):
        _choose_mode(authed_page, label)
        expect(authed_page.locator("h1")).to_have_text(heading)
        expect(authed_page.locator("#scan-mode")).to_have_value(mode)


def test_manual_add_copy_from_picker(live_server, authed_page):
    """#19: the "Copy from an existing item" picker on the manual-add form
    (reached from a not-found scan) prefills authors/publisher/series/
    location from the picked item. Title is never copied, and the new
    item's own title is saved as its own.

    Proves the fix for the $el/$root bug in applyTemplate() —
    static/js/components-item.js — where prefill silently no-opped because
    it read a per-evaluation "current element" magic (first this.$el, then
    this.$root — neither survives the async fetch().then() continuation
    pick() runs it from) instead of a closure-captured rootEl set once in
    init().

    Reaching the not_found branch: the ISBN path (_lookup_metadata) calls
    Open Library/Google Books directly, and a real network failure there is
    caught as status="error" (not "not_found"), so it can't render the
    manual-add form. The UPC/DVD path can, and since #123 it does so with no
    request leaving the machine: `upc_stub` (tests/e2e/conftest.py) answers
    "999999999999" with the recorded `400 INVALID_UPC`, which is the same
    route to not_found the live API takes. `upcitemdb.lookup` no longer
    swallows transport failures — `transport_failed` renders a "Metadata
    lookup failed — check connectivity" card instead of not_found — so the
    400 matters: it is a real non-200 answer, not an unreachable host.
    """
    data_dir = live_server["data_dir"]

    loc_id = _insert_location(data_dir, "Copy Shelf")
    insert_item(
        data_dir, title="Copy Source Vol 1", media_type="book",
        isbn="9780000004444", authors="Jane Doe", publisher="Acme Books",
        series_name="Copy Saga", location_id=loc_id,
    )

    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    authed_page.select_option("#media-type", "dvd")
    # "999999999999" fails UPC Item DB's own format validation (HTTP 400,
    # not a catalog miss) — a stable, deterministic non-match. `upc_stub`
    # serves that recorded 400, so the scan reaches not_found the same way it
    # would live, with no request leaving the machine (#123).
    authed_page.fill("#isbn-input", "999999999999")
    authed_page.press("#isbn-input", "Enter")

    scan_result = authed_page.locator(".scan-result").first
    expect(scan_result).to_contain_text("not found", timeout=20_000)

    # Use the "Copy from…" picker.
    copy_input = scan_result.locator("input[placeholder*='Copy from']")
    copy_input.fill("Copy Source")
    suggestion = scan_result.locator("button", has_text="Copy Source Vol 1")
    suggestion.wait_for(state="visible", timeout=5_000)
    suggestion.click()

    # pick() prefills fields once its GET /copy-template response lands —
    # wait for that specific field rather than a fixed sleep.
    expect(scan_result.locator("input[name=authors]")).to_have_value("Jane Doe", timeout=5_000)
    expect(scan_result.locator("input[name=publisher]")).to_have_value("Acme Books")
    expect(scan_result.locator("input[name=series_name]")).to_have_value("Copy Saga")
    expect(scan_result.locator("select[name=location_id]")).to_have_value(str(loc_id))
    # Title is deliberately not copied — the whole point is a fresh title
    # for a book that has never been in the collection.
    expect(scan_result.locator("input[name=title]")).to_have_value("")

    scan_result.locator("input[name=title]").fill("Copied Movie")
    scan_result.locator("button[type=submit]").click()

    new_link = authed_page.locator("a", has_text="Copied Movie").first
    expect(new_link).to_be_visible(timeout=10_000)
    with authed_page.expect_navigation():
        new_link.click()

    expect(authed_page.locator("body")).to_contain_text("Copied Movie")
    expect(authed_page.locator("body")).to_contain_text("Jane Doe")
    expect(authed_page.locator("body")).to_contain_text("Acme Books")
    expect(authed_page.locator("body")).to_contain_text("Copy Saga")
    expect(authed_page.locator("body")).to_contain_text("Copy Shelf")


def test_rescanning_a_manually_added_upc_reports_duplicate(live_server, authed_page):
    """#20: the exact reported repro, end to end.

    Scan an unresolvable UPC, add it manually, scan the same barcode again.
    Before the fix step 4 offered the manual form a second time (the scan
    path dedupes on items.upc, but manual_add filed the code in items.isbn)
    and step 5 returned a 500 from an uncaught UNIQUE(isbn, media_type).

    "888888888888" has a bad UPC-A check digit, so UPC Item DB rejects it on
    format (HTTP 400) rather than as a catalog miss — the same deterministic
    route to not_found that test_manual_add_copy_from_picker documents, and
    since #123 it is served by `upc_stub` with no request leaving the machine.
    It must still differ from that test's code: live_server is session-scoped,
    so both tests share one database.
    """
    barcode = "888888888888"

    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")
    authed_page.select_option("#media-type", "dvd")
    authed_page.fill("#isbn-input", barcode)
    authed_page.press("#isbn-input", "Enter")

    scan_result = authed_page.locator(".scan-result").first
    expect(scan_result).to_contain_text("not found", timeout=20_000)

    scan_result.locator("input[name=title]").fill("Unresolvable Disc")
    scan_result.locator("button[type=submit]").click()
    expect(authed_page.locator("a", has_text="Unresolvable Disc").first).to_be_visible(
        timeout=10_000
    )

    # Step 4: the same barcode again. This is what used to re-offer the form.
    failed_responses = []
    authed_page.on(
        "response",
        lambda r: failed_responses.append((r.url, r.status)) if r.status >= 500 else None,
    )
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")
    authed_page.select_option("#media-type", "dvd")
    authed_page.fill("#isbn-input", barcode)
    authed_page.press("#isbn-input", "Enter")

    scan_result = authed_page.locator(".scan-result").first
    expect(scan_result).to_contain_text("duplicate", timeout=20_000)
    expect(scan_result).to_contain_text("Unresolvable Disc")
    assert failed_responses == []


# --- Camera engine selection -------------------------------------------------
#
# Release gate for the iOS path (issue #12): these pin the `ZXingBrowser`
# global and its API surface, so the class of bug the original contribution
# shipped with (wrong UMD global, un-exported DecodeHintType, nonexistent
# reset()) cannot silently regress. Container visibility alone would only
# prove the UA check, so each test waits for the video element to actually
# reach `readyState >= 2` — the positive liveness signal — before asserting
# that no error toast appeared.

IOS_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
    "Mobile/15E148 Safari/604.1"
)

CAMERA_ERRORS = ("Camera access denied", "Camera requires HTTPS")


def _login_page(live_server, ctx, setup_admin):
    """Log in inside a caller-owned context (the shared authed_page fixture
    can't carry a per-test user_agent override)."""
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{live_server['url']}/login")
    pg.fill("input[name=username]", setup_admin["username"])
    pg.fill("input[name=password]", setup_admin["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    return pg


def _start_scan_camera(pg, live_server):
    pg.goto(f"{live_server['url']}/scan")
    pg.wait_for_load_state("networkidle")
    pg.click("button:has-text('Scan with Camera')")


def _expect_no_camera_error(pg):
    body = pg.locator("body")
    for message in CAMERA_ERRORS:
        expect(body).not_to_contain_text(message)


def test_scan_camera_uses_zxing_on_ios(live_server, browser, setup_admin):
    """iOS UA -> ZXing engine, and the ZXing stream actually starts."""
    ctx = browser.new_context(user_agent=IOS_UA)
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        _start_scan_camera(pg, live_server)

        expect(pg.locator("#zxing-video-container")).to_be_visible()
        expect(pg.locator("#camera-reader")).to_be_hidden()

        # Liveness: the fake stream is attached and decoding, which is only
        # reachable through the real ZXingBrowser API.
        wait_for_video_ready(pg, "#zxing-video")
        _expect_no_camera_error(pg)
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.firefox
def test_scan_camera_uses_zxing_on_desktop(live_server, browser, setup_admin):
    """Mouse as the primary pointer -> ZXing: html5-qrcode's default webcam
    resolution and small qrbox miss an EAN-13 a desktop webcam shows soft."""
    ctx = browser.new_context()
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        _start_scan_camera(pg, live_server)

        expect(pg.locator("#zxing-video-container")).to_be_visible()
        expect(pg.locator("#camera-reader")).to_be_hidden()
        wait_for_video_ready(pg, "#zxing-video")
        _expect_no_camera_error(pg)
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_scan_camera_uses_zxing_on_a_touch_screen_laptop(live_server, browser, setup_admin):
    """A laptop with a touch screen (or a Windows driver that reports touch
    points) still has a mouse as its primary pointer and a webcam -> ZXing."""
    ctx = browser.new_context()
    ctx.add_init_script(
        "Object.defineProperty(navigator, 'maxTouchPoints', {get: () => 10});"
        "window.ontouchstart = null;"
    )
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        assert pg.evaluate("navigator.maxTouchPoints") == 10
        _start_scan_camera(pg, live_server)

        expect(pg.locator("#zxing-video-container")).to_be_visible()
        expect(pg.locator("#camera-reader")).to_be_hidden()
        wait_for_video_ready(pg, "#zxing-video")
        _expect_no_camera_error(pg)
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_scan_camera_uses_html5_qrcode_on_touch_devices(live_server, browser, setup_admin):
    """A touch device that is not iOS (Android) -> html5-qrcode engine."""
    ctx = browser.new_context(has_touch=True)
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        _start_scan_camera(pg, live_server)

        expect(pg.locator("#camera-reader")).to_be_visible()
        expect(pg.locator("#zxing-video-container")).to_be_hidden()

        # html5-qrcode injects its own <video> into the container once the
        # stream is live.
        wait_for_video_ready(pg, "#camera-reader video")
        _expect_no_camera_error(pg)
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_scan_camera_denial_on_plain_http_loopback_is_not_an_https_error(
    live_server, browser, setup_admin
):
    """http://127.0.0.1 is a secure context, so a refused camera is a
    permission denial — not the "requires HTTPS" advice a URL-scheme check
    would give."""
    ctx = browser.new_context()
    ctx.add_init_script(
        "navigator.mediaDevices.getUserMedia = () => Promise.reject("
        "Object.assign(new Error('denied'), {name: 'NotAllowedError'}));"
    )
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        assert live_server["url"].startswith("http://")
        _start_scan_camera(pg, live_server)
        assert pg.evaluate("window.isSecureContext") is True

        toasts = pg.locator("#toast-container")
        expect(toasts).to_contain_text("Camera access denied")
        expect(toasts).not_to_contain_text("Camera requires HTTPS")
    finally:
        ctx.close()


def test_manual_entry_shows_toast_feedback(live_server, authed_page):
    """Typed ISBN + Enter surfaces a toast — the result card lands below the
    fold, so without this the submit looks like a silent no-op."""
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")
    authed_page.fill("#isbn-input", "not-an-isbn")
    authed_page.press("#isbn-input", "Enter")
    toast = authed_page.locator("#toast-container > div").first
    expect(toast).to_be_visible(timeout=5_000)
    expect(toast).to_contain_text("Invalid", timeout=5_000)


# A genuinely valid 1x1 JPEG. A file with only the magic bytes would still
# fail to decode, and a broken <img alt=""> can collapse to a zero-size box —
# which is why these tests also assert on count rather than visibility.
_TINY_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRof"
    "Hh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAAB"
    "AAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q=="
)

# htmx processes a swapped-in subtree, so injecting the fragment and calling
# htmx.process reproduces exactly what a real scan does — without needing the
# live Open Library lookup an ISBN scan would require (see this file's
# manual-add docstring for why no e2e scans an ISBN). This runs through CDP,
# not page-side eval, so the strict CSP does not refuse it.
_INJECT = """(html) => {
    const el = document.getElementById('scan-results');
    el.innerHTML = html;
    htmx.process(el);
}"""


def _set_cover_path(data_dir: Path, item_id: int, cover_path: str) -> None:
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        conn.execute("UPDATE items SET cover_path = ? WHERE id = ?", (cover_path, item_id))
        conn.commit()
    finally:
        conn.close()


def test_scan_cover_poll_swaps_in_cover_when_it_lands(live_server, authed_page):
    """#27: the scan card's placeholder polls until the queued cover lands.

    The worker is off in E2E (SHELF_DISABLE_COVER_ENRICH), so the cover
    "landing" is simulated by writing the row between the first render and
    the first poll — which is precisely the race the poller exists to close.
    """
    data_dir = live_server["data_dir"]
    url = live_server["url"]

    item_id = insert_item(data_dir, title="Poll Lands", isbn="9780000007001")

    covers_dir = data_dir / "covers"
    covers_dir.mkdir(parents=True, exist_ok=True)
    # The item's own name: /covers/ serves only `<id>.jpg` for the row whose
    # cover_path names it (Households 1a, T13).
    (covers_dir / f"{item_id}.jpg").write_bytes(_TINY_JPEG)

    # The card as a fresh scan would render it: pending, first poller armed.
    fragment = authed_page.request.get(
        f"{url}/api/items/{item_id}/cover-status?attempt=0"
    ).text()
    assert "data-cover-pending" in fragment

    # The cover lands while the card is on screen.
    _set_cover_path(data_dir, item_id, f"covers/{item_id}.jpg")

    authed_page.goto(f"{url}/scan")
    authed_page.wait_for_load_state("networkidle")
    authed_page.evaluate(_INJECT, fragment)

    expect(
        authed_page.locator(f"#scan-results img[src='/covers/{item_id}.jpg']")
    ).to_have_count(1, timeout=10_000)


def test_scan_cover_poll_settles_after_two_attempts(live_server, authed_page):
    """The poll is bounded: two attempts, then it stops asking."""
    data_dir = live_server["data_dir"]
    url = live_server["url"]

    item_id = insert_item(data_dir, title="Poll Settles", isbn="9780000070029")

    fragment = authed_page.request.get(
        f"{url}/api/items/{item_id}/cover-status?attempt=0"
    ).text()

    authed_page.goto(f"{url}/scan")
    authed_page.wait_for_load_state("networkidle")

    polls = []
    authed_page.on(
        "request",
        lambda r: polls.append(r.url) if "/cover-status" in r.url else None,
    )

    authed_page.evaluate(_INJECT, fragment)

    # No wait_for_function (G21) — Playwright's own polling does the waiting.
    expect(authed_page.locator("#scan-results [data-cover-settled]")).to_have_count(
        1, timeout=15_000
    )

    assert len(polls) == 2, f"expected exactly 2 polls, got {polls}"
    assert (
        authed_page.locator("#scan-results [data-cover-settled]").get_attribute("hx-get")
        is None
    )


# --- T6: the scan card states its own outcome ------------------------------
#
# Both readers of fragments/scan_result.html used to guess: the camera overlay
# in scan.js and the typed/Enter toast in app.js each re-derived the result by
# substring-matching Tailwind class names out of the raw HTML, and pulled the
# title and authors by first-match-in-DOM-order. These pin the replacement —
# `scanCardOutcome()` reading `data-scan-*` — and they need a browser, because
# the thing under test is JavaScript parsing rendered markup.

# The card HTML under test is rendered from the **real** template with fake
# *data* — never hand-written here. `G31`: a stub that authors its own markup
# asserts against itself, so deleting `data-scan-authors` from
# fragments/scan_result.html would not fail a test that wrote the attribute
# itself. Mutation-checked both ways.
def _render_card(**overrides):
    ctx = {
        "status": "added",
        "isbn": "085391163121",
        "title": "Goodfellas",
        "authors": "Martin Scorsese",
        "cover_path": "covers/7.jpg",
        "item_id": 7,
        "source": "tmdb",
        "media_type_label": "DVD / Blu-ray",
        "enrich_status": "no_match",
        "enrich_provider": "TMDb",
        "detect_overrode": False,
        "detect_reason": "",
        "message": "",
    }
    ctx.update(overrides)
    return template_env().get_template("fragments/scan_result.html").render(**ctx)


_OUTCOME = "(html) => { const d = document.createElement('div'); d.innerHTML = html; " \
           "return scanCardOutcome(d.querySelector('.scan-result')); }"


def test_scan_card_outcome_reads_fields_past_a_notice(live_server, authed_page):
    """The §3 contract: a notice in the card must not become the author.

    The old extractor took the first `.text-sm.text-shelf-muted` in DOM order
    as the authors line, so any muted paragraph above it won the slot. This
    card carries two extra paragraphs *below* the authors line, including the
    thin-metadata notice, and every field must still resolve to its own value.
    """
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    card = _render_card()
    assert "Added with title only" in card, "the notice must be in the card under test"
    outcome = authed_page.evaluate(_OUTCOME, card)

    assert outcome["title"] == "Goodfellas"
    assert outcome["authors"] == "Martin Scorsese"
    assert outcome["cover"] == "/covers/7.jpg"
    assert outcome["label"] == "added"
    assert_page_clean(authed_page)


def test_a_success_card_containing_a_notice_still_classifies_ok(live_server, authed_page):
    """A notice inside an *added* card must not flip it to a failure.

    This is the case the old ternary got right only by accident of ordering:
    `ok` matched `bg-shelf-success` and was checked first, so a warning-styled
    element inside a success card was masked rather than handled. Classifying
    on `data-scan-status` makes it structural instead of lucky.
    """
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    outcome = authed_page.evaluate(_OUTCOME, _render_card())

    assert outcome["ok"] is True
    assert outcome["warn"] is False
    assert outcome["status"] == "added"

    # ...and the same card styled with a *background* warning token, which is
    # what would have broken the substring parser outright.
    louder = _render_card().replace(
        'class="text-xs text-shelf-warning mt-1"',
        'class="text-xs bg-shelf-warning/20 text-shelf-warning mt-1"',
    )
    assert "bg-shelf-warning" in louder
    still = authed_page.evaluate(_OUTCOME, louder)
    assert still["ok"] is True, "a bg-shelf-warning notice flipped a success card"
    assert still["warn"] is False
    assert_page_clean(authed_page)


def test_a_duplicate_card_classifies_warn(live_server, authed_page):
    """The warn statuses still classify as warn — the table is not all-ok."""
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    outcome = authed_page.evaluate(_OUTCOME, _render_card(status="duplicate"))

    assert outcome["ok"] is False
    assert outcome["warn"] is True
    assert_page_clean(authed_page)


def test_typed_entry_with_a_warning_styled_notice_toasts_as_success(
    live_server, authed_page
):
    """app.js's copy of the parser, retired in the same task.

    The typed/Enter path has no camera overlay, so it toasts the outcome. Its
    old classifier read `bg-shelf-error` OR `bg-shelf-warning` out of the raw
    card HTML, which meant any warning-styled element inside a successful card
    turned the toast into a failure. Inject a success card carrying exactly
    that and assert the toast is a success.

    The first version of this test called `scanCardOutcome` and rebuilt the
    toast itself, which asserted on the assertion and left `app.js:106-130`
    untested — `G31`'s vacuous pin, caught by the diff review. It now fires
    the real `htmx:afterRequest` on the real form so the handler under test is
    the one that computes the toast.
    """
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    louder = _render_card().replace(
        'class="text-xs text-shelf-warning mt-1"',
        'class="text-xs bg-shelf-warning/20 text-shelf-warning mt-1"',
    )
    assert "bg-shelf-warning" in louder
    authed_page.evaluate(_INJECT, louder)

    card = authed_page.locator("#scan-results > .scan-result").first
    expect(card).to_be_visible()

    # Drive app.js's handler the way an htmx settle does: the real event, on
    # the real form, so `isErr = !outcome.ok` is what decides the toast.
    authed_page.evaluate(
        "() => { const form = document.querySelector("
        "    'form[data-after-request=\"clear-scan-input\"]');"
        " if (!form) throw new Error('scan form not found');"
        " document.body.dispatchEvent(new CustomEvent('htmx:afterRequest',"
        "     {detail: {elt: form, successful: true}})); }"
    )

    toast = authed_page.locator("#toast-container > div").first
    expect(toast).to_be_visible(timeout=5_000)
    expect(toast).to_contain_text("Added: Goodfellas")
    assert "bg-shelf-success" in (toast.get_attribute("class") or "")
    assert_page_clean(authed_page)


# --- T7: Auto in the media-type picker -------------------------------------

def _scan_with_seeded_storage(browser, live_server, setup_admin, storage):
    """Log in through a fresh context with localStorage seeded before paint.

    `G52` — `authed_page` builds its context inside the fixture, so it cannot
    take an `add_init_script`, and a fresh context has no session cookie:
    without the login below, `/scan` redirects to `/login` and the test dies at
    whatever it waited for next, which is never the line that is wrong.
    Mirrors `_login_with_seeded_storage` in tests/e2e/test_browse.py.
    Returns (ctx, page); the caller closes the context.
    """
    import json as _json

    ctx = browser.new_context()
    if storage:
        ctx.add_init_script("\n".join(
            f"localStorage.setItem({_json.dumps(k)}, {_json.dumps(v)});"
            for k, v in storage.items()
        ))
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{live_server['url']}/login")
    pg.fill("input[name=username]", setup_admin["username"])
    pg.fill("input[name=password]", setup_admin["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    return ctx, pg


def test_a_fresh_browser_lands_on_auto(live_server, browser, setup_admin):
    """Auto is the default for a *new* user — nothing in localStorage."""
    ctx, pg = _scan_with_seeded_storage(browser, live_server, setup_admin, {})
    try:
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        expect(pg.locator("#media-type")).to_have_value("auto")
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_a_stored_choice_is_never_migrated_to_auto(live_server, browser, setup_admin):
    """`"book"` is also what someone who scans books deliberately chose.

    Reinterpreting a stored value as "no choice" is guessing at intent; §1's
    barcode rule is what reaches those users instead. This pins that the
    migration was *not* done.
    """
    ctx, pg = _scan_with_seeded_storage(
        browser, live_server, setup_admin, {"shelf_media_type": "book"}
    )
    try:
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        expect(pg.locator("#media-type")).to_have_value("book")
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_a_stale_kids_book_hint_is_normalized_to_book(live_server, browser, setup_admin):
    """`kids_book` left the live vocabulary (T6); a device whose cache still
    holds it from before the retirement must land on `book`, not on a
    now-nonexistent `<option>` that leaves the select showing nothing.

    Pins both halves: the rendered picker *and* that the stored value was
    corrected, not merely reinterpreted for this one load (contrast
    `test_a_stored_choice_is_never_migrated_to_auto`, where `book` is left
    alone because it is still a live, deliberate choice).
    """
    ctx, pg = _scan_with_seeded_storage(
        browser, live_server, setup_admin, {"shelf_media_type": "kids_book"}
    )
    try:
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        expect(pg.locator("#media-type")).to_have_value("book")
        assert pg.evaluate("localStorage.getItem('shelf_media_type')") == "book"
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_the_platform_picker_is_visible_under_auto(live_server, browser, setup_admin):
    """A game can still be *detected* under Auto, and platform comes from here.

    `x-show` only hides the field — scan.js rebuilds FormData from the live
    form, so a hidden picker still submits whatever it last held. Hidden under
    Auto meant filing a wrong platform invisibly, which is worse than a
    missing one because nothing on screen disagrees with it.
    """
    ctx, pg = _scan_with_seeded_storage(browser, live_server, setup_admin, {})
    try:
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        expect(pg.locator("#media-type")).to_have_value("auto")
        expect(pg.locator("#platform")).to_be_visible()

        # ...and still hidden for a media type that has no platform.
        pg.select_option("#media-type", "dvd")
        expect(pg.locator("#platform")).to_be_hidden()

        pg.select_option("#media-type", "video_game")
        expect(pg.locator("#platform")).to_be_visible()
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_auto_does_not_claim_a_book_title_search(live_server, browser, setup_admin):
    """The Open Library helper line asserted a book search under Auto.

    Its guard was `mediaType !== 'video_game' && mediaType !== 'dvd'`, which is
    **true** under `auto` — so a setting meaning "I don't know" announced a
    book search. Auto now has its own arm saying why.
    """
    ctx, pg = _scan_with_seeded_storage(browser, live_server, setup_admin, {})
    try:
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")

        ol = pg.locator("text=Search Open Library for books by title")
        expect(ol).to_be_hidden()
        expect(pg.locator("text=Title search has no barcode to detect from")).to_be_visible()

        pg.select_option("#media-type", "book")
        expect(ol).to_be_visible()
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.firefox
def test_auto_survives_the_camera_formdata_round_trip(live_server, browser, setup_admin):
    """`G8` — media_type must appear exactly once, carrying `auto`.

    The camera path rebuilds FormData from the live form and then `.set()`s
    over individual keys. Starlette's `.get()` returns the *last* duplicate, so
    a second `media_type` entry would silently win.
    """
    ctx, pg = _scan_with_seeded_storage(browser, live_server, setup_admin, {})
    try:
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        values = pg.evaluate(
            "() => { const f = document.querySelector('form[hx-post=\"/api/scan\"]');"
            " return new FormData(f).getAll('media_type'); }"
        )
        assert values == ["auto"], values
        assert_page_clean(pg)
    finally:
        ctx.close()


# --- T9: the stale-hint user, the camera overlay, and the detect notice ----
#
# §1's whole reason to exist: a user whose `shelf_media_type` has said "book"
# in localStorage for months scans a video game UPC, and the item must be
# filed as a game anyway — the product record outranks the dropdown (T1-T4).
# A real e2e scan of a UPC would need a live UPC Item DB call (see the
# `test_manual_add_copy_from_picker` docstring above for why no test in this
# file drives one), so `test_a_stale_book_hint_is_submitted_verbatim_and_the_detector_overrides_it`
# below covers only the browser-reachable half and says so in its own
# docstring; `tests/test_scan_upc_enrichment.py::TestTheProductRecordOutranksTheDropdown`
# covers the half that needs the product record.

def _detected_game_override_reason():
    """The real `detect.py` verdict (and its exact wording) for the T9 §1
    scenario: dropdown hint 'book', but the scanned UPC's product record is
    a video game. Calls the real, pure `detect_media_type` rather than
    hand-writing its reason string, so the fixture card below can't drift
    from production wording.
    """
    from app.services import detect

    detection = detect.detect_media_type(
        "upc", "book", "Super Mario Odyssey", "Software > Video Game Software",
    )
    assert detection.media_type == "video_game", (
        "fixture scenario stopped detecting as a game"
    )
    return detection.reason


def test_a_stale_book_hint_is_submitted_verbatim_and_the_detector_overrides_it(
    live_server, browser, setup_admin
):
    """§1: the exact person who reported the bug — a stored dropdown value
    from six months ago must not become an oracle.

    **This test does not observe the item being filed.** It observes the two
    halves a browser can reach, and the name says so; the stored row is the
    unit suite's job, named below. Do not read a green run here as proof that
    a game was catalogued.

    Browser half (this test, offline):
      - seeds `shelf_media_type='book'` before first paint (G52) and confirms
        the scan form still submits that stale hint **verbatim** — nothing
        client-side ever reinterprets or corrects it, so the fix has to live
        server-side, which is exactly what T1-T4 did;
      - then, using the real `fragments/scan_result.html` template rendered
        with the values `/api/scan` would actually send back for this
        scenario (hint=book, product=a game, detection overrides the hint),
        confirms the page displays the item filed under **Video Game** — not
        Book — even though the media-type select and localStorage still read
        "book".
    Unit half (needs the product record, can't run in a browser without a
    live network call):
      `tests/test_scan_upc_enrichment.py::TestTheProductRecordOutranksTheDropdown::
      test_a_video_game_software_category_routes_to_igdb_whatever_the_hint_said`
      drives the real `/api/scan` route against a mocked UPC Item DB record
      with a wrong hint, and asserts the **stored DB row**'s `media_type` and
      that **IGDB, not TMDb, was queried**.
    """
    reason = _detected_game_override_reason()

    ctx, pg = _scan_with_seeded_storage(
        browser, live_server, setup_admin, {"shelf_media_type": "book"}
    )
    try:
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        expect(pg.locator("#media-type")).to_have_value("book")

        # The stale hint goes out as-is — the browser never corrects it.
        values = pg.evaluate(
            "() => { const f = document.querySelector('form[hx-post=\"/api/scan\"]');"
            " return new FormData(f).getAll('media_type'); }"
        )
        assert values == ["book"], values

        # What /api/scan actually returns for this scenario.
        card = _render_card(
            title="Super Mario Odyssey", authors="Nintendo EPD",
            media_type_label="Video Game", source="igdb",
            enrich_status=None, enrich_provider=None,
            detect_overrode=True, detect_reason=reason,
        )
        # Substring checks here, not `reason in card`: the raw HTML has the
        # reason's apostrophe/angle-bracket HTML-entity-escaped (Jinja
        # autoescape), so only the browser-decoded `to_contain_text` below can
        # match it verbatim.
        assert "Video Game" in card, "fixture card is missing its own data"
        assert "video game software" in card, "fixture card is missing its own data"
        pg.evaluate(_INJECT, card)

        result = pg.locator("#scan-results .scan-result").first
        expect(result).to_contain_text("Video Game via igdb")
        expect(result).to_contain_text(reason)

        # The dropdown itself is untouched by any of this — it is still the
        # stale value the user left behind, exactly as the bug report found it.
        expect(pg.locator("#media-type")).to_have_value("book")
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_an_overridden_media_type_shows_a_detected_notice_on_the_card(
    live_server, authed_page
):
    """§3: an overridden media type must say so on the card, and the line
    must not be mistaken for the authors line by `scanCardOutcome` — the same
    misreading T6 fixed for the enrichment notice, now for the detection
    notice that sits directly below it.
    """
    reason = _detected_game_override_reason()

    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    card = _render_card(
        title="Super Mario Odyssey", authors=None,
        media_type_label="Video Game", source="igdb",
        enrich_status=None, enrich_provider=None,
        detect_overrode=True, detect_reason=reason,
    )
    # Substring, not `reason in card`: Jinja autoescape HTML-entity-escapes
    # the reason's apostrophe/angle-bracket, so only the browser-decoded
    # `to_contain_text` below can match the full string verbatim.
    assert "video game software" in card, "the detect-reason line must be in the card under test"

    authed_page.evaluate(_INJECT, card)
    result = authed_page.locator("#scan-results .scan-result").first
    expect(result).to_contain_text(reason)

    outcome = authed_page.evaluate(_OUTCOME, card)
    assert outcome["title"] == "Super Mario Odyssey"
    assert outcome["authors"] is None, "the detect-reason line got read as the authors line"
    assert_page_clean(authed_page)


def test_camera_overlay_reads_the_right_fields_through_a_real_scan_with_a_notice(
    live_server, browser, setup_admin
):
    """§2: re-assert `scanCardOutcome` end to end, through the real camera
    path — T6 pinned it by calling it directly on synthetic markup; this
    drives the same notice-bearing card through a real `onScan()` call, a
    real `fetch('/api/scan')`, and the real overlay template, so a
    regression in *how the overlay reads its own inputs* (not just in the
    parser function) would be caught here too.

    `/api/scan` is routed to a canned response built from the real
    `fragments/scan_result.html` template (never hand-written — G31), since
    a live UPC Item DB record isn't available offline (see this file's
    `_INJECT` comment).

    `onScan()` itself is invoked via `Alpine.$data()` rather than a real
    barcode decode: there is no existing pattern in this suite for feeding a
    synthetic barcode through the fake camera's video stream, and
    `Alpine.$data(el)` is documented, stable, public Alpine 3 API for
    reaching a component's data from outside a component — not a private
    internal, and not a production testing hook (out of scope for this
    task's file list).
    """
    ctx = browser.new_context(has_touch=True)  # html5-qrcode's <video>, waited on below
    try:
        pg = _login_page(live_server, ctx, setup_admin)

        card = _render_card()  # default: added, Goodfellas, no_match notice
        assert "Added with title only" in card, "the notice must be in the card under test"
        pg.route(
            "**/api/scan",
            lambda route: route.fulfill(body=card, content_type="text/html"),
        )

        _start_scan_camera(pg, live_server)
        wait_for_video_ready(pg, "#camera-reader video")

        pg.evaluate(
            "async (code) => {"
            " const el = document.querySelector('[x-data=\"scanPage\"]');"
            " await Alpine.$data(el).onScan(code);"
            " }",
            "999999999999",
        )

        overlay = pg.locator('[x-show="scanPaused"]')
        expect(overlay).to_be_visible()
        expect(overlay.get_by_test_id("overlay-title")).to_have_text("Goodfellas")
        expect(overlay.locator("p.text-shelf-muted.text-sm.mb-2")).to_have_text(
            "Martin Scorsese"
        )
        expect(overlay.locator("span.rounded-full")).to_have_text("added")

        _expect_no_camera_error(pg)
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_a_cover_less_overlay_result_requests_no_cover(live_server, authed_page):
    """`x-show` hides the element; it does not stop `:src` from evaluating.

    scan.js assigns `cover: null` whenever the card carries no cover, so an
    unguarded binding that built a path from it produced the string
    `/null` and the browser fetched it — a 404 on every camera scan of a
    cover-less result. Alpine removes an attribute bound to `null`, so the
    guarded binding emits no `src` at all.
    """
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    requested = []
    authed_page.on("request", lambda r: requested.append(r.url))

    authed_page.evaluate(
        "() => { const root = document.querySelector('[x-data=\"scanPage\"]');"
        " Alpine.$data(root).scanResult = {ok: true, warn: false, label: 'added',"
        "     title: 'Goodfellas', authors: null, cover: null, isbn: '085391163121'}; }"
    )
    authed_page.wait_for_timeout(250)

    assert not [u for u in requested if u.rstrip("/").endswith("/null")], requested
    assert_page_clean(authed_page)


def test_an_overlay_result_with_a_cover_still_requests_it(live_server, authed_page):
    """The other half of the guard: a present cover binds exactly as before.

    Without this the fix above is equally satisfied by a binding that never
    renders a cover at all.
    """
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    authed_page.evaluate(
        "() => { const root = document.querySelector('[x-data=\"scanPage\"]');"
        " Alpine.$data(root).cameraActive = true;"
        " Alpine.$data(root).scanResult = {ok: true, warn: false, label: 'added',"
        "     title: 'Goodfellas', authors: null, cover: '/covers/7.jpg',"
        "     isbn: '085391163121'}; }"
    )
    cover = authed_page.locator("img[alt=''][src='/covers/7.jpg']")
    expect(cover).to_have_count(1, timeout=5_000)
    assert_page_clean(authed_page)


# --- Issues #42/#44: scan-outcome honesty, the browser leg ------------------
#
# The unit suite already pins every enrich_status branch's *decision*
# (app/services/scan_outcome.py, tests/test_scan_upc_enrichment.py,
# tests/test_scan_isbn.py). What it cannot see is the rendered card in a real,
# CSP-strict browser — whether the new notices render at all without tripping
# the CSP, and, for no_provider specifically, whether the real /api/scan
# route reaches that state end to end rather than a hand-built context. G59
# is not in play here: neither new arm below is `x-show` + `:src` — both are
# plain <p> elements with no Alpine bindings.

def _watch_csp_violations(pg):
    """Console error messages naming a CSP violation, collected from `pg`.

    Call before whatever the test wants to check. Chromium reports a CSP
    violation as a `console` "error" whose text names the refused directive —
    not as a `pageerror` (what `attach_page_guard`/`assert_page_clean`
    already watch) and not as a DOM `securitypolicyviolation` event this
    suite has any existing listener for, so it gets its own collector rather
    than reusing one.
    """
    violations: list[str] = []
    pg.on(
        "console",
        lambda msg: violations.append(msg.text)
        if msg.type == "error" and "Content Security Policy" in msg.text
        else None,
    )
    return violations


def test_a_cd_hinted_upc_scan_files_title_only_with_a_musicbrainz_no_match_notice(
    live_server, authed_page, upc_stub
):
    """#44, then #251, driven for real through `/api/scan` — not a rendered fixture.

    G31 rules out `_render_card(enrich_status="no_match", ...)` here: the
    thing this test has to catch is the scan path *deciding* the state, and a
    hand-built context can't fail when that decision changes. The mutation
    check: make `items_music_scan.route_after_lookup`'s title-only branch
    return `None` (plan issue-251), and the scan falls through to the old
    `no_metadata_provider` card, turning this test red.

    Since #251 a CD asks MusicBrainz by barcode first. Every E2E server points
    MusicBrainz at the shared stub (`SHELF_MUSICBRAINZ_URL`), which does not
    know this barcode, so the answer is a miss and the item is filed under its
    UPC Item DB title with the "no MusicBrainz match" notice.

    Filing under a title needs the product lookup to resolve the barcode — an
    empty UPC Item DB record short-circuits to not_found. `upc_stub`
    (tests/e2e/conftest.py) answers "000000000000" from the recorded
    placeholder record in tests/fixtures/upcitemdb_lookup_000000000000.json —
    title "ORGANIC BLUE CORN TORTILLA CHIPS", category Food/Snacks. That title
    carries no video-game/DVD marker, so `detect_media_type`'s tier 4 keeps
    the scanned "cd" hint exactly as sent (app/services/detect.py).

    TMDb is never asked; neither api.upcitemdb.com nor musicbrainz.org is
    reached by any test on the gate. That the live UPC Item DB still serves
    this record is checked by `make test-contract`, off every gate (#123, G94).
    """
    csp_violations = _watch_csp_violations(authed_page)

    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    authed_page.select_option("#media-type", "cd")
    authed_page.fill("#isbn-input", "000000000000")
    authed_page.press("#isbn-input", "Enter")

    scan_result = authed_page.locator(".scan-result").first
    expect(scan_result).to_contain_text(
        "no MusicBrainz match for this barcode", timeout=20_000
    )
    expect(scan_result).to_contain_text("added")
    expect(scan_result).to_contain_text("CD")

    # The product lookup really went out through the seam. Without this, a
    # future short-circuit that answered without ever looking the product up
    # would pass this test for the wrong reason.
    assert ("/lookup", "000000000000") in upc_stub["requests"]
    # And MusicBrainz was asked for this barcode, through the stub (G141:
    # filter on path and barcode, never the list's total length).
    assert [
        path for path, code in upc_stub["requests"]
        if path.startswith("/musicbrainz/") and code == "000000000000"
    ], upc_stub["requests"]

    assert csp_violations == [], csp_violations
    assert_page_clean(authed_page)


def test_a_rate_limited_upc_lookup_renders_the_quota_card_not_a_bare_miss(
    live_server, authed_page, upc_stub
):
    """#123: a product lookup that 429s must render the quota notice
    *distinctly* from a plain catalog miss and from `no_provider` — the "no
    metadata source for this format" arm. Until #123 the `quota` arm on this
    gate was reachable only when the live UPC Item DB trial quota happened to
    be spent, so it was never actually exercised; the suite merely survived
    it. The sibling test above stubs the *markup* for the ISBN version of
    this because it cannot drive a real 429 out of Open Library or Google
    Books. This one does not need to: `upc_stub` (tests/e2e/conftest.py)
    serves a recorded 429 for barcode "000000000429", so this test drives a
    real rate-limit response through the router, `provider_result.py`'s
    `classify_response`, and the template — nothing here is hand-rendered.
    """
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    # `dvd`, not `cd`: under `cd` the same 429 also lands on the not_found
    # card, because the product lookup sits above the media-type fork — that
    # would only prove the 429 is visible somewhere. `dvd` is the type that
    # *has* a provider (TMDb), so choosing it pins the more informative claim:
    # a spent quota outranks "go ask TMDb", not just "no provider configured".
    authed_page.select_option("#media-type", "dvd")
    authed_page.fill("#isbn-input", "000000000429")
    authed_page.press("#isbn-input", "Enter")

    scan_result = authed_page.locator(".scan-result").first
    expect(scan_result).to_have_attribute("data-scan-status", "not_found")
    expect(scan_result).to_contain_text(
        "A metadata source is rate-limiting us right now"
    )
    expect(scan_result).not_to_contain_text(
        "Shelf has no metadata source for this format yet"
    )
    expect(scan_result).not_to_contain_text("rejected the configured key")

    # Same form, same fields, same submit button — only the notice above it
    # changed.
    form = scan_result.locator("form")
    expect(form).to_have_count(1)
    expect(form.locator("input[name=title]")).to_be_visible()

    assert ("/lookup", "000000000429") in upc_stub["requests"]

    assert_page_clean(authed_page)


def test_the_quota_line_on_an_isbn_not_found_card_leaves_the_manual_form_intact(
    live_server, authed_page
):
    """#42's ISBN not_found quota line, and the contract behind it: "the
    user's options do not change, only the explanation does" — checked by
    asserting the manual-add form is still fully there, not just the
    sentence.

    Driving a genuine 429 out of Open Library/Google Books here is not
    deterministic: nothing in this suite controls when either provider
    actually rate-limits a request, and retrying until one does would trade
    a reliable test for a slow, flaky one. So this test stubs the scenario
    instead of the live call: it renders the *real* template (`_render_card`,
    G31 — never hand-written markup) with exactly the context
    `app/routers/items.py:398` sends for this branch — `status="not_found"`,
    `enrich_status="quota"` — and injects it as `/api/scan`'s real response
    would land in the DOM. `lookup_rate_limited` itself, the flag that
    produces that context, is the unit suite's job
    (`tests/test_scan_isbn.py`); what only a browser can prove is that the
    rendered page shows the rate-limit sentence *and* the same manual-add
    form, with the same fields and submit button, as every other not_found
    card — nothing about the user's options shrinks because the explanation
    changed.
    """
    csp_violations = _watch_csp_violations(authed_page)

    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    card = _render_card(
        status="not_found", isbn="9780000009999", media_type="book",
        message="Not found — add manually below", enrich_status="quota",
        preview_cover=None, locations=[],
    )
    assert "rate-limiting us" in card, "fixture card is missing its own data"
    authed_page.evaluate(_INJECT, card)

    scan_result = authed_page.locator("#scan-results .scan-result").first
    expect(scan_result).to_contain_text(
        "A metadata source is rate-limiting us right now"
    )
    expect(scan_result).to_contain_text("not found")

    # Same form, same fields, same submit button — only the notice above it
    # changed.
    form = scan_result.locator("form")
    expect(form).to_have_count(1)
    expect(form.locator("input[name=title]")).to_be_visible()
    expect(
        form.locator("button[type=submit]", has_text="Add to Collection")
    ).to_be_visible()

    assert csp_violations == [], csp_violations
    assert_page_clean(authed_page)


# --- T3: one toast per typed scan (issue #45) ------------------------------
#
# These three drive a REAL htmx POST through the live server. That is the
# whole point: the #45 double only exists when htmx processes a genuine
# `HX-Trigger` off the response, so an injected card plus a dispatched
# `htmx:afterRequest` (the technique `test_typed_entry_with_a_warning_styled
# _notice_toasts_as_success` uses, correctly, for what it pins) could never
# have seen it. All three stay offline: lend and move resolve an existing row
# through `_find_item_by_barcode`, and the add-mode duplicate check at
# `items.py:360` runs *before* `_lookup_metadata`, so no branch here reaches
# the network.


def _assert_exactly_one_toast(pg, polls: int = 5, gap_ms: int = 100) -> None:
    """`G21` — poll the toast count from Python, and poll it more than once.

    `page.wait_for_function` needs `eval()`, which this app's CSP refuses, so
    it would time out somewhere unrelated instead of failing here. And a
    single immediate count is the assertion that would have missed #45
    entirely: the server's `HX-Trigger` toast and the client's
    `htmx:afterRequest` toast land on different ticks, so whichever arrives
    first satisfies a count taken the moment it appears. Toasts start fading
    at 2700ms and are removed at 3000ms, errors 5 s later (`app.js` `showToast`), so a ~500ms
    window is comfortably inside the lifetime of a legitimate single toast.
    """
    for i in range(polls):
        n = pg.evaluate(
            "() => document.querySelectorAll('#toast-container > div').length"
        )
        assert n == 1, f"expected exactly one toast, saw {n} on poll {i + 1}/{polls}"
        pg.wait_for_timeout(gap_ms)


def _open_scan_in_mode(pg, live_server, mode_label: str):
    """Load /scan and switch to a mode, waiting out the switch's own fetch.

    `setMode()` calls `loadRecentScans()`, which replaces `#scan-results`
    innerHTML from `/api/recent-scans`. The scan form swaps into that same
    container with `hx-swap="afterbegin"`, so a scan submitted before that
    fetch resolves has its result card wiped out from under the assertion.
    """
    pg.goto(f"{live_server['url']}/scan")
    pg.wait_for_load_state("networkidle")
    button = pg.get_by_role("button", name=mode_label, exact=True)
    expect(button).to_be_visible(timeout=5_000)
    with pg.expect_response(lambda r: "/api/recent-scans" in r.url and r.ok):
        button.click()


def test_a_typed_move_scan_raises_exactly_one_toast_naming_the_destination(
    live_server, authed_page
):
    """#45: move used to double-toast, and its server string named the
    destination the card title cannot. One toast now, destination intact."""
    data_dir = live_server["data_dir"]
    dest_id = _insert_location(data_dir, "Toast Destination Shelf")
    insert_item(
        data_dir, title="Toast Move Subject", media_type="book",
        isbn="9780000450012",
    )

    _open_scan_in_mode(authed_page, live_server, "Move")
    authed_page.select_option("#location", str(dest_id))
    authed_page.fill("#isbn-input", "9780000450012")
    authed_page.press("#isbn-input", "Enter")

    toast = authed_page.locator("#toast-container > div").first
    expect(toast).to_be_visible(timeout=10_000)
    expect(toast).to_contain_text("Moved:")
    expect(toast).to_contain_text("Toast Move Subject")
    expect(toast).to_contain_text("Toast Destination Shelf")
    _assert_exactly_one_toast(authed_page)
    assert_page_clean(authed_page)


def test_a_typed_lend_scan_raises_exactly_one_toast_naming_the_borrower(
    live_server, authed_page
):
    """#45: lend used to double-toast, and its server string named the
    borrower the card title cannot. One toast now, borrower intact."""
    data_dir = live_server["data_dir"]
    _insert_borrower(data_dir, "Toast Borrower Bea")
    insert_item(
        data_dir, title="Toast Lend Subject", media_type="book",
        isbn="9780000450029",
    )

    _open_scan_in_mode(authed_page, live_server, "Lend")
    authed_page.select_option(
        "select[name=borrower_id]", label="Toast Borrower Bea"
    )
    authed_page.fill("#isbn-input", "9780000450029")
    authed_page.press("#isbn-input", "Enter")

    toast = authed_page.locator("#toast-container > div").first
    expect(toast).to_be_visible(timeout=10_000)
    expect(toast).to_contain_text("Lent:")
    expect(toast).to_contain_text("Toast Lend Subject")
    expect(toast).to_contain_text("Toast Borrower Bea")
    _assert_exactly_one_toast(authed_page)
    assert_page_clean(authed_page)


@pytest.mark.firefox
def test_a_typed_duplicate_scan_raises_exactly_one_warning_toast(
    live_server, authed_page
):
    """#45's other half: `duplicate` never had a server toast, so the client
    handler is its only one — and it is the side that types it as a warning.
    Offline by construction: `items.py`'s duplicate check runs above
    `_lookup_metadata`, so this branch never reaches a metadata provider."""
    data_dir = live_server["data_dir"]
    insert_item(
        data_dir, title="Toast Duplicate Subject", media_type="book",
        isbn="9780000045003",
    )

    _open_scan_in_mode(authed_page, live_server, "Add")
    authed_page.fill("#isbn-input", "9780000045003")
    authed_page.press("#isbn-input", "Enter")

    toast = authed_page.locator("#toast-container > div").first
    expect(toast).to_be_visible(timeout=10_000)
    expect(toast).to_contain_text("Toast Duplicate Subject")
    assert "bg-shelf-warning" in (toast.get_attribute("class") or "")
    _assert_exactly_one_toast(authed_page)
    assert_page_clean(authed_page)


def test_a_wishlisted_isbn_scanned_in_add_mode_promotes_it(
    live_server, authed_page
):
    """Issue #125 T11: Add mode scanning a wishlisted ISBN answers
    `promoted`, the card shows the "Now owned" detail, and the row is owned
    afterwards — the reporter's Add-mode scenario for the neither-state
    plan."""
    data_dir = live_server["data_dir"]
    item_id = insert_item(
        data_dir, title="Promote On Add Scan Subject", media_type="book",
        isbn="9780000450098", owned=0, wishlisted=True,
    )

    _open_scan_in_mode(authed_page, live_server, "Add")
    authed_page.fill("#isbn-input", "9780000450098")
    with authed_page.expect_response(lambda r: "/api/scan" in r.url and r.ok):
        authed_page.press("#isbn-input", "Enter")

    card = authed_page.locator("#scan-results .scan-result").first
    expect(card).to_have_attribute("data-scan-status", "promoted", timeout=10_000)
    expect(card.locator("[data-scan-detail]")).to_contain_text("Now owned")

    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        row = conn.execute(
            "SELECT owned FROM items WHERE id = ?", (item_id,)
        ).fetchone()
    finally:
        conn.close()
    assert row[0] == 1
    assert_page_clean(authed_page)


# --- T7: every status toasts something (issue #50) -------------------------
#
# T1+T2 replaced app.js's toast extractor with `scanCardToast()`, which reads
# `data-scan-*` attributes exclusively (no CSS-class matching), and floored
# `showToast`'s message to 'Done' when empty/whitespace. Both came out of one
# bug: a `not_found` card toasted `''`, because the old selector
# `.text-shelf-error:not(span)` matched the empty `x-text="copyError"`
# paragraph inside the not_found arm's manual-add form — a hidden element
# that still yields a (blank) textContent (`G51`).
#
# This section pins the fix across 23 statuses: all but the three choice cards
# (board game, film, music), which have their own fragments and test files. So
# a regressed data-scan-* attribute fails here instead of reaching a user as a
# blank toast.
#
# `G31`: every card is rendered from the real template with fake *data*,
# never hand-written here — same discipline as `_render_card` above.


def _render_status_card(status, **overrides):
    ctx = {
        "status": status,
        "isbn": "025192107801",
        "title": "",
        "authors": "",
        "cover_path": "",
        "cover_pending": False,
        "item_id": None,
        "source": "",
        "media_type": "book",
        "media_type_label": "Book",
        "message": "",
        "enrich_status": None,
        "enrich_provider": "",
        "detect_overrode": False,
        "detect_reason": "",
        "locations": [],
        "preview_cover": None,
        "legacy_candidates": [],
        "mode": "add",
        "supplement_rejected": False,
    }
    ctx.update(overrides)
    if status == "periodical_confirm":
        # Its own fragment, not an arm of scan_result.html (G78).
        return template_env().get_template(
            "fragments/periodical_scan_result.html"
        ).render(**ctx)
    return template_env().get_template("fragments/scan_result.html").render(**ctx)


_TOAST = "(html) => { const d = document.createElement('div'); d.innerHTML = html; " \
         "return scanCardToast(d.querySelector('.scan-result')); }"


# Context per status, ported from what app/routers/items.py actually sends —
# the design plan's own evidence for this table.
_STATUS_CASES = {
    "added": dict(title="Dune", authors="Frank Herbert", item_id=7, source="openlibrary"),
    "restored": dict(title="Dune", authors="Frank Herbert", item_id=7, source="openlibrary"),
    "copy_added": dict(title="Dune", authors="Frank Herbert", item_id=7, message="Copy #2 · Office Shelf"),
    "wishlisted": dict(title="Dune", authors="Frank Herbert", item_id=7, source="openlibrary"),
    "duplicate": dict(title="Dune", item_id=7),
    "promoted": dict(title="Dune", item_id=7),
    "checked_out": dict(title="Dune", item_id=7, message="Lent to Bea"),
    "returned": dict(title="Dune", item_id=7, message="Returned from Bea"),
    "moved": dict(title="Dune", item_id=7, message="Office Shelf → Loft Box"),
    "confirmed": dict(title="Dune", item_id=7, message="Confirmed at Office Shelf"),
    "relocated": dict(title="Dune", item_id=7, message="Was at Office Shelf, updated to Loft Box"),
    "elsewhere": dict(title="Dune", item_id=7, message="Copies at Office Shelf and Loft Box; none here."),
    "periodical_confirm": dict(
        candidate={
            "publication_title": "Wired",
            "issn": "1059-1028",
            "barcode_ean": "9771059102003",
        },
        raw_barcode="9771059102003",
        typed={},
        page_owner="1:7:",
        location_id=None,
        notice="",
        mode="add",
    ),
    "found": dict(title="Dune", item_id=7, message="Location: Office Shelf"),
    "marked_read": dict(title="Dune", item_id=7, media_type="dvd", message="Marked as watched",
                        rating_item={"id": 7, "rating": None}),
    "already_checked_out": dict(title="Dune", item_id=7, message="Already lent to Bea"),
    "not_checked_out": dict(title="Dune", item_id=7, message="Not currently checked out"),
    "in_trash": dict(title="Dune", item_id=7, mode="lookup", deleted_at="2026-09-01 10:00:00"),
    "legacy_ambiguous": dict(
        legacy_candidates=[
            {"isbn13": "9780000000026", "isbn10": "0000000002", "title": "Dune", "authors": "Frank Herbert"}
        ],
        message="Older book barcode matches more than one book",
        mode="add",
    ),
    "legacy_incomplete": dict(mode="add", supplement_rejected=False),
    "not_owned": dict(message="Not in your collection"),
    "not_found": dict(message="No metadata found for this barcode", media_type="book"),
    "error": dict(message="Invalid ISBN"),
}

# Per app.js's SCAN_OK_STATUSES.
_OK_STATUSES = {
    "added", "wishlisted", "returned", "confirmed", "marked_read",
    "checked_out", "moved", "found", "relocated", "promoted", "restored",
    "copy_added",
}

# Per app.js's SCAN_INFO_STATUSES — the scan worked and the answer is a
# report, so it is neither a success nor a warning. Kept as its own set
# rather than folded into _OK_STATUSES because the point of the status is
# that three other consumers used to classify it as an *error* (issue #116);
# a two-way split here would not notice that coming back.
_INFO_STATUSES = {"elsewhere", "periodical_confirm"}

# Everything else toasts as a warning.

# What each status's toast must actually SAY — the field the card declares,
# not merely "some text".
#
# Non-emptiness alone is too weak to pin this contract, and `G31` caught it:
# deleting `data-scan-error` from the error arm leaves the toast reading
# "Error" (the badge's `{% else %}` literal, capitalised), which is non-empty
# and correctly typed `warning`, so a non-empty assertion passes against the
# broken template. The defect class here is "the toast says LESS than the card
# beside it" — blank was only its loudest instance; #50 also found `not_owned`
# dropping the barcode and `found` dropping the location. Pinning content is
# what makes all three fail, and what makes a fourth instance impossible to
# ship silently.
_TOAST_MUST_CONTAIN = {
    "added": "Dune",
    "restored": "Restored from Trash",
    "copy_added": "Copy #2 · Office Shelf",
    "wishlisted": "Dune",
    "duplicate": "Dune",
    "promoted": "Dune",
    "checked_out": "Lent to Bea",
    "returned": "Returned from Bea",
    "moved": "Office Shelf \u2192 Loft Box",
    "confirmed": "Confirmed at Office Shelf",
    "relocated": "Was at Office Shelf, updated to Loft Box",
    "elsewhere": "Copies at Office Shelf and Loft Box; none here.",
    "periodical_confirm": "Confirm the issue below",
    "found": "Location: Office Shelf",
    "marked_read": "Watched: Dune",
    "already_checked_out": "Already lent to Bea",
    "not_checked_out": "Not currently checked out",
    "in_trash": "In Trash since 2026-09-01",
    "not_owned": "025192107801",
    "not_found": "025192107801",
    "error": "Invalid ISBN",
    "legacy_ambiguous": "Which book is this?",
    "legacy_incomplete": "five more digits",
}

assert set(_STATUS_CASES) == _OK_STATUSES | _INFO_STATUSES | {
    "duplicate", "already_checked_out", "not_checked_out", "in_trash",
    "not_owned", "not_found", "error", "legacy_ambiguous", "legacy_incomplete",
}, "status table drifted from its 23 statuses"
assert not (_OK_STATUSES & _INFO_STATUSES), "a status is one class or the other"
assert set(_TOAST_MUST_CONTAIN) == set(_STATUS_CASES), (
    "every status case needs the text its toast must carry"
)


@pytest.mark.parametrize("status", sorted(_STATUS_CASES), ids=sorted(_STATUS_CASES))
def test_every_scan_status_toasts_non_empty_text(live_server, authed_page, status):
    """The pin: every status in the router's vocabulary toasts *something*.

    Parametrised over the full 23-status table so a future status — or a
    regressed data-scan-* attribute on an existing one — fails here instead
    of shipping a blank toast."""
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    card = _render_status_card(status, **_STATUS_CASES[status])
    toast = authed_page.evaluate(_TOAST, card)

    assert toast["text"].strip() != "", f"{status} toasted empty text"
    # The card declares this field; the toast must carry it. A toast that
    # degrades to the bare badge label is the #50 defect in a quieter form.
    must = _TOAST_MUST_CONTAIN[status]
    assert must in toast["text"], (
        f"{status} toasted {toast['text']!r}, which does not carry {must!r}"
    )
    if status in _OK_STATUSES:
        expected_type = "success"
    elif status in _INFO_STATUSES:
        expected_type = "info"
    else:
        expected_type = "warning"
    assert toast["type"] == expected_type, (
        f"{status} toasted type {toast['type']!r}, expected {expected_type!r}"
    )
    assert_page_clean(authed_page)


_UNBROKEN = "W" * 126


def _unbroken(value):
    """The same context with every text on the card as one long word."""
    if isinstance(value, dict):
        return {k: v if k in ("id", "isbn13", "barcode_ean") else _unbroken(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_unbroken(v) for v in value]
    return _UNBROKEN if value and isinstance(value, str) else value


def _long_cards():
    keep = {"media_type", "mode", "deleted_at", "source", "raw_barcode", "page_owner"}
    for status, ctx in _STATUS_CASES.items():
        long = {k: v if k in keep else _unbroken(v) for k, v in ctx.items()}
        yield status, _render_status_card(status, isbn=_UNBROKEN, **long)
    get = template_env().get_template
    yield "magazine search", get("fragments/periodical_assisted_results.html").render(
        candidates=[{"title": _UNBROKEN, "publisher": _UNBROKEN, "google_volume_id": "v"}], raw_barcode="977")
    yield "film choice", get("fragments/dvd_search_results.html").render(
        from_scan=True, status="film_choice", fallback_title=_UNBROKEN,
        results=[{"title": _UNBROKEN, "kind": "movie", "tmdb_id": 1}])
    yield "no film", get("fragments/dvd_search_results.html").render(query=_UNBROKEN)


def test_no_scan_card_widens_a_phone_page(live_server, authed_page):
    """One word of 126 letters, in every text a card can show."""
    page = authed_page
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{live_server['url']}/scan")
    page.wait_for_load_state("networkidle")
    wide = {}
    for name, card in _long_cards():
        over = page.evaluate("""(html) => {
            const list = document.querySelector('#scan-results');
            list.innerHTML = html;
            const root = document.documentElement;
            return [root.scrollWidth - root.clientWidth, list.textContent.includes('W'.repeat(126))];
        }""", card)
        # Only the older barcode's question shows no text of the reader's or a provider's.
        assert over[1] or name == "legacy_incomplete", name
        if over[0] > 0:
            wide[name] = over[0]
    assert wide == {}


_MOVED_DETAIL = "Office Shelf \u2192 Loft Box"


def _moved_toast_text(pg, title):
    """The toast text for a real `moved` card with this title (G31: real template)."""
    card = _render_status_card("moved", title=title, message=_MOVED_DETAIL)
    return pg.evaluate(_TOAST, card)["text"]


def test_a_title_over_80_characters_is_cut_to_79_plus_an_ellipsis(
    live_server, authed_page
):
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    at_limit = "a" * 80
    assert _moved_toast_text(authed_page, at_limit).endswith(
        ": " + at_limit + " \u2014 " + _MOVED_DETAIL
    )
    over = "a" * 81
    assert _moved_toast_text(authed_page, over).endswith(
        ": " + "a" * 79 + "\u2026 \u2014 " + _MOVED_DETAIL
    )
    # The cut ends on a letter, not on a space left hanging before the dots.
    spaced = "a" * 78 + " " + "b" * 10
    assert _moved_toast_text(authed_page, spaced).endswith(
        ": " + "a" * 78 + "\u2026 \u2014 " + _MOVED_DETAIL
    )
    assert_page_clean(authed_page)


def test_a_cut_title_never_splits_an_emoji(live_server, authed_page):
    """An emoji is two UTF-16 code units; a plain slice would cut one in half."""
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    text = _moved_toast_text(authed_page, "\U0001F600" * 100)
    assert text.endswith(": " + "\U0001F600" * 79 + "\u2026 \u2014 " + _MOVED_DETAIL)
    assert_page_clean(authed_page)


def test_a_1500_character_title_leaves_the_status_and_the_whole_detail(
    live_server, authed_page
):
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    title = "Word " * 300
    card = _render_status_card("moved", title=title, message=_MOVED_DETAIL)
    text = authed_page.evaluate(_TOAST, card)["text"]
    assert text.startswith("Moved: Word Word")
    assert text.endswith("\u2026 \u2014 " + _MOVED_DETAIL)
    assert len(text) < 140

    # The camera overlay reads the outcome, and it still gets the whole title.
    outcome = authed_page.evaluate(_OUTCOME, card)
    assert outcome["title"] == title.strip()
    assert len(outcome["title"]) == 1499
    assert_page_clean(authed_page)


def test_a_long_scan_error_line_is_not_cut(live_server, authed_page):
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    long_error = "Could not read this barcode because " + "x " * 200
    card = _render_status_card("error", message=long_error)
    text = authed_page.evaluate(_TOAST, card)["text"]
    assert text == long_error.strip()
    assert_page_clean(authed_page)


def test_a_1500_character_unbroken_title_fits_a_phone_screen(
    browser, live_server, setup_admin
):
    """G195: measure the painted box, with a title that has no break points.
    G42: wait for the toast to be visible before reading its rect."""
    ctx = browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    )
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        card = _render_status_card("moved", title="W" * 1500, message=_MOVED_DETAIL)
        pg.evaluate(
            "(html) => { const d = document.createElement('div'); d.innerHTML = html; "
            "const t = scanCardToast(d.querySelector('.scan-result')); "
            "showToast(t.text, t.type); }",
            card,
        )
        toast = pg.locator("#toast-container > div").first
        expect(toast).to_be_visible()
        expect(toast).to_contain_text(_MOVED_DETAIL)
        box = toast.bounding_box()
        assert box["x"] >= 0 and box["y"] >= 0, box
        assert box["x"] + box["width"] <= 390, box
        assert box["y"] + box["height"] <= 844, box
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_the_elsewhere_status_is_never_rendered_as_a_failure(
    live_server, authed_page
):
    """Issue #116's own repro, in the three places the parametrised test above
    cannot reach.

    `elsewhere` reports that a scan succeeded and the copy lives somewhere
    else. Four consumers classify a scan status and three of them treat an
    unlisted one as an ERROR: app.js's outcome tables (covered above), the
    camera overlay's `:class` ternary in scan.html, and the persisted history
    row in fragments/recent_scans.html. A status added to the card alone would
    show the user a successful scan in red, three ways, and the history row
    would keep showing it in red forever.

    The overlay and the history row are asserted against template source
    rather than a live render: the overlay only exists while the camera is
    open, and the history row needs a persisted scan_log write. Both are class
    strings, which is what the acceptance is about — the classification, not
    the word.
    """
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    # 1. app.js classifies it as info — neither ok nor warn.
    card = _render_status_card("elsewhere", **_STATUS_CASES["elsewhere"])
    outcome = authed_page.evaluate(
        "(html) => { const d = document.createElement('div'); d.innerHTML = html; "
        "return scanCardOutcome(d.querySelector('.scan-result')); }",
        card,
    )
    assert outcome["info"] is True
    assert outcome["ok"] is False and outcome["warn"] is False

    # 2. The card itself wears the neutral badge, not a warning or an error.
    assert "bg-blue-500/20 text-blue-400" in card
    assert "bg-shelf-error" not in card
    assert "bg-shelf-warning" not in card
    assert "data-scan-error" not in card

    # 3. The camera overlay has an info arm ahead of its red fallback.
    overlay = (Path(__file__).resolve().parents[2]
               / "app" / "templates" / "scan.html").read_text()
    info_arm = overlay.index("scanResult.info")
    error_arm = overlay.index("bg-shelf-error/30 text-shelf-error")
    assert info_arm < error_arm, "the info arm must precede the red fallback"

    # 4. The persisted history row is blue, not the {% else %} error colour.
    history = (Path(__file__).resolve().parents[2] / "app" / "templates"
               / "fragments" / "recent_scans.html").read_text()
    blue_arm = [l for l in history.splitlines() if "bg-blue-500/20" in l]
    assert len(blue_arm) == 1 and "'elsewhere'" in blue_arm[0]

    assert_page_clean(authed_page)


def test_the_legacy_incomplete_status_is_never_rendered_as_a_failure(
    live_server, authed_page
):
    """Issue #90 T3: a sibling of `test_the_elsewhere_status_is_never_rendered_
    as_a_failure` above, for the other status this task adds to app.js's
    warn table. A bare legacy UPC without its five-digit supplement is a
    warning asking for more input, not an error — `outcome.warn` must be
    true and `outcome.ok`/`outcome.info` false, and the card itself must
    wear the warning colour, never the error one."""
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    card = _render_status_card("legacy_incomplete", **_STATUS_CASES["legacy_incomplete"])
    outcome = authed_page.evaluate(_OUTCOME, card)

    assert outcome["warn"] is True
    assert outcome["ok"] is False and outcome["info"] is False

    assert "bg-shelf-warning/20" in card
    assert "bg-shelf-error" not in card
    assert "data-scan-error" not in card

    assert_page_clean(authed_page)


def test_inventory_on_a_multi_copy_item_at_a_shelf_holding_none_reports_and_writes_nothing(
    live_server, authed_page
):
    """#116 T10, driven for real through `/api/scan` rather than a rendered
    fixture (unlike `test_the_elsewhere_status_is_never_rendered_as_a_failure`
    above, which pins the card/overlay/history classification against
    hand-supplied context). A two-copy item scanned at a shelf holding
    neither copy must render the `elsewhere` card *and* leave both copies
    exactly where they were — the destructive half of #116 that
    `tests/test_scan_modes.py::test_a_multi_copy_item_reports_rather_than_moving`
    pins at the database layer. This test proves the same thing from the
    browser side: reload the item page and confirm both original locations
    are still shown, rather than trusting the card's message alone.
    """
    data_dir = live_server["data_dir"]

    office = _insert_location(data_dir, "Elsewhere Office")
    loft = _insert_location(data_dir, "Elsewhere Loft")
    hall = _insert_location(data_dir, "Elsewhere Hall")

    item_id = insert_item(
        data_dir, title="Elsewhere Copies Book", media_type="book",
        isbn="9780000116017", location_id=office,
    )

    from app.services.item_copies import insert_copy
    with household.household_scope(1), get_db(data_dir / "shelf.db") as conn:
        insert_copy(conn, {"item_id": item_id, "copy_number": 1,
                            "location_id": office, "is_primary": 1})
        insert_copy(conn, {"item_id": item_id, "copy_number": 2,
                            "location_id": loft, "is_primary": 0})

    _open_scan_in_mode(authed_page, live_server, "Inventory")
    authed_page.select_option("#location", str(hall))
    authed_page.fill("#isbn-input", "9780000116017")
    authed_page.press("#isbn-input", "Enter")

    scan_result = authed_page.locator(".scan-result").first
    expect(scan_result).to_contain_text(
        "Copies at Elsewhere Office and Elsewhere Loft; none here.",
        timeout=10_000,
    )
    assert scan_result.get_attribute("data-scan-status") == "elsewhere"
    assert scan_result.locator("[data-scan-detail]").count() == 1
    assert scan_result.locator("[data-scan-error]").count() == 0
    badge = scan_result.locator("[data-scan-badge]")
    assert "bg-blue-500/20 text-blue-400" in (badge.get_attribute("class") or "")
    expect(badge).to_contain_text("elsewhere")

    # The point: reload the item page and confirm nothing moved. Reading
    # only the card's message would not catch a write that happened anyway.
    authed_page.goto(f"{live_server['url']}/item/{item_id}")
    authed_page.wait_for_load_state("networkidle")
    # Scoped to the copy rows' own location links, not the block's whole
    # text. Since the copies surface landed, the block also renders an
    # Add-copy <select> listing *every* location, so "Elsewhere Hall" appears
    # inside it as an <option> whether or not anything moved there — a bare
    # `not_to_contain_text` over the container is green only until a control
    # inside it legitimately names the value the pin excludes.
    copies_block = authed_page.locator("#item-copies")
    linked = copies_block.locator("a").all_text_contents()
    assert "Elsewhere Office" in linked
    assert "Elsewhere Loft" in linked
    assert "Elsewhere Hall" not in linked, (
        "the scan must not have moved a copy to the audited shelf"
    )

    assert_page_clean(authed_page)


def test_a_not_found_card_toasts_the_barcode_not_the_copy_error_slot(
    live_server, authed_page
):
    """#50's own repro. The not_found arm's manual-add form carries an empty
    `x-show="copyError"` paragraph — the exact element the old CSS-class
    selector matched and toasted blank. Confirm it's genuinely present in the
    rendered card (otherwise this isn't exercising the bug), then assert the
    toast reads the barcode instead of that slot."""
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    card = _render_status_card("not_found", **_STATUS_CASES["not_found"])
    assert 'x-show="copyError"' in card, (
        "the empty copyError paragraph must be in the card under test"
    )

    toast = authed_page.evaluate(_TOAST, card)
    assert toast["text"] != ""
    assert "025192107801" in toast["text"]
    assert_page_clean(authed_page)


def test_a_not_owned_card_toasts_the_barcode(live_server, authed_page):
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    card = _render_status_card("not_owned", **_STATUS_CASES["not_owned"])
    toast = authed_page.evaluate(_TOAST, card)

    assert "025192107801" in toast["text"]
    assert_page_clean(authed_page)


def test_a_lookup_found_card_toasts_the_location(live_server, authed_page):
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    card = _render_status_card("found", **_STATUS_CASES["found"])
    toast = authed_page.evaluate(_TOAST, card)

    assert "Location:" in toast["text"]
    assert "Office Shelf" in toast["text"]
    assert_page_clean(authed_page)


def test_an_empty_toast_message_still_renders_text(live_server, authed_page):
    """T2's own pin, independent of any card: `showToast('')` must not render
    a blank pill. Deliberately end-to-end (`G51`) — the point is what lands
    in the live DOM, not a return value."""
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    authed_page.evaluate("() => showToast('', 'success')")

    toast = authed_page.locator("#toast-container > div").first
    expect(toast).to_be_visible(timeout=5_000)
    assert (toast.text_content() or "").strip() != ""
    assert_page_clean(authed_page)


# ---------------------------------------------------------------------------
# The manual entry panel (#120)
# ---------------------------------------------------------------------------


def _login_seeding_scan_mode(browser, live_server, setup_admin, mode, path):
    """Log in through a fresh context with the scan mode seeded before first
    paint, then land on `path`.

    G52: `add_init_script` must run before the very first navigation, and
    `authed_page` builds its context inside the fixture, so it cannot be used
    — a fresh context has no session cookie and every authenticated page just
    redirects to /login. Mirrors `authed_page`'s login sequence. The caller
    owns closing the context.
    """
    import json as _json

    ctx = browser.new_context()
    ctx.add_init_script(
        "localStorage.setItem('shelf_scan_mode', %s);" % _json.dumps(mode)
    )
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{live_server['url']}/login")
    pg.fill("input[name=username]", setup_admin["username"])
    pg.fill("input[name=password]", setup_admin["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    pg.goto(f"{live_server['url']}{path}")
    return ctx, pg


def test_deep_link_opens_the_panel_even_from_a_lookup_mode(
    browser, live_server, setup_admin
):
    """R1: `mode` is restored from localStorage, and six of the eight modes
    hide the panel *and its only toggle*. Without the normalization in
    scanPage.init, every returning user whose last mode was Lookup follows
    Home's "Add by hand" link and sees nothing change.

    The key is `shelf_scan_mode`, with underscores — hyphenated, this seeds
    nothing and the test passes vacuously.
    """
    ctx, pg = _login_seeding_scan_mode(
        browser, live_server, setup_admin, "lookup", "/scan?add=manual"
    )
    try:
        expect(pg.locator('[data-manual-host="panel"]')).to_be_visible(timeout=10_000)
        assert pg.evaluate("localStorage.getItem('shelf_scan_mode')") == "add"
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_deep_link_preserves_a_seeded_wishlist_mode(browser, live_server, setup_admin):
    """The normalization must not move someone off wishlist mode: wishlist
    already shows the panel, and arriving by deep link is not a request to
    start adding to the shelf instead."""
    ctx, pg = _login_seeding_scan_mode(
        browser, live_server, setup_admin, "wishlist", "/scan?add=manual"
    )
    try:
        expect(pg.locator('[data-manual-host="panel"]')).to_be_visible(timeout=10_000)
        assert pg.evaluate("localStorage.getItem('shelf_scan_mode')") == "wishlist"
        assert_page_clean(pg)
    finally:
        ctx.close()


def _panel_with_seeded_media_type(browser, live_server, setup_admin, stored):
    """Log in through a fresh context with `shelf_media_type` seeded before
    first paint, then open the manual panel.

    G52 again: `add_init_script` has to be registered on the context before
    the very first navigation, so `authed_page` cannot carry it. The caller
    owns closing the context.
    """
    import json as _json

    ctx = browser.new_context()
    if stored is not None:
        ctx.add_init_script(
            "localStorage.setItem('shelf_media_type', %s);" % _json.dumps(stored)
        )
    pg = _login_page(live_server, ctx, setup_admin)
    pg.goto(f"{live_server['url']}/scan?add=manual")
    expect(pg.locator('[data-manual-host="panel"]')).to_be_visible(timeout=10_000)
    return ctx, pg


def test_the_panel_opens_on_the_pages_persisted_media_type(
    browser, live_server, setup_admin
):
    """B2: the panel is a *nested* Alpine component, so it shadows the Scan
    page's `mediaType` and inherits nothing from it. Reading only its own
    <select> in init() recovers what the server marked selected, which
    without `?from=` is the first option — Book. A user whose page has said
    DVD for months opened Add by hand, saw Book, submitted without touching
    it and stored a Book.

    Asserts the *stored* type, not just the control: the visible default is
    only a symptom, the wrong row is the defect.
    """
    ctx, pg = _panel_with_seeded_media_type(
        browser, live_server, setup_admin, "dvd"
    )
    try:
        expect(pg.locator("#media-type")).to_have_value("dvd")
        expect(pg.locator("#manual-media-type")).to_have_value("dvd")

        title = "Panel Seeded Type Nebula Atlas"
        base = pg.locator("#scan-results .scan-result").count()
        panel = pg.locator('[data-manual-host="panel"]')
        panel.locator('input[name="title"]').fill(title)
        with pg.expect_response(lambda r: "/api/items/manual" in r.url and r.ok):
            panel.locator('button[type="submit"]').click()

        expect(pg.locator("#scan-results .scan-result")).to_have_count(
            base + 1, timeout=10_000
        )
        added_card = pg.locator("#scan-results .scan-result").first
        expect(added_card).to_have_attribute("data-scan-status", "added")

        with pg.expect_navigation():
            added_card.locator("[data-scan-title] a").click()
        type_row = pg.get_by_text("Type:", exact=True).locator("xpath=..")
        expect(type_row).to_contain_text("DVD")
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_the_panel_falls_back_to_book_when_the_page_is_on_auto(
    browser, live_server, setup_admin
):
    """`auto` means "detect it from the barcode", and the panel has no
    barcode to detect from — so it is not an answer the panel can take, and
    the fallback stays Book. Pinned because the fix for B2 could just as
    easily have copied `auto` across and offered a type the select does not
    even carry."""
    ctx, pg = _panel_with_seeded_media_type(
        browser, live_server, setup_admin, "auto"
    )
    try:
        expect(pg.locator("#media-type")).to_have_value("auto")
        expect(pg.locator("#manual-media-type")).to_have_value("book")
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_a_from_prefill_outranks_the_pages_persisted_media_type(
    browser, live_server, setup_admin
):
    """Precedence, in one walk: the page says DVD, the panel opens on DVD,
    the user files a video game, and re-opening the panel with `?from=` that
    item shows *its* type rather than the page's. A server prefill is an
    explicit answer about this item; the stored value is only a standing
    preference."""
    ctx, pg = _panel_with_seeded_media_type(
        browser, live_server, setup_admin, "dvd"
    )
    try:
        expect(pg.locator("#manual-media-type")).to_have_value("dvd")

        title = "Panel From Prefill Nebula Atlas"
        base = pg.locator("#scan-results .scan-result").count()
        panel = pg.locator('[data-manual-host="panel"]')
        panel.locator('input[name="title"]').fill(title)
        pg.select_option("#manual-media-type", "video_game")
        with pg.expect_response(lambda r: "/api/items/manual" in r.url and r.ok):
            panel.locator('button[type="submit"]').click()

        expect(pg.locator("#scan-results .scan-result")).to_have_count(
            base + 1, timeout=10_000
        )
        added_card = pg.locator("#scan-results .scan-result").first
        expect(added_card).to_have_attribute("data-scan-status", "added")
        href = added_card.locator("[data-scan-title] a").get_attribute("href")
        item_id = href.rstrip("/").rsplit("/", 1)[-1]

        pg.goto(f"{live_server['url']}/scan?add=manual&from={item_id}")
        expect(pg.locator('[data-manual-host="panel"]')).to_be_visible(timeout=10_000)
        # localStorage still says DVD; the prefill still wins.
        expect(pg.locator("#media-type")).to_have_value("dvd")
        expect(pg.locator("#manual-media-type")).to_have_value("video_game")
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_a_hidden_platform_select_is_not_submitted(authed_page, live_server):
    """R2: x-show only sets display:none, and a hidden <select> is still a
    successful control that posts its value. manual_add reads `platform`
    unconditionally and item_write validates only that the key exists, never
    that the media type is video_game — so without :disabled, choosing
    PlayStation 5 and switching to DVD stores `ps5` on the DVD row."""
    pg = authed_page
    pg.goto(f"{live_server['url']}/scan?add=manual")
    expect(pg.locator('[data-manual-host="panel"]')).to_be_visible(timeout=10_000)

    pg.select_option("#manual-media-type", "video_game")
    expect(pg.locator('[data-manual-host="panel"] select[name=platform]')).to_be_visible()
    pg.select_option('[data-manual-host="panel"] select[name=platform]', "ps5")

    pg.select_option("#manual-media-type", "dvd")
    expect(
        pg.locator('[data-manual-host="panel"] select[name=platform]')
    ).to_be_hidden()
    # The data half, not the visual one: a disabled control is not submitted.
    assert pg.eval_on_selector(
        '[data-manual-host="panel"] select[name=platform]', "el => el.disabled"
    ) is True
    assert_page_clean(pg)


def test_the_panel_and_the_cards_do_not_reach_into_each_other(
    authed_page, live_server
):
    """R3: manualAddForm is mounted by the panel *and* by every not_found
    card, and several cards can sit on one page at once. Unguarded, the
    panel's window listener would mutate every card's form and its dataset
    read would throw inside each card's init(), killing every copy picker."""
    pg = authed_page
    pg.goto(f"{live_server['url']}/scan?add=manual")
    expect(pg.locator('[data-manual-host="panel"]')).to_be_visible(timeout=10_000)

    # #scan-results loads recent scans on page load, so count from a
    # baseline rather than from zero.
    pg.wait_for_load_state("networkidle")
    base = pg.locator(".scan-result").count()

    # Two not_found cards, from the same offline-deterministic non-match —
    # 999999999120 is a `upc_stub` key answering the recorded 400 (#123).
    # A barcode of this test's own: 999999999999 is filed as "Copied Movie"
    # by test_manual_add_copy_from_picker, so reusing it makes this pass or fail
    # on suite order — the second scan would return a duplicate card, which
    # carries no manual form and no copy picker at all.
    barcode = "999999999120"
    pg.select_option("#media-type", "dvd")
    for added in (1, 2):
        pg.fill("#isbn-input", barcode)
        pg.press("#isbn-input", "Enter")
        expect(pg.locator(".scan-result")).to_have_count(base + added, timeout=20_000)

    # Assert the shape rather than trusting it: a duplicate or error card
    # would satisfy the count above and silently defeat the rest.
    expect(pg.locator('.scan-result[data-scan-status="not_found"]')).to_have_count(2)

    # Every card's copy picker initialised — an unguarded JSON.parse in init()
    # would have thrown before this input was reachable. Only the two
    # not_found cards carry one; the recent-scan rows are status cards.
    pickers = pg.locator('.scan-result input[placeholder^="Copy from"]')
    expect(pickers).to_have_count(2)

    pg.evaluate(
        "window.dispatchEvent(new CustomEvent('shelf:manual-add',"
        " {detail: {title: 'Only The Panel', media_type: 'book'}}))"
    )

    panel_title = pg.locator('[data-manual-host="panel"] input[name=title]')
    expect(panel_title).to_have_value("Only The Panel")
    card_titles = pg.locator('.scan-result input[name="title"]')
    assert card_titles.count() == 2
    for i in range(card_titles.count()):
        assert (card_titles.nth(i).input_value() or "") == ""

    assert_page_clean(pg)


@pytest.mark.parametrize(
    "context_kwargs,label",
    [
        pytest.param(
            {"viewport": {"width": 1280, "height": 800}}, "desktop", id="desktop", marks=pytest.mark.firefox
        ),
        pytest.param(
            {
                "viewport": {"width": 390, "height": 844},
                "is_mobile": True,
                "has_touch": True,
            },
            "mobile",
            id="mobile",
        ),
    ],
)
def test_a_typed_title_walks_manual_add_through_to_the_item_page(
    browser, live_server, setup_admin, context_kwargs, label
):
    """#120's E2E contract: type a title that fails ISBN check-digit
    validation, open the manual panel from the resulting error card's
    "Add it by hand" button (data-manual-add), pick a media type, submit, and
    land on an added card whose item page shows the type chosen.

    Run at desktop (1280x800) and a real mobile context (390x844,
    is_mobile + touch, per a real device rather than merely resizing
    authed_page — the fallback `set_viewport_size` used at test_nav.py:236):
    the mobile nav is a different component and the panel's two-column
    grids wrap differently there, so both are real coverage, not a repeat.
    """
    ctx = browser.new_context(**context_kwargs)
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        title = f"Manual Add Walk Nebula Atlas ({label})"
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")

        # #scan-results loads recent scans on page load, and other tests in
        # this session have left rows in it — count from a baseline, never
        # from zero (see test_the_panel_and_the_cards_do_not_reach_into_
        # each_other above).
        base = pg.locator("#scan-results .scan-result").count()

        # A title fails the ISBN check digit and lands in the same "error"
        # arm a mistyped barcode does (items.py's `pair is None` branch),
        # which is what offers the manual-add button (#120).
        pg.fill("#isbn-input", title)
        with pg.expect_response(lambda r: "/api/scan" in r.url and r.ok):
            pg.press("#isbn-input", "Enter")
        expect(pg.locator("#scan-results .scan-result")).to_have_count(
            base + 1, timeout=10_000
        )

        error_card = pg.locator("#scan-results .scan-result").first
        expect(error_card).to_have_attribute("data-scan-status", "error")
        manual_btn = error_card.locator("[data-manual-add]")
        expect(manual_btn).to_have_attribute("data-manual-add-title", title)

        # No request in flight from this click — it only flips Alpine state
        # and dispatches shelf:manual-add.
        manual_btn.click()

        panel = pg.locator('[data-manual-host="panel"]')
        expect(panel).to_be_visible(timeout=10_000)
        panel_title = panel.locator('input[name="title"]')
        expect(panel_title).to_have_value(title)

        # No `auto` option on the panel's media type — it is the user's
        # choice to make, not a detection to defer.
        pg.select_option("#manual-media-type", "magazine")
        # Magazine opens the form for an issue, with the same text as its publication.
        expect(pg.locator('[name="publication_title"]')).to_have_value(title)
        pg.get_by_role("button", name="Add it without a publication").click()

        submit_btn = panel.get_by_role("button", name="Add to Collection")
        with pg.expect_response(lambda r: "/api/items/manual" in r.url and r.ok):
            submit_btn.click()

        expect(pg.locator("#scan-results .scan-result")).to_have_count(
            base + 2, timeout=10_000
        )
        added_card = pg.locator("#scan-results .scan-result").first
        # Assert the card's own status, never a bare count — a duplicate or
        # error card would satisfy the count above just as well.
        expect(added_card).to_have_attribute("data-scan-status", "added")
        expect(added_card).to_contain_text(title)

        title_link = added_card.locator("[data-scan-title] a")
        expect(title_link).to_be_visible()
        with pg.expect_navigation():
            title_link.click()

        expect(pg.locator("h1")).to_contain_text(title)
        # The row's own <div>, reached from its label rather than from a
        # six-class Tailwind chain that any restyle would break.
        type_row = pg.get_by_text("Type:", exact=True).locator("xpath=..")
        expect(type_row).to_contain_text("Magazine")

        assert_page_clean(pg)
    finally:
        ctx.close()


# --- Issue #90 T3: client consumers of the new `legacy_incomplete` status --


def test_a_typed_bare_legacy_upc_asks_for_the_five_digits(live_server, authed_page):
    """Add mode, typed path: a bare legacy Scholastic UPC with no supplement
    renders the `legacy_incomplete` card asking for the five digits, entirely
    from the router's own logic — the check runs before any lookup, so
    nothing leaves the machine and no stub is needed."""
    _open_scan_in_mode(authed_page, live_server, "Add")

    authed_page.fill("#isbn-input", "078073003501")
    with authed_page.expect_response(lambda r: "/api/scan" in r.url and r.ok):
        authed_page.press("#isbn-input", "Enter")

    expect(
        authed_page.locator(
            '[data-scan-status="legacy_incomplete"] input[name="legacy_supplement"]'
        )
    ).to_be_visible()
    assert_page_clean(authed_page)


def test_camera_scan_of_a_bare_legacy_upc_stops_the_scanner_for_the_five_digits(
    live_server, browser, setup_admin
):
    """Add mode, camera path: the same bare legacy UPC through a real
    `onScan()` call must stop the scanner and drop the camera overlay so the
    five-digit card underneath is the thing the user acts on next — the
    `legacy_incomplete` half of the check T2 added for `legacy_ambiguous`.

    `cameraActive`/`scanner` are read back with `page.evaluate` polled from
    Python rather than `page.wait_for_function` (G21: that needs `eval()`,
    which this app's CSP refuses).
    """
    ctx = browser.new_context(has_touch=True)  # html5-qrcode's <video>, waited on below
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        _start_scan_camera(pg, live_server)
        wait_for_video_ready(pg, "#camera-reader video")

        pg.evaluate(
            "async (code) => {"
            " const el = document.querySelector('[x-data=\"scanPage\"]');"
            " await Alpine.$data(el).onScan(code);"
            " }",
            "078073003501",
        )

        def _state():
            return pg.evaluate(
                "() => { const el = document.querySelector('[x-data=\"scanPage\"]');"
                " const d = Alpine.$data(el);"
                " return {cameraActive: d.cameraActive, scanner: !!d.scanner}; }"
            )

        deadline = time.monotonic() + 10
        state = _state()
        while (state["cameraActive"] or state["scanner"]) and time.monotonic() < deadline:
            pg.wait_for_timeout(100)
            state = _state()

        assert state["cameraActive"] is False
        assert state["scanner"] is False

        expect(
            pg.locator(
                '#scan-results [data-scan-status="legacy_incomplete"] '
                'input[name="legacy_supplement"]'
            )
        ).to_be_visible()

        toast = pg.locator("#toast-container div")
        expect(toast.first).to_be_visible()
        expect(toast.first).to_contain_text("five digits")

        _expect_no_camera_error(pg)
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_look_it_up_refuses_an_empty_supplement_without_posting(
    live_server, authed_page
):
    """diff-review codex B2: the five-digit field carries `required`.

    `pattern` does not reject an *empty* value, so before this the
    submit button posted an untouched field and the identical card came back
    with nothing to say — a click that looks like a no-op. The browser must
    refuse it instead, which means no second request leaves the page.
    """
    _open_scan_in_mode(authed_page, live_server, "Add")

    authed_page.fill("#isbn-input", "078073003501")
    with authed_page.expect_response(lambda r: "/api/scan" in r.url and r.ok):
        authed_page.press("#isbn-input", "Enter")

    card = authed_page.locator('[data-scan-status="legacy_incomplete"]')
    expect(card.locator('input[name="legacy_supplement"]')).to_be_visible()

    # G83: this click is supposed to fire nothing, so there is no waiter to
    # arm — count requests instead and let the expect() calls auto-retry.
    posts = []
    authed_page.on("request", lambda r: posts.append(r.url) if "/api/scan" in r.url else None)

    card.get_by_role("button", name="Look it up").click()
    authed_page.wait_for_timeout(500)

    assert posts == [], f"empty supplement still posted: {posts}"
    expect(card.locator('input[name="legacy_supplement"]')).to_be_visible()
    assert authed_page.evaluate(
        "() => document.querySelector('input[name=\"legacy_supplement\"]')"
        ".checkValidity()"
    ) is False
    assert_page_clean(authed_page)


def test_an_unproved_older_book_is_confirmed_with_add(live_server, authed_page):
    """#340: one match under a publisher number no real book proved is shown
    first. Its Add sends the ISBN shown, with the whole barcode."""
    card = _render_status_card(
        "legacy_ambiguous", isbn="07678300395826000", legacy_unproved=True,
        legacy_candidates=[{"isbn13": "9780553260007", "isbn10": "0553260006",
                            "title": "A Bantam Book", "authors": "A. Author"}])
    posts = []

    def answer(route):
        posts.append(route.request.post_data)
        route.fulfill(status=200, content_type="text/html", body=card if len(posts) == 1
                      else _render_status_card("added", title="A Bantam Book", item_id=7))

    _open_scan_in_mode(authed_page, live_server, "Add")
    authed_page.route("**/api/scan", answer)
    authed_page.fill("#isbn-input", "07678300395826000")
    with authed_page.expect_response(lambda r: "/api/scan" in r.url):
        authed_page.press("#isbn-input", "Enter")
    shown = authed_page.locator("#scan-results [data-scan-status=legacy_ambiguous]")
    expect(shown.locator("[data-scan-title]")).to_have_text("Is this the book in your hand?")
    with authed_page.expect_response(lambda r: "/api/scan" in r.url):
        shown.get_by_text("Add", exact=True).click()
    expect(authed_page.locator("#scan-results [data-scan-status=added]")).to_be_visible()
    assert "9780553260007" in posts[1] and "07678300395826000" in posts[1]
    assert_page_clean(authed_page)


# --- T7: default tags — persistence, manual-add wiring, datalist re-filter -


def _insert_tag(data_dir: Path, name: str, media_type: "str | None" = None) -> int:
    """Insert a tag row directly into the E2E SQLite DB; return its id.

    There is no HTTP route that sets a tag's scope — inline creation via
    `attach_tags` is always global — so a scoped tag for case 3 below has to
    be seeded this way, mirroring `_insert_location`/`_insert_borrower` above.
    """
    db_path = data_dir / "shelf.db"
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.execute(
            "INSERT INTO tags (name, media_type) VALUES (?, ?)", (name, media_type)
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _item_tag_names(data_dir: Path, item_id: int) -> list:
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        rows = conn.execute(
            "SELECT t.name FROM item_tags it JOIN tags t ON it.tag_id = t.id "
            "WHERE it.item_id = ? ORDER BY t.name COLLATE NOCASE",
            (item_id,),
        ).fetchall()
    finally:
        conn.close()
    return [r[0] for r in rows]


def test_default_tags_input_persists_across_reload(live_server, authed_page):
    """Case 1: the sticky value survives a reload with no localStorage seeding
    needed — `fill()` fires a real `input` event, which is what
    tag-suggest.js saves on. Add mode is the fresh-context default, so the
    field is already visible and enabled."""
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("#default-tags")).to_be_visible()

    authed_page.fill("#default-tags", "Cookbook")
    authed_page.reload()
    authed_page.wait_for_load_state("networkidle")

    expect(authed_page.locator("#default-tags")).to_have_value("Cookbook")
    assert_page_clean(authed_page)


def test_manual_add_panel_attaches_default_tags_to_the_new_item(
    live_server, authed_page
):
    """Case 2: the manual-add panel's `hx-include="#scan-mode, #default-tags"`
    actually reaches `/api/items/manual` in a real browser — the only test in
    this file that exercises that include."""
    data_dir = live_server["data_dir"]
    title = "T7 Manual Wiring Subject"

    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    authed_page.fill("#default-tags", "Cookbook")

    authed_page.click("button[data-manual-toggle]")
    panel = authed_page.locator('[data-manual-host="panel"]')
    expect(panel).to_be_visible()
    panel.locator("input[name=title]").fill(title)

    # G83: arm the waiter before the click — the assertion below reads the
    # DB the response wrote to, not merely the swapped fragment.
    with authed_page.expect_response(
        lambda r: "/api/items/manual" in r.url and r.ok
    ):
        panel.locator("form button[type=submit]").click()

    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        row = conn.execute(
            "SELECT id FROM items WHERE title = ?", (title,)
        ).fetchone()
    finally:
        conn.close()
    assert row is not None, "manual add did not create the item"
    assert _item_tag_names(data_dir, row[0]) == ["Cookbook"]
    assert_page_clean(authed_page)


_STATUS_SELECT = "#default-reading-status"


def _status_words(page) -> list:
    """The five option texts, read one option at a time (G51, G70)."""
    return [
        page.locator(f'{_STATUS_SELECT} option[value="{v}"]').text_content().strip()
        for v in READING_STATUSES
    ]


def _open_scan(page, live_server):
    page.goto(f"{live_server['url']}/scan")
    page.wait_for_load_state("networkidle")
    expect(page.locator(_STATUS_SELECT)).to_be_attached()


def test_default_reading_status_is_enabled_in_add_and_disabled_elsewhere(
    live_server, authed_page
):
    """G90: the control is hidden outside add/wishlist, and hidden is not
    enough: only `disabled` keeps it out of the POST."""
    _open_scan(authed_page, live_server)
    select = authed_page.locator(_STATUS_SELECT)
    expect(select).to_be_visible()
    expect(select).to_be_enabled()

    switcher = authed_page.locator("div.flex.flex-wrap.gap-2.mb-4")
    for label in ("Lend", "Move"):
        switcher.get_by_role("button", name=label, exact=True).click()
        expect(select).to_be_hidden()
        expect(select).to_be_disabled()
    switcher.get_by_role("button", name="Add", exact=True).click()
    expect(select).to_be_visible()
    expect(select).to_be_enabled()
    assert_page_clean(authed_page)


def test_default_reading_status_persists_across_reload(live_server, authed_page):
    """A real `change` writes the sticky value; no localStorage seeding."""
    _open_scan(authed_page, live_server)
    authed_page.select_option(_STATUS_SELECT, "reading")
    authed_page.reload()
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator(_STATUS_SELECT)).to_have_value("reading")
    assert_page_clean(authed_page)


def test_stored_paused_default_is_selected_on_first_paint(
    browser, setup_admin, live_server
):
    """G52: seed localStorage before the first navigation, with its own login.
    `paused` is a server status value, so the stored default survives init()."""
    ctx = browser.new_context()
    ctx.add_init_script("localStorage.setItem('shelf_reading_status', 'paused')")
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{live_server['url']}/login")
    page.fill("input[name=username]", setup_admin["username"])
    page.fill("input[name=password]", setup_admin["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    _open_scan(page, live_server)
    expect(page.locator(_STATUS_SELECT)).to_have_value("paused")
    assert_page_clean(page)
    ctx.close()


def test_default_reading_status_words_follow_the_media_type(
    live_server, authed_page
):
    _open_scan(authed_page, live_server)
    select = authed_page.locator(_STATUS_SELECT)

    expect(select.locator('option[value="want_to_read"]')).to_have_text("Want to")
    assert _status_words(authed_page) == [
        "Want to", "In progress", "Paused", "Did not finish", "Finished",
    ]

    authed_page.select_option("#media-type", "dvd")
    expect(select.locator('option[value="want_to_read"]')).to_have_text(
        "Want to Watch"
    )
    assert _status_words(authed_page) == [
        "Want to Watch", "Watching", "Paused", "Stopped watching", "Watched",
    ]
    expect(select).to_be_enabled()

    authed_page.select_option("#media-type", "vinyl")
    expect(select).to_be_disabled()

    authed_page.select_option("#media-type", "auto")
    expect(select).to_be_enabled()
    assert _status_words(authed_page) == [
        "Want to", "In progress", "Paused", "Did not finish", "Finished",
    ]
    assert_page_clean(authed_page)


def test_manual_add_panel_applies_the_default_reading_status(
    live_server, authed_page
):
    """The panel's `hx-include` carries the status to /api/items/manual."""
    data_dir = live_server["data_dir"]
    title = "T5 Manual Status Subject"
    _open_scan(authed_page, live_server)
    authed_page.select_option(_STATUS_SELECT, "want_to_read")

    authed_page.click("button[data-manual-toggle]")
    panel = authed_page.locator('[data-manual-host="panel"]')
    expect(panel).to_be_visible()
    panel.locator("select[name=media_type]").select_option("book")
    panel.locator("input[name=title]").fill(title)
    with authed_page.expect_response(
        lambda r: "/api/items/manual" in r.url and r.ok
    ):
        panel.locator("form button[type=submit]").click()

    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        row = conn.execute(
            "SELECT id FROM items WHERE title = ?", (title,)
        ).fetchone()
    finally:
        conn.close()
    assert row is not None, "manual add did not create the item"
    assert personal_state(data_dir, row[0])["reading_status"] == "want_to_read"

    authed_page.goto(f"{live_server['url']}/item/{row[0]}")
    authed_page.wait_for_load_state("networkidle")
    section = authed_page.locator("#reading-status-section")
    expect(section.get_by_role("button", name="Want to Read")).to_be_visible()
    assert_page_clean(authed_page)


def _tag_suggestion_names(page) -> list:
    return page.evaluate(
        "() => Array.from(document.querySelectorAll("
        "'#tag-suggestions option')).map(o => o.value)"
    )


def _wait_for_tag_names(page, predicate, timeout_ms: int = 10_000) -> list:
    """G21 — poll from Python, never `page.wait_for_function` (the CSP
    refuses its eval()). Returns the names seen once `predicate` is true."""
    deadline = time.monotonic() + timeout_ms / 1000
    names = []
    while time.monotonic() < deadline:
        names = _tag_suggestion_names(page)
        if predicate(names):
            return names
        page.wait_for_timeout(100)
    raise AssertionError(
        f"tag datalist never satisfied the expected condition; last saw {names}"
    )


def test_default_tags_datalist_refilters_by_media_type(server_factory, browser):
    """Case 3 (rev 1 — codex-R2): its own server.

    `live_server` is session-scoped, and the previous test above creates
    `Cookbook` as a *global* tag on it — a global tag is offered for every
    type, so asserting "dvd excludes Cookbook" against the shared server
    would be G34's second face (a page whose datalist is built from the
    whole table). A throwaway `server_factory` server with a `dvd`-scoped
    `Movie` tag seeded directly (no HTTP route sets a tag's scope) and
    `Cookbook` relied on only as the `book` starter (config.TAG_SUGGESTIONS)
    keeps the two branches genuinely distinguishable.
    """
    server = server_factory()
    base = server["url"]
    credentials = _run_setup_wizard(browser, base)
    _insert_tag(server["data_dir"], "Movie", media_type="dvd")

    ctx = browser.new_context()
    try:
        pg = attach_page_guard(ctx.new_page())
        csp_violations = _watch_csp_violations(pg)

        pg.goto(f"{base}/login")
        pg.fill("input[name=username]", credentials["username"])
        pg.fill("input[name=password]", credentials["password"])
        pg.click("button[type=submit]")
        pg.wait_for_url(f"{base}/", timeout=10_000)

        pg.goto(f"{base}/scan")
        pg.wait_for_load_state("networkidle")
        expect(pg.locator("#default-tags")).to_be_visible()

        pg.select_option("#media-type", "book")
        book_names = _wait_for_tag_names(pg, lambda names: "Cookbook" in names)
        assert "Movie" not in book_names, book_names

        pg.select_option("#media-type", "dvd")
        dvd_names = _wait_for_tag_names(pg, lambda names: "Movie" in names)
        assert "Cookbook" not in dvd_names, dvd_names

        assert csp_violations == [], csp_violations
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_enter_in_default_tags_does_not_submit_a_scan(live_server, authed_page):
    """The scan form carries a hidden default button so Enter in the barcode
    field still submits with the tags field beside it; Enter in the tags
    field itself must not post a blank scan."""
    posts = []
    authed_page.on(
        "request",
        lambda r: posts.append(r.url) if r.method == "POST" and "/api/scan" in r.url else None,
    )
    authed_page.goto(f"{live_server['url']}/scan")
    authed_page.wait_for_load_state("networkidle")

    authed_page.fill("#default-tags", "Cookbook")
    authed_page.press("#default-tags", "Enter")
    authed_page.wait_for_timeout(500)

    assert posts == []
    assert_page_clean(authed_page)


def test_shelf_fill_enter_submits_with_default_tags(live_server, authed_page):
    """Shelf Fill's Default tags field is form-associated with the scan form,
    making it the form's second text field — without the hidden default
    button, Enter in the barcode field would submit nothing. The typed post
    carries the tags; an item already in the library is placed, not tagged."""
    data_dir = live_server["data_dir"]
    loc_id = _insert_location(data_dir, "T7 Enter Shelf")
    isbn = "9780000777775"
    item_id = insert_item(data_dir, title="Shelf Fill Enter Subject", isbn=isbn)

    authed_page.goto(f"{live_server['url']}/shelf-fill")
    authed_page.wait_for_load_state("networkidle")
    authed_page.select_option("#shelf-fill-location", str(loc_id))
    authed_page.fill("#default-tags", "Cookbook")
    authed_page.fill("#shelf-fill-barcode", isbn)

    with authed_page.expect_response(
        lambda r: "/api/shelf-fill/scan" in r.url
    ) as resp_info:
        authed_page.press("#shelf-fill-barcode", "Enter")
    resp = resp_info.value
    assert resp.ok
    assert "tags=Cookbook" in (resp.request.post_data or "")

    assert _item_tag_names(data_dir, item_id) == []
    assert_page_clean(authed_page)


_SUBMIT_CONTEXTS = [
    pytest.param(
        {"viewport": {"width": 1280, "height": 800}}, "desktop", id="desktop", marks=pytest.mark.firefox
    ),
    pytest.param(
        {
            "viewport": {"width": 390, "height": 844},
            "is_mobile": True,
            "has_touch": True,
        },
        "mobile",
        id="mobile",
    ),
]


def _shelf_fill_posts(pg):
    posts = []
    pg.on(
        "request",
        lambda r: posts.append(r.url)
        if r.method == "POST" and "/api/shelf-fill/scan" in r.url
        else None,
    )
    return posts


@pytest.mark.parametrize("context_kwargs,label", _SUBMIT_CONTEXTS)
def test_the_shelf_fill_submit_button_sends_one_scan_and_resets_the_field(
    browser, live_server, setup_admin, context_kwargs, label
):
    """#194: the visible Scan button files a typed code on Shelf Fill. One tap
    is one POST, a card lands in the results, and the field is emptied and
    focused for the next code."""
    data_dir = live_server["data_dir"]
    loc_id = _insert_location(data_dir, f"Submit Shelf {label}")
    isbn = {"desktop": "9780000194053", "mobile": "9780000194060"}[label]
    insert_item(data_dir, title=f"Shelf Fill Submit {label}", isbn=isbn)
    ctx = browser.new_context(**context_kwargs)
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        posts = _shelf_fill_posts(pg)
        pg.goto(f"{live_server['url']}/shelf-fill")
        pg.wait_for_load_state("networkidle")
        pg.select_option("#shelf-fill-location", str(loc_id))

        pg.fill("#shelf-fill-barcode", isbn)
        with pg.expect_response(lambda r: "/api/shelf-fill/scan" in r.url and r.ok):
            pg.get_by_test_id("shelf-fill-submit").click()

        expect(pg.locator("#shelf-fill-results .scan-result")).to_have_count(
            1, timeout=10_000
        )
        assert len(posts) == 1
        expect(pg.locator("#shelf-fill-barcode")).to_have_value("")
        expect(pg.locator("#shelf-fill-barcode")).to_be_focused()
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.parametrize("context_kwargs,label", _SUBMIT_CONTEXTS)
def test_shelf_fill_clears_and_focuses_the_field_after_an_enter_scan(
    browser, live_server, setup_admin, context_kwargs, label
):
    """The field state after an Enter-submitted scan matches the button's:
    scan-queue.js finds the field by name, not by Scan's id."""
    data_dir = live_server["data_dir"]
    loc_id = _insert_location(data_dir, f"Enter Shelf {label}")
    isbn = {"desktop": "9780000194077", "mobile": "9780000194084"}[label]
    insert_item(data_dir, title=f"Shelf Fill Enter Reset {label}", isbn=isbn)
    ctx = browser.new_context(**context_kwargs)
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        pg.goto(f"{live_server['url']}/shelf-fill")
        pg.wait_for_load_state("networkidle")
        pg.select_option("#shelf-fill-location", str(loc_id))

        pg.fill("#shelf-fill-barcode", isbn)
        with pg.expect_response(lambda r: "/api/shelf-fill/scan" in r.url and r.ok):
            pg.press("#shelf-fill-barcode", "Enter")

        expect(pg.locator("#shelf-fill-results .scan-result")).to_have_count(
            1, timeout=10_000
        )
        expect(pg.locator("#shelf-fill-barcode")).to_have_value("")
        expect(pg.locator("#shelf-fill-barcode")).to_be_focused()
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.parametrize("context_kwargs,label", _SUBMIT_CONTEXTS)
def test_the_shelf_fill_submit_button_needs_a_location(
    browser, live_server, setup_admin, context_kwargs, label
):
    """With no shelf location chosen a tap sends nothing, shows the toast, and
    leaves the typed code in the field."""
    ctx = browser.new_context(**context_kwargs)
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        posts = _shelf_fill_posts(pg)
        pg.goto(f"{live_server['url']}/shelf-fill")
        pg.wait_for_load_state("networkidle")
        pg.fill("#shelf-fill-barcode", "9780000194091")
        pg.get_by_test_id("shelf-fill-submit").click()

        expect(pg.locator("#toast-container > div").first).to_contain_text(
            "Choose a shelf location first"
        )
        assert posts == []
        expect(pg.locator("#shelf-fill-barcode")).to_have_value("9780000194091")
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_add_scan_after_lend_does_not_post_the_hidden_borrower(live_server, authed_page):
    """G90: `x-show` hides the Lend-only borrower select but leaves it in the
    form, and scan.js builds its body with `new FormData(form)`. Only
    `:disabled` keeps a borrower picked in Lend out of an Add-mode POST.
    The request is intercepted and answered here, so nothing is written."""
    from urllib.parse import parse_qs

    data_dir = live_server["data_dir"]
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        borrower = conn.execute(
            "INSERT INTO borrowers (name) VALUES ('Hidden Borrower')"
        ).lastrowid
        conn.commit()
    finally:
        conn.close()

    def _answer(route):
        route.fulfill(status=200, content_type="text/html", body="")

    try:
        authed_page.route("**/api/scan", _answer)
        authed_page.goto(f"{live_server['url']}/scan")
        switcher = authed_page.locator("div.flex.flex-wrap.gap-2.mb-4")
        switcher.get_by_role("button", name="Lend", exact=True).click()
        borrower_select = authed_page.locator('select[name="borrower_id"]')
        expect(borrower_select).to_be_visible()
        borrower_select.select_option(str(borrower))

        switcher.get_by_role("button", name="Add", exact=True).click()
        expect(borrower_select).to_be_hidden()

        authed_page.locator("#isbn-input").fill("9780000000002")
        with authed_page.expect_request(
            lambda r: r.method == "POST" and r.url.endswith("/api/scan")
        ) as request_info:
            authed_page.locator("#isbn-input").press("Enter")
        posted = parse_qs(request_info.value.post_data or "", keep_blank_values=True)
        assert posted.get("mode") == ["add"], posted
        assert "borrower_id" not in posted, posted
    finally:
        authed_page.unroute("**/api/scan")
        conn = sqlite3.connect(str(data_dir / "shelf.db"))
        try:
            conn.execute("DELETE FROM borrowers WHERE id = ?", (borrower,))
            conn.commit()
        finally:
            conn.close()


@pytest.mark.parametrize("context_kwargs,label", _SUBMIT_CONTEXTS)
def test_the_scan_submit_button_sends_one_scan_and_resets_the_field(
    browser, live_server, setup_admin, context_kwargs, label
):
    """#194: a typed code can be sent with the visible Scan button (the only
    path on a phone keyboard). One tap is one POST /api/scan, a result card
    appears, and the field is emptied and focused for the next code."""
    # One row per parametrization: the E2E DB is shared across the session.
    isbn = {"desktop": "9780000194015", "mobile": "9780000194046"}[label]
    insert_item(live_server["data_dir"], title=f"Submit Button Subject {label}", isbn=isbn)
    ctx = browser.new_context(**context_kwargs)
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        posts = []
        pg.on(
            "request",
            lambda r: posts.append(r.url)
            if r.method == "POST" and "/api/scan" in r.url
            else None,
        )
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        base = pg.locator("#scan-results .scan-result").count()

        pg.fill("#isbn-input", isbn)
        with pg.expect_response(lambda r: "/api/scan" in r.url and r.ok):
            pg.get_by_test_id("scan-submit").click()

        expect(pg.locator("#scan-results .scan-result")).to_have_count(
            base + 1, timeout=10_000
        )
        assert len(posts) == 1
        expect(pg.locator("#isbn-input")).to_have_value("")
        expect(pg.locator("#isbn-input")).to_be_focused()
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.parametrize("context_kwargs,label", _SUBMIT_CONTEXTS)
def test_the_scan_submit_button_in_lend_mode_needs_a_borrower(
    browser, live_server, setup_admin, context_kwargs, label
):
    """Tapping Scan in Lend mode with no borrower chosen sends nothing and
    shows the same toast Enter does."""
    ctx = browser.new_context(**context_kwargs)
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        posts = []
        pg.on(
            "request",
            lambda r: posts.append(r.url)
            if r.method == "POST" and "/api/scan" in r.url
            else None,
        )
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        with pg.expect_response(lambda r: "/api/recent-scans" in r.url and r.ok):
            pg.get_by_role("button", name="Lend", exact=True).click()
        # The fields that Lend does not use fade out first, and then the button moves up.
        for name in ("media_type", "location_id"):
            expect(pg.locator(f'form[hx-post$="/api/scan"] select[name="{name}"]')).to_be_hidden()
        pg.fill("#isbn-input", "9780000194022")
        pg.get_by_test_id("scan-submit").click()

        expect(pg.locator("#toast-container > div").first).to_contain_text(
            "Select a borrower first"
        )
        assert posts == []
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_a_scan_after_a_refused_one_takes_its_place(live_server, authed_page):
    """The refused barcode stays, and the next one is not added behind it."""
    pg = authed_page
    pg.goto(f"{live_server['url']}/scan")
    pg.wait_for_load_state("networkidle")
    pg.get_by_role("button", name="Lend", exact=True).click()
    field = pg.locator("#isbn-input")
    field.focus()
    for code in ("9780000194022", "9780441013593"):
        pg.keyboard.type(code)
        pg.keyboard.press("Enter")
        expect(field).to_have_value(code)
        expect(field).to_be_focused()
    expect(pg.locator("#toast-container")).to_contain_text("Select a borrower first")
    pg.evaluate("localStorage.removeItem('shelf_scan_mode')")
    assert_page_clean(pg)


def test_the_scan_submit_button_fits_its_card_on_a_phone(
    browser, live_server, setup_admin
):
    """At 390x844 the button sits inside the card and the input is at least as
    wide as the button -- the design's phone-containment contract.

    This test does not guard the input's min-w-36 floor: at 390px the field
    spans the full card, so a min-w-0 input still passes here. The width that
    crushes it is 640px, where the field sits in a one-third grid column;
    test_responsive.py::test_no_collapsed_text_controls[640] is that pin (G43)."""
    ctx = browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    )
    try:
        pg = _login_page(live_server, ctx, setup_admin)
        pg.goto(f"{live_server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        btn = pg.get_by_test_id("scan-submit")
        expect(btn).to_be_visible()
        card = btn.locator("xpath=ancestor::div[contains(@class,'bg-shelf-card')][1]")
        b = btn.bounding_box()
        c = card.bounding_box()
        i = pg.locator("#isbn-input").bounding_box()
        assert b["x"] >= c["x"] and b["x"] + b["width"] <= c["x"] + c["width"]
        assert b["y"] >= c["y"] and b["y"] + b["height"] <= c["y"] + c["height"]
        assert i["width"] >= b["width"]
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.firefox
def test_a_title_result_is_added_with_the_pickers_as_they_are_now(browser, upc_stub):
    """The shelf and platform can change after the results are on screen.

    Each result form holds its own copy of both. Copied only when the results
    arrived, the add bought the wish on the platform picked before, on the
    shelf picked before. IGDB is answered by `igdb_app`; the rest is real.
    """
    with _boot_server(
        {"IGDB_CLIENT_ID": "id", "IGDB_CLIENT_SECRET": "secret"},
        clear_env=("SHELF_I18N",), upc_stub_url=upc_stub["url"],
        target="tests.e2e.igdb_app:app",
    ) as server:
        data_dir = server["data_dir"]
        credentials = _run_setup_wizard(browser, server["url"])
        old_shelf = _insert_location(data_dir, "Old Shelf")
        new_shelf = _insert_location(data_dir, "New Shelf")
        wishes = {
            platform: insert_item(data_dir, title="Picker Quest", media_type="video_game",
                                  platform=platform, owned=0, wishlisted=True)
            for platform in ("switch", "ps5", None)
        }

        def owned_and_shelf():
            conn = sqlite3.connect(str(data_dir / "shelf.db"))
            try:
                return {p: conn.execute("SELECT owned, location_id FROM items WHERE id = ?",
                                        (item_id,)).fetchone() for p, item_id in wishes.items()}
            finally:
                conn.close()

        ctx = browser.new_context()
        try:
            pg = _login_page(server, ctx, credentials)
            pg.goto(f"{server['url']}/scan")
            pg.wait_for_load_state("networkidle")
            pg.select_option("#media-type", "video_game")
            add = pg.locator("#title-search-results").get_by_role("button", name="Add", exact=True)

            def add_after_changing_to(platform, shelf):
                pg.select_option("#platform", "switch")
                pg.select_option("#location", str(old_shelf))
                pg.locator("#title-search-input").press_sequentially("picker")
                expect(add).to_be_visible()
                expect(pg.locator(".htmx-added")).to_have_count(0)  # htmx has bound the form (G189)
                pg.select_option("#platform", platform)
                pg.select_option("#location", shelf)
                with pg.expect_response(lambda r: "/api/games/add" in r.url and r.ok):
                    add.click()
                expect(pg.locator("#scan-results .scan-result").first).to_have_attribute(
                    "data-scan-status", "promoted")
                expect(add).to_have_count(0)  # the results are cleared after an add

            add_after_changing_to("ps5", str(new_shelf))
            assert owned_and_shelf() == {"switch": (0, None), "ps5": (1, new_shelf), None: (0, None)}

            # None is a choice too: no platform, and no shelf.
            add_after_changing_to("", "")
            assert owned_and_shelf() == {"switch": (0, None), "ps5": (1, new_shelf), None: (1, None)}
            assert_page_clean(pg)
        finally:
            ctx.close()


@pytest.fixture(scope="module")
def title_search_server(browser, upc_stub):
    """A server whose IGDB title search always finds "Picker Quest"; (server, credentials)."""
    with _boot_server(
        {"IGDB_CLIENT_ID": "id", "IGDB_CLIENT_SECRET": "secret"},
        clear_env=("SHELF_I18N",), upc_stub_url=upc_stub["url"],
        target="tests.e2e.igdb_app:app",
    ) as server:
        yield server, _run_setup_wizard(browser, server["url"])


def _choose_mode(pg, label):
    """Press a scan mode's button and wait for that mode's recent scans."""
    with pg.expect_response(lambda r: "/api/recent-scans" in r.url and r.ok):
        pg.get_by_role("button", name=label, exact=True).click()


def _game_and_wish(server, platform):
    """(owned, on the wishlist) of each game on `platform`."""
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        return conn.execute(
            f"SELECT i.owned, {WISHLISTED_SQL} FROM items i WHERE i.platform = ?",
            (platform,)).fetchall()
    finally:
        conn.close()


def test_a_title_result_added_in_wishlist_mode_is_a_wish(browser, title_search_server):
    server, credentials = title_search_server
    ctx = browser.new_context()
    try:
        pg = _login_page(server, ctx, credentials)
        pg.goto(f"{server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        _choose_mode(pg, "Wishlist")
        pg.select_option("#media-type", "video_game")
        pg.select_option("#platform", "switch")
        add = pg.locator("#title-search-results").get_by_role("button", name="Add", exact=True)
        pg.locator("#title-search-input").press_sequentially("picker")
        expect(add).to_be_visible()
        expect(pg.locator(".htmx-added")).to_have_count(0)  # htmx has bound the form (G189)
        with pg.expect_response(lambda r: "/api/games/add" in r.url and r.ok):
            add.click()

        expect(pg.locator("#scan-results .scan-result").first).to_have_attribute(
            "data-scan-status", "wishlisted")
        expect(pg.locator("#toast-container")).to_contain_text("Added to wishlist: Picker Quest")
        assert _game_and_wish(server, "switch") == [(0, 1)]

        # The recent list shows one mode's scans, and the page reopens in this one.
        with pg.expect_response(lambda r: "/api/recent-scans?mode=wishlist" in r.url and r.ok):
            pg.reload()
        expect(pg.locator("#scan-results")).to_contain_text("Picker Quest")
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.fixture
def title_search_page(browser, title_search_server):
    """Scan, in Add mode, set to search for PS4 games."""
    server, credentials = title_search_server
    ctx = browser.new_context()
    try:
        pg = _login_page(server, ctx, credentials)
        pg.goto(f"{server['url']}/scan")
        pg.wait_for_load_state("networkidle")
        pg.select_option("#media-type", "video_game")
        pg.select_option("#platform", "ps4")
        yield pg
        assert_page_clean(pg)
    finally:
        ctx.close()


def _title_add(pg):
    return pg.locator("#title-search-results").get_by_role("button", name="Add", exact=True)


def _hold(pg, pattern):
    """Hold every request to `pattern`; return the list they are added to."""
    held = []
    pg.route(pattern, lambda route: held.append(route))  # a bound method is refused
    return held


def _wait_for_requests(pg, held, count=1):
    for _ in range(100):
        if len(held) >= count:
            break
        pg.wait_for_timeout(50)  # not time.sleep: it would block the route (G246)
    assert len(held) == count


def _release(route):
    """Let a held request go on, one that the page has cancelled included."""
    try:
        route.continue_()
    except PlaywrightError:
        pass


def _search_title(pg, text="picker"):
    """Type a title and wait until the Add button of its result works."""
    pg.locator("#title-search-input").press_sequentially(text)
    expect(_title_add(pg)).to_be_visible()
    expect(pg.locator(".htmx-added")).to_have_count(0)  # htmx has bound the form (G189)


def _expect_no_title_search(pg):
    pg.wait_for_timeout(500)  # time for a late answer to land
    expect(pg.locator("#title-search-results")).to_be_empty()
    box = pg.locator("#title-search-input")
    expect(box).to_have_value("")
    expect(box).not_to_have_attribute("aria-busy", "true")


def test_a_late_title_search_does_not_land_after_a_type_change(title_search_page):
    pg = title_search_page
    held = _hold(pg, "**/api/title-search*")
    pg.locator("#title-search-input").press_sequentially("picker")
    _wait_for_requests(pg, held)

    pg.select_option("#media-type", "book")
    _release(held[0])
    _expect_no_title_search(pg)

    pg.unroute("**/api/title-search*")
    pg.select_option("#media-type", "video_game")
    _search_title(pg)


def test_the_same_title_pasted_after_a_mode_change_is_searched_again(title_search_page):
    pg = title_search_page
    _search_title(pg)
    box = pg.locator("#title-search-input")
    box.press("Control+a")
    box.press("Control+c")
    _choose_mode(pg, "Wishlist")
    _expect_no_title_search(pg)

    box.press("Control+v")
    expect(box).to_have_value("picker")
    expect(_title_add(pg)).to_be_visible()


def test_the_same_letter_typed_after_a_type_change_is_searched_again(title_search_page):
    pg = title_search_page
    _search_title(pg, "x")
    pg.select_option("#media-type", "book")
    _expect_no_title_search(pg)
    pg.select_option("#media-type", "video_game")
    _search_title(pg, "x")


def test_a_late_title_search_does_not_land_after_an_add(title_search_page):
    pg = title_search_page
    _search_title(pg)
    held = _hold(pg, "**/api/title-search*")
    pg.locator("#title-search-input").press_sequentially(" two")
    _wait_for_requests(pg, held)

    with pg.expect_response(lambda r: "/api/games/add" in r.url and r.ok):
        _title_add(pg).click()
    expect(pg.locator("#scan-results .scan-result").first).to_contain_text("Picker Quest")
    _release(held[0])
    _expect_no_title_search(pg)

    pg.unroute("**/api/title-search*")
    _search_title(pg)


def test_an_add_clears_a_search_that_replaced_its_result(title_search_page):
    pg = title_search_page
    pg.select_option("#platform", "pc")
    _search_title(pg)
    form = pg.locator("#title-search-results form").element_handle()
    held = _hold(pg, "**/api/games/add")
    _title_add(pg).click()
    _wait_for_requests(pg, held)

    with pg.expect_response(lambda r: "/api/title-search" in r.url and "two" in r.url and r.ok):
        pg.locator("#title-search-input").press_sequentially(" two")
    for _ in range(100):
        if not form.evaluate("el => el.isConnected"):
            break
        pg.wait_for_timeout(50)
    assert not form.evaluate("el => el.isConnected")
    expect(_title_add(pg)).to_be_visible()

    held[0].continue_()
    expect(pg.locator("#scan-results .scan-result").first).to_contain_text("Picker Quest")
    _expect_no_title_search(pg)
    _search_title(pg)


def test_a_title_search_waiting_its_turn_is_sent_empty(title_search_page):
    """htmx sends the search it queued as soon as the one before it is cancelled."""
    pg = title_search_page
    held = _hold(pg, "**/api/title-search*")
    # Each pause in the typing is one search: the first is sent, the second waits.
    box = pg.locator("#title-search-input")
    box.press_sequentially("picker")
    _wait_for_requests(pg, held)
    box.press_sequentially(" two")
    pg.wait_for_timeout(700)
    assert len(held) == 1

    pg.select_option("#media-type", "book")
    _wait_for_requests(pg, held, 2)
    assert parse_qs(urlsplit(held[1].request.url).query, keep_blank_values=True)["q"] == [""]
    for route in held:
        _release(route)
    _expect_no_title_search(pg)

    pg.unroute("**/api/title-search*")
    pg.select_option("#media-type", "video_game")
    _search_title(pg)


def test_a_late_title_search_does_not_land_after_a_mode_change(title_search_page, title_search_server):
    pg = title_search_page
    pg.select_option("#platform", "ps5")
    held = _hold(pg, "**/api/title-search*")
    pg.locator("#title-search-input").press_sequentially("picker")
    _wait_for_requests(pg, held)

    _choose_mode(pg, "Wishlist")
    _release(held[0])
    _expect_no_title_search(pg)

    # A search made in the new mode files its result there.
    pg.unroute("**/api/title-search*")
    _search_title(pg)
    with pg.expect_response(lambda r: "/api/games/add" in r.url and r.ok):
        _title_add(pg).click()
    expect(pg.locator("#scan-results .scan-result").first).to_have_attribute(
        "data-scan-status", "wishlisted")
    assert _game_and_wish(title_search_server[0], "ps5") == [(0, 1)]


# --- "Copy from an existing item": an older answer never replaces a newer one ---


@pytest.fixture
def copy_from_page(live_server, authed_page):
    """The manual panel, with every "Copy from" request held; (page, panel, held)."""
    authed_page.goto(f"{live_server['url']}/scan?add=manual")
    authed_page.wait_for_load_state("networkidle")
    panel = authed_page.locator('[data-manual-host="panel"]')
    expect(panel).to_be_visible()
    held = {}

    def hold(route):
        url = urlsplit(route.request.url)
        held[parse_qs(url.query)["q"][0] if url.query else url.path.split("/")[-2]] = route

    authed_page.route("**/api/items/suggest*", hold)
    authed_page.route("**/api/items/*/copy-template", hold)
    return authed_page, panel, held


def _wait_until_held(pg, held, key):
    for _ in range(100):
        if key in held:
            return
        pg.wait_for_timeout(50)
    raise AssertionError(f"no request for {key!r}; held {sorted(held)}")


def _answer(pg, route, body):
    """Answer a held request and let the page act on it and paint (G286)."""
    with pg.expect_response(lambda r: r.request.url == route.request.url):
        route.fulfill(json=body)
    pg.wait_for_timeout(200)
    pg.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")


def _type_copy_from(pg, panel, held, text, query):
    panel.locator('input[placeholder^="Copy from"]').press_sequentially(text)
    _wait_until_held(pg, held, query)


def _suggestions(panel):
    return panel.locator("button:visible").filter(has_text="Result")


def test_an_older_copy_from_answer_does_not_replace_a_newer_one(copy_from_page):
    pg, panel, held = copy_from_page
    _type_copy_from(pg, panel, held, "du", "du")
    _type_copy_from(pg, panel, held, "nes", "dunes")

    _answer(pg, held["dunes"], [{"id": 2, "title": "Result for dunes", "authors": ""}])
    _answer(pg, held["du"], [{"id": 1, "title": "Result for du", "authors": ""}])
    expect(_suggestions(panel)).to_have_text(["Result for dunes"])


def test_a_late_copy_from_answer_does_not_reopen_the_list_after_a_pick(copy_from_page):
    pg, panel, held = copy_from_page
    _type_copy_from(pg, panel, held, "du", "du")
    _answer(pg, held["du"], [{"id": 1, "title": "Result for du", "authors": ""}])
    _type_copy_from(pg, panel, held, "nes", "dunes")

    _suggestions(panel).click()
    expect(_suggestions(panel)).to_have_count(0)
    _answer(pg, held["dunes"], [{"id": 2, "title": "Result for dunes", "authors": ""}])
    expect(_suggestions(panel)).to_have_count(0)


def test_an_older_copy_from_pick_does_not_replace_a_newer_one(copy_from_page):
    pg, panel, held = copy_from_page
    _type_copy_from(pg, panel, held, "du", "du")
    _answer(pg, held["du"], [{"id": 1, "title": "Result one", "authors": ""}])
    _suggestions(panel).click()
    _wait_until_held(pg, held, "1")
    _type_copy_from(pg, panel, held, "nes", "nes")
    _answer(pg, held["nes"], [{"id": 2, "title": "Result two", "authors": ""}])
    _suggestions(panel).click()
    _wait_until_held(pg, held, "2")

    _answer(pg, held["2"], {"publisher": "Second Press"})
    _answer(pg, held["1"], {"publisher": "First Press"})
    expect(panel.locator("input[name=publisher]")).to_have_value("Second Press")
    expect(panel.get_by_text("Copied fields from")).to_contain_text("Result two")


TWO_FRAMES = "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"


def _pick_held(pg, panel, held, query, source_id):
    """Pick a suggestion, so its template request is out and held."""
    _type_copy_from(pg, panel, held, query, query)
    _answer(pg, held[query], [{"id": source_id, "title": f"Result {source_id}", "authors": ""}])
    _suggestions(panel).click()
    _wait_until_held(pg, held, str(source_id))


def _template(**fields):
    """What the route answers: every copyable field, empty ones as null."""
    return {**dict.fromkeys(("authors", "publisher", "publish_year", "media_type",
                             "platform", "series_name", "location_id")), **fields}


KEPT_NOTE = "Fields you changed while it loaded were kept."


def _add_and_read_back(pg, panel, data_dir, title):
    panel.locator("input[name=title]").fill(title)
    with pg.expect_response(lambda r: "/api/items/manual" in r.url and r.ok):
        panel.get_by_role("button", name="Add to Collection").click()
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    conn.row_factory = sqlite3.Row
    try:
        return dict(conn.execute("SELECT * FROM items WHERE title = ?", (title,)).fetchone())
    finally:
        conn.close()


def test_copy_from_keeps_what_was_typed_or_emptied_after_the_pick(copy_from_page, live_server):
    pg, panel, held = copy_from_page
    panel.locator("input[name=series_name]").fill("Old Saga")
    _pick_held(pg, panel, held, "typed", 11)
    panel.locator("input[name=publisher]").fill("My Press")
    panel.locator("input[name=series_name]").fill("")

    _answer(pg, held["11"], _template(authors="Copied Author", publisher="Copied Press",
                                      publish_year=1999, series_name="Copied Saga", media_type="book"))
    expect(panel.locator("input[name=authors]")).to_have_value("Copied Author")
    expect(panel.locator("input[name=publish_year]")).to_have_value("1999")
    expect(panel.locator("input[name=publisher]")).to_have_value("My Press")
    expect(panel.locator("input[name=series_name]")).to_have_value("")
    expect(panel.get_by_text("Copied fields from")).to_contain_text("Result 11")
    expect(panel.get_by_text(KEPT_NOTE)).to_be_visible()

    row = _add_and_read_back(pg, panel, live_server["data_dir"], "Copy From Typed After The Pick")
    assert (row["publisher"], row["authors"], row["publish_year"]) == ("My Press", "Copied Author", 1999)
    assert not row["series_name"]


@pytest.mark.parametrize("change", ["type", "platform", "add-by-hand"])
def test_copy_from_keeps_type_and_platform_together(copy_from_page, change):
    """One changed after the pick holds back both: a copied platform on a type
    the person chose would be a pair nobody asked for."""
    pg, panel, held = copy_from_page
    kind = panel.locator("select[name=media_type]")
    platform = panel.locator("select[name=platform]")
    kind.select_option("video_game")
    platform.select_option("ps5")
    _pick_held(pg, panel, held, "pair", 12)
    if change == "type":
        kind.select_option("dvd")
    elif change == "platform":
        platform.select_option("nes")
    else:
        pg.evaluate("""() => {
            const b = document.createElement('button');
            b.setAttribute('data-manual-add', '');
            b.dataset.manualAddType = 'dvd';
            b.dataset.manualAddTitle = 'By hand';
            document.body.appendChild(b);
            b.click();
        }""")
    want = ("video_game", "nes") if change == "platform" else ("dvd", "ps5")
    expect(kind).to_have_value(want[0])

    _answer(pg, held["12"], _template(authors="Copied Author", media_type="video_game", platform="snes"))
    expect(panel.locator("input[name=authors]")).to_have_value("Copied Author")
    expect(kind).to_have_value(want[0])
    expect(platform).to_have_value(want[1])
    expect(panel.get_by_text(KEPT_NOTE)).to_be_visible()


def test_a_second_copy_from_pick_starts_again(copy_from_page):
    pg, panel, held = copy_from_page
    publisher = panel.locator("input[name=publisher]")
    note = panel.get_by_text(KEPT_NOTE)
    _pick_held(pg, panel, held, "first", 13)
    publisher.fill("Typed In Between")
    _answer(pg, held["13"], _template(publisher="First Press", media_type="book"))
    expect(note).to_be_visible()

    _pick_held(pg, panel, held, "second", 14)
    expect(note).to_be_hidden()
    _pick_held(pg, panel, held, "third", 15)
    _answer(pg, held["15"], _template(publisher="Third Press", media_type="book"))
    _answer(pg, held["14"], _template(publisher="Second Press", authors="Late", media_type="book"))
    expect(publisher).to_have_value("Third Press")
    expect(panel.locator("input[name=authors]")).to_have_value("")
    expect(panel.get_by_text("Copied fields from")).to_contain_text("Result 15")
    expect(note).to_be_hidden()


def _pick_titled(pg, panel, held, query, source_id, title):
    _type_copy_from(pg, panel, held, query, query)
    _answer(pg, held[query], [{"id": source_id, "title": title, "authors": ""}])
    panel.locator("template + button", has_text=title).click()
    _wait_until_held(pg, held, str(source_id))


@pytest.mark.parametrize("fails", [True, False], ids=["then-fails", "then-works"])
def test_copy_from_says_nothing_of_the_first_item_once_a_second_is_picked(copy_from_page, fails):
    pg, panel, held = copy_from_page
    line, error = panel.get_by_text("Copied fields from"), panel.get_by_text("Could not copy from that item.")
    _pick_held(pg, panel, held, "one", 21)
    _answer(pg, held["21"], _template(authors="First Author", media_type="book"))
    expect(line).to_be_visible()

    _pick_held(pg, panel, held, "two", 22)
    pg.evaluate(TWO_FRAMES)
    expect(line).to_be_hidden()
    expect(error).to_be_hidden()
    if fails:
        _answer(pg, held["22"], {"error": "gone"})
        expect(error).to_be_visible()
        expect(line).to_be_hidden()
    else:
        _answer(pg, held["22"], _template(authors="Second Author", media_type="book"))
        expect(line).to_contain_text("Copied fields from Result 22 — edit anything below before adding.")
        expect(line).to_be_visible()
        expect(error).to_be_hidden()


def test_copy_from_shows_a_title_as_it_was_typed(copy_from_page):
    """`$&` and `{title}` mean something to `replace` and to the phrase (G206)."""
    pg, panel, held = copy_from_page
    title = "Cash $& $' {title} <b>Carry</b>"
    _pick_titled(pg, panel, held, "cash", 23, title)
    _answer(pg, held["23"], _template(authors="Author", media_type="book"))
    expect(panel.get_by_text("Copied fields from")).to_contain_text(
        f"Copied fields from {title} — edit anything below before adding.")


@pytest.mark.parametrize("width", [390, 1280])
def test_a_long_title_in_the_copy_from_line_does_not_widen_the_page(copy_from_page, width):
    """G195. The list above cuts nothing either, so measure once it has closed."""
    pg, panel, held = copy_from_page
    pg.set_viewport_size({"width": width, "height": 844})
    title = "W" * 500
    _pick_titled(pg, panel, held, "wide", 24, title)
    _answer(pg, held["24"], _template(authors="Author", media_type="book"))
    line = panel.get_by_text("Copied fields from")
    expect(line).to_contain_text(title)
    assert line.evaluate("el => el.scrollWidth - el.clientWidth") <= 0
    assert pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0


def test_copy_from_a_game_without_a_platform_empties_the_platform(copy_from_page, live_server):
    pg, panel, held = copy_from_page
    platform = panel.locator("select[name=platform]")
    _pick_held(pg, panel, held, "with", 16)
    _answer(pg, held["16"], _template(media_type="video_game", platform="snes"))
    expect(platform).to_have_value("snes")
    _pick_held(pg, panel, held, "without", 17)
    _answer(pg, held["17"], _template(media_type="video_game"))
    expect(platform).to_have_value("")
    expect(panel.get_by_text(KEPT_NOTE)).to_be_hidden()
    row = _add_and_read_back(pg, panel, live_server["data_dir"], "Copy From No Platform")
    assert row["media_type"] == "video_game" and not row["platform"]


def test_copy_from_fills_an_untouched_form(copy_from_page):
    pg, panel, held = copy_from_page
    panel.locator("input[name=authors]").fill("Typed before the pick")
    panel.locator("input[name=publisher]").fill("Kept: the source has none")
    _pick_held(pg, panel, held, "plain", 18)
    _answer(pg, held["18"], _template(authors="Copied Author", publish_year=2001,
                                      media_type="video_game", platform="nes"))
    expect(panel.locator("input[name=authors]")).to_have_value("Copied Author")
    expect(panel.locator("input[name=publish_year]")).to_have_value("2001")
    expect(panel.locator("input[name=publisher]")).to_have_value("Kept: the source has none")
    expect(panel.locator("select[name=media_type]")).to_have_value("video_game")
    expect(panel.locator("select[name=platform]")).to_have_value("nes")
    expect(panel.locator("select[name=platform]")).to_be_visible()
    expect(panel.get_by_text("Copied fields from")).to_be_visible()
    expect(panel.get_by_text(KEPT_NOTE)).to_be_hidden()


def test_copy_from_on_a_scan_card_keeps_a_platform_chosen_after_the_pick(copy_from_page):
    pg, _, held = copy_from_page
    pg.select_option("#media-type", "video_game")
    # A `upc_stub` key with the recorded 400. Nothing files it, so it stays unknown.
    pg.fill("#isbn-input", "999999999120")
    pg.press("#isbn-input", "Enter")
    card = pg.locator('.scan-result[data-scan-status="not_found"]').first
    expect(card).to_be_visible(timeout=20_000)
    _pick_held(pg, card, held, "card", 19)
    card.locator("select[name=platform]").select_option("nes")
    _answer(pg, held["19"], _template(authors="Copied Author", media_type="book", platform="snes"))
    expect(card.locator("input[name=authors]")).to_have_value("Copied Author")
    expect(card.locator("select[name=platform]")).to_have_value("nes")
    expect(card.locator("input[name=media_type]")).to_have_value("video_game")
    expect(card.get_by_text(KEPT_NOTE)).to_be_visible()

    _pick_held(pg, card, held, "again", 20)
    _answer(pg, held["20"], _template(media_type="book", platform="snes"))
    expect(card.locator("select[name=platform]")).to_have_value("snes")
    expect(card.locator("input[name=media_type]")).to_have_value("video_game")
    expect(card.get_by_text(KEPT_NOTE)).to_be_hidden()


@pytest.mark.parametrize("status, more, line", [
    ("promoted", {"series_location": "Loft"},
     "Owned: Dune — Now owned — was on your wishlist. Location: Loft, the default location of its series"),
    ("in_trash", {"deleted_at": "2026-12-01 10:00:00", "owned": 0},
     "In Trash: Dune — In Trash since 2026-12-01. It was not marked owned. Restore it, then scan it "
     "again if you have it now."),
    ("not_found", {"enrich_status": "offline", "enrich_provider": "GameUPC", "names_provider": True},
     "Try again: 025192107801. Could not reach GameUPC — this may not be a genuine miss. "
     "Check connectivity and try again, or add it below."),
])
def test_the_toast_says_the_second_sentence_of_the_card(authed_page, live_server, status, more, line):
    """The card can be far below the message on a phone."""
    authed_page.goto(f"{live_server['url']}/scan")
    html = _render_status_card(status, title="Dune", item_id=7, **more)
    toast = authed_page.evaluate(_TOAST, html)
    assert (toast["text"], toast["spoken"]) == (line, line)
