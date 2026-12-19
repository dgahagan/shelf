"""E2E: importing finished Audiobookshelf books from the Account page.

A stub Audiobookshelf answers `GET /api/me` for two accounts and records every
request, so the walk (save a key, Test, Check, untick one, Import, Check again,
the item page) runs against the real routes with nothing leaving the machine.
The stub can hold one reply, which is how the races are made: a Check reply
that lands after the key was replaced or removed, or after an import, and a key
saved or removed while an import waits on Audiobookshelf. Console errors and 5xx responses are asserted
by `assert_page_quiet` (G168).
"""
import json
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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

ALICE, BOB, WRONG = "key-alice", "key-bob", "key-wrong"
LONG_USER = "U" * 100
LONG_TITLE = "W" * 200
LONG_LIBRARY = "L" * 100

VIEWPORTS = {
    "desktop": {"width": 1280, "height": 800},
    "mobile": {"width": 390, "height": 844},
}


class Gate:
    """One held reply: set `arrived` when the request is in, wait for `release`."""

    def __init__(self, key):
        self.key = key
        self.arrived = threading.Event()
        self.release = threading.Event()
        self.answered = threading.Event()


class AbsStub:
    def __init__(self):
        self.accounts: dict[str, dict] = {}
        self.requests: list[tuple[str, str]] = []
        self.gate: Gate | None = None
        self.delay = 0.0
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _answer(self, status, body, ctype="application/json"):
                data = body if isinstance(body, bytes) else body.encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _any(self):
                stub.requests.append((self.command, self.path))
                if self.command != "GET" or self.path != "/api/me":
                    return self._answer(404, "no")
                key = self.headers.get("Authorization", "").removeprefix("Bearer ")
                me = stub.accounts.get(key)
                gate = stub.gate
                if gate is not None and gate.key == key:
                    stub.gate = None
                    gate.arrived.set()
                    gate.release.wait(20)
                if stub.delay:
                    time.sleep(stub.delay)
                try:
                    if me is None:
                        return self._answer(401, "Unauthorized", "text/plain")
                    self._answer(200, json.dumps(me))
                except OSError:
                    pass  # the app gave up on a reply that was held
                finally:
                    if gate is not None and gate.key == key:
                        gate.answered.set()

            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def hold(self, key) -> Gate:
        self.gate = Gate(key)
        return self.gate


@pytest.fixture
def abs_stub():
    stub = AbsStub()
    stub.thread.start()
    try:
        yield stub
    finally:
        stub.server.shutdown()
        stub.server.server_close()
        stub.thread.join(timeout=5)


def _ms(days_ago: float) -> int:
    return int((time.time() - days_ago * 86400) * 1000)


def _finished(progress_id: str, library_item: str, days_ago: float) -> dict:
    finished = _ms(days_ago)
    return {
        "id": progress_id, "libraryItemId": library_item, "mediaItemType": "book",
        "isFinished": True, "finishedAt": finished, "startedAt": finished - 3 * 86400 * 1000,
    }


def _me(account_id: str, username: str, *rows) -> dict:
    return {"id": account_id, "username": username, "mediaProgress": list(rows)}


