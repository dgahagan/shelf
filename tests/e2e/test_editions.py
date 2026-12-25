"""E2E coverage for "Your editions" and "Adaptations" on the item page.

The unit suite proves the rows' content; this file drives the browser for what
only a browser shows: the rows' width at phone and desktop sizes, the
Show-all disclosure, the panel's link and unlink refreshing the block in place,
the copies block refreshing the current row's places, and the open-in-app link.
"""
import sqlite3

import pytest
from playwright.sync_api import expect

from app import household
from app.database import get_db
from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
)

pytestmark = pytest.mark.e2e

LONG = "W" * 200
CYRILLIC = "Война и мир — том первый, издание для тестирования переноса"
CHINESE = "红楼梦第一卷的长标题用于测试换行行为是否正确无误"

# 640 is where the page turns into two columns, so the text column is
# narrowest just above it (G43).
WIDTHS = [(390, 844), (640, 844), (700, 844), (768, 844), (1280, 800)]


def _connect(data_dir):
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    conn.row_factory = sqlite3.Row
    return conn


class Seeder:
    """Rows a test owns, removed again at the end (G126)."""

    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.items: list[int] = []
        self.locations: list[int] = []

    def location(self, name: str) -> int:
        conn = _connect(self.data_dir)
        try:
            lid = conn.execute("INSERT INTO locations (name) VALUES (?)", (name,)).lastrowid
            conn.commit()
        finally:
            conn.close()
        self.locations.append(lid)
        return lid

    def item(self, title: str, media_type: str = "book", *, place: int | None = None, **fields) -> int:
        item_id = insert_item(
            self.data_dir, title=title, media_type=media_type, location_id=place, **fields
        )
        self.items.append(item_id)
        if place is not None:
            self.copy(item_id, place)
        return item_id

    def copy(self, item_id: int, place: int) -> int:
        from app.services.item_copies import insert_copy

        with household.household_scope(1), get_db(self.data_dir / "shelf.db") as conn:
            copy_id = insert_copy(conn, {
                "item_id": item_id, "copy_number": 1, "location_id": place, "is_primary": 1,
            })
        return copy_id

    def link(self, a: int, b: int, link_type: str = "format") -> None:
        conn = _connect(self.data_dir)
        try:
            conn.execute(
                "INSERT INTO item_links (item_a_id, item_b_id, link_type) VALUES (?, ?, ?)",
                (a, b, link_type),
            )
            conn.commit()
        finally:
            conn.close()

    def clear(self) -> None:
        conn = _connect(self.data_dir)
        try:
            for item_id in self.items:
                conn.execute("DELETE FROM item_links WHERE item_a_id = ? OR item_b_id = ?", (item_id, item_id))
                conn.execute("DELETE FROM item_copies WHERE item_id = ?", (item_id,))
                conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
            for location_id in self.locations:
                conn.execute("DELETE FROM locations WHERE id = ?", (location_id,))
            conn.commit()
        finally:
            conn.close()


@pytest.fixture
def seed(live_server, authed_page):
    # authed_page first: the setup wizard has made the first user by now.
    seeder = Seeder(live_server["data_dir"])
    yield seeder
    seeder.clear()


def _open(page, base, item_id, suffix=""):
    """Open the item page and wait until the panel and the block are settled."""
    page.goto(f"{base}/item/{item_id}{suffix}")
    expect(page.locator("#related-media-panel")).to_be_visible()
    expect(page.locator("#also-available-as")).to_be_attached()
    expect(page.locator(".htmx-added")).to_have_count(0)


def _overflow(page) -> dict:
    return page.evaluate(
        """() => {
            const doc = document.documentElement;
            const card = document.querySelector('#also-available-as').parentElement;
            const edge = card.getBoundingClientRect().right;
            let worst = 0;
            for (const row of document.querySelectorAll('[data-testid=edition-row], [data-testid=adaptation-row]')) {
                for (const el of [row, ...row.querySelectorAll('*')]) {
                    worst = Math.max(worst, el.getBoundingClientRect().right - edge);
                }
            }
            return {doc: doc.scrollWidth - doc.clientWidth, row: worst};
        }"""
    )


