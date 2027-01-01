"""E2E: the picture on a "Check before adding" card, for a CD and in the camera view.

The browser loads it from the provider, so here each request for it is parked and
answered by the test. The buttons must not move, whatever becomes of the picture.
"""
import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, scoped_connect
from tests.e2e.test_scan_check import Desk, Overlay, _check_card
from tests.e2e.test_scan_queue import A, B, SCAN, _scan

pytestmark = pytest.mark.e2e

#: One CD release in the MusicBrainz stand-in, with a front cover.
CD = "5050505050517"
FRONT = "https://coverartarchive.org/release/c0de0000-0000-4000-8000-000000000a01/front-250"
PICTURE = ('<svg xmlns="http://www.w3.org/2000/svg" width="250" height="250">'
           '<rect width="250" height="250" fill="teal"/></svg>')


def _forget_the_cd(live_server):
    """Other files of a serial run file the same CD (G253)."""
    conn = scoped_connect(live_server["data_dir"] / "shelf.db")
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("DELETE FROM scan_log WHERE item_id IN (SELECT id FROM items WHERE upc LIKE ?)", (f"%{CD}",))
        conn.execute("DELETE FROM items WHERE upc LIKE ?", (f"%{CD}",))
        conn.commit()
    finally:
        conn.close()


def _filed(live_server):
    conn = scoped_connect(live_server["data_dir"] / "shelf.db")
    try:
        return conn.execute("SELECT COUNT(*) FROM items WHERE upc LIKE ?", (f"%{CD}",)).fetchone()[0]
    finally:
        conn.close()


@pytest.fixture(params=[390, 1280])
def page_at(request, live_server, browser, setup_admin):
    """The Scan page at one width, and the parked requests for pictures."""
    _forget_the_cd(live_server)
    ctx = browser.new_context(viewport={"width": request.param, "height": 800})
    pg = attach_page_guard(ctx.new_page())
    pictures = []
    pg.route(re.compile(r"^https://"), lambda route: pictures.append(route))
    pg.goto(f"{live_server['url']}/login")
    pg.fill("input[name=username]", setup_admin["username"])
    pg.fill("input[name=password]", setup_admin["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    pg.goto(f"{live_server['url']}/scan")
    pg.wait_for_load_state("networkidle")
    yield pg, pictures
    assert_page_clean(pg)
    ctx.close()


def _parked(pg, pictures, n):
    for _ in range(100):
        if len(pictures) >= n:
            break
        pg.wait_for_timeout(50)
    assert len(pictures) == n
    return pictures[-1]


def _place(box, button):
    """Where the button stands in its box, by the layout alone: the card slides in and
    the camera view grows while it opens, and neither moves the button in its box."""
    return button.evaluate("""(button, box) => {
        const at = el => { let x = 0, y = 0;
            for (let up; el; el = up) {
                up = el.offsetParent;
                x += el.offsetLeft + (up ? up.clientLeft : 0);
                y += el.offsetTop + (up ? up.clientTop : 0);
            }
            return [x, y]; };
        const a = at(box), b = at(button);
        return [b[0] - a[0], b[1] - a[1]]; }""", box.element_handle())


def _answer(route, ok):
    if ok:
        route.fulfill(content_type="image/svg+xml", body=PICTURE)
    else:
        route.fulfill(status=404, body="")


def _settled(image, ok):
    """The picture is drawn, or hidden so that no broken one shows."""
    expect(image).to_have_js_property("complete", True)
    expect(image).to_have_js_property("naturalWidth", 250 if ok else 0)
    expect(image).to_have_css("visibility", "visible" if ok else "hidden")


@pytest.mark.parametrize("ok", [True, False], ids=["loads", "fails"])
def test_a_cd_card_shows_its_front_cover(page_at, live_server, ok):
    pg, pictures = page_at
    pg.select_option("#media-type", "cd")
    pg.get_by_test_id("scan-check-switch").check()
    _scan(pg, SCAN, CD)
    card = pg.locator("#scan-results > .scan-result").first
    expect(card).to_have_attribute("data-scan-status", "scan_check", timeout=20_000)
    expect(card).to_contain_text("Harbour Lights Atlas")

    # The card is there, and can be answered, before the picture is.
    route = _parked(pg, pictures, 1)
    assert route.request.url == FRONT
    add, image = card.get_by_test_id("scan-check-add"), card.locator("[data-scan-cover]")
    expect(add).to_be_enabled()
    before = _place(card, add)
    assert image.evaluate("el => [el.offsetWidth, el.offsetHeight]") == [64, 64]

    _answer(route, ok)
    _settled(image, ok)
    assert _place(card, add) == before
    assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
    card.get_by_test_id("scan-check-cancel").click()
    expect(pg.locator("#scan-results [data-scan-status=scan_check]")).to_have_count(0)
    assert _filed(live_server) == 0


def test_the_camera_views_buttons_stay_in_place(page_at):
    pg, pictures = page_at
    overlay = Overlay(Desk(pg))
    image, add = overlay.box.locator("[data-scan-picture]"), overlay.box.get_by_test_id("overlay-add")
    for n, (code, ok, shape, height) in enumerate([(A, False, "cd", 64), (B, True, "book", 96)], start=1):
        overlay.scan(code, _check_card(code, cover_url=f"https://covers.openlibrary.org/b/id/{n}-M.jpg",
                                       media_type=shape))
        route = _parked(pg, pictures, n)
        expect(add).to_be_visible()
        before = _place(overlay.box, add)
        assert overlay.box.get_by_test_id("overlay-cover").evaluate("el => el.offsetHeight") == height
        _answer(route, ok)
        _settled(image, ok)
        assert _place(overlay.box, add) == before
        overlay.button("Cancel").click()