class Reader:
    """A signed-in page on a server whose Audiobookshelf is the stub."""

    def __init__(self, page, server, creds):
        self.page, self.server, self.creds = page, server, creds
        self.base = server["url"]
        self.db_path = server["data_dir"] / "shelf.db"

    def sql(self, query, args=()):
        conn = sqlite3.connect(str(self.db_path))
        try:
            rows = conn.execute(query, args).fetchall()
            conn.commit()
            return rows
        finally:
            conn.close()

    def book(self, title, abs_id, media_type="audiobook", **fields) -> int:
        return insert_item(self.server["data_dir"], title=title, media_type=media_type,
                           abs_id=abs_id, **fields)

    def open_account(self):
        self.page.goto(f"{self.base}/account")
        self.page.wait_for_load_state("networkidle")
        expect(self.page.get_by_test_id("account-section-abs")).to_be_visible()

    def save_key(self, key, expect_message="Audiobookshelf key saved"):
        pg = self.page
        pg.get_by_test_id("account-abs-token").fill(key)
        with pg.expect_response(lambda r: r.url.endswith("/api/account/audiobookshelf")):
            pg.get_by_test_id("account-abs-save").click()
        expect(pg.get_by_test_id("account-abs-result")).to_have_text(expect_message)

    def check(self, press=None):
        """Press Check, or call `press`, and wait until its answer can be used."""
        pg = self.page
        # Emptied first, so an earlier answer cannot pass for this one.
        pg.evaluate("document.getElementById('abs-finished-result').replaceChildren()")
        with pg.expect_response(lambda r: r.url.endswith("/api/account/audiobookshelf/finished")):
            (press or pg.get_by_test_id("abs-finished-check").click)()
        expect(pg.get_by_test_id("abs-finished-heading").or_(
            pg.get_by_test_id("abs-finished-error"))).to_be_visible()
        self.settled()

    def settled(self):
        """Call it after an assertion that the swap landed: it also passes before one."""
        expect(self.page.locator(".htmx-added")).to_have_count(0)  # G189

    def do_import(self):
        pg = self.page
        with pg.expect_response(lambda r: r.url.endswith("/api/account/audiobookshelf/import")):
            pg.get_by_test_id("abs-finished-import").click()
        expect(pg.get_by_test_id("abs-finished-imported")).to_be_visible()
        self.settled()

    def titles(self):
        return self.page.locator('[data-testid="abs-finished-row"]')

    def no_scroll(self):
        pg = self.page
        widths = pg.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        assert widths[0] <= widths[1], widths


@pytest.fixture
def reader_for(browser, server_factory, abs_stub):
    """`reader_for(viewport)` -> a signed-in Reader; contexts close at teardown."""
    contexts = []
    server = server_factory({"ABS_URL": abs_stub.url})
    creds = _run_setup_wizard(browser, server["url"])

    def make(viewport=None) -> Reader:
        ctx = browser.new_context(viewport=viewport or VIEWPORTS["desktop"])
        contexts.append(ctx)
        page = attach_page_guard(ctx.new_page())
        page.goto(f"{server['url']}/login")
        page.fill("input[name=username]", creds["username"])
        page.fill("input[name=password]", creds["password"])
        page.click("button[type=submit]")
        page.wait_for_url(f"{server['url']}/", timeout=10_000)
        return Reader(page, server, creds)

    try:
        yield make
    finally:
        for ctx in contexts:
            ctx.close()


def _assert_only_me_was_asked(abs_stub, upc_stub):
    assert abs_stub.requests, "Audiobookshelf was never asked"
    assert set(abs_stub.requests) == {("GET", "/api/me")}, set(abs_stub.requests)
    assert not [r for r in upc_stub["requests"] if r[0] == "/hardcover/graphql"]


