"""E2E: Auto-refresh on the Logs page updates the list in place."""
import sqlite3
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard

pytestmark = pytest.mark.e2e

_TOAST = "Could not refresh the log"

_RECORD_TOASTS = """(text) => {
    window.__logToasts = 0;
    new MutationObserver((records) => records.forEach((r) => r.addedNodes.forEach((n) => {
        if (n.parentElement && n.parentElement.id === 'toast-container' && n.textContent === text) {
            window.__logToasts += 1;
        }
    }))).observe(document, {childList: true, subtree: true});
}"""


def _log(live_server, marker, *notes):
    """Write one log line for each note, all holding `marker`."""
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        conn.executemany(
            "INSERT INTO log_entries (level, module, message) VALUES ('INFO', ?, ?)",
            [("shelf.test", f"{marker} {note}") for note in notes],
        )
        conn.commit()
    finally:
        conn.close()


def _is_logs(request):
    return urlsplit(request.url).path == "/logs"


def _open(pg, live_server, marker, extra=""):
    """Open the log with the clock stopped; return the list of later /logs requests."""
    pg.clock.install()
    pg.goto(f"{live_server['url']}/logs?q={marker}{extra}")
    pg.wait_for_load_state("networkidle")
    pg.clock.pause_at(pg.evaluate("Date.now()") / 1000 + 5)
    requests = []
    pg.on("request", lambda r: requests.append(r) if _is_logs(r) else None)
    _answer(pg, lambda route: route.continue_())
    return requests


def _answer(pg, handler):
    """Give each refresh to `handler`.

    A refresh must not load a page. One that tries is stopped, because a page
    load under a stopped clock hangs the test instead of failing it."""
    pg.route("**/logs?*", lambda route: route.abort("aborted")
             if route.request.is_navigation_request() else handler(route))


def _box(pg):
    return pg.get_by_label("Auto-refresh")


def _tick(pg):
    """Move the clock one refresh on and wait for its answer to be handled."""
    with pg.expect_response(lambda r: _is_logs(r.request), timeout=10_000):
        pg.clock.run_for(10_000)
    _settle(pg)


def _settle(pg):
    """Wait until the page has handled every answer it has received."""
    for _ in range(100):
        pg.wait_for_timeout(50)  # real time: the page's own clock is stopped
        if not pg.evaluate("Alpine.$data(document.querySelector('[x-data=logsPage]')).busy"):
            return
    raise AssertionError("the refresh did not end")


def test_auto_refresh_keeps_the_page_as_it_is(live_server, authed_page):
    pg, marker = authed_page, "refresh-in-place"
    _log(live_server, marker, *[f"old {n}" for n in range(60)])
    pg.set_viewport_size({"width": 420, "height": 700})
    requests = _open(pg, live_server, marker)
    panel = pg.locator("#log-panel")
    expect(panel.get_by_text("60 entries", exact=True)).to_be_visible()

    _box(pg).check()
    pg.evaluate("window.__sameDocument = true")
    field = pg.locator("input[name=q]")
    field.click()
    field.press("Control+a")
    field.press_sequentially("half ty")
    _log(live_server, marker, "the new line")
    pg.evaluate("window.scrollTo(0, 300)")
    before = pg.evaluate("window.scrollY")
    assert before > 0

    for _ in range(3):
        _tick(pg)
    pg.clock.run_for(5_000)

    expect(_box(pg)).to_be_checked()
    expect(panel.get_by_text(f"{marker} the new line")).to_have_count(1)
    expect(panel.get_by_text("61 entries", exact=True)).to_have_count(1)
    expect(field).to_have_value("half ty")
    expect(field).to_be_focused()
    assert pg.evaluate("window.__sameDocument") is True
    assert pg.evaluate("window.scrollY") == before
    assert len(requests) == 3
    assert [parse_qs(urlsplit(r.url).query) for r in requests] == [{"q": [marker]}] * 3


def test_unticking_stops_the_refresh(live_server, authed_page):
    pg, marker = authed_page, "refresh-stops"
    _log(live_server, marker, "one")
    requests = _open(pg, live_server, marker)
    held = []
    _answer(pg, held.append)

    _box(pg).check()
    pg.clock.run_for(10_000)
    for _ in range(100):
        if held:
            break
        pg.wait_for_timeout(50)
    assert len(held) == 1
    # A tick sends nothing while an answer is out.
    pg.clock.run_for(10_000)
    pg.wait_for_timeout(200)
    assert len(held) == 1

    _box(pg).uncheck()
    _log(live_server, marker, "two")
    with pg.expect_response(lambda r: _is_logs(r.request)) as answer:
        held[0].continue_()
    assert f"{marker} two" in answer.value.text()
    _settle(pg)
    expect(pg.locator("#log-panel").get_by_text("1 entry", exact=True)).to_be_visible()

    pg.clock.run_for(30_000)
    _settle(pg)
    assert len(requests) == 1


