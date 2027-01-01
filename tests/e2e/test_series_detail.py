"""E2E: the single-series page, /series/{name} (series-detail-page T5).

Each test seeds a series name no other E2E test uses, because the live
server's database is shared by the whole session.
"""
import json
import sqlite3
import re
import time
from pathlib import Path
from urllib.parse import quote, unquote

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard, insert_item
from tests.e2e.test_release_radar import _set_token

pytestmark = pytest.mark.e2e


def _store_books(data_dir: Path, name: str, books: list) -> None:
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        missing = sum(1 for b in books if b.get("_missing"))
        conn.execute(
            "INSERT INTO series_meta (name, hc_total, hc_missing, hc_checked_at, hc_books) "
            "VALUES (?, ?, ?, '2026-12-01T00:00:00', ?)",
            (name, len(books), missing,
             json.dumps([{k: v for k, v in b.items() if k != "_missing"} for b in books])),
        )
        conn.commit()
    finally:
        conn.close()


def _drop_meta(data_dir: Path, name: str) -> None:
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        conn.execute("DELETE FROM series_meta WHERE name = ? COLLATE NOCASE", (name,))
        conn.commit()
    finally:
        conn.close()


def test_item_link_opens_the_page_and_rename_lands_on_the_new_name(live_server, authed_page):
    """Round trip: the item page's series link (G164: the app builds the URL)
    opens the page; a rename there lands on the new name's own page."""
    base, data_dir = live_server["url"], live_server["data_dir"]
    item = insert_item(data_dir, title="Roundtrip Vol 1", isbn="9789020009019",
                       series_name="Foo / Bar & Baz", series_position=1, owned=1)
    try:
        authed_page.goto(f"{base}/item/{item}")
        authed_page.wait_for_load_state("networkidle")
        with authed_page.expect_navigation():
            authed_page.get_by_role("link", name="Foo / Bar & Baz").click()
        expect(authed_page.get_by_test_id("series-title")).to_have_text("Foo / Bar & Baz")
        expect(authed_page.get_by_test_id("series-card")).to_contain_text("Roundtrip Vol 1")

        card = authed_page.get_by_test_id("series-card")
        card.get_by_test_id("series-actions").click()
        card.get_by_test_id("rename-series").click()
        card.get_by_test_id("rename-input").fill("Qux / Quux")
        with authed_page.expect_navigation():
            card.get_by_test_id("rename-submit").click()

        assert unquote(authed_page.url) == f"{base}/series/Qux / Quux"
        expect(authed_page.get_by_test_id("series-title")).to_have_text("Qux / Quux")
        expect(authed_page.get_by_test_id("series-card")).to_contain_text("Roundtrip Vol 1")
    finally:
        _drop_meta(data_dir, "Foo / Bar & Baz")
        _drop_meta(data_dir, "Qux / Quux")


def test_a_merge_says_when_it_drops_the_tags_of_this_series(live_server, authed_page):
    page, data_dir = authed_page, live_server["data_dir"]
    tags = {"Mergetag Old": ("Mt One", "Mt Two"), "Mergetag Other": ("Mt Three",),
            "Mergetag Same": ("Mt One", "Mt Two", "Mt Three"), "Mergetag Bare": ()}
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        for series, names in tags.items():
            insert_item(data_dir, title=f"{series} 1", series_name=series, series_position=1)
            for name in names:
                conn.execute("INSERT OR IGNORE INTO tags (household_id, name) VALUES (1, ?)", (name,))
                conn.execute("INSERT INTO series_tags (household_id, series_name, tag_id) "
                             "SELECT 1, ?, id FROM tags WHERE household_id = 1 AND name = ?", (series, name))
            conn.commit()
    finally:
        conn.close()

    def check(own, target, warns):
        page.goto(f"{live_server['url']}/series/{quote(own, safe='')}")
        page.wait_for_load_state("networkidle")
        page.get_by_test_id("series-actions").click()
        page.get_by_test_id("rename-series").click()
        page.get_by_test_id("rename-input").fill(target)
        label = "Rename" if target == "Mergetag Free" else "Merge into"
        expect(page.get_by_test_id("rename-submit")).to_contain_text(label)
        # The warning is drawn after the label: wait, before saying that there is none too.
        page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
        expect(page.get_by_test_id("rename-drops-tags")).to_be_visible(visible=warns)

    check("Mergetag Old", "mergetag OTHER ", True)
    for own, target in (("Mergetag Old", "Mergetag Free"), ("Mergetag Old", "Mergetag Bare"),
                        ("Mergetag Old", "Mergetag Same"), ("Mergetag Bare", "Mergetag Other")):
        check(own, target, False)


def test_the_stored_list_shows_on_load_with_no_click(live_server, authed_page):
    base, data_dir = live_server["url"], live_server["data_dir"]
    name = "Lumen Stored Saga"
    insert_item(data_dir, title="Lumen Vol 1", isbn="9789020009026", series_name=name,
                series_position=1, owned=1, hardcover_book_id=919101)
    _store_books(data_dir, name, [
        {"hardcover_book_id": 919101, "title": "Lumen Vol 1", "authors": "A. Writer",
         "cover_url": None, "year": 2001, "series_position": 1},
        {"hardcover_book_id": 919102, "title": "Lumen Vol 2", "authors": "A. Writer",
         "cover_url": None, "year": 2002, "series_position": 2, "_missing": True},
    ])
    try:
        authed_page.goto(f"{base}/series/{quote(name)}")
        authed_page.wait_for_load_state("networkidle")
        expect(authed_page.get_by_test_id("series-book-owned").filter(visible=True)).to_have_count(1)
        expect(authed_page.get_by_test_id("series-book-missing").filter(visible=True)).to_have_count(1)
        expect(authed_page.get_by_test_id("series-missing-row")).to_contain_text("Lumen Vol 2")
        expect(authed_page.get_by_test_id("series-book-row")).to_contain_text("Lumen Vol 1")
    finally:
        _drop_meta(data_dir, name)


def test_a_list_typed_as_the_series_number_counts_every_volume(live_server, authed_page):
    """#354: an omnibus holds #8, #15 and #19 once they are typed in Series #."""
    base, data_dir = live_server["url"], live_server["data_dir"]
    name = "Omnibus Typed Saga"
    item = insert_item(data_dir, title="Omnibus Typed Book", isbn=None,
                       series_name=name, series_position=8, owned=1)
    _store_books(data_dir, name, [
        {"hardcover_book_id": 919200 + n, "title": f"Omnibus Part {n}", "authors": "A. Writer",
         "cover_url": None, "year": 2001, "series_position": n, "_missing": n != 8}
        for n in (8, 9, 15, 19)])
    owned = authed_page.get_by_test_id("series-book-owned").filter(visible=True)
    try:
        authed_page.goto(f"{base}/series/{quote(name)}")
        expect(owned).to_have_count(1)

        authed_page.set_viewport_size({"width": 360, "height": 740})
        authed_page.goto(f"{base}/item/{item}/edit")
        number = authed_page.get_by_label("Series #")
        expect(number).to_have_accessible_description("For an omnibus, list its volumes: 8, 15, 19 or 1-3")
        expect(authed_page.locator("#series_position-help")).to_be_visible()
        assert authed_page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
        number.fill("8, 15, 19")
        with authed_page.expect_navigation():
            authed_page.get_by_test_id("save-btn").click()
        expect(authed_page.get_by_test_id("series-progress")).to_contain_text("you own 3 of 1–19")

        authed_page.goto(f"{base}/series/{quote(name)}")
        expect(owned).to_have_count(3)
        missing = authed_page.get_by_test_id("series-missing-row").filter(visible=True)
        expect(missing).to_have_count(1)
        expect(missing).to_contain_text("Omnibus Part 9")
    finally:
        _drop_meta(data_dir, name)


