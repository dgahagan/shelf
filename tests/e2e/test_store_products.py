"""E2E: Store Mode for discs, games and music, by barcode and by title.

"Offline" here also cuts the server off, because `set_offline` does not stop
the service worker's own requests (G243).
"""
import json
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, insert_item
from tests.e2e.test_sign_out import _cuttable
from tests.e2e.test_store_pwa import _login, _scan, _stored_queue, _wait_for_sw_control

pytestmark = pytest.mark.e2e

OWNED_UPC12 = "085391163725"
OWNED_EAN = "0" + OWNED_UPC12
TWICE_EAN = "5051892007191"
UNKNOWN_EAN = "4005556208166"
LATER_EAN = "5060756414006"
MISREAD = "4005556208167"
MAGAZINE = "9771234567003"
BOOK_ISBN = "9780999900017"  # of this file alone: another file on the same server may hold a real book's
UNKNOWN_BOOK = "9780306406157"
BOX_EAN = "5000000000012"

NOT_SAVED = "Not saved. The same title can have another barcode, so search your titles below."
NO_LIST = ("This device has no list of your discs, games and music yet. "
           "Open Store Mode once while it can reach Shelf.")


@pytest.fixture(scope="module")
def shop(live_server, setup_admin, browser):
    """The rows every test here reads. The admin signs in first (state rows)."""
    data = live_server["data_dir"]
    ctx = browser.new_context()
    _login(live_server, ctx, setup_admin)
    ctx.close()

    def film(title, **kw):
        return insert_item(data, title=title, **{"media_type": "dvd", **kw})

    film("Zheat", upc=OWNED_EAN, disc_format="dvd", authors="Michael Mann")
    film("Zheat", disc_format="bluray", owned=0, wishlisted=True)  # wished by title: no barcode
    # One code on two items, in both orders of the list.
    film("Zdouble Wished", upc=TWICE_EAN, owned=0, wishlisted=True)
    insert_item(data, title="Zdouble Owned", media_type="cd", upc=TWICE_EAN)
    film("Zdouble Wished Too", media_type="vinyl", upc=TWICE_EAN, owned=0, wishlisted=True)
    insert_item(data, title="Zdune", isbn=BOOK_ISBN, authors="Frank Herbert")
    film("L’Été Zamélie <b>& Łódź</b>")
    film("Zbox", upc=BOX_EAN, owned=0, wishlisted=True)
    for n in range(12):
        film(f"Alpha Zbox {n:02d}")
    return live_server


def _open(server, ctx, setup_admin):
    pg = _login(server, ctx, setup_admin)
    pg.goto(f"{server['url']}/store")
    expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles cached"), timeout=10_000)
    return pg


def _search(pg, text):
    pg.get_by_test_id("title-search").fill(text)


def _results(pg):
    return pg.locator("#title-results li")


