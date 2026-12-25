"""E2E: a film barcode scanned on /scan resolves through a local TMDb stub (#252).

TMDb is reached through `outbound.fetch` at the shared stub (`SHELF_TMDB_URL`),
so nothing here reaches api.themoviedb.org. The titles, ids and barcodes are
invented, every fixture's `poster_path` is null (a poster would build an
image.tmdb.org URL), and the barcodes carry valid check digits.

This file boots its own server, with a TMDb key. The key stays out of the
shared env block on purpose: with it, every existing E2E DVD scan would reach
the stub and change its arm.

Each test's console errors and 5xx responses come from the page guard, which
records from page creation (so the login and Home load are covered), and the
`film_page` fixture asserts them empty in its teardown with `assert_page_quiet`
(G168): `assert_page_clean` covers only uncaught page errors.
Each test also has its own barcode, so any one runs alone.
"""
import re
import sqlite3

import pytest
from app.services.lists import WISHLISTED_SQL
from playwright.sync_api import expect

from tests.e2e.conftest import _boot_server, _run_setup_wizard, assert_page_clean, assert_page_quiet

pytestmark = pytest.mark.e2e

ONE_FILM_BARCODE = "404040404048"   # "Lantern Harbor Chronicle": exactly one agreeing film
TWO_FILMS_BARCODE = "414141414143"  # "Copper Meridian Sealed": two films, 1951 and 1987
RESCAN_BARCODE = "424242424248"     # the same title as TWO_FILMS_BARCODE, for the self-contained rescan test
LATE_CARD_BARCODE = "454545454543"  # the same title again, for the card that arrives after a mode change

@pytest.fixture(scope="module")
def live_server(upc_stub):
    with _boot_server(
        {"TMDB_API_KEY": "0123456789abcdef0123456789abcdef"},
        clear_env=("SHELF_I18N",), upc_stub_url=upc_stub["url"],
    ) as server:
        yield server


@pytest.fixture(scope="module")
def setup_admin(live_server, browser):
    return _run_setup_wizard(browser, live_server["url"])


@pytest.fixture
def film_page(authed_page):
    """`authed_page`, asserted free of console errors and 5xx at teardown (G168)."""
    yield authed_page
    assert_page_quiet(authed_page)


def _scan(page, live_server, barcode: str):
    page.goto(f"{live_server['url']}/scan")
    page.wait_for_load_state("networkidle")
    page.select_option("#media-type", "dvd")
    page.fill("#isbn-input", barcode)
    page.press("#isbn-input", "Enter")
    return page.locator(".scan-result").first


def _tmdb_paths(upc_stub, prefix: str) -> list[str]:
    # G141: filter by path prefix, never by the list's total length.
    return [p for p, _ in upc_stub["requests"] if p.startswith(prefix)]


def _rows(live_server, barcode: str):
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        return conn.execute(
            "SELECT id, title, media_type, publish_year FROM items WHERE upc IN (?, ?)", (barcode, "0" + barcode)
        ).fetchall()
    finally:
        conn.close()


def test_a_disc_with_one_agreeing_film_is_filed_with_director_and_runtime(
    live_server, film_page, upc_stub
):
    card = _scan(film_page, live_server, ONE_FILM_BARCODE)

    expect(card).to_have_attribute("data-scan-status", "added", timeout=20_000)
    expect(card).to_contain_text("Lantern Harbor Chronicle")
    # The stub's title ends in [DVD], so the card names the format it recorded.
    expect(card.locator("[data-scan-format]")).to_have_text("Format: DVD")
    assert _tmdb_paths(upc_stub, "/tmdb/search/movie"), upc_stub["requests"]
    assert "/tmdb/movie/920001" in _tmdb_paths(upc_stub, "/tmdb/movie/"), upc_stub["requests"]

    rows = _rows(live_server, ONE_FILM_BARCODE)
    assert [(r[1], r[2]) for r in rows] == [("Lantern Harbor Chronicle", "dvd")]
    film_page.goto(f"{live_server['url']}/item/{rows[0][0]}")
    film_page.wait_for_load_state("networkidle")
    body = film_page.locator("body")
    expect(body).to_contain_text("Odalys Verrimont")
    expect(body).to_contain_text("1h 57m")
    expect(film_page.get_by_test_id("disc-format")).to_contain_text("DVD")
    assert_page_clean(film_page)


