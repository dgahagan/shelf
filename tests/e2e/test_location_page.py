"""E2E: the page of one location, and the links that leave it.

Each case boots its own server (G34) with a small tree: Study holds one book,
and its shelves A, B and C hold the rest. Shelf A holds two books with three
copies, so the page reads "2 items, 3 copies" there and Browse must agree.
Seeds go in through plain SQL, committed before the first request (G48).
Browser-side storage is seeded after sign-in, on a page of the same origin
(G52); requests are armed before the click that sends them (G83).
"""
import re
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _CONSOLE_ERRORS_ATTR,
    _SERVER_ERRORS_ATTR,
    _run_setup_wizard,
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
)

pytestmark = pytest.mark.e2e

DESKTOP = {"width": 1280, "height": 800}
MOBILE = {"width": 390, "height": 844}
VIEWPORTS = [pytest.param(DESKTOP, id="desktop"), pytest.param(MOBILE, id="phone")]


def _seed(server, long_names=False):
    """The tree and its books. Returns the place ids by short name."""
    ids = {}
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        conn.execute("PRAGMA foreign_keys=ON")

        def place(key, name, parent=None):
            ids[key] = conn.execute(
                "INSERT INTO locations (name, label, parent_id) VALUES (?, ?, ?)",
                (name, name, ids.get(parent)),
            ).lastrowid

        if long_names:
            place("study", "W" * 200)
            place("a", "M" * 200, "study")
        else:
            place("study", "Study")
            place("a", "Shelf A", "study")
        place("b", "Shelf B", "study")
        place("c", "Shelf C", "study")
        conn.commit()
    finally:
        conn.close()

    def book(title, *places):
        item = insert_item(server["data_dir"], title=title)
        db = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
        try:
            for number, key in enumerate(places, 1):
                db.execute(
                    "INSERT INTO item_copies (item_id, copy_number, location_id) VALUES (?, ?, ?)",
                    (item, number, ids[key]),
                )
            db.commit()
        finally:
            db.close()

    book("Lp Atlas", "a", "a")
    book("Lp Bible", "a")
    book("Lp Cat", "b")
    book("Lp Dune", "study")
    return ids