def test_unbroken_and_non_latin_values_hold_their_width(seed, authed_page, live_server):
    """G195/G43: 200-character words and Cyrillic/Chinese titles stay in the card."""
    page = authed_page
    place = seed.location(LONG)
    current = seed.item("Editions Width Current", place=place)
    for title, media_type in ((LONG, "audiobook"), (CYRILLIC, "ebook"), (CHINESE, "dvd")):
        other = seed.item(title, media_type, place=place, publisher=LONG, publish_year=1999)
        seed.link(current, other)
    # An adaptation with a long title too.
    film = seed.item("W" * 120, "dvd")
    seed.link(current, film, "adaptation")

    for width, height in WIDTHS:
        page.set_viewport_size({"width": width, "height": height})
        _open(page, live_server["url"], current)
        # The long title is printed by the linked rows, so wait for it (R3).
        expect(page.locator("#related-media-panel")).to_contain_text(CYRILLIC[:12])
        expect(page.locator("#also-available-as")).to_contain_text(CHINESE[:6])
        expect(page.get_by_test_id("edition-row")).to_have_count(4)
        expect(page.get_by_test_id("adaptation-row")).to_have_count(1)
        measured = _overflow(page)
        assert measured["doc"] <= 0, f"document wider than the viewport at {width}: {measured}"
        assert measured["row"] <= 1, f"a row sticks out of its card at {width}: {measured}"
    assert_page_quiet(page)


def test_twelve_editions_show_eight_and_the_rest_open_on_show_all(seed, authed_page, live_server):
    page = authed_page
    current = seed.item("Editions Pressing Zero")
    for n in range(1, 12):
        other = seed.item(f"Editions Pressing Zero Pressing {n}", "vinyl", publish_year=1960 + n)
        seed.link(current, other)
    _open(page, live_server["url"], current)

    rows = page.get_by_test_id("edition-row")
    expect(rows).to_have_count(12)
    visible = [rows.nth(i).is_visible() for i in range(12)]
    assert visible == [True] * 8 + [False] * 4
    more = page.get_by_test_id("editions-more")
    summary = more.locator("summary")
    expect(summary).to_have_text("Show all (12)")

    summary.click()
    expect(rows.nth(11)).to_be_visible()
    summary.click()
    expect(rows.nth(11)).to_be_hidden()

    # The keyboard opens it too.
    summary.focus()
    page.keyboard.press("Enter")
    expect(rows.nth(11)).to_be_visible()
    page.keyboard.press("Space")
    expect(rows.nth(11)).to_be_hidden()
    assert_page_quiet(page)


def test_linking_and_unlinking_an_adaptation_refreshes_the_block_in_place(seed, authed_page, live_server):
    page = authed_page
    current = seed.item("Editions Adapt Source")
    seed.item("Editions Adapt Film Zq", "dvd")
    _open(page, live_server["url"], current)
    page.evaluate("window.__stay = 'same document'")

    expect(page.get_by_test_id("adaptation-row")).to_have_count(0)
    page.locator("#related-media-panel summary").click()
    search = page.locator("#related-media-panel input[type=search]")
    with page.expect_response(lambda r: "/search" in r.url and r.request.method == "GET"):
        search.press_sequentially("Adapt Film Zq")
    form = page.locator("#related-media-panel form", has_text="Link")
    expect(form).to_have_count(1)
    expect(page.locator(".htmx-added")).to_have_count(0)

    form.locator("select[name=link_type]").select_option("adaptation")
    with page.expect_response(lambda r: "/links" in r.url and r.request.method == "POST") as resp:
        form.get_by_role("button", name="Link").click()
    assert resp.value.status == 200
    row = page.get_by_test_id("adaptation-row")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("Editions Adapt Film Zq")
    unlink = page.get_by_role("button", name="Unlink")
    expect(unlink).to_have_count(1)
    expect(page.locator(".htmx-added")).to_have_count(0)

    with page.expect_response(lambda r: "/links/" in r.url and r.request.method == "DELETE") as resp:
        unlink.click()
    assert resp.value.status == 200
    expect(page.get_by_test_id("adaptation-row")).to_have_count(0)
    assert page.evaluate("window.__stay") == "same document"
    assert_page_quiet(page)


