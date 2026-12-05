"""E2E: a film barcode scanned on /scan resolves through a local TMDb stub (#252).

TMDb is reached through `outbound.fetch` at the shared stub (`SHELF_TMDB_URL`),
so nothing here reaches api.themoviedb.org. The titles, ids and barcodes are
invented, every fixture's `poster_path` is null (a poster would build an
image.tmdb.org URL), and the barcodes carry valid check digits.

This file boots its own server, with a TMDb key. The key stays out of the
shared env block on purpose: with it, every existing E2E DVD scan would reach
the stub and change its arm.

The console and 5xx collectors live at module level and are asserted empty by
the last test (G168): `assert_page_clean` covers only uncaught page errors.
"""
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _boot_server, _run_setup_wizard, assert_page_clean

pytestmark = pytest.mark.e2e

ONE_FILM_BARCODE = "404040404048"   # "Lantern Harbor Chronicle": exactly one agreeing film
TWO_FILMS_BARCODE = "414141414143"  # "Copper Meridian Sealed": two films, 1951 and 1987

_console_errors: list[str] = []
_server_errors: list[tuple[str, int]] = []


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


def _collect(page) -> None:
    page.on("console", lambda m: _console_errors.append(m.text) if m.type == "error" else None)
    page.on("response", lambda r: _server_errors.append((r.url, r.status)) if r.status >= 500 else None)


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
    live_server, authed_page, upc_stub
):
    _collect(authed_page)
    card = _scan(authed_page, live_server, ONE_FILM_BARCODE)

    expect(card).to_have_attribute("data-scan-status", "added", timeout=20_000)
    expect(card).to_contain_text("Lantern Harbor Chronicle")
    assert _tmdb_paths(upc_stub, "/tmdb/search/movie"), upc_stub["requests"]
    assert "/tmdb/movie/920001" in _tmdb_paths(upc_stub, "/tmdb/movie/"), upc_stub["requests"]

    rows = _rows(live_server, ONE_FILM_BARCODE)
    assert [(r[1], r[2]) for r in rows] == [("Lantern Harbor Chronicle", "dvd")]
    authed_page.goto(f"{live_server['url']}/item/{rows[0][0]}")
    authed_page.wait_for_load_state("networkidle")
    body = authed_page.locator("body")
    expect(body).to_contain_text("Odalys Verrimont")
    expect(body).to_contain_text("1h 57m")
    assert_page_clean(authed_page)


def test_two_same_titled_films_offer_a_choice_and_a_pick_files_with_the_barcode(
    live_server, authed_page, upc_stub
):
    _collect(authed_page)
    card = _scan(authed_page, live_server, TWO_FILMS_BARCODE)

    expect(card).to_have_attribute("data-scan-status", "film_choice", timeout=20_000)
    forms = card.locator("form[hx-post*='/api/dvds/add']")
    expect(forms).to_have_count(3)  # two films, then "file without details"
    expect(card.locator("form button[type=submit]").nth(2)).to_contain_text("without details")
    # The toast is the info kind (accent), not the warning or error colour.
    toast = authed_page.locator("#toast-container > div").first
    expect(toast).to_have_class(re.compile(r"bg-shelf-accent"))
    assert "bg-shelf-error" not in (toast.get_attribute("class") or "")
    assert "bg-shelf-warning" not in (toast.get_attribute("class") or "")
    assert _rows(live_server, TWO_FILMS_BARCODE) == []  # nothing filed until a pick

    expect(authed_page.locator(".htmx-added")).to_have_count(0)  # htmx has bound the swapped-in forms (G189)
    with authed_page.expect_response(lambda r: r.url.split("?")[0].endswith("/api/dvds/add")):
        card.locator("form", has=authed_page.locator("input[name=tmdb_id][value='920003']")) \
            .locator("button[type=submit]").click()
    added = authed_page.locator(".scan-result[data-scan-status='added']").first
    expect(added).to_be_visible(timeout=10_000)
    expect(added).to_contain_text("Copper Meridian")

    rows = _rows(live_server, TWO_FILMS_BARCODE)
    assert [(r[1], r[2], r[3]) for r in rows] == [("Copper Meridian", "dvd", 1987)]
    authed_page.goto(f"{live_server['url']}/item/{rows[0][0]}")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text(TWO_FILMS_BARCODE)
    assert_page_clean(authed_page)


def test_rescanning_the_picked_disc_is_a_duplicate_and_files_nothing_new(live_server, authed_page):
    _collect(authed_page)
    before = _rows(live_server, TWO_FILMS_BARCODE)
    assert len(before) == 1
    card = _scan(authed_page, live_server, TWO_FILMS_BARCODE)

    expect(card).to_have_attribute("data-scan-status", "duplicate", timeout=20_000)
    assert _rows(live_server, TWO_FILMS_BARCODE) == before
    assert_page_clean(authed_page)


def test_no_scan_raised_a_console_error_or_a_server_error():
    """Last in the file on purpose: it reads what the scans above collected (G168)."""
    assert _console_errors == [], _console_errors
    assert _server_errors == [], _server_errors

