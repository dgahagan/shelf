"""E2E: a scan that comes back without a scan card is reported as a failure.

After an expired session the typed path (htmx) gets a 401 that names the sign-in
page, and must stay where it is. The camera path (fetch) follows the redirect and
gets the sign-in page with a 200, which must not land in the results list. Both
say that you are signed out. An HTTP
error on a typed scan must say something.

Toasts are recorded by a `MutationObserver` installed before the first
navigation (G82): a toast removes itself after 3 s. The recorder takes every
toast, so "one toast" also means "no 'Done' beside it". A 500 and an aborted
request log a console error, so these tests end with `assert_page_clean` (G168).
Cards are rendered from the real templates.
"""
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, template_env

pytestmark = pytest.mark.e2e

CODE = "9780000194022"
LOST = "No reply from Shelf. If you made a change, reload to check whether it was saved."
SIGNED_OUT = "You are signed out. Sign in and try again."

PAGES = {
    "scan": {"path": "/scan", "api": "/api/scan", "field": "#isbn-input",
             "list": "#scan-results", "data": "scanPage"},
    "shelf_fill": {"path": "/shelf-fill", "api": "/api/shelf-fill/scan",
                   "field": "#shelf-fill-barcode", "list": "#shelf-fill-results",
                   "data": "shelfFillPage"},
}

_WATCH = """
window.__toasts = [];
new MutationObserver(function (records) {
    records.forEach(function (r) {
        if (r.target.id !== 'toast-container') return;
        r.addedNodes.forEach(function (n) {
            window.__toasts.push([n.textContent, n.className.split(' ')[0]]);
        });
    });
}).observe(document, { childList: true, subtree: true });
"""


@pytest.fixture(params=sorted(PAGES))
def where(request):
    return PAGES[request.param]


@pytest.fixture(scope="module")
def shelf_id(live_server, setup_admin):
    """One shelf per server. test_scan_sounds.py imports this fixture, and in a
    serial run both files share a server, so the shelf may be there already."""
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        name = ("Scan Failures Shelf",)
        row = conn.execute("SELECT id FROM locations WHERE name = ?", name).fetchone()
        if row:
            return row[0]
        cur = conn.execute("INSERT INTO locations (name) VALUES (?)", name)
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


@pytest.fixture
def scan_at(live_server, browser, setup_admin, shelf_id):
    """Open one of PAGES, signed in, with the toast recorder running."""
    ctx = browser.new_context()
    pg = attach_page_guard(ctx.new_page())
    pg.add_init_script(_WATCH)

    def open_(where):
        pg.goto(f"{live_server['url']}/login")
        pg.fill("input[name=username]", setup_admin["username"])
        pg.fill("input[name=password]", setup_admin["password"])
        pg.click("button[type=submit]")
        pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
        pg.goto(live_server["url"] + where["path"])
        pg.wait_for_load_state("networkidle")
        if where["data"] == "shelfFillPage":
            pg.select_option("#shelf-fill-location", str(shelf_id))
            expect(pg.locator("#shelf-fill-summary")).to_have_attribute(
                "data-location-id", str(shelf_id))
            expect(pg.locator(".htmx-added")).to_have_count(0)
        return pg

    yield open_
    assert_page_clean(pg)
    ctx.close()


def _type(pg, where):
    pg.fill(where["field"], CODE)
    pg.press(where["field"], "Enter")


def _on_scan(pg, where):
    """Scan through the camera path, overlay on screen, and wait for the end."""
    pg.evaluate(
        """async ([name, code]) => {
            const data = Alpine.$data(document.querySelector(`[x-data="${name}"]`));
            data.cameraActive = true;
            await data.onScan(code);
        }""", [where["data"], CODE])


def _sign_in_page(r):
    return r.request.method == "GET" and r.url.split("?")[0].endswith("/login")


def _refused(where):
    """The scan route's answer to an expired session."""
    return lambda r: (r.request.method == "POST" and r.status == 401
                      and r.url.split("?")[0].endswith(where["api"]))


def _toasts(pg):
    """Every toast raised so far, once the reply has been handled."""
    waited = 0
    while not pg.evaluate("window.__toasts.length") and waited < 5_000:
        pg.wait_for_timeout(50)
        waited += 50
    pg.wait_for_timeout(300)  # a second toast would come in the same turn
    return pg.evaluate("window.__toasts")


def _assert_no_sign_in_page(pg, where):
    assert pg.locator(f"{where['list']} input[type=password]").count() == 0, (
        "the sign-in page is in the results list")


def _pill(pg):
    return pg.locator('[x-show="scanPaused"] span.rounded-full')


def test_a_typed_scan_with_an_expired_session(scan_at, where):
    pg = scan_at(where)
    address = pg.url
    pg.context.clear_cookies()
    with pg.expect_response(_refused(where)):
        _type(pg, where)
    toasts = _toasts(pg)
    assert pg.url == address
    _assert_no_sign_in_page(pg, where)
    assert toasts == [[SIGNED_OUT, "bg-shelf-error"]]