@pytest.mark.firefox
def test_products_and_titles_with_no_connection(shop, browser, setup_admin):
    with _cuttable(shop) as (server, cut):
        ctx = browser.new_context(locale="en-US", viewport={"width": 390, "height": 844})
        try:
            pg = _open(server, ctx, setup_admin)
            _wait_for_sw_control(pg)
            cut()
            ctx.set_offline(True)
            pg.reload()
            expect(pg.get_by_test_id("status-line")).to_contain_text("offline", timeout=10_000)
            card = pg.get_by_test_id("verdict")
            kind = pg.get_by_test_id("verdict-kind")
            note = pg.locator("#verdict-note")

            for code in (OWNED_UPC12, OWNED_EAN):
                _scan(pg, code)
                expect(pg.locator("#verdict-label")).to_have_text("OWNED")
                expect(pg.locator("#verdict-title")).to_have_text("Zheat")
                expect(kind).to_have_text("DVD")
                _scan(pg, BOOK_ISBN)
                expect(pg.locator("#verdict-title")).to_have_text("Zdune")
                expect(kind).to_be_hidden()
            _scan(pg, "0999900013")  # the ISBN-10 the device works out itself
            expect(pg.locator("#verdict-title")).to_have_text("Zdune")
            _scan(pg, TWICE_EAN)
            expect(pg.locator("#verdict-title")).to_have_text("Zdouble Owned")
            _scan(pg, BOX_EAN)
            expect(pg.locator("#verdict-label")).to_have_text("ON WISHLIST")

            # Only checked: none of these is kept.
            _scan(pg, UNKNOWN_EAN)
            expect(card).to_contain_text("NOT IN LIBRARY")
            expect(card).to_contain_text(f"Barcode {UNKNOWN_EAN}")
            expect(note).to_have_text(NOT_SAVED)
            _scan(pg, MISREAD)
            expect(note).to_have_text("This barcode was not read correctly. Scan it again.")
            expect(card).not_to_contain_text("NOT IN LIBRARY")
            for code in (MAGAZINE, MAGAZINE + "05"):
                _scan(pg, code)
                expect(note).to_contain_text("A magazine barcode does not say which issue it is.")
                expect(card).not_to_contain_text("NOT IN LIBRARY")
            assert _stored_queue(pg) == []

            # A book that is not known is kept, as before.
            _scan(pg, UNKNOWN_BOOK)
            expect(card).to_contain_text(f"ISBN {UNKNOWN_BOOK}")
            expect(note).to_have_text("Queued — will be added to your wishlist when back online.")
            assert _stored_queue(pg) == [UNKNOWN_BOOK]

            _search(pg, "ZHE")
            expect(_results(pg)).to_have_text([
                "ZheatDVD · Michael Mann · Owned", "ZheatBlu-ray · On wishlist"])
            _search(pg, "mann zheat")
            expect(_results(pg)).to_have_count(1)
            # Case, accents and marks do not count, and a title is text, not HTML.
            _search(pg, "ete zamelie and lodz")
            expect(_results(pg)).to_have_count(1)
            expect(_results(pg).locator("p").first).to_have_text("L’Été Zamélie <b>& Łódź</b>")
            # The very title is first although it is only wished and ten others are owned.
            _search(pg, "zbox")
            expect(_results(pg)).to_have_count(10)
            expect(_results(pg).first).to_contain_text("On wishlist")
            expect(pg.get_by_test_id("title-search-note")).to_have_text("and 3 more")
            _search(pg, "heat")  # not the start of a word
            expect(pg.get_by_test_id("title-search-note")).to_have_text(
                "No title on this device matches. Check the spelling.")
            expect(_results(pg)).to_have_count(0)
            _search(pg, "")
            expect(pg.get_by_test_id("title-search-note")).to_be_hidden()
            assert pg.evaluate(
                "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")
            assert_page_clean(pg)
        finally:
            ctx.close()


def test_a_list_from_an_older_release_gives_no_verdict_on_a_disc(shop, browser, setup_admin):
    """The phone got the new page at home, on Browse say, but Store was not open
    since. Its list holds books only, so "not in library" would be a guess."""
    with _cuttable(shop) as (server, cut):
        ctx = browser.new_context(locale="en-US")
        try:
            pg = _open(server, ctx, setup_admin)
            _wait_for_sw_control(pg)
            pg.evaluate(
                "(old) => { const k = Object.keys(localStorage).find(k => k.startsWith('shelf-store-data'));"
                " localStorage.setItem(k, old); }",
                json.dumps({"generated_at": "2026-12-01T00:00:00+00:00", "household_id": 1, "user_id": 1,
                            "count": 1, "items": [{"title": "Old List Book", "authors": None,
                                                   "owned": True, "codes": [BOOK_ISBN]}]}))
            cut()
            ctx.set_offline(True)
            pg.reload()
            expect(pg.get_by_test_id("status-line")).to_contain_text("1 title cached", timeout=10_000)
            _scan(pg, BOOK_ISBN)
            expect(pg.locator("#verdict-title")).to_have_text("Old List Book")
            _scan(pg, OWNED_EAN)
            expect(pg.locator("#verdict-note")).to_have_text(NO_LIST)
            expect(pg.get_by_test_id("verdict")).not_to_contain_text("NOT IN LIBRARY")
            _search(pg, "zheat")
            expect(pg.get_by_test_id("title-search-note")).to_have_text(NO_LIST)
            _search(pg, "old list")
            expect(_results(pg)).to_have_count(1)
            assert_page_clean(pg)
        finally:
            ctx.close()


