"""E2E: every text on the main pages can be read in the light theme, and a toast,
Remove books and the field with the focus in both.

tests/test_theme.py measures the colours; this measures what the pages make of
them: a colour on a surface nobody thought of, a tint over a tint, a fading.
`contrast.js` does the measuring in the page.

The server is this file's own (G34), so the pages hold what is seeded here.
"""
import json
import re
import sqlite3
from pathlib import Path

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _boot_server,
    _run_setup_wizard,
    assert_page_clean,
    attach_page_guard,
    insert_item,
)
from tests.e2e.test_sign_out import _sign_in

pytestmark = pytest.mark.e2e

CONTRAST = (Path(__file__).parent / "contrast.js").read_text(encoding="utf-8")
WIDTHS = [pytest.param(1280, id="desktop"), pytest.param(390, id="phone")]
_GROUND = {"light": "rgb(248, 250, 252)", "dark": "rgb(15, 17, 23)"}  # --shelf-bg
_BOTH_THEMES = pytest.mark.parametrize("theme", sorted(_GROUND))


@pytest.fixture(scope="module")
def shelf(browser, upc_stub):
    """A server with an item in each state that has a colour of its own."""
    with _boot_server({}, upc_stub_url=upc_stub["url"]) as server:
        credentials = _run_setup_wizard(browser, server["url"])
        data_dir = server["data_dir"]
        old = {"created_at": "2026-01-05 10:00:00"}
        first = insert_item(data_dir, title="Contrast Series Book", isbn="9780000086013", authors="Mara Lind",
                            series_name="Contrast Cycle", series_position=1, reading_status="read",
                            date_finished="2026-03-11", rating=8, description="An invented description. " * 8)
        insert_item(data_dir, title="Contrast Later Book", isbn="9780000086020", authors="Mara Lind",
                    series_name="Contrast Cycle", series_position=3, reading_status="reading", **old)
        insert_item(data_dir, title="Contrast Wish", isbn="9780000086037", owned=0, wishlisted=True)
        lent = insert_item(data_dir, title="Contrast Lent Book", isbn="9780000086044", **old)
        late = insert_item(data_dir, title="Contrast Late Book", isbn="9780000086051", **old)
        # On the packing list of the trip, with one still to choose there.
        packed = insert_item(data_dir, title="Contrast Packed Book", isbn="9780000086075", authors="Mara Lind", **old)
        later = insert_item(data_dir, title="Contrast Trip Book", isbn="9780000086082", authors="Mara Lind",
                            series_name="Contrast Cycle", series_position=5, **old)
        insert_item(data_dir, title="Contrast Film", media_type="dvd", **old)
        conn = sqlite3.connect(str(data_dir / "shelf.db"))
        try:
            conn.execute("INSERT INTO borrowers (name) VALUES ('Robin')")
            conn.executemany("INSERT INTO checkouts (item_id, borrower_id, due_date) VALUES (?, 1, ?)",
                             [(lent, "2099-06-02"), (late, "2026-01-02")])
            conn.executemany("INSERT INTO scan_log (isbn, result, item_id) VALUES ('9780000086013', ?, ?)",
                             [(result, first) for result in ("added", "duplicate", "wishlisted", "checked_out",
                                                             "moved", "not_found", "error")])
            conn.executemany("INSERT INTO trip_items (item_id, household_id, packed) VALUES (?, 1, ?)",
                             [(packed, 1), (lent, 0), (first, 0)])
            # The admin shows their library what they have finished.
            conn.execute("UPDATE household_members SET share_finished = 1")
            conn.commit()
        finally:
            conn.close()
        yield {**server, "credentials": credentials, "item": first, "packed": packed, "later": later}


@pytest.fixture
def themed(browser, shelf):
    """themed(theme, width) -> a signed-in page on a light or dark device, in a context
    of its own: Browse keeps the list view in local storage."""
    contexts = []

    def open_(theme, width, signed_in=True):
        ctx = browser.new_context(color_scheme=theme, viewport={"width": width, "height": 844})
        contexts.append(ctx)
        page = attach_page_guard(ctx.new_page())
        if signed_in:
            _sign_in(page, shelf, shelf["credentials"])
        return page

    yield open_
    for ctx in contexts:
        for page in ctx.pages:
            assert_page_clean(page)
        ctx.close()