def test_a_camera_scan_with_an_expired_session(scan_at, where):
    """The overlay says so and links to sign-in; the next scan's 500 has no link."""
    pg = scan_at(where)
    panel = "(document.getElementById('shelf-fill-summary') || {}).outerHTML || ''"
    before = pg.evaluate(panel)
    pg.context.clear_cookies()
    _on_scan(pg, where)
    _assert_no_sign_in_page(pg, where)
    overlay = pg.locator('[x-show="scanPaused"]')
    expect(overlay.get_by_test_id("overlay-title")).to_have_text(SIGNED_OUT)
    expect(_pill(pg)).to_be_visible()
    expect(_pill(pg)).to_have_class(re.compile(r"\bbg-shelf-error/30\b"))
    assert pg.evaluate(panel) == before
    link = overlay.get_by_test_id("overlay-sign-in")
    expect(link).to_be_visible()
    expect(link).to_have_attribute("href", "/login")

    pg.route("**" + where["api"], lambda route: route.fulfill(status=500, body=""))
    overlay.get_by_role("button", name="Scan Next").click()
    expect(overlay).to_be_hidden()
    _on_scan(pg, where)
    expect(overlay.get_by_test_id("overlay-title")).to_have_text("Scan failed")
    expect(_pill(pg)).to_be_visible()
    expect(link).to_be_hidden()


def test_a_camera_scan_answered_by_a_plain_401(scan_at, where):
    """A user removed during the request gets a 401, not the redirect to sign-in."""
    pg = scan_at(where)
    pg.route("**" + where["api"], lambda route: route.fulfill(status=401, body=""))
    _on_scan(pg, where)
    overlay = pg.locator('[x-show="scanPaused"]')
    expect(overlay.get_by_test_id("overlay-title")).to_have_text(SIGNED_OUT)
    expect(overlay.get_by_test_id("overlay-sign-in")).to_be_visible()


def test_a_typed_scan_answered_by_a_500(scan_at, where):
    pg = scan_at(where)
    pg.route("**" + where["api"], lambda route: route.fulfill(status=500, body=""))
    _type(pg, where)
    assert _toasts(pg) == [["Scan failed", "bg-shelf-error"]]
    expect(pg.locator(where["field"])).to_have_value("")
    expect(pg.locator(where["field"])).to_be_focused()


def test_a_rate_limited_scan_raises_only_the_limiters_toast(scan_at, where):
    from starlette.requests import Request

    from app.main import _refusal

    refusal = _refusal(Request({"type": "http", "headers": [(b"hx-request", b"true")]}), 7)
    assert "shelfRefused" in refusal.headers["HX-Trigger"]
    pg = scan_at(where)
    pg.route("**" + where["api"], lambda route: route.fulfill(
        status=refusal.status_code, headers=dict(refusal.headers), body=refusal.body))
    _type(pg, where)
    assert _toasts(pg) == [["Too many requests — try again in 7 s", "bg-shelf-error"]]


def test_a_scan_lost_by_the_network_raises_only_the_no_reply_toast(scan_at, where):
    pg = scan_at(where)
    pg.route("**" + where["api"], lambda route: route.abort("failed"))
    _type(pg, where)
    assert _toasts(pg) == [[LOST, "bg-shelf-error"]]


def test_a_pick_with_an_expired_session_keeps_its_card(scan_at, where):
    card = template_env().get_template("fragments/scan_result.html").render(
        status="legacy_ambiguous", isbn=CODE, mode="add", media_type="book",
        scan_action=where["api"],
        legacy_candidates=[{"isbn13": CODE, "isbn10": "0000194026",
                            "title": "Dune", "authors": "Frank Herbert"}])
    pg = scan_at(where)
    pg.route("**" + where["api"],
             lambda route: route.fulfill(content_type="text/html", body=card))
    _type(pg, where)
    shown = pg.locator(f"{where['list']} [data-scan-status=legacy_ambiguous]")
    expect(shown).to_have_count(1)
    expect(pg.locator(".htmx-added")).to_have_count(0)  # htmx has bound the pick (G189)
    pg.unroute("**" + where["api"])
    pg.evaluate("window.__toasts = []")

    address = pg.url
    pick = shown.locator("form button[type=submit]").first
    pg.context.clear_cookies()
    with pg.expect_response(_refused(where)):
        pick.click()
    toasts = _toasts(pg)
    assert pg.url == address
    _assert_no_sign_in_page(pg, where)
    expect(shown).to_have_count(1)
    # Not the pick: the next scan would be lost there, and its Enter would press it.
    expect(pg.locator(where["field"])).to_be_focused()
    assert toasts == [[SIGNED_OUT, "bg-shelf-error"]]


