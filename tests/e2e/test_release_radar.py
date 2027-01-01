"""E2E: the release radar — the Series card's watch button, Watch all, and the
/upcoming page (wishlist, dismiss, stop watching).

No Hardcover request is made anywhere: the radar loop is disabled in the E2E
env block (`SHELF_DISABLE_RELEASE_RADAR`), the announced rows are seeded by
direct SQLite with `cover_url` NULL (so + Wishlist's add-to-shelf makes no
outbound cover download), and no control here calls Hardcover.
"""
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, insert_item
from tests.e2e.test_access_lost import _WATCH

pytestmark = pytest.mark.e2e

SIZES = [(1280, 800), (390, 844)]
IDS = ["desktop", "phone"]


def _csrf_headers(pg):
    return {"X-CSRF-Token": pg.evaluate("() => window.csrfToken()")}


def _set_token(pg, base_url, token):
    resp = pg.request.post(
        f"{base_url}/api/settings", form={"hardcover_token": token}, headers=_csrf_headers(pg))
    assert resp.status in (200, 303), resp.status


def _clear_token(pg, base_url):
    resp = pg.request.post(
        f"{base_url}/api/settings",
        form={"hardcover_token": "", "clear_hardcover_token": "on"},
        headers=_csrf_headers(pg),
    )
    assert resp.status in (200, 303), resp.status


def _db(data_dir):
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    conn.row_factory = sqlite3.Row
    return conn


def _query(data_dir, sql, params=()):
    conn = _db(data_dir)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _write(data_dir, sql, params=()):
    conn = _db(data_dir)
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def _seed_series(data_dir, series, isbns):
    for n, isbn in enumerate(isbns, start=1):
        insert_item(data_dir, title=f"{series} Vol {n}", isbn=isbn,
                    series_name=series, series_position=n)
    _write(data_dir, "INSERT INTO series_meta (name, hc_missing) VALUES (?, 0)", (series,))


def _seed_releases(data_dir, series, base_id):
    """Three announcements under the series' watch: dated, undated, and one
    dated earlier that the test sends to the wishlist. cover_url stays NULL."""
    watch_id = _query(data_dir, "SELECT id FROM release_watches WHERE series_name = ?",
                      (series,))[0]["id"]
    rows = [
        (base_id + 1, f"{series} Dated", "2099-01-01", 3),
        (base_id + 2, f"{series} Undated", None, 4),
        (base_id + 3, f"{series} Wish", "2098-03-01", 5),
    ]
    for hc_id, title, date, pos in rows:
        _write(
            data_dir,
            "INSERT INTO upcoming_releases (watch_id, hc_book_id, title, authors, "
            "cover_url, series_position, release_date) VALUES (?, ?, ?, 'E2E Author', NULL, ?, ?)",
            (watch_id, hc_id, title, pos, date))
    return {"dated": f"{series} Dated", "undated": f"{series} Undated",
            "wish": f"{series} Wish", "wish_hc_id": base_id + 3}