@pytest.fixture
def light(themed):
    return lambda width, signed_in=True: themed("light", width, signed_in)


def assert_readable(page, where, at_least, shows=(), theme="light"):
    """No text under WCAG AA, and those in `shows` were measured. Reads again for
    a moment: a colour or a part of the page can be on its way."""
    expect(page.locator("body")).to_have_css("background-color", _GROUND[theme])
    for _ in range(20):
        seen = page.evaluate(CONTRAST)
        missing = set(shows) - set(seen["texts"])
        if len(seen["texts"]) >= at_least and not missing and not seen["failures"]:
            return seen
        page.wait_for_timeout(100)
    assert len(seen["texts"]) >= at_least, f"{where}: only {len(seen['texts'])} texts were measured"
    assert not missing, f"{where}: not measured: {sorted(missing)}"
    assert not seen["failures"], f"{where}:\n" + "\n".join(seen["failures"])


@pytest.mark.parametrize("width", WIDTHS)
def test_browse_can_be_read_in_light(light, shelf, width):
    page = light(width)
    page.goto(f"{shelf['url']}/browse")
    item = shelf["item"]
    expect(page.locator(f"#item-grid a[data-item-id='{item}']").first).to_be_visible()
    seen = assert_readable(page, "grid", 15)
    # A card with no cover: its title and author stand on a gradient.
    assert {"Contrast Series Book", "Mara Lind"} <= set(seen["onGradient"])
    with page.expect_response(lambda r: "/api/search" in r.url):
        page.get_by_test_id("view-list").click()
    expect(page.locator(f"#item-grid tr[data-item-id='{item}']")).to_be_visible()
    assert page.locator("#item-grid a[data-item-id] img, [data-testid='item-grid']").count() == 0
    assert_readable(page, "list", 15)


@pytest.mark.parametrize("width", WIDTHS)
def test_the_main_pages_can_be_read_in_light(light, shelf, width):
    page = light(width)
    for path, ready, at_least in (
            (f"/item/{shelf['item']}", page.get_by_test_id("finished-by"), 20),
            ("/stats", page.get_by_test_id("chart-read").locator("svg"), 40),
            ("/scan", page.locator("#isbn-input"), 15),
            ("/account", page.get_by_test_id("account-section-share-finished").get_by_role("checkbox"), 15),
            ("/store", page.get_by_test_id("status-line"), 5)):
        page.goto(shelf["url"] + path)
        expect(ready).to_be_visible()
        # The value of a select's first option is often blank; its text is not.
        assert_readable(page, path, at_least, shows=["Automatic (device setting)"] if path == "/account" else [])


@pytest.mark.parametrize("width", WIDTHS)
def test_the_trip_list_can_be_read_in_light(light, shelf, width):
    page = light(width)
    page.goto(f"{shelf['url']}/trip?plan=1")
    expect(page.get_by_test_id(f"trip-missing-{shelf['later']}")).to_be_visible()
    assert_readable(page, "plan", 10)

    page.goto(f"{shelf['url']}/trip")
    expect(page.get_by_test_id(f"trip-pack-{shelf['packed']}")).to_have_attribute("aria-checked", "true")
    expect(page.get_by_test_id("trip-note")).to_have_text("Lent to Robin")
    assert_readable(page, "packing list", 10, shows=["Contrast Packed Book", "Contrast Lent Book"])

    # A row that was taken off, with its way back. Put back at the end: the server is shared.
    row = page.get_by_test_id(f"trip-row-{shelf['item']}")
    page.get_by_test_id(f"trip-toggle-{shelf['item']}").click()
    expect(row).to_contain_text("Not on the list")
    assert_readable(page, "removed row", 10)
    page.get_by_test_id(f"trip-toggle-{shelf['item']}").click()
    expect(row).not_to_contain_text("Not on the list")