def test_look_up_again_with_an_expired_session_keeps_the_page(scan_at, live_server, shelf_id):
    """The session panel's button scans too, though it has no mark of a scan form."""
    where = PAGES["shelf_fill"]
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        session = conn.execute(
            "INSERT INTO fill_sessions (household_id, name, location_id, location_name) "
            "SELECT household_id, 'Expired look up', id, name FROM locations WHERE id = ?",
            (shelf_id,)).lastrowid
        conn.execute(
            "INSERT INTO fill_entries (household_id, session_id, request_key, barcode, location_id, result) "
            "SELECT household_id, id, 'expired-look-up', ?, location_id, 'deferred' FROM fill_sessions WHERE id = ?",
            (CODE, session))
        conn.commit()
    finally:
        conn.close()
    pg = scan_at(where)
    pg.goto(f"{live_server['url']}/shelf-fill?session={session}")
    pg.wait_for_load_state("networkidle")
    button = pg.get_by_role("button", name="Look up again")
    expect(button).to_have_count(1)
    address = pg.url
    pg.context.clear_cookies()
    with pg.expect_response(_refused(where)):
        button.click()
    toasts = _toasts(pg)
    assert pg.url == address
    _assert_no_sign_in_page(pg, where)
    # Not the button: the next scan would be lost there, and its Enter would press it.
    expect(pg.locator(where["field"])).to_be_focused()
    assert toasts == [[SIGNED_OUT, "bg-shelf-error"]]


def test_an_unplaced_item_is_a_warning_in_the_overlay(scan_at):
    where = PAGES["shelf_fill"]
    card = template_env().get_template("fragments/shelf_fill_unplaced.html").render(
        status="added", title="Dune", authors="Frank Herbert", item_id=7,
        media_type="book", cover_path="", summary=None,
        reason="Shelf could not save its place on the shelf.")
    pg = scan_at(where)
    pg.route("**" + where["api"],
             lambda route: route.fulfill(content_type="text/html", body=card))
    _on_scan(pg, where)
    expect(_pill(pg)).to_have_text("placement incomplete")
    expect(_pill(pg)).to_have_class(re.compile(r"\bbg-shelf-warning/30\b"))
    outcome = pg.evaluate("(html) => scanCardOutcome(scanReplyCard(html))", card)
    assert (outcome["status"], outcome["ok"], outcome["warn"], outcome["info"]) == (
        "added", False, True, False)


@pytest.mark.parametrize("context, label", [
    ({"fill_unplaced": True, "title": "Dune", "item_id": 7, "media_type": "book",
      "location_name": "Shelf 9"}, "Already recorded in this session"),
    ({"item_unavailable": True}, "Already recorded in this session"),
    ({"fill_decided": True, "isbn": CODE},
     "Someone has filed or removed this one, so nothing was filed."),
], ids=["unplaced", "unavailable", "decided"])
def test_a_card_without_a_badge_never_says_shelved_in_the_overlay(scan_at, context, label):
    where = PAGES["shelf_fill"]
    card = template_env().get_template("fragments/shelf_fill_result.html").render(
        fill_no_summary=True, **context)
    pg = scan_at(where)
    pg.route("**" + where["api"],
             lambda route: route.fulfill(content_type="text/html", body=card))
    _on_scan(pg, where)
    expect(_pill(pg)).to_have_text(label)


def test_a_filed_item_that_needs_a_place_is_a_warning(scan_at):
    """The second argument: 'added' is only done where no shelf place is due."""
    pg = scan_at(PAGES["scan"])
    template = template_env().get_template("fragments/scan_result.html")
    flags = {}
    for status in ("added", "promoted", "restored", "moved", "duplicate", "error"):
        card = template.render(status=status, isbn=CODE, title="Dune", item_id=7,
                               media_type="book", message="x", mode="add")
        flags[status] = pg.evaluate(
            """(html) => [false, true].map((needs) => {
                const o = scanCardOutcome(scanReplyCard(html), needs);
                return o.ok ? 'ok' : o.warn ? 'warn' : o.info ? 'info' : 'failed';
            })""", card)
    assert flags == {"added": ["ok", "warn"], "promoted": ["ok", "warn"],
                     "restored": ["ok", "warn"],
                     "moved": ["ok", "ok"], "duplicate": ["warn", "warn"],
                     "error": ["failed", "failed"]}


def test_a_mode_switch_with_an_expired_session(scan_at):
    where = PAGES["scan"]
    pg = scan_at(where)
    pg.context.clear_cookies()
    with pg.expect_response(_sign_in_page):
        pg.get_by_role("button", name="Wishlist", exact=True).click()
    toasts = _toasts(pg)
    _assert_no_sign_in_page(pg, where)
    assert toasts == [["Could not load recent scans", "bg-shelf-error"]]