def _cleanup(data_dir, series, base_id, preexisting_watch_ids):
    """Delete everything this test seeded, plus watches Watch all added for
    other files' complete series."""
    conn = _db(data_dir)
    try:
        conn.execute("DELETE FROM upcoming_releases WHERE hc_book_id BETWEEN ? AND ?",
                     (base_id + 1, base_id + 3))
        conn.execute("DELETE FROM upcoming_releases WHERE watch_id IN "
                     "(SELECT id FROM release_watches WHERE series_name = ?)", (series,))
        conn.execute("DELETE FROM release_watches WHERE series_name = ?", (series,))
        if preexisting_watch_ids is not None:
            marks = ",".join("?" for _ in preexisting_watch_ids)
            conn.execute(
                "DELETE FROM upcoming_releases WHERE watch_id NOT IN (%s)" % (marks or "NULL"),
                list(preexisting_watch_ids))
            conn.execute(
                "DELETE FROM release_watches WHERE id NOT IN (%s)" % (marks or "NULL"),
                list(preexisting_watch_ids))
        conn.execute("DELETE FROM list_items WHERE item_id IN "
                     "(SELECT id FROM items WHERE hardcover_book_id BETWEEN ? AND ? "
                     "OR series_name = ?)", (base_id + 1, base_id + 3, series))
        conn.execute("DELETE FROM items WHERE hardcover_book_id BETWEEN ? AND ? "
                     "OR series_name = ?", (base_id + 1, base_id + 3, series))
        conn.execute("DELETE FROM series_meta WHERE name = ?", (series,))
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_release_radar_series_card_and_upcoming_page(live_server, authed_page, size):
    pg = authed_page
    base = live_server["url"]
    data_dir = live_server["data_dir"]
    width = size[0]
    series = f"RR Saga {width}"
    base_id = 9_100_000 + width * 10
    isbns = {1280: ["9789030001015", "9789030001022"],
             390: ["9789030002012", "9789030002029"]}[width]
    preexisting = [r["id"] for r in _query(data_dir, "SELECT id FROM release_watches")]
    pg.set_viewport_size({"width": size[0], "height": size[1]})

    try:
        _cleanup(data_dir, series, base_id, None)
        _set_token(pg, base, "e2e-fake-hardcover-token")
        # Seeded BEFORE the first page load of /series.
        _seed_series(data_dir, series, isbns)

        card_sel = f'[data-testid="series-card"][data-series-name="{series}"]'
        pg.goto(f"{base}/series")
        card = pg.locator(card_sel)
        button = card.get_by_test_id("watch-series")
        expect(button).to_have_text("Watch for new volumes", timeout=10_000)

        # Watch: the button flips, then the page reloads and still says Watching.
        with pg.expect_navigation(timeout=15_000):
            button.click()
        button = pg.locator(card_sel).get_by_test_id("watch-series")
        expect(button).to_have_text("Watching", timeout=10_000)
        expect(button).to_have_attribute("aria-pressed", "true")
        assert len(_query(data_dir, "SELECT 1 FROM release_watches WHERE series_name = ?",
                          (series,))) == 1

        # Toggle off, and survive that reload too.
        with pg.expect_navigation(timeout=15_000):
            button.click()
        button = pg.locator(card_sel).get_by_test_id("watch-series")
        expect(button).to_have_text("Watch for new volumes", timeout=10_000)
        assert _query(data_dir, "SELECT 1 FROM release_watches WHERE series_name = ?",
                      (series,)) == []

        # Watch all adds the seeded complete series (hc_missing = 0).
        with pg.expect_navigation(timeout=15_000):
            pg.get_by_test_id("watch-all").click()
        expect(pg.locator(card_sel).get_by_test_id("watch-series")).to_have_text(
            "Watching", timeout=10_000)
        assert len(_query(data_dir, "SELECT 1 FROM release_watches WHERE series_name = ?",
                          (series,))) == 1

        rel = _seed_releases(data_dir, series, base_id)

        # The upcoming link on the Series page reaches the page.
        with pg.expect_navigation(timeout=15_000):
            pg.get_by_test_id("upcoming-link").click()
        rows = pg.get_by_test_id("upcoming-row")
        expect(rows.filter(has_text=rel["dated"])).to_have_count(1, timeout=10_000)

        titles = [t for t in pg.get_by_test_id("upcoming-row-title").all_inner_texts()
                  if t.startswith(series)]
        assert titles == [rel["wish"], rel["dated"], rel["undated"]], titles
        expect(rows.filter(has_text=rel["undated"]).get_by_test_id("upcoming-row-date")
               ).to_have_text("announced — date TBA")
        expect(rows.filter(has_text=rel["dated"]).get_by_test_id("upcoming-row-date")
               ).to_have_text("2099-01-01")
        expect(pg.get_by_test_id("upcoming-attribution")).to_have_text("Powered by Hardcover")

        # + Wishlist: add-to-shelf, reload, the row is gone and the item is on the wishlist.
        # cover_url is NULL, so the route makes no outbound download.
        with pg.expect_navigation(timeout=15_000):
            rows.filter(has_text=rel["wish"]).get_by_test_id("upcoming-row-wishlist").click()
        expect(pg.get_by_test_id("upcoming-row").filter(has_text=rel["wish"])).to_have_count(
            0, timeout=10_000)
        on_list = _query(
            data_dir,
            "SELECT i.title FROM items i JOIN list_items li ON li.item_id = i.id "
            "JOIN lists l ON l.id = li.list_id "
            "WHERE l.slug = 'wishlist' AND i.hardcover_book_id = ?", (rel["wish_hc_id"],))
        assert [r["title"] for r in on_list] == [rel["wish"]]

        # Dismiss: the row leaves without a reload.
        pg.evaluate("() => { window.__rr_marker = 1; }")
        rows = pg.get_by_test_id("upcoming-row")
        with pg.expect_response(lambda r: "/dismiss" in r.url and r.request.method == "POST"):
            rows.filter(has_text=rel["dated"]).get_by_test_id("upcoming-row-dismiss").click()
        expect(rows.filter(has_text=rel["dated"])).to_have_count(0, timeout=10_000)
        assert pg.evaluate("() => window.__rr_marker") == 1
        assert _query(data_dir,
                      "SELECT dismissed FROM upcoming_releases WHERE title = ?",
                      (rel["dated"],))[0]["dismissed"] == 1

        # Stop watching: the watch and its rows go; the page falls to the empty state.
        with pg.expect_navigation(timeout=15_000):
            rows.filter(has_text=rel["undated"]).get_by_test_id("upcoming-row-stop").click()
        expect(pg.get_by_test_id("upcoming-empty")).to_be_visible(timeout=10_000)
        expect(pg.get_by_test_id("upcoming-attribution")).to_have_text("Powered by Hardcover")
        assert _query(data_dir, "SELECT 1 FROM release_watches WHERE series_name = ?",
                      (series,)) == []
    finally:
        try:
            _clear_token(pg, base)
        finally:
            _cleanup(data_dir, series, base_id, preexisting)
    # At the end of the body, not in the finally (G44) — authed_page's fixture
    # also asserts on teardown.
    assert_page_clean(pg)