@pytest.mark.parametrize("viewport", VIEWPORTS.values(), ids=VIEWPORTS.keys())
def test_the_walk_from_saving_a_key_to_the_item_page(reader_for, abs_stub, upc_stub, viewport):
    abs_stub.accounts[ALICE] = _me(
        "acct-alice", "alice",
        _finished("p1", "li-1", 3), _finished("p2", "li-2", 2), _finished("p3", "li-3", 1),
        _finished("p9", "li-unknown", 1),
    )
    me = reader_for(viewport)
    page = me.page
    ids = {n: me.book(f"Walk Book {n}", f"li-{n}") for n in (1, 2, 3)}
    me.open_account()

    expect(page.get_by_test_id("abs-finished-check")).to_be_disabled()
    # Test with a typed key shows the account's name; nothing is saved yet.
    page.get_by_test_id("account-abs-token").fill(ALICE)
    page.get_by_test_id("account-abs-test").click()
    expect(page.get_by_test_id("account-abs-test-result")).to_contain_text("alice")
    me.save_key(ALICE)
    expect(page.get_by_test_id("abs-finished-check")).to_be_enabled()

    me.check()
    expect(page.get_by_test_id("abs-finished-heading")).to_contain_text("alice")
    expect(page.get_by_test_id("abs-finished-heading")).to_be_focused()
    expect(me.titles()).to_have_count(3)
    expect(page.get_by_test_id("abs-finished-counts")).to_contain_text("Not in Shelf: 1")
    boxes = page.get_by_test_id("abs-finished-form").get_by_role("checkbox")
    expect(boxes).to_have_count(3)
    for i in range(3):
        expect(boxes.nth(i)).to_be_checked()
    left_out_row = 2
    left_out = me.titles().nth(left_out_row).locator("a").inner_text()
    boxes.nth(left_out_row).uncheck()

    me.do_import()
    expect(page.get_by_test_id("abs-finished-imported")).to_have_text("Import finished")
    expect(page.get_by_test_id("abs-finished-imported")).to_be_focused()
    expect(page.get_by_test_id("abs-finished-result-counts")).to_have_text("Imported: 2")
    expect(page.get_by_test_id("abs-finished-check")).to_be_enabled()

    me.check()
    expect(me.titles()).to_have_count(1)
    expect(me.titles().first).to_contain_text(left_out)
    expect(page.get_by_test_id("abs-finished-counts")).to_contain_text("Already imported: 2")
    if viewport["width"] < 640:
        me.no_scroll()

    done = [i for n, i in ids.items() if f"Walk Book {n}" != left_out]
    assert len(done) == 2
    page.goto(f"{me.base}/item/{done[0]}")
    page.wait_for_load_state("networkidle")
    expect(page.get_by_test_id("reading-history-summary")).to_contain_text("1 time")
    page.get_by_test_id("reading-history-summary").click()
    expect(page.get_by_test_id("read-row")).to_have_count(1)
    expect(page.get_by_test_id("read-outcome")).to_have_text("Read")
    status = me.sql("SELECT reading_status FROM user_item_state WHERE item_id = ?", (done[0],))
    assert status == [("read",)]
    other = [i for i in ids.values() if i not in done][0]
    assert me.sql("SELECT COUNT(*) FROM user_reads WHERE item_id = ?", (other,)) == [(0,)]

    _assert_only_me_was_asked(abs_stub, upc_stub)
    assert_page_quiet(page)


def test_a_wrong_key_shows_the_refusal_sentence(reader_for, abs_stub, upc_stub):
    abs_stub.accounts[ALICE] = _me("acct-alice", "alice")
    me = reader_for()
    page = me.page
    me.open_account()
    refusal = "Audiobookshelf refused this key"

    page.get_by_test_id("account-abs-token").fill(WRONG)
    page.get_by_test_id("account-abs-test").click()
    expect(page.get_by_test_id("account-abs-test-result")).to_contain_text(refusal)

    me.save_key(WRONG)
    me.check()
    expect(page.get_by_test_id("abs-finished-error")).to_contain_text(refusal)
    expect(page.get_by_test_id("abs-finished-error")).to_be_focused()
    expect(page.get_by_test_id("abs-finished-form")).to_have_count(0)
    _assert_only_me_was_asked(abs_stub, upc_stub)
    assert_page_quiet(page)


def test_replacing_the_key_empties_the_preview(reader_for, abs_stub):
    abs_stub.accounts[ALICE] = _me("acct-alice", "alice", _finished("p1", "li-1", 2))
    abs_stub.accounts[BOB] = _me("acct-bob", "bob", _finished("q1", "li-1", 1))
    me = reader_for()
    page = me.page
    me.book("Swap Book", "li-1")
    me.open_account()
    me.save_key(ALICE)
    me.check()
    expect(page.get_by_test_id("abs-finished-heading")).to_contain_text("alice")
    expect(me.titles()).to_have_count(1)

    me.save_key(BOB)
    expect(page.get_by_test_id("abs-finished-result")).to_be_empty()
    me.check()
    expect(page.get_by_test_id("abs-finished-heading")).to_contain_text("bob")
    assert_page_quiet(page)


