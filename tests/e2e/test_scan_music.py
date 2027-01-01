"""E2E: a music barcode scanned on /scan resolves through a local MusicBrainz stub (#251).

Every request leaves the app through `outbound.fetch` to the shared stub
(`SHELF_MUSICBRAINZ_URL`, `SHELF_COVERART_URL`), so nothing here reaches
musicbrainz.org or coverartarchive.org. The barcodes are synthetic, with valid
check digits, and the fixtures under tests/fixtures/musicbrainz_*.json are
invented. The stub answers an unknown barcode with 200 and no releases, the
real miss shape.

The console and 5xx collectors live at module level and are asserted empty by
the last test (G168): `assert_page_clean` covers only uncaught page errors.
"""
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, scoped_connect

pytestmark = pytest.mark.e2e

CD_BARCODE = "5050505050517"      # one CD release
AUTO_BARCODE = "5050505050524"    # one CD release, scanned on Auto
PRESSINGS_BARCODE = "5050505050531"  # a CD and a vinyl of one album

_console_errors: list[str] = []
_server_errors: list[tuple[str, int]] = []


def _collect(page) -> None:
    page.on("console", lambda m: _console_errors.append(m.text) if m.type == "error" else None)
    page.on("response", lambda r: _server_errors.append((r.url, r.status)) if r.status >= 500 else None)


def _scan(page, live_server, media_type: str, barcode: str):
    page.goto(f"{live_server['url']}/scan")
    page.wait_for_load_state("networkidle")
    page.select_option("#media-type", media_type)
    page.fill("#isbn-input", barcode)
    page.press("#isbn-input", "Enter")
    return page.locator(".scan-result").first


def _musicbrainz_rows(upc_stub, barcode: str):
    # G141: filter by path and barcode, never by the list's total length.
    return [p for p, code in upc_stub["requests"] if p.startswith("/musicbrainz/release/") and code == barcode]


def _row(live_server, barcode: str):
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        return conn.execute(
            "SELECT id, title, media_type, source FROM items WHERE upc = ?", (barcode,)
        ).fetchall()
    finally:
        conn.close()


def test_a_cd_scan_is_answered_by_musicbrainz_and_never_asks_upc_item_db(
    live_server, authed_page, upc_stub
):
    _collect(authed_page)
    card = _scan(authed_page, live_server, "cd", CD_BARCODE)

    expect(card).to_contain_text("Harbour Lights Atlas", timeout=20_000)
    expect(card).to_contain_text("The Velvet Kestrels")
    assert _musicbrainz_rows(upc_stub, CD_BARCODE), upc_stub["requests"]
    assert [p for p, code in upc_stub["requests"] if p == "/lookup" and code == CD_BARCODE] == []
    assert_page_clean(authed_page)


def test_an_auto_scan_of_an_unknown_barcode_files_the_musicbrainz_release_as_a_cd(
    live_server, authed_page, upc_stub
):
    _collect(authed_page)
    card = _scan(authed_page, live_server, "auto", AUTO_BARCODE)

    expect(card).to_contain_text("Paper Meridian Tide", timeout=20_000)
    # UPC Item DB was asked first and did not know it, then MusicBrainz answered.
    assert ("/lookup", AUTO_BARCODE) in upc_stub["requests"]
    assert _musicbrainz_rows(upc_stub, AUTO_BARCODE), upc_stub["requests"]
    rows = _row(live_server, "5050505050524")
    assert [(r[1], r[2], r[3]) for r in rows] == [("Paper Meridian Tide", "cd", "musicbrainz")]
    assert_page_clean(authed_page)


@pytest.fixture
def no_pressings(live_server, setup_admin):
    """Other files of a serial run add a record with the same barcode (G253)."""
    conn = scoped_connect(live_server["data_dir"] / "shelf.db")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("DELETE FROM scan_log WHERE item_id IN (SELECT id FROM items WHERE upc = ?)", (PRESSINGS_BARCODE,))
    conn.execute("DELETE FROM items WHERE upc = ?", (PRESSINGS_BARCODE,))
    conn.commit()
    conn.close()


def test_several_pressings_offer_a_choice_and_the_vinyl_pick_keeps_the_barcode(
    live_server, authed_page, upc_stub, no_pressings
):
    _collect(authed_page)
    card = _scan(authed_page, live_server, "auto", PRESSINGS_BARCODE)

    expect(card).to_have_attribute("data-scan-status", "music_choice", timeout=20_000)
    forms = card.locator("form[hx-post*='/music/scan-add']")
    expect(forms).to_have_count(2)
    # The toast is the info kind (accent), not the warning or error colour.
    toast = authed_page.locator("#toast-container > div").first
    expect(toast).to_contain_text("Choose the matching release below")
    expect(toast).to_have_class(re.compile(r"bg-shelf-accent"))
    assert "bg-shelf-error" not in (toast.get_attribute("class") or "")
    assert "bg-shelf-warning" not in (toast.get_attribute("class") or "")
    assert _row(live_server, PRESSINGS_BARCODE) == []  # nothing filed until a pick

    vinyl_form = card.locator("form", has=authed_page.locator("input[name=media_type][value=vinyl]"))
    expect(vinyl_form).to_have_count(1)
    expect(authed_page.locator(".htmx-added")).to_have_count(0)  # htmx has bound the swapped-in form (G189)
    with authed_page.expect_response(lambda r: r.url.split("?")[0].endswith("/api/music/scan-add")):
        vinyl_form.locator("button[type=submit]").click()
    added = authed_page.locator(".scan-result[data-scan-status='added']").first
    expect(added).to_be_visible(timeout=10_000)
    expect(added).to_contain_text("Copper Orchard Hours")

    rows = _row(live_server, PRESSINGS_BARCODE)
    assert [(r[1], r[2], r[3]) for r in rows] == [("Copper Orchard Hours", "vinyl", "musicbrainz")]
    authed_page.goto(f"{live_server['url']}/item/{rows[0][0]}")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text(PRESSINGS_BARCODE)
    assert_page_clean(authed_page)


def test_no_scan_raised_a_console_error_or_a_server_error():
    """Last in the file on purpose: it reads what the three scans above collected (G168)."""
    assert _console_errors == [], _console_errors
    assert _server_errors == [], _server_errors