def test_a_refresh_keeps_the_filter_the_page_and_the_focus(live_server, authed_page):
    pg, marker = authed_page, "refresh-page-two"
    _log(live_server, marker, *[f"line {n}" for n in range(101)])
    requests = _open(pg, live_server, marker, "&page=2")
    expect(pg.locator("#log-panel tbody tr")).to_have_count(1)

    _box(pg).check()
    pg.locator("#logs-prev").focus()
    _log(live_server, marker, "one more")
    _tick(pg)
    _tick(pg)

    expect(pg.locator("#log-panel tbody tr")).to_have_count(2)
    expect(pg.locator("#logs-prev")).to_be_focused()
    assert len(requests) == 2
    for request in requests:
        assert parse_qs(urlsplit(request.url).query) == {"q": [marker], "page": ["2"]}


def test_a_failed_refresh_says_so_once_and_tries_again(live_server, authed_page):
    pg, marker = authed_page, "refresh-fails"
    pg.add_init_script(f"({_RECORD_TOASTS})({_TOAST!r})")
    _log(live_server, marker, "one")
    _open(pg, live_server, marker)
    panel = pg.locator("#log-panel")
    _box(pg).check()

    answers = [
        {"status": 503, "body": "down"},
        {"status": 200, "content_type": "text/html", "body": "<p>no panel here</p>"},
    ]
    _answer(pg, lambda route: route.fulfill(**answers.pop(0)))
    _tick(pg)
    _tick(pg)
    assert not answers
    assert pg.evaluate("window.__logToasts") == 1
    expect(panel.get_by_text(f"{marker} one")).to_be_visible()
    expect(_box(pg)).to_be_checked()

    _answer(pg, lambda route: route.continue_())
    _log(live_server, marker, "two")
    _tick(pg)
    expect(panel.get_by_text("2 entries", exact=True)).to_be_visible()
    assert pg.evaluate("window.__logToasts") == 1


def test_a_refresh_moves_between_an_empty_and_a_filled_list(live_server, authed_page):
    pg, marker = authed_page, "refresh-from-empty"
    _open(pg, live_server, marker)
    expect(pg.locator("[data-log-scroll]")).to_have_count(0)
    _box(pg).check()
    _log(live_server, marker, "the first line")
    _tick(pg)
    expect(pg.locator("[data-log-scroll]")).to_have_count(1)
    expect(pg.locator("#log-panel").get_by_text(f"{marker} the first line")).to_be_visible()


def test_the_box_tells_the_truth_after_going_back(live_server, authed_page):
    """A browser ticks the box again on the way back, without telling the page."""
    pg = authed_page
    pg.goto(f"{live_server['url']}/logs")
    pg.wait_for_load_state("networkidle")
    _box(pg).check()
    pg.goto(f"{live_server['url']}/browse")
    pg.go_back()
    pg.wait_for_load_state("networkidle")

    runs = pg.evaluate("Alpine.$data(document.querySelector('[x-data=logsPage]')).auto")
    expect(_box(pg)).to_be_checked(checked=runs)


_MODULE = "m" * 119 + "z"
_TRACEBACK = "Traceback (most recent call last):\n" + "\n".join(
    f'  File "/usr/local/lib/python3.12/site-packages/package/module_{n}.py", line {n}, in call'
    for n in range(40))

# For each entry: its content box, its four cells, and what lies past an edge.
_LAYOUT = """() => {
    const box = e => {
        const r = e.getBoundingClientRect();
        return {left: r.left, right: r.right, width: r.width, height: r.height, top: r.top};
    };
    const wide = e => [e.scrollWidth, e.clientWidth];
    return {
        page: wide(document.documentElement),
        table: wide(document.querySelector('[data-log-scroll]')),
        filters: wide(document.querySelector('form[action$="/logs"]')),
        head: getComputedStyle(document.querySelector('#log-panel thead')).display,
        rows: Array.from(document.querySelectorAll('.log-row')).map(row => {
            const css = getComputedStyle(row), outer = row.getBoundingClientRect();
            return {
                display: css.display,
                left: outer.left + parseFloat(css.paddingLeft),
                right: outer.right - parseFloat(css.paddingRight),
                cells: Array.from(row.cells).map(box),
                texts: Array.from(row.cells).map(e => e.textContent.trim()),
                module: [row.cells[2].scrollWidth, row.cells[2].clientWidth,
                         row.cells[2].scrollHeight, row.cells[2].clientHeight],
            };
        }),
    };
}"""