def test_remove_all_on_the_page_lands_on_the_list(live_server, authed_page):
    base, data_dir = live_server["url"], live_server["data_dir"]
    name = "Vanish Page Saga"
    insert_item(data_dir, title="Vanish Vol 1", isbn="9789020009033", series_name=name,
                series_position=1, owned=1)
    authed_page.goto(f"{base}/series/{quote(name)}")
    authed_page.wait_for_load_state("networkidle")
    card = authed_page.get_by_test_id("series-card")
    card.get_by_test_id("series-actions").click()
    card.get_by_test_id("remove-all").click()
    with authed_page.expect_navigation():
        card.get_by_test_id("remove-all-confirm").click()
    assert authed_page.url == f"{base}/series"
    expect(authed_page.locator(f'[data-testid="series-card"][data-series-name="{name}"]')).to_have_count(0)


def test_the_list_card_title_opens_the_page(live_server, authed_page):
    base, data_dir = live_server["url"], live_server["data_dir"]
    name = "Lintel Link Saga"
    insert_item(data_dir, title="Lintel Vol 1", isbn="9789020009040", series_name=name,
                series_position=1, owned=1)
    authed_page.goto(f"{base}/series")
    authed_page.wait_for_load_state("networkidle")
    card = authed_page.locator(f'[data-testid="series-card"][data-series-name="{name}"]')
    with authed_page.expect_navigation():
        card.get_by_test_id("series-card-link").click()
    assert unquote(authed_page.url) == f"{base}/series/{name}"
    expect(authed_page.get_by_test_id("series-title")).to_have_text(name)


