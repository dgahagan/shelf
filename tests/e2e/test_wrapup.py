"""E2E coverage for the wrap-up preview and its browser-drawn PNG export.

Drives `/stats/wrapup` at desktop and mobile viewports, proves the canvas
actually reaches `data-ready`/`data-font="inter"`, and that clicking the
download link (static/js/wrapup.js) yields a real PNG under a predictable
name. Also proves a null cover and a cover file missing on disk both still
produce a tile and a working export (wrapup.js's `loadCover` resolves those
to a placeholder rather than aborting), and that an empty period shows the
empty state with no canvas/download control.

Server per test via `server_factory` (test_stats.py's shape) rather than the
session-scoped `live_server` — no G126 cleanup is needed because nothing here
is shared with the other ~130 E2E tests.
"""
import json
import os
import re
import sqlite3
import time
from datetime import date
from pathlib import Path

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
    insert_entry,
    insert_item,
    insert_read,
)

pytestmark = pytest.mark.e2e

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_VIOLATION_PROBE = """
window.__cspViolations = [];
document.addEventListener('securitypolicyviolation', function(e) {
    window.__cspViolations.push(
        e.violatedDirective + ' <- ' + (e.blockedURI || e.sourceFile || 'inline')
    );
});
"""

_VIEWPORTS = {
    "desktop": {"viewport": {"width": 1280, "height": 800}},
    "mobile": {
        "viewport": {"width": 390, "height": 844},
        "is_mobile": True,
        "has_touch": True,
    },
}


def _seed_finished_period(server, period: str) -> None:
    """Two items finished in `period` (YYYY-MM) — one with no cover, one whose
    cover_path points at a file that was never written to disk. Both must
    still produce a tile and a working export (wrapup.js's loadCover
    resolves a missing/failed image to a placeholder, never a failure)."""
    no_cover_id = insert_item(
        server["data_dir"],
        title="Wrap-up No Cover",
        media_type="book",
        isbn="9780000200016",
        authors="Wrap Author",
        owned=1,
        reading_status="read",
        date_finished=f"{period}-05",
        cover_path=None,
    )
    insert_read(server["data_dir"], no_cover_id, started=f"{period}-01", ended=f"{period}-05")
    missing_id = insert_item(
        server["data_dir"],
        title="Wrap-up Missing Cover File",
        media_type="book",
        isbn="9780000200023",
        authors="Wrap Author",
        owned=1,
        reading_status="read",
        date_finished=f"{period}-10",
        cover_path="covers/999999.jpg",
    )
    insert_read(server["data_dir"], missing_id, started=f"{period}-01", ended=f"{period}-10")


def _login(browser, server, credentials, context_kwargs=None):
    """New context + guarded page, logged in — the shape test_stats.py and
    test_scan.py's `_login_page` both use, inlined here since it also needs
    to accept per-viewport context kwargs (test_scan.py:2062)."""
    ctx = browser.new_context(**(context_kwargs or {}))
    page = attach_page_guard(ctx.new_page())
    page.add_init_script(_VIOLATION_PROBE)
    page.goto(f"{server['url']}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{server['url']}/", timeout=10_000)
    return ctx, page


def _wait_for_canvas_ready(page, timeout_s: float = 15.0) -> None:
    """Poll from Python (G21 — wait_for_function needs eval(), CSP refuses it)."""
    deadline = time.monotonic() + timeout_s
    expr = (
        "(function () { var c = document.getElementById('wrapup-canvas'); "
        "return c && c.getAttribute('data-ready'); })()"
    )
    while time.monotonic() < deadline:
        if page.evaluate(expr) == "true":
            return
        page.wait_for_timeout(100)
    raise AssertionError("wrapup-canvas never reached data-ready=\"true\" within "
                          f"{timeout_s}s")