def test_the_keyboard_path_keeps_focus_in_the_result(reader_for, abs_stub):
    abs_stub.accounts[ALICE] = _me(
        "acct-alice", "alice", _finished("p1", "li-1", 2), _finished("p2", "li-2", 1))
    me = reader_for()
    page = me.page
    me.book("Key Book 1", "li-1")
    me.book("Key Book 2", "li-2")
    me.open_account()
    me.save_key(ALICE)

    check = page.get_by_test_id("abs-finished-check")
    check.focus()
    me.check(press=lambda: page.keyboard.press("Enter"))
    expect(page.get_by_test_id("abs-finished-heading")).to_be_focused()

    page.keyboard.press("Tab")
    first = page.get_by_test_id("abs-finished-form").get_by_role("checkbox").first
    expect(first).to_be_focused()
    page.keyboard.press("Space")
    expect(first).not_to_be_checked()

    page.get_by_test_id("abs-finished-import").focus()
    with page.expect_response(lambda r: r.url.endswith("/audiobookshelf/import")):
        page.keyboard.press("Enter")
    expect(page.get_by_test_id("abs-finished-imported")).to_be_visible()
    me.settled()
    expect(page.get_by_test_id("abs-finished-imported")).to_be_focused()
    expect(page.get_by_test_id("abs-finished-result-counts")).to_have_text("Imported: 1")
    assert_page_quiet(page)


def test_importing_with_nothing_ticked_keeps_the_list(reader_for, abs_stub):
    abs_stub.accounts[ALICE] = _me("acct-alice", "alice", _finished("p1", "li-1", 2))
    me = reader_for()
    page = me.page
    me.book("Untick Book", "li-1")
    me.open_account()
    me.save_key(ALICE)
    me.check()
    page.get_by_test_id("abs-finished-form").get_by_role("checkbox").first.uncheck()
    with page.expect_response(lambda r: r.url.endswith("/audiobookshelf/import")):
        page.get_by_test_id("abs-finished-import").click()
    expect(page.locator("#abs-finished-refusal")).to_have_text("No book is selected.")
    me.settled()
    expect(me.titles()).to_have_count(1)
    expect(page.get_by_test_id("abs-finished-imported")).to_have_count(0)
    assert_page_quiet(page)


def test_a_key_saved_for_another_address_shows_the_sentence(reader_for, abs_stub):
    abs_stub.accounts[ALICE] = _me("acct-alice", "alice", _finished("p1", "li-1", 2))
    me = reader_for()
    page = me.page
    me.book("Moved Book", "li-1")
    me.open_account()
    me.save_key(ALICE)
    expect(page.get_by_test_id("account-abs-moved")).to_have_count(0)
    me.sql("UPDATE user_settings SET value = ? WHERE key = 'abs_token_url'", ("http://elsewhere.invalid:1",))

    me.open_account()
    expect(page.get_by_test_id("account-abs-moved")).to_be_visible()
    expect(page.get_by_test_id("account-abs-moved")).to_contain_text("server address has changed")
    expect(page.get_by_test_id("abs-finished-check")).to_be_disabled()
    expect(page.get_by_test_id("account-abs-test")).to_be_disabled()
    expect(page.get_by_test_id("account-abs-remove")).to_be_visible()
    assert_page_quiet(page)


@pytest.mark.parametrize("how", ["replace", "remove"])
def test_a_held_check_reply_is_never_drawn(reader_for, abs_stub, how):
    abs_stub.accounts[ALICE] = _me("acct-alice", "alice", _finished("p1", "li-1", 2))
    abs_stub.accounts[BOB] = _me("acct-bob", "bob", _finished("q1", "li-1", 1))
    me = reader_for()
    page = me.page
    me.book("Held Book", "li-1")
    me.open_account()
    me.save_key(ALICE)

    gate = abs_stub.hold(ALICE)
    page.get_by_test_id("abs-finished-check").click()
    assert gate.arrived.wait(10), "the Check never reached Audiobookshelf"
    if how == "replace":
        me.save_key(BOB)
    else:
        with page.expect_response(lambda r: r.url.endswith("/api/account/audiobookshelf")):
            page.get_by_test_id("account-abs-remove").click()
        expect(page.get_by_test_id("account-abs-result")).to_have_text("Audiobookshelf key removed")

    gate.release.set()
    assert gate.answered.wait(10)
    # The app has its reply now; give the browser every chance to draw it.
    page.wait_for_timeout(700)
    expect(page.get_by_test_id("abs-finished-result")).to_be_empty()
    expect(page.get_by_test_id("abs-finished-heading")).to_have_count(0)
    assert_page_quiet(page)