def test_an_unbroken_200_character_name_never_widens_the_page(live_server, authed_page):
    """G195 (triage gemini-R7): the page <h1> and the list card title wrap a
    name with no break points, at phone and desktop widths. So does a
    1,000-character unbroken synopsis (diff triage codex-M2), on both hosts
    of the shared card."""
    base, data_dir = live_server["url"], live_server["data_dir"]
    name = "Widename" + "W" * 192
    assert len(name) == 200
    synopsis = "Widesynopsis" + "W" * 988
    assert len(synopsis) == 1000
    insert_item(data_dir, title="Wide Vol 1", isbn="9789020009057", series_name=name,
                series_position=1, owned=1)
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        conn.execute("INSERT INTO series_meta (name, description) VALUES (?, ?)", (name, synopsis))
        conn.commit()
    finally:
        conn.close()
    try:
        for width in (390, 1280):
            authed_page.set_viewport_size({"width": width, "height": 844})
            for path, testid in ((f"/series/{quote(name)}", "series-title"),
                                 ("/series", "series-card-link")):
                authed_page.goto(f"{base}{path}")
                authed_page.wait_for_load_state("networkidle")
                expect(authed_page.get_by_test_id(testid).filter(has_text=name[:40])).to_have_count(1)
                expect(authed_page.get_by_test_id("series-synopsis")
                       .filter(has_text=synopsis[:40])).to_be_visible()
                scroll, client = authed_page.evaluate(
                    "[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
                assert scroll <= client, (path, width, scroll, client)
    finally:
        _drop_meta(data_dir, name)


def test_a_list_card_never_seeds_from_a_stored_result(live_server, authed_page):
    """G91: the seed is gated in JS on the page host as well as in the
    template. The template never gives a list card the attribute, so this
    injects one into the real /series response to pin the JS gate alone."""
    base, data_dir = live_server["url"], live_server["data_dir"]
    name = "Seedless List Saga"
    insert_item(data_dir, title="Seedless Vol 1", isbn="9789020009064", series_name=name,
                series_position=1, owned=1)
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        conn.execute("INSERT INTO series_meta (name, hc_total, hc_missing) VALUES (?, 2, 1)", (name,))
        conn.commit()
    finally:
        conn.close()
    stored = json.dumps({"ok": True, "series": name, "total": 2, "missing": 1, "wishlisted": 0,
                         "buy_links_disclosure": None,
                         "books": [{"hardcover_book_id": 929202, "title": "Seedless Vol 2",
                                    "authors": "", "series_position": 2, "status": "missing",
                                    "series_name": name, "buy_links": []}]})
    marker = f'data-series-name="{name}"'

    def _inject(route):
        resp = route.fetch()
        body = resp.text()
        assert body.count(marker) == 1
        route.fulfill(response=resp, body=body.replace(marker, f"{marker} data-stored-result='{stored}'"))

    authed_page.route(f"{base}/series", _inject)
    try:
        authed_page.goto(f"{base}/series")
        authed_page.wait_for_load_state("networkidle")
        card = authed_page.locator(f'[data-testid="series-card"][{marker}]')
        expect(card).to_have_attribute("data-stored-result", stored)
        # Alpine has run on this card (the stored count's badge shows) ...
        expect(card.get_by_test_id("series-missing-badge")).to_be_visible()
        # ... and it did not seed the result block from the attribute.
        expect(card.get_by_test_id("series-missing-row")).to_have_count(0)
        expect(card).not_to_contain_text("Seedless Vol 2")
    finally:
        authed_page.unroute(f"{base}/series", _inject)
        _drop_meta(data_dir, name)


def test_a_wishlist_add_moves_the_row_to_on_wishlist_without_reload(live_server, authed_page):
    """Diff triage codex-m1: after a confirmed + Wishlist the page's row reads
    On wishlist, not Missing beside Wishlisted, and the summary agrees."""
    base, data_dir = live_server["url"], live_server["data_dir"]
    name = "Wishful Page Saga"
    insert_item(data_dir, title="Wishful Vol 1", isbn="9789020009071", series_name=name,
                series_position=1, owned=1, hardcover_book_id=939101)
    _store_books(data_dir, name, [
        {"hardcover_book_id": 939101, "title": "Wishful Vol 1", "authors": "A. Writer",
         "cover_url": None, "year": 2001, "series_position": 1},
        {"hardcover_book_id": 939102, "title": "Wishful Vol 2", "authors": "A. Writer",
         "cover_url": None, "year": 2002, "series_position": 2, "_missing": True},
    ])
    try:
        authed_page.goto(f"{base}/series/{quote(name, safe='')}")
        authed_page.wait_for_load_state("networkidle")
        card = authed_page.get_by_test_id("series-card")
        row = card.get_by_test_id("series-missing-row").filter(has_text="Wishful Vol 2")
        expect(row.get_by_test_id("series-book-missing")).to_be_visible()
        with authed_page.expect_response(
                lambda r: r.url.endswith("/api/hardcover/add-to-shelf")) as added:
            row.get_by_role("button", name="+ Wishlist").click()
        assert added.value.ok

        # The row is no longer a missing row; it reads On wishlist alone.
        expect(card.get_by_test_id("series-missing-row")).to_have_count(0)
        moved = card.get_by_test_id("series-book-row").filter(has_text="Wishful Vol 2")
        expect(moved.get_by_test_id("series-book-wishlist")).to_be_visible()
        expect(moved.get_by_test_id("series-book-missing")).to_be_hidden()
        expect(moved.get_by_text("Wishlisted", exact=True)).to_be_hidden()
        # The summary counts moved with it: none missing, one on the wishlist.
        expect(card.locator("span.text-shelf-success").filter(has_text="on your wishlist.")
               .filter(visible=True)).to_have_count(1)
        expect(card.locator("span.text-shelf-warning").filter(has_text="missing:")
               .filter(visible=True)).to_have_count(0)
    finally:
        _drop_meta(data_dir, name)


def test_the_page_badge_counts_the_list_it_shows(live_server, authed_page):
    """QA Observation 1: the badge on the page follows the stored list's labels,
    not the hc_missing the last check stored. Here the stored count says 3, but
    one of those books has since been scanned, so the page reads 2, then 1
    after a wishlist add."""
    base, data_dir = live_server["url"], live_server["data_dir"]
    name = "Stale Badge Saga"
    insert_item(data_dir, title="Stale Vol 1", isbn="9789020009088", series_name=name,
                series_position=1, owned=1, hardcover_book_id=939201)
    _store_books(data_dir, name, [
        {"hardcover_book_id": 939201 + i, "title": f"Stale Vol {i + 1}", "authors": "A. Writer",
         "cover_url": None, "year": 2001 + i, "series_position": i + 1, "_missing": True}
        for i in range(3)
    ])
    try:
        authed_page.goto(f"{base}/series/{quote(name, safe='')}")
        card = authed_page.get_by_test_id("series-card")
        badge = card.get_by_test_id("series-missing-badge")
        expect(badge).to_have_text(re.compile(r"^2 missing"))
        row = card.get_by_test_id("series-missing-row").filter(has_text="Stale Vol 2")
        with authed_page.expect_response(
                lambda r: r.url.endswith("/api/hardcover/add-to-shelf")) as added:
            row.get_by_role("button", name="+ Wishlist").click()
        assert added.value.ok
        expect(badge).to_have_text(re.compile(r"^1 missing"))
    finally:
        _drop_meta(data_dir, name)


# --- the next volume (#316) ---------------------------------------------------
# A server of their own: a status, a queue and a Hardcover token would otherwise
# reach the other tests on the shared one.


def _own_page(server_factory, browser, **context):
    server = server_factory()
    login = _run_setup_wizard(browser, server["url"])
    ctx = browser.new_context(**context)
    page = attach_page_guard(ctx.new_page())
    page.goto(server["url"] + "/login")
    page.fill("input[name=username]", login["username"])
    page.fill("input[name=password]", login["password"])
    page.click("button[type=submit]")
    page.wait_for_url(server["url"] + "/")
    return server["url"], server["data_dir"], ctx, page


LONG_TITLE = "The Extraordinarily Long Title of the Third Volume in Which Almost Everything Happens at Once"
LONG_WORD = "W" * 1000  # the longest title a CSV import accepts (G195)
SYNOPSIS = "A synopsis."
# (series, status of #1, status of #2, the shown volume's number and title)
LAYOUT_SERIES = [
    ("Reading Saga", "read", "reading", 2, "Two"),
    ("Long Saga", "read", None, 4, LONG_TITLE),
    ("Word Saga", "read", None, 2, LONG_WORD),
]

# Tops and bottoms on one card, in px. The header row is the card's first child.
MEASURE = """card => {
  const box = s => { const e = card.querySelector(s); return e && e.getBoundingClientRect(); };
  const line = box('[data-testid=series-next-volume]'), button = box('#up-next-toggle');
  return {
    row: card.firstElementChild.getBoundingClientRect().top,
    menu: box('[data-testid=series-actions]').top,
    line: line.bottom,
    button: button && button.bottom,
    synopsis: box('[data-testid=series-synopsis]').top,
  };
}"""
OVERFLOW = "document.documentElement.scrollWidth - document.documentElement.clientWidth"


def test_the_next_volume_keeps_its_distance_at_every_width(server_factory, browser):
    base, data_dir, ctx, page = _own_page(server_factory, browser)
    for n, (name, first, second, number, title) in enumerate(LAYOUT_SERIES):
        insert_item(data_dir, title="One", isbn=f"97890200200{n}1", series_name=name,
                    series_position=1, owned=1, reading_status=first)
        insert_item(data_dir, title=title, isbn=f"97890200200{n}2", series_name=name,
                    series_position=number, owned=1, reading_status=second)
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    conn.executemany("INSERT INTO series_meta (name, description) VALUES (?, ?)",
                     [(name, SYNOPSIS) for name, *_ in LAYOUT_SERIES])
    conn.commit()
    conn.close()

    for width in (320, 390, 640, 768, 1280):
        page.set_viewport_size({"width": width, "height": 800})
        for name, _first, second, number, title in LAYOUT_SERIES:
            where = (width, name)
            page.goto(f"{base}/series/{quote(name)}")
            card = page.get_by_test_id("series-card")
            # Painted, and in full, before anything is measured (G42, G284).
            expect(card.get_by_test_id("series-synopsis")).to_have_text(SYNOPSIS)
            expect(card.get_by_test_id("series-synopsis")).to_be_visible()
            expect(card.get_by_test_id("series-next-volume")).to_contain_text(f"#{number} {title}")
            expect(card.get_by_test_id("series-next-volume")).to_be_visible()
            if second == "reading":
                expect(card.locator("#up-next-toggle")).to_have_count(0)
            else:
                expect(card.locator("#up-next-toggle")).to_be_visible()
            at = card.evaluate(MEASURE)
            assert at["synopsis"] - at["line"] >= 8, (where, at)
            if second != "reading":
                assert at["button"] > at["line"], (where, at)
                assert at["synopsis"] - at["button"] >= 8, (where, at)
            assert abs(at["menu"] - at["row"]) <= 4, (where, at)
            assert page.evaluate(OVERFLOW) <= 0, where

        page.goto(f"{base}/series")
        for name, _first, _second, number, title in LAYOUT_SERIES:
            card = page.locator(f'[data-testid="series-card"][data-series-name="{name}"]')
            expect(card.get_by_test_id("series-synopsis")).to_be_visible()
            expect(card.get_by_test_id("series-next-volume")).to_contain_text(f"#{number} {title}")
            expect(card.get_by_test_id("series-next-volume")).to_be_visible()
            at = card.evaluate(MEASURE)
            assert at["synopsis"] - at["line"] >= 8, (width, "list", name, at)
            assert abs(at["menu"] - at["row"]) <= 4, (width, "list", name, at)
        assert page.evaluate(OVERFLOW) <= 0, (width, "list")
    assert_page_clean(page)
    ctx.close()


def _queue(data_dir):
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        return [r[0] for r in conn.execute("SELECT item_id FROM user_up_next ORDER BY position")]
    finally:
        conn.close()


def test_the_next_volume_joins_and_leaves_up_next_by_keyboard(server_factory, browser):
    base, data_dir, ctx, page = _own_page(server_factory, browser)
    insert_item(data_dir, title="One", isbn="9789020021011", series_name="Key Saga",
                series_position=1, owned=1, reading_status="read")
    two = insert_item(data_dir, title="Two", isbn="9789020021028", series_name="Key Saga",
                      series_position=2, owned=1)
    page.goto(f"{base}/series/Key%20Saga")
    page.wait_for_load_state("networkidle")
    link = page.get_by_test_id("series-next-volume").get_by_role("link")
    button = page.locator("#up-next-toggle")
    expect(button).to_have_text("Add to Up Next")

    # From a control outside the block, Tab reaches the link and then the button (G288).
    page.get_by_test_id("series-actions").focus()
    page.keyboard.press("Tab")
    expect(link).to_be_focused()
    page.keyboard.press("Tab")
    expect(button).to_be_focused()

    def press():
        with page.expect_response(lambda r: r.url.endswith(f"/api/items/{two}/up-next")
                                  and r.request.method == "POST") as answer:
            page.keyboard.press("Enter")
        assert answer.value.ok

    press()
    expect(button).to_have_text("Remove from Up Next")
    expect(page.locator(".htmx-added")).to_have_count(0)  # bound again (G189)
    expect(button).to_be_focused()
    assert _queue(data_dir) == [two]

    press()
    expect(button).to_have_text("Add to Up Next")
    expect(page.locator(".htmx-added")).to_have_count(0)
    expect(button).to_be_focused()
    assert _queue(data_dir) == []
    assert_page_clean(page)
    ctx.close()


@pytest.mark.parametrize("host", ["page", "list"])
def test_adding_the_missing_volume_hides_the_line_that_skipped_it(server_factory, browser, host):
    """The line and its button name #3 because #2 was missing. Once #2 is on the
    wishlist they are out of date, so they go until the next load."""
    base, data_dir, ctx, page = _own_page(server_factory, browser)
    name = "Hole Saga"
    insert_item(data_dir, title="Hole Vol 1", isbn="9789020022018", series_name=name, series_position=1,
                owned=1, hardcover_book_id=949101, reading_status="read")
    insert_item(data_dir, title="Hole Vol 3", isbn="9789020022032", series_name=name, series_position=3,
                owned=1, hardcover_book_id=949103)

    def book(n, **extra):
        return {"hardcover_book_id": 949100 + n, "title": f"Hole Vol {n}", "authors": "A. Writer",
                "cover_url": None, "year": 2000 + n, "series_position": n, **extra}

    if host == "page":
        _store_books(data_dir, name, [book(1), book(2, _missing=True), book(3), book(5, _missing=True)])
        page.goto(f"{base}/series/{quote(name)}")
    else:
        _set_token(page, base, "e2e-fake-hardcover-token")
        missing = [book(n, status="missing", series_name=name, buy_links=[]) for n in (2, 5)]
        page.route("**/api/series/check?*", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"ok": True, "series": name, "total": 4, "missing": 2, "books": missing,
                             "buy_links_disclosure": None})))
        page.goto(f"{base}/series")
        page.get_by_test_id("check-series").click()

    card = page.get_by_test_id("series-card")
    line = card.get_by_test_id("series-next-volume")
    toggle = card.locator("#up-next-toggle")
    expect(line).to_contain_text("#3 Hole Vol 3")
    expect(line.get_by_test_id("series-next-missing")).to_have_text("#2 is missing")

    def add(n):
        row = card.get_by_test_id("series-missing-row").filter(has_text=f"Hole Vol {n}")
        with page.expect_response(lambda r: r.url.endswith("/api/hardcover/add-to-shelf")) as added:
            row.get_by_role("button", name="+ Wishlist").click()
        assert added.value.ok
        expect(page.get_by_text("Added to wishlist").first).to_be_visible()

    # A later volume changes nothing: #3 is still next.
    add(5)
    if host == "page":
        expect(card.get_by_test_id("series-book-row").filter(has_text="Hole Vol 5")).to_be_visible()
    else:
        expect(card.get_by_text("Wishlisted", exact=True).filter(visible=True)).to_have_count(1)
    expect(line).to_be_visible()

    add(2)
    expect(line).to_be_hidden()
    expect(toggle).to_have_count(1 if host == "page" else 0)
    expect(toggle.filter(visible=True)).to_have_count(0)

    page.reload()
    expect(line).to_contain_text("#2 Hole Vol 2")
    expect(line.get_by_test_id("series-next-missing")).to_have_count(0)
    assert_page_clean(page)
    ctx.close()