def test_a_log_entry_uses_the_whole_width_until_the_table_fits(server_factory, browser):
    """On a server of its own: the long module name stays in the Module menu."""
    server = server_factory()
    admin = _run_setup_wizard(browser, server["url"])
    # Dates ahead, which the 30-day clean-up of the log never reaches.
    entries = [("2099-01-01 10:00:00", "INFO", "shelf.test", "wide-log short"),
               ("2099-01-01 10:00:01", "ERROR", _MODULE, f"wide-log {_TRACEBACK}")]
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        conn.executemany(
            "INSERT INTO log_entries (timestamp, level, module, message) VALUES (?, ?, ?, ?)", entries)
        conn.commit()
    finally:
        conn.close()
    context = browser.new_context()
    pg = attach_page_guard(context.new_page())
    pg.goto(f"{server['url']}/login")
    pg.fill("input[name=username]", admin["username"])
    pg.fill("input[name=password]", admin["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{server['url']}/", timeout=10_000)
    pg.goto(f"{server['url']}/logs?q=wide-log")
    rows = pg.locator(".log-row")
    expect(rows).to_have_count(2)

    def layout(width):
        pg.set_viewport_size({"width": width, "height": 800})
        for row in rows.all():
            for cell in row.locator("td").all():
                expect(cell).to_be_visible()
        seen = pg.evaluate(_LAYOUT)
        # The whole text first: a shortened one fits just as well (G284).
        assert sorted(tuple(row["texts"]) for row in seen["rows"]) == entries, width
        for part in ("page", "table", "filters"):
            scroll, client = seen[part]
            assert scroll <= client, f"{part} scrolls sideways at {width}px: {scroll} > {client}"
        return seen

    for width in (320, 390, 767, 768, 1023):
        seen = layout(width)
        assert seen["head"] == "none", width
        for row in seen["rows"]:
            *short, message = row["cells"]
            wide, room, high, tall = row["module"]
            assert wide <= room and high <= tall, (width, row["module"])
            assert abs(message["left"] - row["left"]) < 1, (width, row)
            assert abs(message["right"] - row["right"]) < 1, (width, row)
            for cell in short:
                assert cell["width"] > 0 and cell["top"] < message["top"], (width, row)
                assert cell["left"] >= row["left"] - 1, (width, row)
                assert cell["right"] <= row["right"] + 1, (width, row)

    seen = layout(1024)
    assert seen["head"] == "table-header-group"
    for row in seen["rows"]:
        assert row["display"] == "table-row"
        assert len({cell["top"] for cell in row["cells"]}) == 1, row

    assert_page_clean(pg)
    context.close()


# The top of the first line of text in each cell, from the top of the row.
_FIRST_LINES = """() => {
    const row = document.querySelector('.log-row');
    return Array.from(row.cells).map(cell => {
        const walk = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
        let text = walk.nextNode();
        while (!text.data.trim()) text = walk.nextNode();
        const range = document.createRange();
        range.selectNodeContents(text);
        return range.getClientRects()[0].top - row.getBoundingClientRect().top;
    });
}"""


def test_the_first_lines_of_a_long_entry_stand_level_in_the_table(live_server, authed_page):
    """With a message of 60 lines the short cells must not stand halfway down."""
    pg = authed_page
    message = "level-log first\n" + "\n".join(f"  line {n} of the report" for n in range(60))
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        entry = conn.execute(
            "INSERT INTO log_entries (timestamp, level, module, message) "
            "VALUES ('2099-01-01 10:00:00', 'ERROR', 'shelf.test', ?)", (message,)).lastrowid
        conn.commit()
        pg.goto(f"{live_server['url']}/logs?q=level-log")
        expect(pg.locator(".log-row")).to_have_count(1)
        for width in (1024, 1280):
            pg.set_viewport_size({"width": width, "height": 800})
            expect(pg.locator("#log-panel thead")).to_be_visible()
            tops = pg.evaluate(_FIRST_LINES)
            assert len(tops) == 4 and max(tops) - min(tops) <= 2, (width, tops)
        assert_page_clean(pg)
    finally:
        conn.execute("DELETE FROM log_entries WHERE id = ?", (entry,))
        conn.commit()
        conn.close()