@pytest.mark.parametrize("width", WIDTHS)
def test_the_series_fetch_can_be_read_in_light(light, shelf, width):
    page = light(width)
    events = [{"type": "progress", "current": 1, "total": 2, "title": "Fourth Case", "status": "found"},
              {"type": "progress", "current": 2, "total": 2, "title": "Standalone", "status": "no series"}]
    body = [""]
    page.route("**/api/hardcover/series-backfill/stream?*", lambda route: route.fulfill(
        status=200, content_type="text/event-stream", body=body[0]))
    page.goto(f"{shelf['url']}/settings?tab=data")
    panel = page.get_by_test_id("series-backfill")
    start = panel.get_by_role("button", name="Fetch Missing Series")
    for last in ({"type": "done", "success": 1, "failed": 0, "total": 2},
                 {"type": "error", "message": "Hardcover refused the token."}):
        body[0] = "".join(f"data: {json.dumps(e)}\n\n" for e in [*events, last])
        start.click()
        expect(panel.get_by_role("status")).to_have_text(last.get("message", "Series added to 1 of 2 books."))
        # Each start closes the details.
        panel.get_by_role("button", name="Show details").click()
        expect(panel.get_by_text("Standalone", exact=True).last).to_be_visible()
        assert_readable(page, last["type"], 15, shows=["Standalone"])


@pytest.mark.parametrize("width", WIDTHS)
def test_every_settings_tab_can_be_read_in_light(light, shelf, width):
    page = light(width)
    page.goto(f"{shelf['url']}/settings")
    tabs = page.get_by_test_id("settings-section-nav").locator("button")
    expect(tabs).to_have_count(5)
    for i in range(5):
        tabs.nth(i).click()
        expect(tabs.nth(i)).to_have_class(re.compile(r"\bborder-shelf-accent/40\b"))
        assert_readable(page, tabs.nth(i).get_attribute("data-testid"), 15)


@_BOTH_THEMES
def test_each_toast_can_be_read(themed, shelf, theme):
    page = themed(theme, 390)
    page.goto(f"{shelf['url']}/account")
    kinds = ["success", "warning", "error", "info", "no such kind"]
    # Held still: a toast fades after 2.7 s, and a faded text is a faint one.
    page.clock.pause_at(page.evaluate("Date.now()") / 1000 + 60)
    page.evaluate("kinds => kinds.forEach(kind => showToast('A toast: ' + kind, kind))", kinds)
    expect(page.locator("#toast-container > div")).to_have_count(5)
    seen = page.evaluate(CONTRAST)
    assert {f"A toast: {kind}" for kind in kinds} <= set(seen["texts"])
    assert not [row for row in seen["failures"] if "| A toast: " in row]


@_BOTH_THEMES
def test_remove_books_can_be_read(themed, shelf, theme):
    page = themed(theme, 1280)
    page.goto(f"{shelf['url']}/series")
    card = page.locator("[data-testid=series-card]").filter(has_text="Contrast Cycle")
    card.get_by_test_id("series-actions").click()
    card.get_by_role("button", name="Remove all books").click()
    expect(card.get_by_test_id("remove-all-confirm")).to_be_visible()
    assert_readable(page, "Remove books", 10, shows=["Remove books"], theme=theme)


@_BOTH_THEMES
def test_the_loan_and_failed_labels_can_be_read(themed, shelf, theme):
    """The labels only: the rest of these pages in the dark theme is another matter."""
    page = themed(theme, 1280)

    def measured(*labels):
        expect(page.locator("body")).to_have_css("background-color", _GROUND[theme])
        seen = page.evaluate(CONTRAST)
        assert set(labels) <= set(seen["texts"]), seen["texts"]
        assert not [row for row in seen["failures"] for label in labels if f"| {label}" in row], seen["failures"]

    page.goto(f"{shelf['url']}/browse")
    badges = page.locator("#item-grid").get_by_test_id("loan-badge").filter(visible=True)
    expect(badges).to_have_count(2)  # the grid is on the screen, one lent and one late
    expect(page.locator("#item-grid a[data-item-id]").first).to_be_visible()
    measured("Overdue", "Loaned")
    with page.expect_response(lambda r: "/api/search" in r.url):
        page.get_by_test_id("view-list").click()
    expect(page.locator("#item-grid tr[data-item-id]").first).to_be_visible()
    expect(badges).to_have_count(2)
    measured("Overdue", "Loaned")

    # The label of a cover that could not be stored, as its template writes it. A real
    # one needs a provider that offers a cover and then refuses it.
    source = (Path(__file__).parents[2] / "app/templates/fragments/cover_search.html").read_text(encoding="utf-8")
    [label] = re.findall(r"""<div class="([^"]*)">\{\{ _\('Failed'\) \}\}</div>""", source)
    page.goto(f"{shelf['url']}/item/{shelf['item']}")
    page.locator("main").evaluate("""(main, label) => {
        const card = document.createElement('div');
        card.className = 'relative h-40 bg-shelf-card';
        card.innerHTML = '<div>Failed</div>';
        card.firstChild.className = label;
        main.prepend(card);
    }""", label)
    expect(page.get_by_text("Failed", exact=True)).to_be_visible()
    measured("Failed")