_LANGUAGES = pytest.mark.parametrize("locale", ["en-US", "de-DE"])
_WORDS = {"en-US": {"add": "+ Wishlist", "held": "Already in your library", "missing": "2 missing:"},
          "de-DE": {"add": "+ Wunschliste", "held": "Schon in deiner Bibliothek", "missing": "2 fehlen:"}}
_WATCH_TOASTS = """() => {
    window.__toasts = [];
    new MutationObserver(records => records.forEach(r => {
        if (r.target.id !== 'toast-container') return;
        r.addedNodes.forEach(n => window.__toasts.push([n.textContent, n.className.split(' ')[0]]));
    })).observe(document, {childList: true, subtree: true});
}"""
_OUTSIDE = """e => { const b = e.getBoundingClientRect();
    return [Math.max(0, -b.left), Math.max(0, b.right - document.documentElement.clientWidth)]; }"""


@_LANGUAGES
@pytest.mark.parametrize("host", ["page", "list"])
def test_a_book_held_under_another_name_is_said_to_be_held(server_factory, browser, host, locale):
    """Nothing is added, so nothing on the card may say so, and the row leads to the
    item. The three stores beside that link are the widest the row can be."""
    base, data_dir, ctx, page = _own_page(server_factory, browser, locale=locale)
    words = _WORDS[locale]
    name = "Held Saga"
    insert_item(data_dir, title="Held Vol 1", isbn="9789020024012", series_name=name, series_position=1,
                owned=1, hardcover_book_id=969101)
    _set_token(page, base, "e2e-fake-hardcover-token")
    stores = [{"store": s, "label": label, "url": f"https://{s}.example/", "deep": True} for s, label in
              (("openlibrary", "Open Library"), ("bookshop", "Bookshop.org"), ("amazon", "Amazon"))]
    missing = [{"hardcover_book_id": 969100 + n, "title": f"Held Vol {n}", "authors": "A. Writer", "cover_url": None,
                "year": 2000, "series_position": n, "status": "missing", "series_name": name, "buy_links": stores}
               for n in (2, 3)]
    page.route("**/api/series/check?*", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "series": name, "total": 3, "missing": 2, "books": missing,
                         "buy_links_disclosure": None})))
    page.add_init_script(f"({_WATCH_TOASTS})()")
    page.goto(f"{base}/series/{quote(name)}" if host == "page" else f"{base}/series")
    card = page.get_by_test_id("series-card")
    card.get_by_test_id("check-series").click()
    row = card.get_by_test_id("series-missing-row").filter(has_text="Held Vol 2")
    expect(row).to_be_visible()

    # Held since the list was drawn, as part of another series.
    held = insert_item(data_dir, title="Held Under Another Name", isbn="9789020024029", series_name="Other Cycle",
                       series_position=7, owned=1, hardcover_book_id=969102)
    page.evaluate("window.__toasts.length = 0")
    with page.expect_response(lambda r: r.url.endswith("/api/hardcover/add-to-shelf")):
        row.get_by_role("button", name=words["add"]).click()
    link = row.get_by_test_id("series-book-held")
    expect(link).to_be_visible()
    expect(link).to_have_text(words["held"])
    expect(link).to_have_attribute("href", f"/item/{held}")
    assert page.evaluate("window.__toasts") == [[words["held"], "bg-shelf-accent2"]]

    # Still two missing, and the pressed row is one of them.
    expect(card.get_by_test_id("series-missing-row")).to_have_count(2)
    expect(card.locator("span.text-shelf-warning").filter(has_text=words["missing"].split()[1])
           .filter(visible=True)).to_have_text(words["missing"])
    expect(row.get_by_role("button", name=words["add"])).to_have_count(0)
    expect(card.locator("span.text-shelf-success").filter(visible=True)).to_have_count(0)
    expect(card.get_by_role("button", name=words["add"])).to_have_count(1)

    for width in (320, 390, 640, 1280):
        page.set_viewport_size({"width": width, "height": 800})
        assert page.evaluate(OVERFLOW) <= 0, width
        for part in [link, *row.get_by_test_id("series-buy-link").all()]:
            assert part.evaluate(_OUTSIDE) == [0, 0], (width, part.inner_text())

    link.click()
    page.wait_for_url(f"{base}/item/{held}")
    if host == "page":  # the link is there on the next visit too, without a press
        _store_books(data_dir, name, [{**b, "_missing": True} for b in missing])
        page.goto(f"{base}/series/{quote(name)}")
        expect(link).to_have_attribute("href", f"/item/{held}")
        expect(link).to_be_visible()
        expect(card.get_by_role("button", name=words["add"])).to_have_count(1)
    assert_page_clean(page)
    ctx.close()


