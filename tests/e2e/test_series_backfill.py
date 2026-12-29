"""Settings → Data → Maintenance → Fetch Missing Series, in a real browser.

A run reads the whole library, and where it stopped is kept in the server's
memory. So every test that runs one boots its own server and its own Hardcover
stand-in (G34).
"""

import json
import select
import socket
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    ADMIN_PASSWORD, ADMIN_USERNAME, _run_setup_wizard, assert_page_clean, assert_page_quiet,
    attach_page_guard, insert_item, scoped_connect,
)

pytestmark = pytest.mark.e2e


def _stream(page, *events):
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    page.route("**/api/hardcover/series-backfill/stream?*", lambda route: route.fulfill(
        status=200, content_type="text/event-stream", body=body))


def test_the_button_reports_the_run_and_a_refusal(live_server, authed_page):
    page = authed_page
    page.goto(f"{live_server['url']}/settings?tab=data")
    panel = page.get_by_test_id("series-backfill")
    button = panel.get_by_role("button", name="Fetch Missing Series")

    _stream(page,
            {"type": "progress", "current": 1, "total": 2, "title": "Fourth Case", "status": "found"},
            {"type": "progress", "current": 2, "total": 2, "title": "Standalone", "status": "no series"},
            {"type": "done", "success": 1, "failed": 0, "total": 2})
    button.click()
    expect(panel.get_by_role("status")).to_have_text("Series added to 1 of 2 books.")
    panel.get_by_role("button", name="Show details").click()
    expect(panel.get_by_text("Fourth Case", exact=True).last).to_be_visible()
    expect(button).to_be_enabled()

    page.unroute("**/api/hardcover/series-backfill/stream?*")
    _stream(page, {"type": "error", "message": "Hardcover refused the token."})
    button.click()
    expect(panel.get_by_role("status")).to_have_text("Hardcover refused the token.")
    expect(button).to_be_enabled()


def test_the_details_of_a_second_run_can_be_opened(live_server, authed_page):
    """The second start closes the details, and its answer can be there while they close."""
    page = authed_page
    page.goto(f"{live_server['url']}/settings?tab=data")
    panel = page.get_by_test_id("series-backfill")
    box = panel.locator("[x-show=showLog]")
    for title in ("Fourth Case", "Standalone"):
        _stream(page, {"type": "progress", "current": 1, "total": 1, "title": title, "status": "found"},
                {"type": "error", "message": f"Stopped at {title}."})
        panel.get_by_role("button", name="Fetch Missing Series").click()
        expect(panel.get_by_role("status")).to_have_text(f"Stopped at {title}.")
        # Closed for good, and the button above it with the lines of this run is not.
        expect(box).to_be_hidden()
        panel.get_by_role("button", name="Show details (1 item)").click(timeout=5_000)
        expect(box).to_contain_text(title)
        expect(box).to_be_visible()
        page.unroute("**/api/hardcover/series-backfill/stream?*")
    assert_page_clean(page)


def test_a_cut_run_says_how_many_series_it_had_found(live_server, authed_page):
    """The stream ends with no `done`. Only a run that had begun has a count to give."""
    page = authed_page
    page.goto(f"{live_server['url']}/settings?tab=data")
    panel = page.get_by_test_id("series-backfill")
    button = panel.get_by_role("button", name="Fetch Missing Series")
    progress = [{"type": "progress", "current": 1, "total": 3, "title": "Fourth Case", "status": "found"},
                {"type": "progress", "current": 2, "total": 3, "title": "Standalone", "status": "no series"}]
    for events, message in (
            (progress, "Connection lost. Books with a new series: 1."),
            ([], "Connection lost"),
            (progress + [{"type": "error", "message": "Hardcover refused the token."}],
             "Hardcover refused the token.")):
        _stream(page, *events)
        button.click()
        expect(panel.get_by_role("status")).to_have_text(message)
        expect(button).to_be_enabled()
        page.unroute("**/api/hardcover/series-backfill/stream?*")


# --- against a running server and a stand-in for Hardcover -----------------------

LONG = "Donaudampfschifffahrtsgesellschaftskapitänswitwenrentenbescheid"