def test_a_miss_fetches_a_stale_list_once_and_corrects_the_card(shop, browser, setup_admin):
    ctx = browser.new_context(locale="en-US", service_workers="block")
    try:
        pg = _open(shop, ctx, setup_admin)
        fetches, posts = [], []
        pg.on("request", lambda r: fetches.append(r.url) if r.url.endswith("/api/store/data") else None)
        pg.on("request", lambda r: posts.append(r.url) if r.url.endswith("/api/store/queue") else None)
        insert_item(shop["data_dir"], title="Zlater", media_type="video_game", upc=LATER_EAN)

        # The list is seconds old: no new fetch, so the miss stands.
        _scan(pg, LATER_EAN)
        expect(pg.locator("#verdict-note")).to_have_text(NOT_SAVED)
        assert fetches == []

        pg.evaluate("() => { const now = Date.now; Date.now = () => now() + 6 * 60 * 1000; }")
        _scan(pg, LATER_EAN)
        expect(pg.locator("#verdict-label")).to_have_text("OWNED")
        expect(pg.get_by_test_id("verdict-kind")).to_have_text("Video Game")
        _scan(pg, UNKNOWN_EAN)
        expect(pg.locator("#verdict-note")).to_have_text(NOT_SAVED)
        pg.wait_for_timeout(300)
        assert len(fetches) == 1 and posts == []
        assert_page_clean(pg)
    finally:
        ctx.close()
        conn = sqlite3.connect(str(shop["data_dir"] / "shelf.db"))
        conn.execute("DELETE FROM items WHERE title = 'Zlater'")
        conn.commit()
        conn.close()


def test_the_script_runs_on_the_page_of_an_older_release(shop, browser, setup_admin):
    """The worker can hold the old page beside the new script (G239)."""
    ctx = browser.new_context(locale="en-US", service_workers="block")
    try:
        pg = _login(shop, ctx, setup_admin)

        def old_page(route):
            body = route.fetch().text()
            for part in (r'<div id="title-search-block".*?</div>', r'<p id="verdict-kind".*?</p>'):
                body, n = re.subn(part, "", body, flags=re.S)
                assert n == 1, part
            route.fulfill(body=body, content_type="text/html")

        pg.route("**/store", old_page)
        pg.goto(f"{shop['url']}/store")
        expect(pg.get_by_test_id("status-line")).to_contain_text("titles cached", timeout=10_000)
        assert pg.locator("#title-search").count() == 0
        _scan(pg, OWNED_UPC12)
        expect(pg.locator("#verdict-label")).to_have_text("OWNED")
        _scan(pg, UNKNOWN_EAN)
        expect(pg.locator("#verdict-label")).to_have_text("NOT IN LIBRARY")
        assert_page_clean(pg)
    finally:
        ctx.close()