@pytest.mark.parametrize("host", ["page", "list"])
@pytest.mark.parametrize("held", [True, False], ids=["held", "added"])
def test_a_new_check_forgets_a_book_that_went_to_trash(server_factory, browser, host, held):
    base, data_dir, ctx, page = _own_page(server_factory, browser)
    name = "Trash Saga"
    insert_item(data_dir, title="Trash Vol 1", isbn="9789020024111", series_name=name, series_position=1,
                owned=1, hardcover_book_id=969201)
    _set_token(page, base, "e2e-fake-hardcover-token")
    volume = {"hardcover_book_id": 969202, "title": "Trash Vol 2", "authors": "A. Writer", "cover_url": None,
              "year": 2000, "series_position": 2, "status": "missing", "series_name": name, "buy_links": []}
    page.route("**/api/series/check?*", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "series": name, "total": 2, "missing": 1, "books": [volume],
                         "buy_links_disclosure": None})))
    page.goto(f"{base}/series/{quote(name)}" if host == "page" else f"{base}/series")
    card = page.get_by_test_id("series-card")
    card.get_by_test_id("check-series").click()
    add = card.get_by_role("button", name="+ Wishlist")
    expect(add).to_be_visible()
    if held:
        insert_item(data_dir, title="Under Another Name", isbn="9789020024128", owned=1, hardcover_book_id=969202)
    with page.expect_response(lambda r: r.url.endswith("/api/hardcover/add-to-shelf")):
        add.click()
    expect(add).to_have_count(0)
    if held:
        expect(card.get_by_test_id("series-book-held")).to_be_visible()

    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    conn.execute("UPDATE items SET deleted_at = datetime('now') WHERE hardcover_book_id = 969202")
    conn.commit()
    conn.close()
    card.get_by_test_id("check-series").click()
    expect(add).to_be_visible()
    expect(card.get_by_test_id("series-book-held")).to_be_hidden()
    assert_page_clean(page)
    ctx.close()


@_LANGUAGES
def test_the_open_menu_is_inside_the_window_at_every_width(server_factory, browser, locale):
    base, data_dir, ctx, page = _own_page(server_factory, browser, locale=locale)
    name = "Menu Saga"
    insert_item(data_dir, title="Menu Vol 1", isbn="9789020025019", series_name=name, series_position=1, owned=1)
    _set_token(page, base, "e2e-fake-hardcover-token")  # for the widest row of buttons
    for path in (f"/series/{quote(name)}", "/series"):
        for width in (320, 390, 640, 768, 1024, 1280):
            page.set_viewport_size({"width": width, "height": 800})
            page.goto(base + path)
            card = page.get_by_test_id("series-card")
            expect(card.get_by_test_id("check-series")).to_be_visible()
            card.get_by_test_id("series-actions").click()
            entry = card.get_by_test_id("rename-series")
            expect(entry).to_be_visible()
            assert entry.locator("..").evaluate(_OUTSIDE) == [0, 0], (path, width)
            assert page.evaluate(OVERFLOW) <= 0, (path, width)
    assert_page_clean(page)
    ctx.close()


HC = 959100  # The Hardcover id of #1 below; the added book is always HC + 2.


def _trashed(**fields):
    return {"deleted_at": "2026-12-20 00:00:00", **fields}


# (seeded items, the number Hardcover gives the added book, the line before the
# add, the line after a reload). An item's own values override the defaults.
OUTDATED = {
    # "3.10" is stored as the number 3.1, and comes after 3.9.
    "natural": ([dict(title="Three", series_position=3, reading_status="read"),
                 dict(title="Ten", series_position=3.1, series_label="3.10")],
                3.9, "Next for you: #3.10 Ten", "Next for you: #3.9 Added (Wishlist)"),
    # The restored row keeps its own number, not the one that was asked for.
    "restore": ([dict(title="One", series_position=1, reading_status="read"),
                 _trashed(title="Stored", series_position=2, hardcover_book_id=HC + 2),
                 dict(title="Three", series_position=3)],
                5, "Next for you: #3 Three #2 is missing", "Next for you: #2 Stored"),
    # The restored row brings its finish back, which passes the paused volume.
    "current": ([dict(title="First", series_position=1, reading_status="paused"),
                 _trashed(title="Second", series_position=2, reading_status="read", hardcover_book_id=HC + 2),
                 dict(title="Third", series_position=3)],
                2, "You are on: #1 First", "Next for you: #3 Third"),
    # The volume named is itself the one that joins the wishlist.
    "promote": ([dict(title="One", series_position=1, reading_status="read"),
                 dict(title="Added", series_position=2, owned=0, hardcover_book_id=HC + 2)],
                2, "Next for you: #2 Added (Not owned)", "Next for you: #2 Added (Wishlist)"),
    # Books are asked first, so a new novel takes the line from a film.
    "mixed": ([dict(title="Novel", series_position=1, reading_status="read"),
               dict(title="Film 1", series_position=1, reading_status="read", media_type="dvd"),
               dict(title="Film 2", series_position=2, media_type="dvd")],
              3, "Next for you: #2 Film 2", "Next for you: #3 Added (Wishlist) #2 is missing"),
}


@pytest.mark.parametrize("case", list(OUTDATED))
def test_an_add_that_may_change_the_line_hides_it(server_factory, browser, case):
    """The line and its button go until the next load, which names the right one."""
    items, number, before, after = OUTDATED[case]
    base, data_dir, ctx, page = _own_page(server_factory, browser)
    name = "Outdated Saga"
    for fields in items:
        insert_item(data_dir, **{"series_name": name, "owned": 1, **fields})
    _store_books(data_dir, name, [
        {"hardcover_book_id": HC + 2, "title": "Added", "authors": "A. Writer", "cover_url": None,
         "year": 2011, "series_position": number, "_missing": True}])
    page.goto(f"{base}/series/{quote(name)}")
    line = page.get_by_test_id("series-next-volume")
    toggle = page.locator("#up-next-toggle")
    expect(line).to_have_text(before)
    expect(line).to_be_visible()
    expect(toggle).to_be_visible()

    with page.expect_response(lambda r: r.url.endswith("/api/hardcover/add-to-shelf")) as added:
        page.get_by_test_id("series-missing-row").get_by_role("button", name="+ Wishlist").click()
    assert added.value.ok and added.value.json()["ok"]
    expect(line).to_be_hidden()
    expect(toggle).to_be_hidden()

    page.reload()
    expect(line).to_have_text(after)
    expect(line).to_be_visible()
    assert_page_clean(page)
    ctx.close()


GENERAL = "That did not work. Reload the page to see what is saved, then try again."
NO_REPLY = "No reply from Shelf. If you made a change, reload to check whether it was saved."


@pytest.mark.parametrize("press, address", [
    ("watch", "**/api/series/*/watch"), ("complete", "**/api/series/*/complete"),
    ("wishlist", "**/api/hardcover/add-to-shelf")])
def test_a_series_press_that_fails_says_why_and_can_be_repeated(server_factory, browser, press, address):
    base, data_dir, ctx, page = _own_page(server_factory, browser)
    name = "Failing Saga"
    insert_item(data_dir, title="One", series_name=name, series_position=1, owned=1)
    _store_books(data_dir, name, [
        {"hardcover_book_id": HC + 2, "title": "Two", "authors": "A. Writer", "cover_url": None,
         "year": 2011, "series_position": 2, "_missing": True}])
    _set_token(page, base, "e2e-fake-hardcover-token")  # Watch needs one
    page.add_init_script(f"({_WATCH_TOASTS})()")
    page.goto(f"{base}/series/{quote(name)}")
    card = page.get_by_test_id("series-card")
    button = {"watch": card.get_by_test_id("watch-series"), "complete": card.get_by_test_id("toggle-complete"),
              "wishlist": page.get_by_test_id("series-missing-row").get_by_role("button", name="+ Wishlist")}[press]
    label = button.inner_text() if press == "wishlist" else None
    answers = [
        (lambda route: route.fulfill(status=500, body="Internal Server Error"), GENERAL),
        (lambda route: route.abort("failed"), NO_REPLY),
        (lambda route: route.fulfill(content_type="application/json", body="null"), GENERAL),
        (lambda route: route.fulfill(json={"ok": False, "message": "Said by Shelf"}), "Said by Shelf"),
    ]
    said = []
    page.evaluate("window.__toasts.length = 0")
    for answer, sentence in answers:
        page.route(address, answer)
        if press != "wishlist" and not button.is_visible():
            card.get_by_test_id("series-actions").click()
        button.click()
        said.append([sentence, "bg-shelf-error"])
        expect(page.locator("#toast-container > div").last).to_have_text(sentence)
        assert page.evaluate("window.__toasts") == said
        expect(button).to_be_enabled()
        page.unroute(address)
    if label:
        expect(button).to_have_text(label)
    assert_page_clean(page)
    ctx.close()