def test_moving_the_copy_updates_its_row_and_keeps_the_other_back_links(seed, authed_page, live_server):
    page = authed_page
    old = seed.location("Editions Move Old Shelf")
    new = seed.location("Editions Move New Shelf")
    current = seed.item("Editions Move Current", place=old)
    other = seed.item("Editions Move Other", "audiobook", place=old)
    seed.link(current, other)
    _open(page, live_server["url"], current, "?from=series")
    page.evaluate("window.__stay = 'same document'")

    places = page.locator("#edition-places")
    expect(places).to_be_visible()
    expect(places).to_have_text("Editions Move Old Shelf")
    link = page.locator('[data-testid=edition-row] a[href*="/item/"]')
    expect(link).to_have_attribute("href", f"/item/{other}?from=series")

    copy_id = _copy_id(live_server["data_dir"], current)
    with page.expect_response(lambda r: f"/copies/{copy_id}/edit" in r.url):
        page.get_by_test_id(f"edit-copy-{copy_id}").click()
    # The panel first: the old page has no .htmx-added either (G189).
    expect(page.get_by_test_id("save-copy")).to_be_visible()
    expect(page.locator(".htmx-added")).to_have_count(0)
    page.locator(f"#copy-location-{copy_id}").select_option(str(new))
    with page.expect_response(
        lambda r: r.url.endswith(f"/copies/{copy_id}") and r.request.method == "POST"
    ):
        page.get_by_test_id("save-copy").click()

    # htmx keeps the old `hidden` class a moment: wait for the span to show.
    expect(places).to_be_visible()
    expect(places).to_have_text("Editions Move New Shelf")
    expect(link).to_have_attribute("href", f"/item/{other}?from=series")
    assert page.evaluate("window.__stay") == "same document"
    assert_page_quiet(page)


def _copy_id(data_dir, item_id) -> int:
    conn = _connect(data_dir)
    try:
        return conn.execute(
            "SELECT id FROM item_copies WHERE item_id = ? AND deleted_at IS NULL", (item_id,)
        ).fetchone()["id"]
    finally:
        conn.close()


def test_a_second_unlink_during_a_held_one_is_dropped(seed, authed_page, live_server):
    page = authed_page
    current = seed.item("Editions Hold Current")
    first = seed.item("Editions Hold First", "audiobook")
    second = seed.item("Editions Hold Second", "ebook")
    seed.link(current, first)
    seed.link(current, second)
    _open(page, live_server["url"], current)
    expect(page.get_by_role("button", name="Unlink")).to_have_count(2)

    held: list = []
    calls: list = []

    def handler(route):
        if route.request.method != "DELETE":
            route.continue_()
            return
        calls.append(route.request.url)
        held.append([route, route.fetch()])

    page.route("**/api/related-media/items/*/links/*", handler)
    buttons = page.get_by_role("button", name="Unlink")
    buttons.nth(0).click()
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(50)
    assert held, "the first Unlink never reached the network"
    buttons.nth(1).click()
    page.wait_for_timeout(300)
    # hx-sync refused the second press before it was sent.
    assert len(calls) == 1

    for route, response in held:
        route.fulfill(response=response)
    held.clear()
    expect(page.get_by_role("button", name="Unlink")).to_have_count(1)
    expect(page.locator(".htmx-added")).to_have_count(0)

    page.unroute("**/api/related-media/items/*/links/*")
    with page.expect_response(lambda r: "/links/" in r.url and r.request.method == "DELETE") as resp:
        page.get_by_role("button", name="Unlink").click()
    assert resp.value.status == 200
    expect(page.get_by_role("button", name="Unlink")).to_have_count(0)
    assert_page_quiet(page)


@pytest.mark.parametrize("action", ["add", "save", "remove"])
def test_a_copy_change_during_a_held_unlink_is_kept(action, seed, authed_page, live_server):
    """The Unlink reply was built before the copy changed, so it must land first."""
    page = authed_page
    old = seed.location(f"Editions Late {action} Old")
    new = seed.location(f"Editions Late {action} New")
    current = seed.item("Editions Late Current", place=None if action == "add" else old)
    unlinked = seed.item("Editions Late Unlinked", "audiobook")
    seed.link(current, seed.item("Editions Late Kept", "ebook"))
    seed.link(current, unlinked)
    _open(page, live_server["url"], current)
    expect(page.get_by_test_id("edition-row")).to_have_count(3)

    if action == "add":
        page.locator("#item-copies select[name=location_id]").select_option(str(new))
    else:
        copy_id = _copy_id(live_server["data_dir"], current)
        page.get_by_test_id(f"edit-copy-{copy_id}").click()
        expect(page.get_by_test_id("save-copy")).to_be_visible()
        expect(page.locator(".htmx-added")).to_have_count(0)
        page.locator(f"#copy-location-{copy_id}").select_option(str(new))

    held: list = []
    writes: list = []
    page.on("request", lambda r: writes.append(r.url) if "/copies" in r.url and r.method != "GET" else None)
    page.on("dialog", lambda d: d.accept())
    page.route(f"**/links/{unlinked}*", lambda route: held.append((route, route.fetch())))
    page.locator(f'button[hx-delete*="/links/{unlinked}"]').click()
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(50)
    assert held, "Unlink never reached the network"

    page.get_by_test_id(f"{action}-copy").click()
    page.wait_for_timeout(500)
    sent_while_held = len(writes)
    route, reply = held[0]
    route.fulfill(response=reply)

    # The Unlink reply is in, then the copy change on top of it.
    expect(page.get_by_test_id("edition-row")).to_have_count(2)
    places = page.locator("#edition-places")
    expected = "" if action == "remove" else f"Editions Late {action} New"
    expect(places).to_have_text(expected)
    expect(page.get_by_test_id("add-copy")).to_be_visible()
    expect(page.locator(".htmx-added")).to_have_count(0)
    assert sent_while_held == 0
    assert len(writes) == 1
    assert _live_places(live_server["data_dir"], current) == ([] if action == "remove" else [new])

    page.reload()
    expect(page.get_by_test_id("edition-row")).to_have_count(2)
    expect(places).to_have_text(expected)
    assert_page_quiet(page)


