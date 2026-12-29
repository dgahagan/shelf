"""E2E: the QR labels of locations, read back the way a phone reads them.

Every code is decoded from what the page renders: the code's box is
screenshotted at device scale 2 and read with the vendored ZXing bundle, never
rebuilt from the address the test expects. Each case boots its own server
(G34). Seeds go in through plain SQL, committed before the first request (G48);
a move goes through the app's own route, which rewrites the stored paths.
"""
import base64
import sqlite3
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _csrf_headers,
    _run_setup_wizard,
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
)

pytestmark = pytest.mark.e2e

DESKTOP = {"width": 1280, "height": 800}
STOCKS = ["avery5160", "averyl7160"]
BUNDLE = "/static/vendor/zxing-browser-0.1.5.min.js"
QR_PX = 21 * 96 / 25.4  # 21 mm in CSS pixels
# The address stored for a code that is then opened. It is not the server's own,
# which holds a random port and would draw another picture on every run.
ADDRESS = "https://shelf.example:8443"

# The PNG goes through createImageBitmap, not an <img src="data:">, so the
# page's own CSP has nothing to refuse. ZXing cannot read about one good code in
# forty at a given size, so a refused picture is tried at other sizes, as a phone
# gets many frames. Each test stores a fixed address, so its pictures are the
# same on every run.
_READ = """async (b64) => {
  const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
  const bmp = await createImageBitmap(new Blob([bytes], {type: 'image/png'}));
  const c = document.createElement('canvas');
  let refused;
  for (const scale of [1, 2, 3, 1.5]) {
    c.width = Math.round(bmp.width * scale); c.height = Math.round(bmp.height * scale);
    c.getContext('2d').drawImage(bmp, 0, 0, c.width, c.height);
    try { return new ZXingBrowser.BrowserQRCodeReader().decodeFromCanvas(c).getText(); }
    catch (e) { refused = e; }
  }
  throw refused;
}"""


def decode(pg, base, code):
    """The text of the code in the `[data-qr]` locator `code`, as rendered.

    `base` is the server's own address with its base path: the bundle is a
    same-origin script, which the CSP allows (an inline one it refuses).
    """
    if not pg.evaluate("typeof ZXingBrowser !== 'undefined'"):
        pg.add_script_tag(url=base + BUNDLE)
    code.scroll_into_view_if_needed()
    return pg.evaluate(_READ, base64.b64encode(code.screenshot()).decode())


def _db(server):
    return sqlite3.connect(str(server["data_dir"] / "shelf.db"))


def set_address(server, address):
    conn = _db(server)
    try:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('public_address', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (address,))
        conn.commit()
    finally:
        conn.close()


def stored_address(server):
    conn = _db(server)
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'public_address'").fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def seed(server, spec):
    """Places from (key, label, parent key) rows, parents first. -> {key: id}.

    The stored name is the full path, as the app writes it.
    """
    ids, names = {}, {}
    conn = _db(server)
    try:
        for key, label, parent in spec:
            names[key] = f"{names[parent]} / {label}" if parent else label
            ids[key] = conn.execute(
                "INSERT INTO locations (name, label, parent_id) VALUES (?, ?, ?)",
                (names[key], label, ids.get(parent))).lastrowid
        conn.commit()
    finally:
        conn.close()
    return ids


TREE = [
    ("study", "Study", None),
    ("a", "Shelf A", "study"),
    ("box", "Blue Box", "a"),
    ("b", "Shelf B", "study"),
    ("attic", "Attic", None),
]


def _boot(server_factory, browser, address="http://127.0.0.1", tree=TREE):
    """A server with `tree` and an address, and a signed-in page at scale 2.

    -> (base, ctx, pg, ids, server, credentials). An `address` of None stores none.
    """
    server = server_factory()
    base = server["url"]
    credentials = _run_setup_wizard(browser, base)
    ids = seed(server, tree)
    if address:
        set_address(server, address)
    ctx = browser.new_context(viewport=DESKTOP, device_scale_factor=2)
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{base}/login")
    _sign_in(pg, credentials)
    pg.wait_for_url(f"{base}/", timeout=10_000)
    return base, ctx, pg, ids, server, credentials


def _sign_in(pg, credentials):
    pg.fill("input[name=username]", credentials["username"])
    pg.fill("input[name=password]", credentials["password"])
    pg.click("button[type=submit]")