def _saga_with_a_trashed_book(server_factory, browser, name, owned, third_wished=False):
    """#1 is owned, #2 is in Trash, #3 is missing (or on the wishlist); the stored
    list names all three."""
    base, data_dir, ctx, page = _own_page(server_factory, browser)
    insert_item(data_dir, title="One", series_name=name, series_position=1, owned=1, hardcover_book_id=HC + 1)
    trashed = insert_item(data_dir, title="Two", series_name=name, series_position=2, owned=owned,
                          hardcover_book_id=HC + 2, deleted_at="2026-12-20 00:00:00")
    if third_wished:
        insert_item(data_dir, title="Three", series_name=name, series_position=3, owned=0, wishlisted=1,
                    hardcover_book_id=HC + 3)
    books = [{"hardcover_book_id": HC + n, "title": title, "authors": "A. Writer", "cover_url": None,
              "year": 2010 + n, "series_position": n, "_missing": n == 2 or (n == 3 and not third_wished)}
             for n, title in enumerate(("One", "Two", "Three"), start=1)]
    _store_books(data_dir, name, books)
    page.add_init_script(f"({_WATCH_TOASTS})()")
    return base, ctx, page, trashed


@pytest.mark.parametrize("owned", [1, 0], ids=["owned", "wished"])
def test_a_book_back_from_trash_shows_what_it_is_on_the_series_page(server_factory, browser, owned):
    name = "Restored Saga"
    base, ctx, page, _trashed_id = _saga_with_a_trashed_book(server_factory, browser, name, owned)
    page.goto(f"{base}/series/{quote(name)}")
    card = page.get_by_test_id("series-card")
    rows = card.locator("[data-testid=series-book-row], [data-testid=series-missing-row]")
    row = rows.filter(has_text="#2")
    expect(card.get_by_test_id("series-missing-badge")).to_have_text(re.compile(r"^2 missing( · checked [0-9-]{10})?$"))
    page.evaluate("window.__toasts.length = 0")
    with page.expect_response(lambda r: r.url.endswith("/api/hardcover/add-to-shelf")) as added:
        row.get_by_role("button", name="+ Wishlist").click()
    assert added.value.json()["owned"] is bool(owned)
    shown, other = "series-book-owned", "series-book-wishlist"
    if not owned:
        shown, other = other, shown
    for reload in (False, True):
        if reload:
            assert page.evaluate("window.__toasts") == [["Restored from Trash", "bg-shelf-accent2"]]
            page.reload()
        expect(row.get_by_test_id(shown)).to_be_visible()
        expect(row.get_by_test_id(other)).to_be_hidden()
        expect(row.get_by_test_id("series-book-missing")).to_be_hidden()
        expect(card.get_by_test_id("series-missing-badge")).to_have_text(re.compile(r"^1 missing( · checked [0-9-]{10})?$"))
        expect(card.get_by_test_id("series-missing-row")).to_have_count(1)
        expect(card.get_by_test_id("series-book-wishlist").filter(visible=True)).to_have_count(0 if owned else 1)
    assert_page_clean(page)
    ctx.close()


def _summary(card):
    return card.locator("p").filter(has_text="Hardcover lists")


@pytest.mark.parametrize("owned, wished", [(1, 1), (0, 2)], ids=["owned", "wished"])
def test_the_last_missing_book_back_from_trash_is_counted_as_what_it_is(server_factory, browser, owned, wished):
    """#3 is on the wishlist, so the summary shows that count as soon as none is missing."""
    name = "Counted Saga"
    base, ctx, page, _trashed_id = _saga_with_a_trashed_book(server_factory, browser, name, owned, third_wished=True)
    page.goto(f"{base}/series/{quote(name)}")
    card = page.get_by_test_id("series-card")
    expect(_summary(card)).to_have_text("Hardcover lists 3 volumes — 1 missing:", use_inner_text=True)
    card.get_by_test_id("series-missing-row").get_by_role("button", name="+ Wishlist").click()
    for reload in (False, True):
        if reload:
            page.reload()
        expect(_summary(card)).to_have_text(
            f"Hardcover lists 3 volumes — none missing; {wished} on your wishlist.", use_inner_text=True)
        expect(card.get_by_test_id("series-missing-badge")).to_be_hidden()
        expect(card.get_by_test_id("series-missing-row")).to_have_count(0)
        expect(card.get_by_test_id("series-book-wishlist").filter(visible=True)).to_have_count(wished)
    assert_page_clean(page)
    ctx.close()


def test_a_refresh_during_a_restore_counts_the_book_once(server_factory, browser):
    """The new list already knows the book as owned when the restore's own answer comes."""
    name = "Raced Saga"
    base, ctx, page, _trashed_id = _saga_with_a_trashed_book(server_factory, browser, name, 1)
    _set_token(page, base, "e2e-fake-hardcover-token")
    held = []
    page.route("**/api/hardcover/add-to-shelf", lambda route: held.append((route, route.fetch())))
    fresh = [{"hardcover_book_id": HC + n, "title": title, "authors": "A. Writer", "cover_url": None, "year": 2010 + n,
              "series_position": n, "status": "missing" if n == 3 else "owned", "series_name": name, "buy_links": []}
             for n, title in enumerate(("One", "Two", "Three"), start=1)]
    page.route("**/api/series/check?*", lambda route: route.fulfill(json={
        "ok": True, "series": name, "total": 3, "missing": 1, "wishlisted": 0, "books": fresh,
        "buy_links_disclosure": None}))
    page.goto(f"{base}/series/{quote(name)}")
    card = page.get_by_test_id("series-card")
    with page.expect_request("**/api/hardcover/add-to-shelf"):
        card.get_by_test_id("series-missing-row").filter(has_text="#2").get_by_role("button", name="+ Wishlist").click()
    card.get_by_test_id("check-series").click()
    expect(card.get_by_test_id("series-missing-row")).to_have_count(1)
    # The server's answer may still be on its way to the handler above.
    deadline = time.monotonic() + 15
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    [(route, reply)] = held
    assert reply.json()["owned"] is True
    route.fulfill(response=reply)
    expect(page.locator("#toast-container")).to_contain_text("Restored from Trash")
    for reload in (False, True):
        if reload:
            page.reload()
        expect(_summary(card)).to_have_text("Hardcover lists 3 volumes — 1 missing:", use_inner_text=True)
        expect(card.get_by_test_id("series-missing-badge")).to_have_text(re.compile(r"^1 missing( · checked [0-9-]{10})?$"))
        expect(card.get_by_test_id("series-missing-row")).to_have_count(1)
        expect(card.get_by_test_id("series-book-owned").filter(visible=True)).to_have_count(2)
    assert_page_clean(page)
    ctx.close()


_ROWS = "[data-testid=series-book-row], [data-testid=series-missing-row]"


def _press_add(page, row, key=False):
    """Press + Wishlist and wait for the answer; with `key` from the keyboard."""
    button = row.get_by_role("button", name="+ Wishlist")
    with page.expect_response(lambda r: r.url.endswith("/api/hardcover/add-to-shelf")):
        if key:
            button.focus()
            page.keyboard.press("Enter")
        else:
            button.click()