class _StandIn(ThreadingHTTPServer):
    """Answers by ISBN: a (series, number) pair, an HTTP status, or "not known"."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server_port}/graphql"
        self.answers = {}
        self.asked = []           # one ISBN-13 for each book
        self.hold = None          # the ISBN whose answer waits for `go`
        self.holding = threading.Event()
        self.go = threading.Event()
        self.dropped = threading.Event()  # Shelf hung up on the held request


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _wait(self):
        """Until the test says go; False when Shelf closed the connection first."""
        stub = self.server
        stub.holding.set()
        while not stub.go.wait(0.05):
            if select.select([self.connection], [], [], 0)[0] \
                    and not self.connection.recv(1, socket.MSG_PEEK):
                stub.dropped.set()
                return False
        return True

    def do_POST(self):  # noqa: N802
        stub = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        isbn = body["variables"]["isbn"]
        if len(isbn) == 13:  # an unknown book is asked for again by its ISBN-10
            stub.asked.append(isbn)
        if isbn == stub.hold and not self._wait():
            return
        answer, editions = stub.answers.get(isbn), []
        if isinstance(answer, tuple):
            series = {"series": {"name": answer[0]}, "position": answer[1]}
            editions = [{"id": 1, "book": {"id": 2, "title": "T", "book_series": [series]}}]
        out = json.dumps({"data": {"editions": editions}}).encode()
        self.send_response(answer if isinstance(answer, int) else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def _isbn(n):
    core = f"978{n:09d}"
    return f"{core}{(10 - sum(int(d) * (1, 3)[i % 2] for i, d in enumerate(core)) % 10) % 10}"


@pytest.fixture
def lookup(server_factory, browser):
    """`lookup.books(answers)` seeds one book for each answer, in id order;
    `lookup.open(...)` signs in on Settings → Data and returns page and panel."""
    stub = _StandIn()
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    server = server_factory({"SHELF_HARDCOVER_URL": stub.url})
    _run_setup_wizard(browser, server["url"])
    contexts = []

    def books(answers, title="Book"):
        with closing(scoped_connect(server["data_dir"] / "shelf.db")) as conn:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
            conn.commit()
        isbns = [_isbn(n) for n in range(1, len(answers) + 1)]
        for n, isbn in enumerate(isbns, 1):
            insert_item(server["data_dir"], title=f"{title} {n}", isbn=isbn, household_id=1)
        stub.answers = dict(zip(isbns, answers))
        return isbns

    def open_settings(locale="en-US", width=1280):
        ctx = browser.new_context(locale=locale, viewport={"width": width, "height": 800})
        contexts.append(ctx)
        page = attach_page_guard(ctx.new_page())
        page.goto(f"{server['url']}/login")
        page.fill("input[name=username]", ADMIN_USERNAME)
        page.fill("input[name=password]", ADMIN_PASSWORD)
        page.click("button[type=submit]")
        page.wait_for_url(lambda u: "/login" not in u)
        page.goto(f"{server['url']}/settings?tab=data")
        panel = page.get_by_test_id("series-backfill")
        expect(panel).to_be_visible()
        return page, panel

    yield SimpleNamespace(stub=stub, server=server, books=books, open=open_settings)
    stub.go.set()
    for ctx in contexts:
        ctx.close()
    stub.shutdown()
    stub.server_close()


def _press_start(page, start):
    """From the control before the panel, so a Start that Tab skips fails (G288)."""
    page.get_by_role("button", name="Fetch Missing Synopses").focus()
    _tab_to(page, start)
    page.keyboard.press("Enter")


def _tab_to(page, target):
    """Reach `target` with Tab, as a person without a mouse does (G288)."""
    for _ in range(5):
        page.keyboard.press("Tab")
        if target.evaluate("el => el === document.activeElement"):
            return
    raise AssertionError("Tab does not reach the control")


def _quiet(page):
    assert_page_quiet(page)
    assert_page_clean(page)


def test_the_page_says_what_the_lookup_does(lookup):
    page, panel = lookup.open()
    for sentence in ("Looks up series name and number on Hardcover for books with an ISBN and no series.",
                     "A series you entered is never changed.",
                     "A book you took out of a series can get it back.",
                     "This is slow: 1,000 books take about half an hour. Keep this page open until it ends."
                     " What was found is saved as it goes."):
        expect(panel.get_by_text(sentence)).to_be_visible()
    expect(panel.get_by_role("button", name="Stop")).to_be_hidden()
    _quiet(page)


def test_stop_by_keyboard_and_going_on_from_there(lookup):
    isbns = lookup.books([None, ("Albin Leclerc", 2)] + [("Miss Merkel", n) for n in range(3, 7)])
    lookup.stub.hold = isbns[2]
    page, panel = lookup.open()
    start = panel.get_by_role("button", name="Fetch Missing Series")
    stop = panel.get_by_role("button", name="Stop")

    _press_start(page, start)
    expect(panel.get_by_text("2 / 6")).to_be_visible()
    expect(panel.get_by_role("button", name="Show details (2 items)")).to_be_visible()
    assert lookup.stub.holding.wait(20)
    _tab_to(page, stop)
    page.keyboard.press("Enter")

    expect(panel.get_by_role("status")).to_have_text("Stopped. Books with a new series: 1.")
    expect(stop).to_be_hidden()
    expect(start).to_be_enabled()
    expect(start).to_be_focused()
    # Shelf hangs up on the held request and asks nothing more.
    assert lookup.stub.dropped.wait(20)
    assert lookup.stub.asked == isbns[:3]

    lookup.stub.asked.clear()
    lookup.stub.hold = None
    page.keyboard.press("Enter")
    expect(panel.get_by_role("status")).to_have_text("Series added to 4 of 5 books.")
    # The unanswered book first, and the one Hardcover does not know last.
    assert lookup.stub.asked == isbns[2:] + isbns[:1]
    _quiet(page)


def test_a_run_that_ends_gives_the_focus_back(lookup):
    isbns = lookup.books([("Miss Merkel", 1)])
    lookup.stub.hold = isbns[0]
    page, panel = lookup.open()
    start = panel.get_by_role("button", name="Fetch Missing Series")
    start.click()
    stop = panel.get_by_role("button", name="Stop")
    expect(stop).to_be_visible()
    _tab_to(page, stop)
    lookup.stub.go.set()
    expect(panel.get_by_role("status")).to_have_text("Series added to 1 of 1 book.")
    expect(start).to_be_focused()
    expect(panel.get_by_role("button", name="Show details (1 item)")).to_be_visible()
    _quiet(page)


def _nothing_sticks_out(page):
    return page.evaluate("() => document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth")


def test_german_on_a_small_phone(lookup):
    isbns = lookup.books([("Miss Merkel", 1), None, 503, ("Miss Merkel", 4)], title=LONG)
    lookup.stub.hold = isbns[3]
    page, panel = lookup.open(locale="de-DE", width=320)
    expect(panel.get_by_text("Ein Buch, das du aus einer Reihe genommen hast, kann sie wieder bekommen.")).to_be_visible()

    panel.get_by_role("button", name="Fehlende Reihen nachladen").click()
    expect(panel.get_by_text("3 / 4")).to_be_visible()
    expect(panel.get_by_role("button", name="Anhalten")).to_be_visible()
    assert _nothing_sticks_out(page)

    panel.get_by_role("button", name="Details").click()
    rows = panel.locator("div.font-mono > div")
    words = rows.locator("span:first-child")
    expect(rows.nth(2)).to_be_visible()
    expect(words).to_have_text(["gefunden", "keine Reihe", "Fehler"])
    expect(rows.locator("span:last-child")).to_have_text([f"{LONG} {n}" for n in (1, 2, 3)])
    assert _nothing_sticks_out(page)

    # The fourth book gets a series by hand while Hardcover is asked for it.
    assert lookup.stub.holding.wait(20)
    with closing(scoped_connect(lookup.server["data_dir"] / "shelf.db")) as conn:
        conn.execute("UPDATE items SET series_name = 'Typed' WHERE isbn = ?", (isbns[3],))
        conn.commit()
    lookup.stub.go.set()
    expect(panel.get_by_role("status")).to_have_text(
        "Reihe bei 1 von 4 Büchern ergänzt. 1 konnte nicht geprüft werden.")
    expect(words).to_have_text(["gefunden", "keine Reihe", "Fehler", "übersprungen"])
    assert words.evaluate_all("els => els.every(el => el.clientWidth > 0 && el.scrollWidth <= el.clientWidth"
                              " && el.getClientRects().length === 1 && el.clientHeight < 24)")
    assert _nothing_sticks_out(page)
    _quiet(page)


def test_a_refused_token_in_german(lookup):
    lookup.books([401, ("Miss Merkel", 2)])
    page, panel = lookup.open(locale="de-DE")
    panel.get_by_role("button", name="Fehlende Reihen nachladen").click()
    expect(panel.get_by_role("status")).to_have_text(
        "Hardcover hat das Token abgelehnt. Ein Server-Admin kann es unter Einstellungen → Integrationen prüfen.")
    assert len(lookup.stub.asked) == 1
    _quiet(page)


def test_a_page_drawn_before_a_library_switch_starts_nothing(lookup):
    """Another tab switched the library; the owner owns both."""
    lookup.books([("Mine", 1)])
    db = lookup.server["data_dir"] / "shelf.db"
    with closing(scoped_connect(db)) as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        conn.execute("INSERT INTO household_members (household_id, user_id, role) "
                     "SELECT 2, MIN(id), 'owner' FROM users")
        conn.commit()
    insert_item(lookup.server["data_dir"], title="Theirs", isbn=_isbn(50), household_id=2)
    page, panel = lookup.open()

    page.evaluate("() => { document.cookie = 'shelf_library=2; path=/'; }")
    panel.get_by_role("button", name="Fetch Missing Series").click()
    expect(panel.get_by_role("status")).to_have_text(
        "This page is open for another person or library. Nothing was started. "
        "Reload the page to go on as you are now.")
    assert lookup.stub.asked == []

    # Reloaded, the page belongs to library 2 and the run asks for its book only.
    page.reload()
    panel.get_by_role("button", name="Fetch Missing Series").click()
    expect(panel.get_by_role("status")).to_have_text("Series added to 0 of 1 book.")
    assert lookup.stub.asked == [_isbn(50)]
    _quiet(page)