def _sign_in(pg, base, credentials, expect_url=None):
    pg.fill("input[name=username]", credentials["username"])
    pg.fill("input[name=password]", credentials["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(expect_url or f"{base}/", timeout=10_000)


def _boot(server_factory, browser, viewport, **seed):
    """A fresh server with the tree, and a signed-in page. -> (base, ctx, pg, ids, server, credentials)."""
    server = server_factory()
    base = server["url"]
    credentials = _run_setup_wizard(browser, base)
    ids = _seed(server, **seed)
    ctx = browser.new_context(viewport=viewport)
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{base}/login")
    _sign_in(pg, base, credentials)
    return base, ctx, pg, ids, server, credentials


def _finish(pg, ctx):
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()


def _stored(pg, key):
    return pg.evaluate("k => localStorage.getItem(k)", key)


def _store(pg, **values):
    pg.evaluate("o => Object.entries(o).forEach(([k, v]) => localStorage.setItem(k, v))", values)


def _audit_rows(server):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        return conn.execute("SELECT COUNT(*) FROM audit_sessions").fetchone()[0]
    finally:
        conn.close()


# 1 --------------------------------------------------------------------------


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_walk_the_tree_and_agree_with_browse(server_factory, browser, viewport):
    base, ctx, pg, ids, _, _ = _boot(server_factory, browser, viewport)
    pg.goto(f"{base}/location/{ids['study']}")
    expect(pg.get_by_test_id("location-title")).to_have_text("Study")
    expect(pg.get_by_test_id("location-here")).to_have_text("1 item, 1 copy")
    below = pg.get_by_test_id("location-below")
    expect(below).to_have_text("4 items, 5 copies")

    # The number beside a child is the child's own.
    expect(pg.get_by_test_id(f"location-child-count-{ids['a']}")).to_have_text("2 items")
    pg.get_by_test_id(f"location-child-{ids['a']}").click()
    expect(pg).to_have_url(f"{base}/location/{ids['a']}")
    expect(pg.get_by_test_id("location-title")).to_have_text("Shelf A")
    here = pg.get_by_test_id("location-here")
    expect(here).to_have_text("2 items, 3 copies")
    expect(pg.get_by_test_id("location-actions")).to_be_visible()

    with pg.expect_navigation():
        here.click()
    expect(pg.locator("#collection-count")).to_have_text("(2)")

    # Back up by the path, then the wide number against Browse's wide number.
    pg.go_back()
    expect(pg.get_by_test_id("location-title")).to_have_text("Shelf A")
    with pg.expect_navigation():
        pg.get_by_test_id("location-path").get_by_role("link", name="Study").click()
    expect(pg).to_have_url(f"{base}/location/{ids['study']}")
    expect(pg.get_by_test_id("location-title")).to_have_text("Study")
    with pg.expect_navigation():
        pg.get_by_test_id("location-below").click()
    expect(pg.locator("#collection-count")).to_have_text("(4)")
    _finish(pg, ctx)


# 2 --------------------------------------------------------------------------


def test_shelf_fill_opens_at_the_page_location(server_factory, browser):
    base, ctx, pg, ids, _, _ = _boot(server_factory, browser, DESKTOP)
    _store(pg, shelf_fill_location=str(ids["b"]))
    pg.goto(f"{base}/location/{ids['a']}")
    with pg.expect_navigation():
        pg.get_by_test_id("location-shelf-fill").click()
    select = pg.locator("#shelf-fill-location")
    expect(select).to_have_value(str(ids["a"]))
    expect(pg.get_by_test_id("shelf-fill-summary-counts")).to_contain_text("3 items on this shelf")
    expect(pg).to_have_url(f"{base}/shelf-fill")
    assert _stored(pg, "shelf_fill_location") == str(ids["a"])

    # A later choice is not undone by a reload.
    select.select_option(str(ids["c"]))
    expect(pg.get_by_test_id("shelf-fill-summary-counts")).to_contain_text("Empty shelf")
    pg.reload()
    expect(select).to_have_value(str(ids["c"]))
    _finish(pg, ctx)


# 3 --------------------------------------------------------------------------


def test_audit_opens_at_the_page_location_and_starts_nothing(server_factory, browser):
    base, ctx, pg, ids, server, _ = _boot(server_factory, browser, DESKTOP)
    _store(pg, shelf_scan_mode="lookup", shelf_location=str(ids["b"]))
    pg.goto(f"{base}/location/{ids['a']}")
    with pg.expect_navigation():
        pg.get_by_test_id("location-audit").click()
    select = pg.locator("#location")
    expect(select).to_have_value(str(ids["a"]))
    expect(pg.get_by_test_id("audit-strip-body")).to_be_visible()
    expect(pg).to_have_url(f"{base}/scan")
    assert _stored(pg, "shelf_scan_mode") == "inventory"
    assert _stored(pg, "shelf_location") == str(ids["a"])
    pg.wait_for_timeout(300)
    assert _audit_rows(server) == 0
    assert not pg.get_by_test_id("audit-strip-body").get_attribute("data-audit-id")

    select.select_option(str(ids["c"]))
    pg.reload()
    expect(pg.get_by_test_id("audit-strip-body")).to_be_visible()
    expect(select).to_have_value(str(ids["c"]))
    assert _audit_rows(server) == 0
    _finish(pg, ctx)


# 4 --------------------------------------------------------------------------


def test_an_open_location_audit_wins_over_the_link(server_factory, browser):
    base, ctx, pg, ids, _, _ = _boot(server_factory, browser, DESKTOP)
    pg.goto(f"{base}/scan?mode=inventory&location={ids['a']}")
    body = pg.get_by_test_id("audit-strip-body")
    expect(body).to_be_visible()
    # htmx binds the button when the strip settles (G189).
    expect(pg.locator("#audit-strip .htmx-added")).to_have_count(0)
    pg.get_by_test_id("audit-start-location").click()
    expect(body).to_have_attribute("data-audit-id", re.compile(r"\d+"))
    audit = body.get_attribute("data-audit-id")

    pg.goto(f"{base}/location/{ids['b']}")
    with pg.expect_navigation():
        pg.get_by_test_id("location-audit").click()
    expect(body).to_have_attribute("data-audit-id", audit)
    expect(pg.locator("#location")).to_have_value(str(ids["a"]))
    expect(pg.get_by_test_id("audit-strip-title")).to_contain_text("Shelf A")
    pg.wait_for_timeout(200)
    assert _stored(pg, "shelf_location") == str(ids["a"])
    _finish(pg, ctx)


# 5 --------------------------------------------------------------------------


def test_an_id_that_is_not_in_the_list_changes_nothing_stored(server_factory, browser):
    base, ctx, pg, ids, _, _ = _boot(server_factory, browser, DESKTOP)
    a = str(ids["a"])
    _store(pg, shelf_fill_location=a, shelf_location=a, shelf_scan_mode="lookup")

    pg.goto(f"{base}/shelf-fill?location=999999")
    expect(pg.locator("#shelf-fill-location")).to_have_value(a)
    pg.wait_for_timeout(300)
    assert _stored(pg, "shelf_fill_location") == a

    pg.goto(f"{base}/scan?mode=inventory&location=999999")
    expect(pg.locator("#location")).to_have_value(a)
    expect(pg.get_by_test_id("audit-strip-body")).to_be_hidden()
    pg.wait_for_timeout(300)
    assert _stored(pg, "shelf_location") == a
    assert _stored(pg, "shelf_scan_mode") == "lookup"
    assert _stored(pg, "shelf_fill_location") == a
    _finish(pg, ctx)


# 6 --------------------------------------------------------------------------


def test_signed_out_to_a_location_returns_to_it(server_factory, browser):
    server = server_factory()
    base = server["url"]
    credentials = _run_setup_wizard(browser, base)
    ids = _seed(server)
    ctx = browser.new_context()
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{base}/location/{ids['a']}")
    expect(pg).to_have_url(f"{base}/login?next=location-{ids['a']}")

    pg.fill("input[name=username]", credentials["username"])
    pg.fill("input[name=password]", "not the password")
    with pg.expect_response(lambda r: r.url == f"{base}/login" and r.request.method == "POST") as wrong:
        pg.click("button[type=submit]")
    assert wrong.value.status == 401
    expect(pg.locator("body")).to_contain_text("Invalid username or password")

    _sign_in(pg, base, credentials, f"{base}/location/{ids['a']}")
    expect(pg.get_by_test_id("location-title")).to_have_text("Shelf A")

    # The wrong password is the only expected console error (G168).
    assert not getattr(pg, _SERVER_ERRORS_ATTR)
    logged = getattr(pg, _CONSOLE_ERRORS_ATTR)
    assert len(logged) == 1 and "Failed to load resource" in logged[0], logged
    assert_page_clean(pg)
    ctx.close()


# 7 --------------------------------------------------------------------------


@pytest.fixture
def link_site():
    """A page on another host (127.0.0.1) that links to a path of Shelf at localhost."""
    state = {"href": ""}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = (
                '<!doctype html><html><head><link rel="icon" href="data:,"></head>'
                f'<body><a id="go" href="{state["href"]}">go</a></body></html>'
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    site = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=site.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"url": f"http://127.0.0.1:{site.server_address[1]}/", "state": state}
    finally:
        site.shutdown()
        site.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize("signed_in", [True, False], ids=["signed-in", "signed-out"])
def test_a_link_from_another_site_ends_on_the_location(server_factory, browser, link_site, signed_in):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    ids = _seed(server)
    base = f"http://localhost:{server['port']}"  # G139: another host, not another port
    target = f"{base}/location/{ids['a']}"
    link_site["state"]["href"] = target
    ctx = browser.new_context()
    pg = attach_page_guard(ctx.new_page())
    if signed_in:
        pg.goto(f"{base}/login")
        _sign_in(pg, base, credentials)
    responses = []
    pg.on("response", lambda r: responses.append(r))
    pg.goto(link_site["url"])
    pg.click("#go")
    if signed_in:
        pg.wait_for_url(target, timeout=10_000)
        # The first leg is the bounce: cookie withheld, answered 200 + Refresh.
        assert [r for r in responses if r.url == target and r.status == 200 and "refresh" in r.headers]
    else:
        pg.wait_for_url(re.compile(r"/login"), timeout=10_000)
        _sign_in(pg, base, credentials, target)
    expect(pg.get_by_test_id("location-title")).to_have_text("Shelf A")
    assert pg.url == target
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()


# 8 --------------------------------------------------------------------------


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_unbroken_long_names_do_not_widen_the_page(server_factory, browser, viewport):
    base, ctx, pg, ids, _, _ = _boot(server_factory, browser, viewport, long_names=True)
    for key in ("study", "a"):
        pg.goto(f"{base}/location/{ids[key]}")
        expect(pg.get_by_test_id("location-title")).to_have_text(re.compile("^[WM]{200}$"))
        widths = pg.evaluate(
            "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
        )
        assert widths[0] <= widths[1], (key, widths)
    _finish(pg, ctx)