@pytest.mark.parametrize("context_kwargs,label", [
    pytest.param(_VIEWPORTS["desktop"], "desktop", id="desktop"),
    pytest.param(_VIEWPORTS["mobile"], "mobile", id="mobile"),
])
def test_wrapup_preview_draws_clean_and_downloads_png(
    server_factory, browser, context_kwargs, label
):
    """The preview loads with no console/page errors and no CSP violations,
    the canvas draws with the bundled Inter font, and the download link
    yields a real PNG named for the period — for a period containing only a
    no-cover item and a missing-cover-file item."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    _seed_finished_period(server, "2025-06")

    ctx, page = _login(browser, server, credentials, context_kwargs)
    try:
        page.goto(f"{server['url']}/stats/wrapup?period=2025-06")
        page.wait_for_load_state("networkidle")

        data_block = page.locator("#wrapup-data")
        expect(data_block).to_have_attribute("data-showing", "finished")

        _wait_for_canvas_ready(page)
        canvas = page.locator("#wrapup-canvas")
        expect(canvas).to_have_attribute("data-ready", "true")
        expect(canvas).to_have_attribute("data-font", "inter")

        download_link = page.locator("#wrapup-download")
        expect(download_link).to_be_visible()

        with page.expect_download() as download_info:
            download_link.click()
        download = download_info.value

        assert download.suggested_filename == "shelf-wrapup-2025-06.png", (
            download.suggested_filename
        )
        saved_path = download.path()
        assert saved_path is not None
        with open(saved_path, "rb") as f:
            header = f.read(8)
        assert header == _PNG_SIGNATURE, header

        sample_out = os.environ.get("WRAPUP_SAMPLE_OUT")
        if sample_out and label == "desktop":
            out_path = Path(sample_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(Path(saved_path).read_bytes())

        assert page.evaluate("window.__cspViolations") == []
        assert_page_clean(page)
    finally:
        ctx.close()


def test_wrapup_empty_period_shows_empty_state_and_no_download(server_factory, browser):
    """A period with nothing finished or added renders the empty state —
    no #wrapup-data, no canvas, no download control — and stays clean."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    # No items seeded on this server at all, so every period is empty.

    ctx, page = _login(browser, server, credentials, _VIEWPORTS["desktop"])
    try:
        page.goto(f"{server['url']}/stats/wrapup?period=2019-01")
        page.wait_for_load_state("networkidle")

        expect(page.locator('[data-testid="wrapup-empty"]')).to_be_visible()
        expect(page.locator("#wrapup-data")).to_have_count(0)
        expect(page.locator("#wrapup-canvas")).to_have_count(0)
        expect(page.locator("#wrapup-download")).to_have_count(0)

        assert page.evaluate("window.__cspViolations") == []
        assert_page_clean(page)
    finally:
        ctx.close()


# --- "A closer look" never reaches the image ------------------------------

_CLOSER_FACTS = ("goal", "again", "stopped", "rated", "lengths", "months", "journal")


def _sql(server, statement, params=()):
    """One raw statement on the server's database, committed."""
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        conn.execute(statement, params)
        conn.commit()
    finally:
        conn.close()


def _first_read_id(server, item_id):
    """The id of an item's first read: `insert_read` returns nothing."""
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        return conn.execute(
            "SELECT id FROM user_reads WHERE item_id = ? ORDER BY id", (item_id,)
        ).fetchone()[0]
    finally:
        conn.close()


def _book(server, title, year, day, **fields):
    """A book finished on `year`-01-`day`, with its read. Returns the item id."""
    item_id = insert_item(
        server["data_dir"], title=title, media_type="book", owned=1,
        authors="Closer Author", reading_status="read",
        date_finished=f"{year}-01-{day:02d}", **fields,
    )
    insert_read(server["data_dir"], item_id, started=f"{year}-01-01", ended=f"{year}-01-{day:02d}")
    return item_id


def _download_png(page):
    """Click the download link and return the PNG's bytes (G83: armed first)."""
    with page.expect_download() as download_info:
        page.locator("#wrapup-download").click()
    return Path(download_info.value.path()).read_bytes()


def _open_year(page, server, year):
    page.goto(f"{server['url']}/stats/wrapup?period={year}")
    page.wait_for_load_state("networkidle")
    _wait_for_canvas_ready(page)
    return page.locator("#wrapup-canvas").get_attribute("data-font")


def _seed_all_facts(server, year, quote="A line worth keeping", long_title=None):
    """A year in which every fact of the closer look has something to say.

    Returns the ids of the quoted book and the second book. The quoted book is
    rated 10, is the longest and carries the quote; it was finished twice, so
    the second finish counts as finished again."""
    quoted = _book(server, long_title or "Quoted Book", year, 20, rating=10, page_count=900)
    insert_read(server["data_dir"], quoted, started=f"{year}-01-01", ended=f"{year}-01-03")
    shorter = _book(server, "Shorter Book", year, 10, page_count=120)
    stopped = insert_item(server["data_dir"], title="Given Up Book", media_type="book", owned=1)
    insert_read(server["data_dir"], stopped, outcome="dnf", started=f"{year}-01-01", ended=f"{year}-01-12")
    insert_entry(server["data_dir"], _first_read_id(server, quoted), entered_on=f"{year}-01-06",
                 kind="quote", body=quote)
    _sql(server, "INSERT INTO user_settings (user_id, key, value) VALUES "
         "((SELECT MIN(id) FROM users), ?, '5')", (f"reading_goal.1.{year}",))
    return quoted, shorter