@pytest.mark.parametrize("held", [False, True], ids=["new", "held"])
def test_a_wishlist_press_on_upcoming_is_told_after_the_reload(live_server, authed_page, held):
    """The toast must live through the reload (G267), and the button must work again
    when the reload is stopped (G287)."""
    pg, base, data_dir = authed_page, live_server["url"], live_server["data_dir"]
    series, base_id = f"RR Told {held}", 9_200_000 + 10 * held
    preexisting = [r["id"] for r in _query(data_dir, "SELECT id FROM release_watches")]
    try:
        _cleanup(data_dir, series, base_id, None)
        _set_token(pg, base, "e2e-fake-hardcover-token")
        _write(data_dir, "INSERT INTO release_watches (series_name, household_id) VALUES (?, 1)", (series,))
        rel = _seed_releases(data_dir, series, base_id)
        pg.add_init_script(_WATCH)  # every toast, from before the page loads (G82)
        pg.goto(f"{base}/upcoming")
        row = pg.get_by_test_id("upcoming-row").filter(has_text=rel["wish"])
        button = row.get_by_test_id("upcoming-row-wishlist")
        expect(button).to_be_visible()
        if held:
            # Since the page was drawn: a held book is not listed here.
            insert_item(data_dir, title="Held Elsewhere", series_name=f"{series} Elsewhere",
                        hardcover_book_id=rel["wish_hc_id"])

        # A 204 stops the page load, as the browser's Stop button does.
        pg.route("**/upcoming", lambda route: route.fulfill(status=204), times=1)
        with pg.expect_response(lambda r: r.url.endswith("/upcoming") and r.status == 204):
            button.click()
        expect(button).to_be_enabled()
        # The next load says it, so a toast here would be a second one.
        assert pg.evaluate("window.__toasts") == []

        # The same press again, and now the page arrives. The book is held by now.
        pg.evaluate("sessionStorage.clear()")
        if not held:
            _write(data_dir, "DELETE FROM list_items WHERE item_id IN (SELECT id FROM items WHERE hardcover_book_id = ?)",
                   (rel["wish_hc_id"],))
            _write(data_dir, "DELETE FROM items WHERE hardcover_book_id = ?", (rel["wish_hc_id"],))
        with pg.expect_navigation():
            button.click()
        toast = pg.locator("#toast-container > div")
        expect(toast).to_have_text("Already in your library" if held else "Added to wishlist")
        expect(toast).to_have_class(re.compile("^bg-shelf-accent2 " if held else "^bg-shelf-success "))
        assert pg.evaluate("window.__toasts") == ["Already in your library" if held else "Added to wishlist"]
        expect(pg.get_by_test_id("upcoming-row").filter(has_text=rel["wish"])).to_have_count(0)
    finally:
        try:
            _clear_token(pg, base)
        finally:
            _cleanup(data_dir, series, base_id, preexisting)
    assert_page_clean(pg)