def test_two_same_titled_films_offer_a_choice_and_a_pick_files_with_the_barcode(
    live_server, film_page, upc_stub
):
    card = _scan(film_page, live_server, TWO_FILMS_BARCODE)

    expect(card).to_have_attribute("data-scan-status", "film_choice", timeout=20_000)
    forms = card.locator("form[hx-post*='/api/dvds/add']")
    expect(forms).to_have_count(3)  # two films, then "file without details"
    expect(card.locator("form button[type=submit]").nth(2)).to_contain_text("without details")
    # The toast is the info kind (accent), not the warning or error colour.
    toast = film_page.locator("#toast-container > div").first
    expect(toast).to_have_class(re.compile(r"bg-shelf-accent"))
    assert "bg-shelf-error" not in (toast.get_attribute("class") or "")
    assert "bg-shelf-warning" not in (toast.get_attribute("class") or "")
    assert _rows(live_server, TWO_FILMS_BARCODE) == []  # nothing filed until a pick
    label = card.locator("p.font-medium", has_text="Copper Meridian").first
    assert label.get_attribute("title") == label.inner_text().strip()  # #258: full title on hover

    expect(film_page.locator(".htmx-added")).to_have_count(0)  # htmx has bound the swapped-in forms (G189)
    with film_page.expect_response(lambda r: r.url.split("?")[0].endswith("/api/dvds/add")):
        card.locator("form", has=film_page.locator("input[name=tmdb_id][value='920003']")) \
            .locator("button[type=submit]").click()
    added = film_page.locator(".scan-result[data-scan-status='added']").first
    expect(added).to_be_visible(timeout=10_000)
    expect(added).to_contain_text("Copper Meridian")

    rows = _rows(live_server, TWO_FILMS_BARCODE)
    assert [(r[1], r[2], r[3]) for r in rows] == [("Copper Meridian", "dvd", 1987)]
    film_page.goto(f"{live_server['url']}/item/{rows[0][0]}")
    film_page.wait_for_load_state("networkidle")
    expect(film_page.locator("body")).to_contain_text(TWO_FILMS_BARCODE)
    assert_page_clean(film_page)


def test_rescanning_the_picked_disc_is_a_duplicate_and_files_nothing_new(live_server, film_page):
    card = _scan(film_page, live_server, RESCAN_BARCODE)
    expect(card).to_have_attribute("data-scan-status", "film_choice", timeout=20_000)
    assert _rows(live_server, RESCAN_BARCODE) == []

    expect(film_page.locator(".htmx-added")).to_have_count(0)  # G189
    with film_page.expect_response(lambda r: r.url.split("?")[0].endswith("/api/dvds/add")):
        card.locator("form", has=film_page.locator("input[name=tmdb_id][value='920003']")) \
            .locator("button[type=submit]").click()
    expect(film_page.locator(".scan-result[data-scan-status='added']").first).to_be_visible(timeout=10_000)
    before = _rows(live_server, RESCAN_BARCODE)
    assert len(before) == 1

    card = _scan(film_page, live_server, RESCAN_BARCODE)
    expect(card).to_have_attribute("data-scan-status", "duplicate", timeout=20_000)
    assert _rows(live_server, RESCAN_BARCODE) == before
    assert_page_clean(film_page)


SEASON_BARCODE = "444444444448"     # "Lantern Tide Station - Season 1 [DVD]": one series, a season marker


def test_a_season_box_files_its_season(live_server, film_page, upc_stub):
    card = _scan(film_page, live_server, SEASON_BARCODE)

    expect(card).to_have_attribute("data-scan-status", "added", timeout=20_000)
    expect(card).to_contain_text("Lantern Tide Station")
    expect(card).to_contain_text("Season 1")
    assert "/tmdb/tv/930001/season/1" in _tmdb_paths(upc_stub, "/tmdb/tv/"), upc_stub["requests"]

    rows = _rows(live_server, SEASON_BARCODE)
    assert [(r[1], r[2]) for r in rows] == [("Lantern Tide Station — Season 1", "dvd")]
    assert_page_clean(film_page)