_EDGE = """e => { const s = getComputedStyle(e); return [s.borderTopColor, s.boxShadow]; }"""


def _tab_to(page, field):
    """Reach the field with the Tab key alone."""
    for _ in range(80):
        page.keyboard.press("Tab")
        if field.evaluate("e => e === document.activeElement"):
            return
    raise AssertionError("Tab never reached the field")


@_BOTH_THEMES
def test_a_field_shows_that_it_has_the_focus(themed, shelf, theme):
    page = themed(theme, 1280)
    accent = {"light": "rgb(79, 70, 229)", "dark": "rgb(99, 102, 241)"}[theme]
    ring = f"{accent} 0px 0px 0px 1px"
    page.goto(f"{shelf['url']}/music")
    for name in ("music-title", "music-artist", "music-barcode", "music-catno"):
        field = page.locator(f"#{name}")
        before = field.evaluate(_EDGE)
        assert accent not in " ".join(before), name
        _tab_to(page, field)
        assert field.evaluate(_EDGE) == [accent, ring], name

    page.goto(f"{shelf['url']}/settings?tab=integrations")
    field = page.locator("#discogs_token")
    expect(field).to_be_visible()
    before = field.evaluate(_EDGE)
    assert accent not in " ".join(before)
    field.evaluate("e => e.closest('form').previousElementSibling.setAttribute('tabindex', '-1')")
    field.evaluate("e => e.closest('form').previousElementSibling.focus()")
    _tab_to(page, field)
    assert field.evaluate(_EDGE) == [accent, ring]


def test_a_field_with_a_focus_sign_of_its_own_keeps_it(light, shelf):
    page = light(1280)
    page.goto(f"{shelf['url']}/music")
    field = page.locator("#music-title")
    edge = field.evaluate(_EDGE)[0]
    field.evaluate("e => e.classList.add('focus:ring-2', 'focus:ring-shelf-accent')")
    _tab_to(page, field)
    now, shadow = field.evaluate(_EDGE)
    assert "rgb(79, 70, 229) 0px 0px 0px 2px" in shadow
    assert now != "rgb(79, 70, 229)", edge


def test_the_sign_in_page_can_be_read_in_light(light, shelf):
    page = light(390, signed_in=False)
    page.goto(f"{shelf['url']}/login")
    expect(page.locator("input[name=username]")).to_be_visible()
    assert_readable(page, "/login", 4)


def test_the_measuring_sees_a_faint_text(light, shelf):
    """Without this, a script that measures nothing would pass every page."""
    page = light(1280, signed_in=False)
    page.goto(f"{shelf['url']}/login")
    page.evaluate("""() => {
        const add = (style, text) => {
            const p = document.createElement('p');
            Object.assign(p.style, style);
            p.textContent = text;
            document.body.append(p);
        };
        add({ color: '#94a3b8', background: '#ffffff' }, 'planted faint text');
        add({ color: '#0f172a', background: '#ffffff', opacity: '0.4' }, 'planted faded text');
        add({ color: '#94a3b8', background: '#ffffff', fontSize: '24px' }, 'planted large text');
        add({ color: '#0f172a', background: '#ffffff' }, 'planted clear text');
        add({ color: '#64748b', backgroundImage: 'linear-gradient(#ffffff, #94a3b8)' }, 'planted text on a gradient');
        const select = document.createElement('select');
        select.append(new Option('planted choice', ''));
        Object.assign(select.style, { color: '#94a3b8', background: '#ffffff' });
        document.body.append(select);
    }""")
    found = [row for row in page.evaluate(CONTRAST)["failures"] if "planted" in row]
    assert len(found) == 5, found
    assert found[0].startswith("2.56 #94a3b8 on #ffffff | planted faint text")
    assert "planted faded text" in found[1] and "planted large text" in found[2]
    # On its light end the text on the gradient is clear, on its dark end not.
    assert "#64748b on #94a3b8 | planted text on a gradient" in found[3]
    assert "planted choice" in found[4]