def _missing_two(server_factory, browser, name, host):
    """#1 and #3 are owned and #2 is missing; `check()` answers what `listed` says."""
    base, data_dir, ctx, page = _own_page(server_factory, browser)
    for n in (1, 3):
        insert_item(data_dir, title=f"Vol {n}", series_name=name, series_position=n, owned=1, hardcover_book_id=HC + n)
    books = [{"hardcover_book_id": HC + n, "title": f"Vol {n}", "authors": "A. Writer", "cover_url": None,
              "year": 2010 + n, "series_position": n, "_missing": n == 2} for n in (1, 2, 3)]
    _store_books(data_dir, name, books)
    _set_token(page, base, "e2e-fake-hardcover-token")
    labelled = [{**{k: v for k, v in b.items() if k != "_missing"}, "series_name": name, "buy_links": [],
                 "status": "missing" if b["_missing"] else "owned"} for b in books]
    answer = {"ok": True, "series": name, "total": 3, "missing": 1, "wishlisted": 0, "books": labelled,
              "buy_links_disclosure": None}
    page.goto(f"{base}/series/{quote(name)}" if host == "page" else f"{base}/series")
    return data_dir, ctx, page, page.get_by_test_id("series-card"), answer


@pytest.mark.parametrize("host", ["page", "list"])
def test_an_add_takes_the_old_counts_and_gaps_away(server_factory, browser, host):
    """The server drew "possibly missing #2", and #2 is on the wishlist now."""
    _, ctx, page, card, answer = _missing_two(server_factory, browser, "Gap Saga", host)
    counts = card.locator("p").filter(has_text="2 owned")
    expect(counts).to_have_text(re.compile(r"2 owned\s+· possibly missing #2"))
    if host == "list":
        page.route("**/api/series/check?*", lambda route: route.fulfill(json=answer))
        card.get_by_test_id("check-series").click()
    expect(counts).to_be_visible()
    _press_add(page, card.get_by_test_id("series-missing-row"))
    expect(counts).to_be_hidden()
    page.reload()
    expect(counts).to_have_text(re.compile(r"2 owned · 1 wishlisted"))
    expect(counts).not_to_contain_text("possibly missing")
    assert_page_clean(page)
    ctx.close()


@pytest.mark.parametrize("host", ["page", "list"])
def test_a_slow_check_does_not_undo_an_add(server_factory, browser, host):
    """The check read the library before the add, and its answer comes after it."""
    _, ctx, page, card, answer = _missing_two(server_factory, browser, "Slow Saga", host)
    held = []
    page.route("**/api/series/check?*", lambda route: held.append(route))
    check = card.get_by_test_id("check-series")
    if host == "list":  # its rows show only after a first check
        check.click()
        expect(check).to_be_disabled()
        page.wait_for_timeout(200)
        held.pop().fulfill(json=answer)
        expect(check).to_be_enabled()
    with page.expect_request("**/api/series/check?*"):
        check.click()
    _press_add(page, card.get_by_test_id("series-missing-row"))
    state = card.get_by_test_id("series-book-wishlist") if host == "page" else card.get_by_text("Wishlisted", exact=True)
    expect(state.filter(visible=True)).to_have_count(1)
    held[0].fulfill(json=answer)
    expect(check).to_be_enabled()
    expect(state.filter(visible=True)).to_have_count(1)
    expect(card.get_by_role("button", name="+ Wishlist")).to_have_count(0)
    if host == "page":
        expect(card.get_by_test_id("series-missing-row")).to_have_count(0)
        expect(card.get_by_test_id("series-missing-badge")).to_be_hidden()
        expect(_summary(card)).to_have_text(
            "Hardcover lists 3 volumes — none missing; 1 on your wishlist.", use_inner_text=True)

    # A later check is believed again: the book can be in Trash by then.
    held.clear()
    check.click()
    expect(check).to_be_disabled()
    page.wait_for_timeout(200)
    held[0].fulfill(json=answer)
    expect(card.get_by_role("button", name="+ Wishlist")).to_have_count(1)
    assert_page_clean(page)
    ctx.close()


@pytest.mark.parametrize("host, held", [("page", False), ("page", True), ("list", False), ("list", True)])
def test_the_keyboard_stays_on_the_row_after_an_add(server_factory, browser, host, held):
    data_dir, ctx, page, card, answer = _missing_two(server_factory, browser, "Focus Saga", host)
    if host == "list":
        page.route("**/api/series/check?*", lambda route: route.fulfill(json=answer))
        card.get_by_test_id("check-series").click()
    row = card.locator(_ROWS).filter(has_text="Vol 2")
    expect(row).to_be_visible()
    if held:
        insert_item(data_dir, title="Other", series_name="Other Cycle", series_position=7, owned=1,
                    hardcover_book_id=HC + 2)
    _press_add(page, row, key=True)
    state = (row.get_by_test_id("series-book-held") if held else row.get_by_test_id("series-book-wishlist")
             if host == "page" else row.get_by_text("Wishlisted", exact=True))
    expect(state).to_be_focused()
    page.wait_for_timeout(200)
    expect(state).to_be_focused()
    assert_page_clean(page)
    ctx.close()


def test_the_focus_goes_where_the_person_went_during_an_add(server_factory, browser):
    _, ctx, page, card, _ = _missing_two(server_factory, browser, "Moved Saga", "page")
    waiting = []
    page.route("**/api/hardcover/add-to-shelf", lambda route: waiting.append(route))
    row = card.locator(_ROWS).filter(has_text="Vol 2")
    row.get_by_role("button", name="+ Wishlist").focus()
    with page.expect_request("**/api/hardcover/add-to-shelf"):
        page.keyboard.press("Enter")
    page.get_by_test_id("series-back").focus()
    page.wait_for_timeout(200)
    waiting[0].continue_()
    expect(row.get_by_test_id("series-book-wishlist")).to_be_visible()
    page.wait_for_timeout(200)
    expect(page.get_by_test_id("series-back")).to_be_focused()
    assert_page_clean(page)
    ctx.close()


@pytest.mark.parametrize("answer", [
    {"ok": True, "description": "A story."}, {"ok": False, "message": "No synopsis found"},
    {"ok": False, "empty": True, "message": "Hardcover has none"}, None], ids=["found", "none", "empty", "lost"])
def test_the_keyboard_stays_on_fetch_synopsis_of_a_series(server_factory, browser, answer):
    _, ctx, page, card, _ = _missing_two(server_factory, browser, "Synopsis Saga", "page")
    page.route("**/api/series/*/fetch-description",
               lambda route: route.fulfill(json=answer) if answer else route.abort("failed"))
    button = card.get_by_test_id("fetch-synopsis")
    button.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#toast-container > *")).to_have_count(1)
    expect(button).to_be_focused()
    assert_page_clean(page)
    ctx.close()


@pytest.mark.parametrize("owned", [1, 0], ids=["owned", "wished"])
def test_a_book_back_from_trash_shows_what_it_is_on_the_series_list(server_factory, browser, owned):
    name = "Restored List Saga"
    base, ctx, page, trashed = _saga_with_a_trashed_book(server_factory, browser, name, owned)
    _set_token(page, base, "e2e-fake-hardcover-token")
    volume = {"hardcover_book_id": HC + 2, "title": "Two", "authors": "A. Writer", "cover_url": None,
              "year": 2012, "series_position": 2, "status": "missing", "series_name": name, "buy_links": []}
    page.route("**/api/series/check?*", lambda route: route.fulfill(json={
        "ok": True, "series": name, "total": 2, "missing": 1, "books": [volume], "buy_links_disclosure": None}))
    page.goto(f"{base}/series")
    card = page.get_by_test_id("series-card")
    card.get_by_test_id("check-series").click()
    row = card.get_by_test_id("series-missing-row")
    with page.expect_response(lambda r: r.url.endswith("/api/hardcover/add-to-shelf")):
        row.get_by_role("button", name="+ Wishlist").click()
    link, wished = row.get_by_test_id("series-book-held"), row.get_by_text("Wishlisted", exact=True)
    if owned:
        expect(link).to_have_text("Already in your library")
        expect(link).to_be_visible()
        expect(wished).to_be_hidden()
        link.click()
        page.wait_for_url(f"{base}/item/{trashed}")
    else:
        expect(wished).to_be_visible()
        expect(link).to_be_hidden()
    assert_page_clean(page)
    ctx.close()