def test_a_new_key_during_an_import_ends_with_the_account_changed_answer(reader_for, abs_stub):
    abs_stub.accounts[ALICE] = _me("acct-alice", "alice", _finished("p1", "li-1", 2))
    abs_stub.accounts[BOB] = _me("acct-bob", "bob")
    me = reader_for()
    page = me.page
    book = me.book("Mid Import Book", "li-1")
    me.open_account()
    me.save_key(ALICE)
    me.check()
    expect(me.titles()).to_have_count(1)

    gate = abs_stub.hold(ALICE)
    page.get_by_test_id("abs-finished-import").click()
    assert gate.arrived.wait(10), "the import never reached Audiobookshelf"
    me.save_key(BOB)
    expect(page.get_by_test_id("abs-finished-result")).to_be_empty()

    gate.release.set()
    expect(page.get_by_test_id("abs-finished-imported")).to_have_text("Import stopped")
    expect(page.get_by_test_id("abs-finished-stopped")).to_contain_text("account changed during the import")
    me.settled()
    expect(page.get_by_test_id("abs-finished-check")).to_be_enabled()
    assert me.sql("SELECT COUNT(*) FROM user_reads WHERE item_id = ?", (book,)) == [(0,)]
    assert_page_quiet(page)


def test_a_held_check_never_replaces_the_import_result(reader_for, abs_stub):
    abs_stub.accounts[ALICE] = _me("acct-alice", "alice", _finished("p1", "li-1", 2))
    me = reader_for()
    page = me.page
    me.book("Overlap Book", "li-1")
    me.open_account()
    me.save_key(ALICE)
    me.check()

    gate = abs_stub.hold(ALICE)
    page.get_by_test_id("abs-finished-check").click()
    assert gate.arrived.wait(10), "the Check never reached Audiobookshelf"
    me.do_import()

    gate.release.set()
    assert gate.answered.wait(10)
    page.wait_for_timeout(700)  # the late answer, if it is still wanted, has time to land
    expect(page.get_by_test_id("abs-finished-imported")).to_have_text("Import finished")
    expect(page.get_by_test_id("abs-finished-result-counts")).to_have_text("Imported: 1")
    expect(page.get_by_test_id("abs-finished-heading")).to_have_count(0)
    expect(page.get_by_test_id("abs-finished-check")).to_be_enabled()
    me.check()
    expect(page.get_by_test_id("abs-finished-counts")).to_contain_text("Already imported: 1")
    assert_page_quiet(page)


def test_check_stays_disabled_when_the_key_is_removed_during_an_import(reader_for, abs_stub):
    abs_stub.accounts[ALICE] = _me("acct-alice", "alice", _finished("p1", "li-1", 2))
    me = reader_for()
    page = me.page
    me.book("Keyless Book", "li-1")
    me.open_account()
    me.save_key(ALICE)
    me.check()

    gate = abs_stub.hold(ALICE)
    page.get_by_test_id("abs-finished-import").click()
    assert gate.arrived.wait(10), "the import never reached Audiobookshelf"
    page.get_by_test_id("account-abs-remove").click()
    expect(page.get_by_test_id("account-abs-result")).to_have_text("Audiobookshelf key removed")
    gate.release.set()
    expect(page.get_by_test_id("abs-finished-imported")).to_have_text("Import stopped")
    me.settled()
    expect(page.get_by_test_id("abs-finished-check")).to_be_disabled()

    me.save_key(ALICE)
    expect(page.get_by_test_id("abs-finished-check")).to_be_enabled()
    assert_page_quiet(page)