def test_a_viewer_and_a_short_barcode_queue_nothing(shop, browser, setup_admin):
    """A viewer's queue would be refused for good, and eight digits are no book."""
    ctx = browser.new_context()
    try:
        pg = _open(shop, ctx, setup_admin)
        _scan(pg, "40123455")
        expect(pg.locator("#verdict-note")).to_have_text(
            "Shelf cannot check a barcode of eight digits. Search your titles below.")
        expect(pg.locator("#verdict-label")).to_have_text("")
        assert _stored_queue(pg) in (None, [])

        # The page as a viewer gets it, with the same script.
        def as_viewer(route):
            reply = route.fetch()
            body = reply.text()
            assert 'data-may-add="1"' in body
            route.fulfill(response=reply, body=body.replace('data-may-add="1"', 'data-may-add="0"'))

        vctx = browser.new_context(service_workers="block")
        try:
            vpg = _login(shop, vctx, setup_admin)
            vpg.route("**/store", as_viewer)
            vpg.goto(f"{shop['url']}/store")
            expect(vpg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles cached"), timeout=10_000)
            _scan(vpg, UNKNOWN_BOOK)
            expect(vpg.locator("#verdict-label")).to_have_text("NOT IN LIBRARY")
            expect(vpg.locator("#verdict-note")).to_have_text(
                "Not saved, because you can only look in this library.")
            assert _stored_queue(vpg) in (None, [])
        finally:
            vctx.close()
    finally:
        ctx.close()


def test_a_disc_queued_by_an_older_script_is_named_and_not_saved(shop, browser, setup_admin):
    """0.169 and older queued every barcode. The first sync takes such a scan off
    the queue, says which one it was, and puts nothing on the wishlist."""
    ctx = browser.new_context()
    try:
        pg = _open(shop, ctx, setup_admin)
        ctx.set_offline(True)
        pg.evaluate("(q) => localStorage.setItem('shelf-store-queue', JSON.stringify(q))", [
            {"isbn": code, "at": "2026-12-01T00:00:00.000Z", "household_id": 1}
            for code in (UNKNOWN_EAN, OWNED_EAN, "40123455")])
        # The card does not promise the wishlist for it while it waits.
        _scan(pg, UNKNOWN_EAN)
        expect(pg.locator("#verdict-note")).to_have_text(NOT_SAVED)
        ctx.set_offline(False)  # the page syncs by itself
        line = pg.get_by_test_id("not-saved-text")
        expect(line).to_have_text(f"Older scans that were not saved: {UNKNOWN_EAN}, 40123455")
        expect(line).to_be_visible()
        expect(pg.get_by_test_id("sync-result")).to_be_hidden()
        expect(pg.locator("#queue-section")).to_be_hidden()
        assert _stored_queue(pg) == []
        _scan(pg, UNKNOWN_EAN)
        expect(pg.locator("#verdict-label")).to_have_text("NOT IN LIBRARY")
        expect(pg.locator("#verdict-note")).to_have_text(NOT_SAVED)
        with sqlite3.connect(f"{shop['data_dir']}/shelf.db") as conn:
            assert conn.execute("SELECT COUNT(*) FROM items WHERE title LIKE ? OR title LIKE '%40123455%'",
                                (f"%{UNKNOWN_EAN}%",)).fetchone()[0] == 0
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.parametrize("old_page", [False, True], ids=["new page", "old page"])
def test_the_line_of_unsaved_codes_stays_until_it_is_dismissed(shop, browser, setup_admin, old_page):
    """Also over a reload, and it says which item is in Trash. An older copy of the
    page has no place of its own for it, so the sync line carries it there (G239)."""
    in_trash = "5010000000035" if old_page else "5010000000028"
    insert_item(shop["data_dir"], title="Zgone", media_type="dvd", upc=in_trash,
                deleted_at="2026-12-20 00:00:00")
    ctx = browser.new_context(locale="en-US", service_workers="block")
    try:
        pg = _login(shop, ctx, setup_admin)

        def without_the_line(route):
            body, n = re.subn(r'<div id="not-saved".*?</div>', "", route.fetch().text(), flags=re.S)
            assert n == 1
            route.fulfill(body=body, content_type="text/html")

        if old_page:
            pg.route("**/store", without_the_line)
        line = pg.get_by_test_id("sync-result" if old_page else "not-saved-text")
        text = (f"Older scans that were not saved: {MISREAD}, {MAGAZINE}, 40123455. "
                f"Not saved, because the item is in Trash: {in_trash}")

        def sync_the_old_queue():
            pg.evaluate("(q) => localStorage.setItem('shelf-store-queue', JSON.stringify(q))", [
                {"isbn": code, "at": "2026-12-01T00:00:00.000Z", "household_id": 1}
                for code in (MISREAD, MAGAZINE, "40123455", in_trash)])
            pg.reload()
            expect(line).to_have_text(text)

        pg.goto(f"{shop['url']}/store")
        sync_the_old_queue()
        assert _stored_queue(pg) == []
        pg.reload()
        expect(pg.get_by_test_id("status-line")).to_contain_text("online")
        expect(line).to_have_text(text)
        expect(line).to_be_visible()
        if not old_page:
            other = attach_page_guard(ctx.new_page())
            other.goto(f"{shop['url']}/store")
            expect(other.get_by_test_id("not-saved-text")).to_have_text(text)
            pg.get_by_test_id("not-saved-dismiss").click()
            expect(line).to_be_hidden()
            expect(pg.locator("#camera-toggle")).to_be_focused()
            expect(other.get_by_test_id("not-saved-text")).to_be_hidden()  # the other tab follows
            assert_page_clean(other)
            other.close()
            pg.reload()
            expect(pg.get_by_test_id("status-line")).to_contain_text("online")
            expect(line).to_be_hidden()
            sync_the_old_queue()
        _scan(pg, in_trash)  # a new scan clears the line as well
        expect(pg.locator("#verdict-label")).to_have_text("IN TRASH")
        ctx.set_offline(True)  # the device keeps the list, so it knows this too
        _scan(pg, UNKNOWN_EAN)
        expect(pg.locator("#verdict-label")).to_have_text("NOT IN LIBRARY")
        _scan(pg, in_trash)
        expect(pg.locator("#verdict-label")).to_have_text("IN TRASH")
        expect(line).to_be_hidden()
        assert _stored_queue(pg) == []
        assert_page_clean(pg)
    finally:
        with sqlite3.connect(f"{shop['data_dir']}/shelf.db") as conn:
            conn.execute("DELETE FROM items WHERE upc = ?", (in_trash,))
        ctx.close()


def test_the_title_search_counts_volumes(shop, browser, setup_admin):
    for n in (10, 2, 1):
        insert_item(shop["data_dir"], title=f"Zseries Season {n}", media_type="dvd")
    ctx = browser.new_context()
    try:
        pg = _open(shop, ctx, setup_admin)
        _search(pg, "zseries")
        expect(_results(pg).locator("p:first-child")).to_have_text(
            ["Zseries Season 1", "Zseries Season 2", "Zseries Season 10"])
    finally:
        ctx.close()


def test_a_disc_restored_while_the_page_is_open_is_owned_at_the_next_scan(shop, browser, setup_admin):
    """Without a connection the stored list answers. What is said is in test_announce_browse.py."""
    ean = "5010000000042"
    item = insert_item(shop["data_dir"], title="Zback", media_type="dvd", upc=ean, deleted_at="2026-12-20 00:00:00")

    def trashed_since(when):
        with sqlite3.connect(f"{shop['data_dir']}/shelf.db") as conn:
            conn.execute("UPDATE items SET deleted_at = ? WHERE id = ?", (when, item))

    ctx = browser.new_context(locale="en-US", service_workers="block")
    try:
        pg = _open(shop, ctx, setup_admin)
        label = pg.locator("#verdict-label")
        _scan(pg, ean)
        expect(label).to_have_text("IN TRASH")
        pg.wait_for_load_state("networkidle")
        trashed_since(None)
        _scan(pg, UNKNOWN_EAN)
        _scan(pg, ean)
        expect(label).to_have_text("OWNED")
        expect(pg.locator("#verdict-title")).to_have_text("Zback")

        trashed_since("2026-12-21 00:00:00")
        pg.reload()
        expect(pg.get_by_test_id("status-line")).to_contain_text("online")
        trashed_since(None)
        pg.route("**/api/store/data", lambda route: route.abort("failed"))
        _scan(pg, ean)
        expect(label).to_have_text("IN TRASH")
        assert_page_clean(pg)
    finally:
        trashed_since("2026-12-21 00:00:00")
        with sqlite3.connect(f"{shop['data_dir']}/shelf.db") as conn:
            conn.execute("DELETE FROM items WHERE id = ?", (item,))
        ctx.close()