def _finish(pg, ctx):
    assert_page_quiet(pg)
    assert_page_clean(pg)
    ctx.close()


def _labels(pg):
    """Every label on the page, painted: {location id: (code text, geometry)}."""
    first = pg.locator("[data-label] [data-qr]").first
    expect(first).to_be_visible()
    out = {}
    for label in pg.locator("[data-label]").all():
        out[int(label.get_attribute("data-label"))] = label
    return out


def _geometry(label):
    """The code's width and whether it lies inside its label, in CSS pixels."""
    return label.evaluate("""el => {
        const l = el.getBoundingClientRect(), q = el.querySelector('[data-qr]').getBoundingClientRect();
        return {width: q.width, height: q.height,
                inside: q.left >= l.left - 0.01 && q.right <= l.right + 0.01
                     && q.top >= l.top - 0.01 && q.bottom <= l.bottom + 0.01};
    }""")


# 1 --------------------------------------------------------------------------


def test_the_saved_address_is_what_the_printed_code_holds(server_factory, browser):
    base, ctx, pg, ids, server, _ = _boot(server_factory, browser, address=None)
    typed = "https://shelf.example:8443"

    pg.goto(f"{base}/settings")
    pg.wait_for_load_state("networkidle")  # leaving during the first loads logs an error
    field = pg.locator("#public_address")
    expect(field).to_have_value(server["origin"])
    expect(pg.get_by_test_id("public-address-hint")).to_be_visible()
    assert stored_address(server) in (None, "")  # a suggestion, not a setting

    field.fill(typed)
    with pg.expect_navigation():
        pg.locator('form[action$="/api/settings/public-address"] button[type=submit]').click()
    assert stored_address(server) == typed
    pg.wait_for_load_state("networkidle")

    pg.goto(f"{base}/location/{ids['box']}")
    pg.get_by_test_id("location-print-label").click()
    expect(pg.get_by_test_id("location-labels-count")).to_be_visible()
    expect(pg.get_by_test_id("location-labels-carried")).to_have_text(typed)
    labels = _labels(pg)
    assert list(labels) == [ids["box"]]
    got = decode(pg, base, labels[ids["box"]].locator("[data-qr]"))
    assert got == f"{typed}/location/{ids['box']}"
    _finish(pg, ctx)


def test_settings_offers_the_browsers_address_and_stores_it_only_on_save(
        server_factory, browser):
    base, ctx, pg, _, server, _ = _boot(server_factory, browser, address=None)
    pg.goto(f"{base}/settings")
    pg.wait_for_load_state("networkidle")  # leaving during the first loads logs an error
    field = pg.locator("#public_address")
    hint = pg.get_by_test_id("public-address-hint")
    expect(field).to_have_value(server["origin"])
    expect(hint).to_be_visible()
    pg.reload()
    pg.wait_for_load_state("networkidle")
    expect(field).to_have_value(server["origin"])
    assert stored_address(server) in (None, "")

    with pg.expect_navigation():
        pg.locator('form[action$="/api/settings/public-address"] button[type=submit]').click()
    expect(field).to_have_value(server["origin"])
    expect(hint).to_be_hidden()
    assert stored_address(server) == server["origin"]
    _finish(pg, ctx)


# 2 --------------------------------------------------------------------------


def test_every_code_on_both_stocks_reads_back_its_own_location(server_factory, browser):
    base, ctx, pg, ids, server, _ = _boot(server_factory, browser, address="https://shelf.example:8443")
    pg.goto(f"{base}/location/{ids['study']}")
    pg.get_by_test_id("location-print-labels-below").click()
    below_url = pg.url
    assert below_url.endswith("/labels?below=1")
    wanted = {ids[k] for k in ("study", "a", "box", "b")}

    for stock in STOCKS:
        pg.goto(f"{below_url}&preset={stock}")
        labels = _labels(pg)
        assert set(labels) == wanted, stock
        seen = set()
        for location_id, label in labels.items():
            got = decode(pg, base, label.locator("[data-qr]"))
            assert got == f"https://shelf.example:8443/location/{location_id}", (stock, location_id)
            seen.add(got)
            box = _geometry(label)
            assert abs(box["width"] - QR_PX) <= 0.5 and abs(box["height"] - QR_PX) <= 0.5, (stock, box)
            assert box["inside"], (stock, location_id)
        assert len(seen) == len(wanted)
    _finish(pg, ctx)