def test_the_keyboard_goes_on_from_a_wishlist_press_on_upcoming(live_server, authed_page):
    """To the title of the row that takes its place, and to the heading after the last.
    After a failure it stays on the button."""
    pg, base, data_dir = authed_page, live_server["url"], live_server["data_dir"]
    series, base_id = "RR Keyboard", 9_400_000
    preexisting = [r["id"] for r in _query(data_dir, "SELECT id FROM release_watches")]
    try:
        _cleanup(data_dir, series, base_id, None)
        _set_token(pg, base, "e2e-fake-hardcover-token")
        _write(data_dir, "INSERT INTO release_watches (series_name, household_id) VALUES (?, 1)", (series,))
        _seed_releases(data_dir, series, base_id)
        _write(data_dir, "DELETE FROM upcoming_releases WHERE hc_book_id NOT BETWEEN ? AND ?",
               (base_id + 1, base_id + 3))
        pg.goto(f"{base}/upcoming")
        titles = pg.get_by_test_id("upcoming-row-title")
        buttons = pg.get_by_test_id("upcoming-row-wishlist")
        expect(titles).to_have_count(3)

        pg.route("**/api/hardcover/add-to-shelf", lambda route: route.fulfill(status=500, body=""), times=1)
        buttons.first.focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#toast-container > div")).to_have_count(1)
        expect(buttons.first).to_be_focused()

        # The first row: the second one moves up. Then the last row: the one before it.
        for pressed, left, focused in ((0, 2, 0), (1, 1, 0), (0, 0, None)):
            buttons.nth(pressed).focus()
            with pg.expect_navigation():
                pg.keyboard.press("Enter")
            expect(titles).to_have_count(left)
            there = pg.locator("h1") if focused is None else titles.nth(focused)
            expect(there).to_be_focused()
            expect(there).not_to_have_css("outline-style", "none")
    finally:
        try:
            _clear_token(pg, base)
        finally:
            _cleanup(data_dir, series, base_id, preexisting)
    assert_page_clean(pg)


def test_a_mouse_press_on_upcoming_leaves_no_frame(live_server, authed_page):
    """The next title still holds the place for a screen reader, without a focus frame."""
    pg, base, data_dir = authed_page, live_server["url"], live_server["data_dir"]
    series, base_id = "RR Mouse", 9_500_000
    preexisting = [r["id"] for r in _query(data_dir, "SELECT id FROM release_watches")]
    try:
        _cleanup(data_dir, series, base_id, None)
        _set_token(pg, base, "e2e-fake-hardcover-token")
        _write(data_dir, "INSERT INTO release_watches (series_name, household_id) VALUES (?, 1)", (series,))
        _seed_releases(data_dir, series, base_id)
        pg.goto(f"{base}/upcoming")
        rows = pg.get_by_test_id("upcoming-row").filter(has_text=series)
        title = rows.nth(1).get_by_test_id("upcoming-row-title")
        name = title.inner_text()
        with pg.expect_navigation():
            rows.first.get_by_test_id("upcoming-row-wishlist").click()
        title = pg.get_by_test_id("upcoming-row-title").filter(has_text=name)
        expect(title).to_be_focused()
        expect(title).to_have_css("outline-style", "none")
        # Only for this once: with the keyboard the frame is back.
        title.blur()
        pg.keyboard.press("Tab")
        title.focus()
        expect(title).not_to_have_css("outline-style", "none")
    finally:
        try:
            _clear_token(pg, base)
        finally:
            _cleanup(data_dir, series, base_id, preexisting)
    assert_page_clean(pg)


@pytest.mark.parametrize("answer, said", [
    (lambda route: route.fulfill(status=500, body="Internal Server Error"),
     "That did not work. Reload the page to see what is saved, then try again."),
    (lambda route: route.abort("failed"),
     "No reply from Shelf. If you made a change, reload to check whether it was saved."),
], ids=["500", "cut"])
def test_a_wishlist_press_on_upcoming_that_fails_says_why(live_server, authed_page, answer, said):
    pg, base, data_dir = authed_page, live_server["url"], live_server["data_dir"]
    series, base_id = "RR Failing", 9_300_000
    preexisting = [r["id"] for r in _query(data_dir, "SELECT id FROM release_watches")]
    try:
        _cleanup(data_dir, series, base_id, None)
        _set_token(pg, base, "e2e-fake-hardcover-token")
        _write(data_dir, "INSERT INTO release_watches (series_name, household_id) VALUES (?, 1)", (series,))
        rel = _seed_releases(data_dir, series, base_id)
        pg.add_init_script(_WATCH)
        pg.goto(f"{base}/upcoming")
        row = pg.get_by_test_id("upcoming-row").filter(has_text=rel["wish"])
        button = row.get_by_test_id("upcoming-row-wishlist")
        pg.route("**/api/hardcover/add-to-shelf", answer)
        for _ in range(2):  # the button works again after a failure
            with pg.expect_event("requestfinished" if "work" in said else "requestfailed",
                                 lambda r: r.url.endswith("/add-to-shelf")):
                button.click()
            expect(pg.locator("#toast-container > div").last).to_have_text(said)
            expect(button).to_be_enabled()
            pg.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            # The second one renews the message that is up.
            assert pg.evaluate("window.__toasts") == [said]
        expect(row).to_be_visible()
    finally:
        try:
            _clear_token(pg, base)
        finally:
            _cleanup(data_dir, series, base_id, preexisting)
    assert_page_clean(pg)