@pytest.mark.parametrize("new_key", [False, True], ids=["", "new key meanwhile"])
@pytest.mark.parametrize("ending", ["imported", "none ticked", "no reply", "server error"])
def test_check_waits_for_the_import_however_it_ends(reader_for, abs_stub, ending, new_key):
    """A key saved meanwhile removes the form, so nothing htmx sends to the
    form after that reaches the rest of the page."""
    abs_stub.accounts[ALICE] = _me("acct-alice", "alice", _finished("p1", "li-1", 2))
    me = reader_for()
    page = me.page
    me.book("Ending Book", "li-1")
    me.open_account()
    me.save_key(ALICE)
    me.check()
    if ending == "none ticked":
        page.get_by_test_id("abs-finished-form").get_by_role("checkbox").first.uncheck()

    held = []
    page.route("**/audiobookshelf/import", lambda route: held.append(route))
    check = page.get_by_test_id("abs-finished-check")
    with page.expect_request("**/audiobookshelf/import") as sent:
        page.get_by_test_id("abs-finished-import").click()
    expect(check).to_be_disabled()
    if new_key:
        me.save_key(ALICE)
        expect(page.get_by_test_id("abs-finished-result")).to_be_empty()
        expect(check).to_be_disabled()

    [route] = held
    failed = ending in ("no reply", "server error")
    with page.expect_event("requestfailed" if ending == "no reply" else "requestfinished",
                           lambda r: r == sent.value):
        if ending == "no reply":
            route.abort("failed")
        elif ending == "server error":
            route.fulfill(status=500, body="no")
        else:
            route.continue_()
    expect(check).to_be_enabled()
    me.check()
    expect(page.get_by_test_id("abs-finished-heading")).to_contain_text("alice")
    if failed:
        assert_page_clean(page)  # the browser logs the failed request itself
    else:
        assert_page_quiet(page)


def test_a_double_click_on_import_gives_one_import(reader_for, abs_stub):
    abs_stub.accounts[ALICE] = _me(
        "acct-alice", "alice", _finished("p1", "li-1", 2), _finished("p2", "li-2", 1))
    me = reader_for()
    page = me.page
    first = me.book("Twice Book 1", "li-1")
    second = me.book("Twice Book 2", "li-2")
    me.open_account()
    me.save_key(ALICE)
    me.check()
    expect(me.titles()).to_have_count(2)

    sent = []
    page.on("request", lambda r: sent.append(r.url) if r.url.endswith("/audiobookshelf/import") else None)
    abs_stub.delay = 0.4  # both clicks land while the first import is waiting
    page.get_by_test_id("abs-finished-import").dblclick()
    expect(page.get_by_test_id("abs-finished-imported")).to_be_visible()
    page.wait_for_timeout(1200)  # a second answer, if one is coming, has time to land
    me.settled()

    expect(page.get_by_test_id("abs-finished-imported")).to_have_text("Import finished")
    expect(page.get_by_test_id("abs-finished-result-counts")).to_have_text("Imported: 2")
    for item in (first, second):
        assert me.sql("SELECT COUNT(*) FROM user_reads WHERE item_id = ?", (item,)) == [(1,)]
    assert len(sent) >= 1
    assert_page_quiet(page)


@pytest.mark.parametrize("viewport", VIEWPORTS.values(), ids=VIEWPORTS.keys())
def test_long_text_never_widens_the_page(reader_for, abs_stub, viewport):
    abs_stub.accounts[ALICE] = _me(
        "acct-alice", LONG_USER, _finished("p1", "li-1", 2), _finished("p2", "li-2", 1))
    me = reader_for(viewport)
    page = me.page
    me.book(LONG_TITLE, "li-1")
    other = me.sql("INSERT INTO households (name) VALUES (?) RETURNING id", (LONG_LIBRARY,))[0][0]
    user_id = me.sql("SELECT id FROM users WHERE username = ?", (me.creds["username"],))[0][0]
    me.sql("INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, 'member')",
           (other, user_id))
    me.sql("INSERT INTO items (title, media_type, source, abs_id, household_id) "
           "VALUES (?, 'audiobook', 'test', 'li-2', ?)", (LONG_TITLE[::-1] + "x", other))
    me.open_account()
    me.no_scroll()

    page.get_by_test_id("account-abs-token").fill(ALICE)
    page.get_by_test_id("account-abs-test").click()
    expect(page.get_by_test_id("account-abs-test-result")).to_contain_text(LONG_USER)
    me.no_scroll()

    me.save_key(ALICE)
    me.check()
    expect(page.get_by_test_id("abs-finished-heading")).to_contain_text(LONG_USER)
    expect(me.titles()).to_have_count(2)
    expect(page.get_by_test_id("abs-finished-library").first).to_contain_text("L" * 20)
    me.no_scroll()
    assert_page_quiet(page)