def test_wrapup_closer_look_leaves_the_image_unchanged(server_factory, browser):
    """A rating, a quote, a stop and a goal appear on the page and change no
    byte of the downloaded PNG. Finishing one more book does, so the
    comparison can fail."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    year = date.today().year
    first = _book(server, "Image Book One", year, 5)
    _book(server, "Image Book Two", year, 10)
    third = insert_item(server["data_dir"], title="Image Book Three", media_type="book", owned=1)

    ctx, page = _login(browser, server, credentials, _VIEWPORTS["desktop"])
    try:
        font_before = _open_year(page, server, year)
        before = _download_png(page)
        assert before.startswith(_PNG_SIGNATURE)
        for fact in ("rated", "stopped", "journal", "goal"):
            expect(page.locator(f'[data-testid="closer-{fact}"]')).to_have_count(0)

        _sql(server, "UPDATE user_item_state SET rating = 10 WHERE item_id = ?", (first,))
        insert_entry(server["data_dir"], _first_read_id(server, first),
                     entered_on=f"{year}-01-06", kind="quote", body="A line worth keeping")
        insert_read(server["data_dir"], third, outcome="dnf",
                    started=f"{year}-01-01", ended=f"{year}-01-12")
        _sql(server, "INSERT INTO user_settings (user_id, key, value) VALUES "
             "((SELECT MIN(id) FROM users), ?, '5')", (f"reading_goal.1.{year}",))

        font_after = _open_year(page, server, year)
        for fact in ("goal", "rated", "stopped", "journal"):
            expect(page.locator(f'[data-testid="closer-{fact}"]')).to_be_visible()
        after = _download_png(page)

        assert font_before == font_after == "inter"
        assert after == before

        # Control: one more finished book changes the image.
        insert_read(server["data_dir"], third, started=f"{year}-01-01", ended=f"{year}-01-15")
        _open_year(page, server, year)
        assert _download_png(page) != before

        assert page.evaluate("window.__cspViolations") == []
        assert_page_quiet(page)
    finally:
        ctx.close()


@pytest.mark.parametrize("context_kwargs", [
    pytest.param(_VIEWPORTS["desktop"], id="desktop"),
    pytest.param(_VIEWPORTS["mobile"], id="mobile"),
])
def test_wrapup_closer_look_sits_between_image_and_covers(server_factory, browser, context_kwargs):
    """With all seven facts the section is below the canvas and above the
    covers, the quote's title opens its item and the entry count opens the
    journal."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    year = date.today().year
    quoted, _ = _seed_all_facts(server, year)

    ctx, page = _login(browser, server, credentials, context_kwargs)
    try:
        _open_year(page, server, year)
        for fact in _CLOSER_FACTS:
            expect(page.locator(f'[data-testid="closer-{fact}"]')).to_be_visible()

        canvas = page.locator("#wrapup-canvas").bounding_box()
        section = page.locator('[data-testid="wrapup-closer"]').bounding_box()
        covers = page.locator('[data-testid="wrapup-tiles"]').bounding_box()
        assert canvas["y"] + canvas["height"] <= section["y"]
        assert section["y"] + section["height"] <= covers["y"]

        quote_link = page.locator('[data-testid="closer-quote"] a')
        expect(quote_link).to_have_attribute("href", re.compile(rf"/item/{quoted}\b"))
        quote_link.click()
        expect(page).to_have_url(re.compile(rf"/item/{quoted}\b"))

        _open_year(page, server, year)
        page.locator('[data-testid="closer-journal"] > dd > a').first.click()
        expect(page).to_have_url(re.compile(r"/journal$"))

        assert page.evaluate("window.__cspViolations") == []
        assert_page_quiet(page)
    finally:
        ctx.close()


_WIDTHS = (320, 390, 640, 768, 1024, 1280)