def _live_places(data_dir, item_id) -> list[int]:
    conn = _connect(data_dir)
    try:
        return [row["location_id"] for row in conn.execute(
            "SELECT location_id FROM item_copies WHERE item_id = ? AND deleted_at IS NULL", (item_id,)
        )]
    finally:
        conn.close()


def test_an_item_with_no_other_edition_has_its_own_open_buttons(seed, authed_page, live_server):
    """Signed in, the account menu is a card of the same style, earlier on the page."""
    page = authed_page
    item = seed.item("Editions Alone", "ebook")
    addresses = {
        "komga_url": "http://komga:1", "komga_public_url": "https://komga.invalid/prefix",
        "romm_url": "http://romm:1", "romm_public_url": "https://romm.invalid/prefix",
    }
    conn = _connect(live_server["data_dir"])
    marks = ",".join("?" * len(addresses))
    before = [tuple(row) for row in conn.execute(
        f"SELECT key, value FROM settings WHERE key IN ({marks})", tuple(addresses)
    )]
    try:
        conn.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", addresses.items())
        conn.execute(
            "INSERT INTO komga_records (komga_id, item_id, library_id, kind)"
            " VALUES ('editions-book-1', ?, 'lib', 'comic')", (item,))
        conn.execute(
            "INSERT INTO romm_records (romm_id, item_id, platform_id)"
            " VALUES ('editions-rom-1', ?, 'p')", (item,))
        conn.commit()

        _open(page, live_server["url"], item)
        expect(page.get_by_test_id("edition-row")).to_have_count(0)
        for name, href in (
            ("Open in Komga", "https://komga.invalid/prefix/book/editions-book-1"),
            ("Open in RomM", "https://romm.invalid/prefix/rom/editions-rom-1"),
        ):
            button = page.get_by_role("link", name=name, exact=True)
            expect(button).to_have_count(1)
            expect(button).to_be_visible()
            expect(button).to_have_attribute("href", href)
        assert_page_quiet(page)
    finally:
        conn.execute("DELETE FROM komga_records WHERE item_id = ?", (item,))
        conn.execute("DELETE FROM romm_records WHERE item_id = ?", (item,))
        conn.execute(f"DELETE FROM settings WHERE key IN ({marks})", tuple(addresses))
        conn.executemany("INSERT INTO settings (key, value) VALUES (?, ?)", before)
        conn.commit()
        conn.close()


def test_audiobookshelf_link_opens_in_a_new_tab_safely(server_factory, browser):
    server = server_factory({
        "ABS_URL": "http://abs.invalid:13378",
        "ABS_PUBLIC_URL": "https://abs-public.invalid/library",
    })
    credentials = _run_setup_wizard(browser, server["url"])
    ctx = browser.new_context()
    page = attach_page_guard(ctx.new_page())
    try:
        page.goto(f"{server['url']}/login")
        page.fill("input[name=username]", credentials["username"])
        page.fill("input[name=password]", credentials["password"])
        page.click("button[type=submit]")
        page.wait_for_url(f"{server['url']}/", timeout=10_000)

        seeder = Seeder(server["data_dir"])
        current = seeder.item("Editions Abs Print")
        listen = seeder.item("Editions Abs Audio", "audiobook", abs_id="li_abs_test_1")
        seeder.link(current, listen)
        _open(page, server["url"], current)

        link = page.get_by_test_id("edition-open-audiobookshelf")
        expect(link).to_have_count(1)
        expect(link).to_have_attribute("href", "https://abs-public.invalid/library/item/li_abs_test_1")
        expect(link).to_have_attribute("target", "_blank")
        expect(link).to_have_attribute("rel", "noopener")
        assert_page_quiet(page)
    finally:
        ctx.close()