def test_the_tags_of_a_series_on_a_phone(live_server, authed_page):
    """#342, at 320 px and with a 40-character tag: add, give to all, take off.
    Element boxes are measured, not only the width of the document (G43)."""
    base, data_dir = live_server["url"], live_server["data_dir"]
    name = "Tagged / Page Saga"
    long_tag = "W" * 40
    books = [insert_item(data_dir, title=f"Tagged Vol {n}", isbn=None, series_name=name,
                         series_position=n, owned=1) for n in (1, 2)]
    box = authed_page.get_by_test_id("series-tags")
    chips = authed_page.get_by_test_id("series-tag")
    button = authed_page.get_by_test_id("series-tags-apply")

    def fits():
        inside = authed_page.evaluate("""() => [...document.querySelectorAll('#series-tags *')]
            .filter(e => e.getClientRects().length)
            .filter(e => { const r = e.getBoundingClientRect(); return r.right > innerWidth || r.left < 0; })
            .map(e => e.outerHTML.slice(0, 80))""")
        assert inside == []
        assert authed_page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0

    authed_page.set_viewport_size({"width": 320, "height": 640})
    authed_page.goto(f"{base}/series/{quote(name, safe='')}")
    for n, tag in enumerate((long_tag, "Fantasy"), start=1):
        field = box.get_by_role("combobox", name="Add tag")
        field.fill(tag)
        field.press("Enter")
        expect(chips).to_have_count(n)
    expect(button).to_have_text("Add to 2 books")
    fits()

    asked = []
    authed_page.once("dialog", lambda d: (asked.append(d.message), d.accept()))
    button.click()
    expect(authed_page.get_by_test_id("series-tags-done")).to_be_visible()
    assert asked == [f"Add Fantasy, {long_tag} to 2 books? Books that have them stay as they are."]
    fits()

    chips.filter(has_text="Fantasy").get_by_role("button").click()
    expect(chips).to_have_count(1)
    # Off the series, and still on the book.
    authed_page.goto(f"{base}/item/{books[0]}")
    expect(authed_page.locator("#item-tags")).to_contain_text("Fantasy")
    # The long tag is now on a book and in the tag list of Settings.
    for path in (f"/item/{books[0]}", "/settings"):
        authed_page.goto(base + path)
        expect(authed_page.get_by_text(long_tag).first).to_be_visible()
        assert authed_page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0, path


def test_the_default_location_of_a_series_on_a_phone(live_server, authed_page):
    """#342, at 320 px and with a long path: a real press saves it, it is still
    chosen after a reload, and the book already there does not move."""
    base, data_dir = live_server["url"], live_server["data_dir"]
    name = "Placed / Page Saga"
    place = "Living Room / " + "W" * 60
    book = insert_item(data_dir, title="Placed Vol 1", isbn=None, series_name=name, owned=1)
    with sqlite3.connect(data_dir / "shelf.db") as conn:
        place_id = conn.execute("INSERT INTO locations (name) VALUES (?)", (place,)).lastrowid
    conn.close()
    select = authed_page.get_by_label("Default location")
    save = authed_page.get_by_test_id("series-default-location-save")

    authed_page.set_viewport_size({"width": 320, "height": 640})
    for value, toast in ((str(place_id), "Default location saved"), ("", "Default location cleared")):
        authed_page.goto(f"{base}/series/{quote(name, safe='')}")
        select.select_option(value)
        save.click()
        expect(authed_page.get_by_text(toast)).to_be_visible()
        authed_page.goto(f"{base}/series/{quote(name, safe='')}")
        expect(select).to_have_value(value)
        for box in (select.bounding_box(), save.bounding_box()):
            assert box["x"] >= 0 and box["x"] + box["width"] <= 320
        assert authed_page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0

    with sqlite3.connect(data_dir / "shelf.db") as conn:
        assert conn.execute("SELECT location_id FROM items WHERE id = ?", (book,)).fetchone()[0] is None
        conn.execute("DELETE FROM locations WHERE id = ?", (place_id,))
    conn.close()


def test_a_list_cut_at_the_limit_says_so(server_factory, browser):
    base, data_dir, ctx, page = _own_page(server_factory, browser)
    for name, more in (("Whole Saga", {}), ("Cut Saga", {"list_cut": True})):
        insert_item(data_dir, title=name, series_name=name)
        _store_books(data_dir, name, [
            {"hardcover_book_id": 9001, "title": "Volume", "authors": "A. Writer", "cover_url": None,
             "year": 2011, "series_position": 7, **more}])
        page.goto(f"{base}/series/{quote(name)}")
        expect(page.get_by_test_id("series-missing-row")).to_have_count(1)
        cut = page.get_by_test_id("series-list-cut")
        expect(cut).to_be_visible() if more else expect(cut).to_be_hidden()
    # Owning every volume of a cut list is not owning them all.
    for name, whole in (("Whole Saga", True), ("Cut Saga", False)):
        with sqlite3.connect(f"{data_dir}/shelf.db") as conn:
            conn.execute("UPDATE items SET hardcover_book_id = 9001, series_position = 7 WHERE series_name = ?", (name,))
        page.goto(f"{base}/series/{quote(name)}")
        expect(page.get_by_test_id("series-missing-row")).to_have_count(0)
        expect(page.get_by_test_id("series-list-cut")).to_be_visible(visible=not whole)
        expect(page.get_by_text("you have them all!")).to_be_visible(visible=whole)
        expect(page.get_by_test_id("series-complete-badge")).to_be_visible(visible=whole)
        expect(page.get_by_test_id("series-missing-badge")).to_be_hidden()
    # Nor on the Series list, in the badge and in the filter.
    with sqlite3.connect(f"{data_dir}/shelf.db") as conn:
        conn.execute("UPDATE series_meta SET hc_missing = 0")
    page.goto(f"{base}/series")
    whole, cut = (page.locator(f'[data-testid="series-card"][data-series-name="{name}"]')
                  for name in ("Whole Saga", "Cut Saga"))
    expect(whole.get_by_test_id("series-complete-badge")).to_be_visible()
    expect(cut.get_by_test_id("series-complete-badge")).to_be_hidden()
    page.get_by_test_id("filter-complete").click()
    expect(whole).to_be_visible()
    expect(cut).to_be_hidden()
    page.get_by_test_id("filter-incomplete").click()
    expect(cut).to_be_visible()
    # Marked complete by hand, it is complete.
    with sqlite3.connect(f"{data_dir}/shelf.db") as conn:
        conn.execute("UPDATE series_meta SET complete = 1 WHERE name = 'Cut Saga'")
    page.goto(f"{base}/series")
    expect(cut.get_by_test_id("series-complete-badge")).to_be_visible()
    assert_page_clean(page)
    ctx.close()


@pytest.mark.parametrize("width", [320, 390])
def test_a_very_long_word_does_not_widen_the_item_pages_or_stats(server_factory, browser, width):
    """The tag chips have their own test above; here it is a title and a location."""
    base, data_dir, ctx, page = _own_page(server_factory, browser)
    word, room = "W" * 90, "M" * 90
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    with conn:
        location = conn.execute("INSERT INTO locations (name, household_id) VALUES (?, 1)", (room,)).lastrowid
    conn.close()
    item = insert_item(data_dir, title=word, subtitle=word, series_name=word, publisher=word, authors=word, location_id=location)
    page.set_viewport_size({"width": width, "height": 800})
    for path, place in ((f"/item/{item}/edit", page.locator("h1")), (f"/item/{item}", page.locator("h1")),
                        ("/stats", page.get_by_text(room))):
        page.goto(base + path)
        expect(place).to_be_visible()
        assert page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0, path
    assert_page_clean(page)
    ctx.close()