def test_catalog_seasons_expand_and_add(live_server, film_page):
    page = film_page
    page.goto(f"{live_server['url']}/scan")
    page.wait_for_load_state("networkidle")
    page.select_option("#media-type", "dvd")
    with page.expect_response(lambda r: r.url.split("?")[0].endswith("/api/title-search")):
        page.locator("#title-search-input").press_sequentially("Lantern Tide Station")
    group = page.locator("[data-dvd-group='tv']")
    expect(group.locator("p.font-medium", has_text="Lantern Tide Station")).to_be_visible(timeout=10_000)
    expect(page.locator(".htmx-added")).to_have_count(0)  # htmx has bound the swapped-in button (G189)

    with page.expect_response(lambda r: r.url.split("?")[0].endswith("/seasons")):
        group.get_by_role("button", name="Seasons").click()
    seasons = group.locator("[data-tv-seasons]")
    season_two = seasons.locator("div.flex", has=page.locator("p.font-medium", has_text="Season 2")).first
    expect(season_two).to_be_visible(timeout=10_000)
    expect(page.locator(".htmx-added")).to_have_count(0)  # G189

    # No season row runs past the viewport at phone widths (codex-R8).
    for width in (320, 390):
        page.set_viewport_size({"width": width, "height": 800})
        rows = seasons.locator("div.flex.items-center")
        assert rows.count() >= 3
        for i in range(rows.count()):
            box = rows.nth(i).bounding_box()
            assert box and box["x"] >= 0 and box["x"] + box["width"] <= width, (width, i, box)
    page.set_viewport_size({"width": 1280, "height": 800})

    with page.expect_response(lambda r: r.url.split("?")[0].endswith("/api/dvds/add")):
        season_two.get_by_role("button", name="Add").click()
    added = page.locator(".scan-result[data-scan-status='added']").first
    expect(added).to_be_visible(timeout=10_000)
    expect(added).to_contain_text("Lantern Tide Station")

    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        titles = [r[0] for r in conn.execute(
            "SELECT title FROM items WHERE title = ? AND media_type = 'dvd'", ("Lantern Tide Station — Season 2",))]
    finally:
        conn.close()
    assert titles == ["Lantern Tide Station — Season 2"]
    assert_page_clean(page)


def test_a_choice_card_that_arrives_after_a_mode_change_keeps_its_own_mode(live_server, film_page):
    page = film_page
    page.goto(f"{live_server['url']}/scan")
    page.wait_for_load_state("networkidle")

    def choose_mode(label):
        with page.expect_response(lambda r: "/api/recent-scans" in r.url and r.ok):
            page.get_by_role("button", name=label, exact=True).click()

    choose_mode("Wishlist")
    page.select_option("#media-type", "dvd")
    held = []
    page.route("**/api/scan", lambda route: held.append(route))
    page.fill("#isbn-input", LATE_CARD_BARCODE)
    page.press("#isbn-input", "Enter")
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(50)  # not time.sleep: it would block the route (G246)
    assert len(held) == 1

    choose_mode("Add")
    held[0].continue_()

    card = page.locator(".scan-result[data-scan-status='film_choice']")
    expect(card).to_be_visible(timeout=20_000)
    expect(page.locator("#scan-mode")).to_have_value("add")
    expect(page.locator(".htmx-added")).to_have_count(0)  # G189
    with page.expect_response(lambda r: r.url.split("?")[0].endswith("/api/dvds/add")):
        card.locator("form", has=page.locator("input[name=tmdb_id][value='920003']")) \
            .locator("button[type=submit]").click()
    expect(page.locator(".scan-result[data-scan-status='wishlisted']")).to_be_visible(timeout=10_000)

    ((item_id, *_rest),) = _rows(live_server, LATE_CARD_BARCODE)
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        filed = conn.execute(
            f"SELECT i.owned, {WISHLISTED_SQL} FROM items i WHERE i.id = ?",
            (item_id,)).fetchone()
    finally:
        conn.close()
    assert filed == (0, 1)
    assert_page_clean(page)