# 3 --------------------------------------------------------------------------


def test_a_100_character_address_still_decodes(server_factory, browser):
    long = "https://" + ".".join(["a" * 30] * 3)
    assert len(long) == 100
    base, ctx, pg, ids, server, _ = _boot(server_factory, browser, address=long)
    pg.goto(f"{base}/location/{ids['box']}/labels")
    labels = _labels(pg)
    code = labels[ids["box"]].locator("[data-qr]")
    assert decode(pg, base, code) == f"{long}/location/{ids['box']}"
    assert abs(_geometry(labels[ids["box"]])["width"] - QR_PX) <= 0.5
    _finish(pg, ctx)


# 4 --------------------------------------------------------------------------


@pytest.mark.parametrize("stock", STOCKS)
def test_in_print_only_the_labels_are_visible(server_factory, browser, stock):
    base, ctx, pg, ids, server, _ = _boot(server_factory, browser, address="https://shelf.example:8443")
    pg.goto(f"{base}/location/{ids['study']}/labels?below=1&preset={stock}")
    labels = _labels(pg)
    expect(pg.get_by_test_id("location-labels-count")).to_be_visible()
    expect(pg.locator("nav").first).to_be_visible()

    pg.emulate_media(media="print")
    expect(pg.locator("[data-label] [data-qr]").first).to_be_visible()
    for test_id in ("location-labels-count", "location-labels-address", "labels-sheet-back"):
        expect(pg.get_by_test_id(test_id)).to_be_hidden()
    expect(pg.locator("[data-print-page]")).to_be_hidden()
    expect(pg.locator("nav").first).to_be_hidden()
    stray = pg.evaluate("""() => {
        const out = [];
        for (const el of document.body.querySelectorAll('*')) {
            if (el.closest('.label-print')) continue;
            const own = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
            if (!own) continue;
            const s = getComputedStyle(el), r = el.getBoundingClientRect();
            if (s.visibility !== 'hidden' && s.display !== 'none' && r.width && r.height) {
                out.push(el.tagName + ': ' + el.textContent.trim().slice(0, 40));
            }
        }
        return out;
    }""")
    assert stray == []
    # The box has a fixed size, so only reading it shows the code is drawn.
    code = labels[ids["box"]].locator("[data-qr]")
    assert decode(pg, base, code) == f"https://shelf.example:8443/location/{ids['box']}"
    _finish(pg, ctx)


# 5 --------------------------------------------------------------------------

DEEP = [
    ("one", "W" * 200, None),
    ("two", "Second", "one"),
    ("three", "Third", "two"),
    ("four", "Fourth", "three"),
    ("five", "Fifth", "four"),
    ("six", "M" * 200, "five"),
]

_FIT = """el => {
    const r = e => e.getBoundingClientRect();
    const l = r(el), q = r(el.querySelector('[data-qr]')), t = r(el.querySelector('.label-text'));
    const parts = [...el.querySelectorAll('.label-name, .label-path')].map(e => ({
        cls: e.className, rect: r(e)}));
    return {label: l, code: q, text: t, parts,
            textOverflowX: el.querySelector('.label-text').scrollWidth - el.querySelector('.label-text').clientWidth};
}"""


@pytest.mark.parametrize("stock", STOCKS)
def test_long_names_stay_inside_the_label_and_clear_of_the_code(
        server_factory, browser, stock):
    base, ctx, pg, ids, server, _ = _boot(server_factory, browser, tree=DEEP)
    pg.goto(f"{base}/location/{ids['one']}/labels?below=1&preset={stock}")
    labels = _labels(pg)
    assert set(labels) == set(ids.values())
    tol = 0.5
    for key, location_id in ids.items():
        label = labels[location_id]
        m = label.evaluate(_FIT)
        where = (stock, key)
        names = [p for p in m["parts"] if "label-name" in p["cls"]]
        paths = [p for p in m["parts"] if "label-path" in p["cls"]]
        assert len(names) == 1, where
        # A top-level place has no path line: it would repeat the name.
        assert len(paths) == (0 if key == "one" else 1), where
        l, q, t = m["label"], m["code"], m["text"]
        assert q["left"] >= l["left"] - tol and q["right"] <= l["right"] + tol, where
        assert q["top"] >= l["top"] - tol and q["bottom"] <= l["bottom"] + tol, where
        assert t["left"] >= q["right"] - tol, where  # does not touch the code
        assert t["right"] <= l["right"] + tol and t["bottom"] <= l["bottom"] + tol, where
        assert m["textOverflowX"] <= 1, where
        for part in m["parts"]:
            p = part["rect"]
            assert p["width"] > 0 and p["height"] > 0, where
            assert p["left"] >= q["right"] - tol, where
            assert p["right"] <= l["right"] + tol and p["bottom"] <= l["bottom"] + tol, where
            assert p["top"] >= l["top"] - tol, where
    _finish(pg, ctx)