def test_wrapup_closer_look_holds_its_width_with_unbroken_text(server_factory, browser):
    """A 5,000-character quote and a 200-character title (top rated, longest
    and quoted) stay inside the section at every width: titles clamp to two
    lines and the quote to four, and the page does not scroll sideways.

    A cover's title clamps to two lines as well."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    year = date.today().year
    _seed_all_facts(server, year, quote="q" * 5000, long_title="T" * 200)

    ctx, page = _login(browser, server, credentials, _VIEWPORTS["desktop"])
    measure = """
    () => {
      const line = (el) => {
        const cs = getComputedStyle(el);
        const lh = parseFloat(cs.lineHeight);
        return Number.isNaN(lh) ? parseFloat(cs.fontSize) * 1.2 : lh;
      };
      const section = document.querySelector('[data-testid="wrapup-closer"]');
      const box = section.getBoundingClientRect();
      const lines = (el) => Math.round(el.getBoundingClientRect().height / line(el));
      return {
        left: box.left, right: box.right,
        inner: section.scrollWidth - section.clientWidth,
        page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        viewport: document.documentElement.clientWidth,
        quoteLines: lines(section.querySelector('blockquote')),
        titleLines: [...section.querySelectorAll('dd a[href*="/item/"]')].map(lines),
        coverLines: [...document.querySelectorAll('[data-wrapup-tile] span')].map(lines),
      };
    }
    """
    try:
        _open_year(page, server, year)
        for width in _WIDTHS:
            page.set_viewport_size({"width": width, "height": 800})
            page.wait_for_timeout(100)
            m = page.evaluate(measure)
            where = f"at {width}px: {m}"
            assert m["left"] >= 0 and m["right"] <= m["viewport"], where
            assert m["inner"] <= 0 and m["page"] <= 0, where
            assert m["quoteLines"] == 4, where
            assert m["titleLines"] and max(m["titleLines"]) <= 2, where
            assert len(m["coverLines"]) == 2 and max(m["coverLines"]) == 2, where
        assert_page_quiet(page)
    finally:
        ctx.close()


def test_wrapup_closer_look_shows_beside_the_empty_box(server_factory, browser):
    """A month with only a stopped read has nothing finished or added, and
    still shows the closer look, with no canvas."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    item_id = insert_item(server["data_dir"], title="Only Stopped", media_type="book", owned=1)
    insert_read(server["data_dir"], item_id, outcome="dnf", started="2024-03-01", ended="2024-03-10")
    _sql(server, "UPDATE items SET created_at = '2023-01-01 00:00:00' WHERE id = ?", (item_id,))

    ctx, page = _login(browser, server, credentials, _VIEWPORTS["desktop"])
    try:
        page.goto(f"{server['url']}/stats/wrapup?period=2024-03")
        page.wait_for_load_state("networkidle")
        expect(page.locator('[data-testid="wrapup-empty"]')).to_be_visible()
        expect(page.locator('[data-testid="wrapup-closer"]')).to_be_visible()
        expect(page.locator('[data-testid="closer-stopped"]')).to_be_visible()
        expect(page.locator("#wrapup-canvas")).to_have_count(0)
        assert page.evaluate("window.__cspViolations") == []
        assert_page_quiet(page)
    finally:
        ctx.close()


_RECORD_TEXT = """
window.__drawn = [];
const fillText = CanvasRenderingContext2D.prototype.fillText;
CanvasRenderingContext2D.prototype.fillText = function (text) {
    window.__drawn.push(text);
    return fillText.apply(this, arguments);
};
navigator.canShare = () => true;
navigator.share = (what) => { window.__shared = what.title; return Promise.resolve(); };
"""


def test_the_picture_draws_the_words_of_the_catalog(server_factory, browser):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    author = "A $& B"  # a pattern that `replace` would fill in from a plain string
    for n in (1, 2):
        insert_item(server["data_dir"], title=f"Added {n}", isbn=None, authors=author,
                    created_at=f"2025-06-0{n} 10:00:00")
    url = f"{server['url']}/stats/wrapup?period=2025-06"

    ctx, page = _login(browser, server, credentials)
    try:
        page.add_init_script(_RECORD_TEXT)

        def drawn():
            page.goto(url)
            _wait_for_canvas_ready(page)
            page.get_by_test_id("wrapup-share").click()
            return page.evaluate("window.__drawn"), page.evaluate("window.__shared")

        lines, shared = drawn()
        assert lines[0] == "WRAP-UP"
        assert lines[2:5] == ["Nothing finished", "2 added to the library", f"Top author: {author} (2)"]
        assert shared == "June 2025 wrap-up"

        # The page reads its catalog once, so the words change in the document itself.
        words = {
            "WRAP-UP": "T-HEAD",
            "Nothing finished": "T-none",
            "{count} added to the library": "T-added {count}",
            "Top author: {name} ({count})": "T-author ({count}) {name}",
            "{period} wrap-up": "T-share {period}",
        }

        def translate(route):
            response = route.fetch()
            body, found = re.subn(
                r'(<script[^>]*id="i18n-catalog"[^>]*>).*?(</script>)',
                lambda m: m[1] + json.dumps(words) + m[2], response.text(), flags=re.S)
            assert found == 1
            route.fulfill(response=response, body=body)

        page.route("**/stats/wrapup?*", translate)
        lines, shared = drawn()
        assert lines[0] == "T-HEAD"
        assert lines[2:5] == ["T-none", "T-added 2", f"T-author (2) {author}"]
        assert shared == "T-share June 2025"
        assert_page_clean(page)
    finally:
        ctx.close()
