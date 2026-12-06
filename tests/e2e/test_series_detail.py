"""E2E: the single-series page, /series/{name} (series-detail-page T5).

Each test seeds a series name no other E2E test uses, because the live
server's database is shared by the whole session.
"""
import json
import sqlite3
import re
from pathlib import Path
from urllib.parse import quote, unquote

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import insert_item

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