# 6 --------------------------------------------------------------------------


def test_with_no_address_there_is_no_sheet_and_the_admin_is_sent_to_settings(
        server_factory, browser):
    base, ctx, pg, ids, server, _ = _boot(server_factory, browser, address=None)
    pg.goto(f"{base}/labels")
    pg.get_by_test_id("labels-locations").locator("summary").click()
    pg.get_by_test_id("labels-locations").get_by_role("link", name="Blue Box").click()
    expect(pg).to_have_url(f"{base}/location/{ids['box']}/labels")
    empty = pg.get_by_test_id("labels-sheet-empty")
    expect(empty).to_be_visible()
    expect(pg.locator("[data-label]")).to_have_count(0)
    expect(pg.locator("[data-qr]")).to_have_count(0)
    expect(pg.locator("[data-print-page]")).to_have_count(0)

    empty.get_by_role("link").click()
    expect(pg).to_have_url(f"{base}/settings")
    expect(pg.locator("#public_address")).to_be_visible()
    _finish(pg, ctx)


# 7 --------------------------------------------------------------------------


def test_a_scanned_label_signs_in_and_lands_on_its_location(server_factory, browser):
    base, ctx, pg, ids, server, credentials = _boot(server_factory, browser, address=None)
    set_address(server, ADDRESS)
    pg.goto(f"{base}/location/{ids['box']}/labels")
    labels = _labels(pg)
    address = decode(pg, base, labels[ids["box"]].locator("[data-qr]"))
    assert address == f"{ADDRESS}/location/{ids['box']}"
    scanned = base + urlsplit(address).path  # the same path on the real server

    anon = browser.new_context(viewport=DESKTOP)
    ap = attach_page_guard(anon.new_page())
    ap.goto(scanned)
    ap.wait_for_url(f"{base}/login?next=location-{ids['box']}")
    _sign_in(ap, credentials)
    ap.wait_for_url(scanned, timeout=10_000)
    expect(ap.get_by_test_id("location-title")).to_have_text("Blue Box")
    assert_page_quiet(ap)
    assert_page_clean(ap)
    anon.close()
    _finish(pg, ctx)


# 8 --------------------------------------------------------------------------


def test_a_box_moved_after_printing_shows_its_new_path(server_factory, browser):
    base, ctx, pg, ids, server, _ = _boot(server_factory, browser, address=None)
    set_address(server, ADDRESS)
    pg.goto(f"{base}/location/{ids['box']}/labels")
    address = decode(pg, base, _labels(pg)[ids["box"]].locator("[data-qr]"))
    assert address == f"{ADDRESS}/location/{ids['box']}"
    scanned = base + urlsplit(address).path  # the same path on the real server

    pg.goto(scanned)
    path = pg.get_by_test_id("location-path")
    expect(path).to_contain_text("Study")
    expect(path).to_contain_text("Shelf A")

    # Move it under the Attic, through the route Settings uses.
    moved = pg.request.post(
        f"{base}/api/locations/{ids['box']}/update",
        form={"name": "Blue Box", "parent_id": str(ids["attic"])},
        headers=_csrf_headers(pg), max_redirects=0)
    assert moved.status == 303 and "error" not in moved.headers["location"]

    pg.goto(scanned)
    expect(pg.get_by_test_id("location-title")).to_have_text("Blue Box")
    path = pg.get_by_test_id("location-path")
    expect(path).to_contain_text("Attic")
    expect(path).not_to_contain_text("Study")
    expect(path).not_to_contain_text("Shelf A")
    _finish(pg, ctx)
