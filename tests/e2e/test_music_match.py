"""Review a pressing on an existing item against Shelf's local MusicBrainz stub."""

from contextlib import closing
import gettext
from pathlib import Path
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard, insert_item, template_env

pytestmark = pytest.mark.e2e

APP_DIR = Path(__file__).resolve().parents[2] / "app"


def test_review_cancel_then_attach_selected_fields(server_factory, browser):
    server = server_factory()
    url = server["url"]
    credentials = _run_setup_wizard(browser, url)
    with closing(sqlite3.connect(server["data_dir"] / "shelf.db")) as db:
        item = db.execute(
            "INSERT INTO items (title, authors, media_type, upc) VALUES (?, ?, 'cd', ?)",
            ("Local title", "Local artist", "5050505050531"),
        ).lastrowid
        db.commit()

    context = browser.new_context(viewport={"width": 375, "height": 800})
    try:
        page = attach_page_guard(context.new_page())
        page.goto(f"{url}/login")
        page.fill("input[name=username]", credentials["username"])
        page.fill("input[name=password]", credentials["password"])
        page.click("button[type=submit]")
        page.wait_for_url(f"{url}/")
        item_url = f"{url}/music/item/{item}"
        page.goto(f"{url}/browse")
        page.locator(f'a[data-item-id="{item}"]').click()
        page.locator(f'a[href="/music/item/{item}"]').click()
        page.wait_for_url(item_url)

        def preview_cd():
            page.get_by_text("Match MusicBrainz release", exact=True).click()
            page.get_by_label("Release title").fill("")
            page.get_by_label("Artist", exact=True).fill("")
            page.get_by_role("button", name="Search MusicBrainz").click()
            results = page.locator("article").filter(has_text="Copper Orchard Hours")
            expect(results).to_have_count(2)
            results.filter(has_text="CD · US").get_by_role("button", name="Review").click()
            listing = page.locator("summary").filter(has_text="Track listing")
            expect(listing).to_have_text("Medium 1 · CD · Track listing (1)")
            listing.click()
            expect(page.get_by_text("1. Lantern Song", exact=True)).to_be_visible()
            expect(page.locator('input[value="title"]')).not_to_be_checked()
            page.locator('input[value="authors"]').check()

        preview_cd()
        page.get_by_role("link", name="Cancel", exact=True).click()
        page.wait_for_url(item_url)
        expect(page.get_by_text("Local artist", exact=True)).to_be_visible()
        expect(page.get_by_text("Match MusicBrainz release", exact=True)).to_be_visible()
        preview_cd()
        page.get_by_role("button", name="Save", exact=True).click()
        page.wait_for_url(item_url)
        expect(page.locator("h1")).to_have_text("Local title")
        expect(page.get_by_text("The Quiet Ferrymen", exact=True)).to_be_visible()
        expect(page.get_by_text("Lantern Song", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="Refresh metadata")).to_be_visible()
        expect(page.get_by_text("Match MusicBrainz release")).to_have_count(0)
        assert_page_clean(page)
    finally:
        context.close()


@pytest.mark.parametrize("locale, heading, review, instruction", [
    ("de", "MusicBrainz-Veröffentlichung zuordnen", "Prüfen", "Wähle nur die Katalogfelder"),
    ("it", "Abbina un’uscita di MusicBrainz", "Esamina", "Seleziona solo i campi"),
    ("zh-CN", "匹配 MusicBrainz 发行版", "核对", "请仅勾选"),
])
@pytest.mark.parametrize("width", [320, 390])
def test_translated_review_fits_phone(live_server, authed_page, locale, heading, review, instruction, width):
    item = insert_item(live_server["data_dir"], title=f"Local CD {locale} {width}", media_type="cd")
    page = authed_page
    page.set_viewport_size({"width": width, "height": 800})
    page.set_extra_http_headers({"Accept-Language": locale})
    page.goto(f"{live_server['url']}/music/item/{item}")
    summary = page.get_by_text(heading, exact=True)
    panel = page.locator("details").filter(has=summary)

    def fits():
        expect(summary).to_be_visible()
        assert panel.evaluate("""el => {
            const box = el.getBoundingClientRect();
            return box.left >= 0 && box.right <= window.innerWidth && el.scrollWidth <= el.clientWidth;
        }""")

    summary.press("Enter")
    panel.locator('input[name="q"]').fill("")
    panel.locator('input[name="barcode"]').fill("5050505050531")
    fits()
    panel.get_by_role("button").press("Enter")
    cd = panel.locator("article").filter(has_text="CD · US")
    button = cd.get_by_role("button", name=review, exact=True)
    expect(button).to_be_visible()
    fits()
    button.press("Enter")
    form = panel.locator('form[action$="/match/save"]')
    expect(form.get_by_text(instruction)).to_be_visible()
    expect(form.locator('input[value="title"]')).not_to_be_checked()
    buttons = form.get_by_role("button")
    expect(buttons).to_have_count(2)  # Tick all boxes, Save
    for i in range(2):
        expect(buttons.nth(i)).to_be_visible()
    fits()


# ── The address after a refused form ────────────────────────────────────────

GONE = "c0de0000-0000-4000-8000-00000000dead"  # the stub knows no such release


def bind_release(data_dir, item, release_id=GONE):
    with closing(sqlite3.connect(data_dir / "shelf.db")) as db:
        db.execute("INSERT INTO music_releases (item_id, musicbrainz_release_id) VALUES (?, ?)",
                   (item, release_id))
        db.commit()


def assert_reload_is_a_get(page, address, refusal):
    """A refused form left the page at `address`, so a reload is an ordinary GET."""
    expect(refusal).to_be_visible()
    assert page.url == address
    with page.expect_request(lambda r: r.is_navigation_request()) as sent:
        page.reload()
    assert (sent.value.method, sent.value.url) == ("GET", address)
    expect(page.locator("h1")).to_be_visible()
    expect(refusal).to_have_count(0)


def test_after_a_refused_refresh_a_reload_does_not_send_it_again(live_server, authed_page):
    page = authed_page
    item = insert_item(live_server["data_dir"], title="Refused refresh", media_type="cd")
    bind_release(live_server["data_dir"], item)
    page.goto(f"{live_server['url']}/music/item/{item}")
    with page.expect_navigation():
        page.get_by_role("button", name="Refresh metadata").click()
    refusal = page.get_by_test_id("music-refusal")
    expect(refusal).to_have_text("MusicBrainz has no release with this id.")
    expect(page.locator("h1")).to_have_text("Refused refresh")
    assert_reload_is_a_get(page, f"{live_server['url']}/music/item/{item}", refusal)


def test_after_a_refused_match_a_reload_does_not_send_it_again(live_server, authed_page):
    page = authed_page
    item = insert_item(live_server["data_dir"], title="Refused match", media_type="cd")
    page.goto(f"{live_server['url']}/music/item/{item}")
    page.get_by_text("Match MusicBrainz release", exact=True).click()
    panel = page.locator('form[action$="/match"]')
    for name in ("q", "artist", "barcode", "catalog_number"):
        panel.locator(f'input[name="{name}"]').fill("")
    with page.expect_navigation():
        panel.get_by_role("button", name="Search MusicBrainz").click()
    refusal = page.get_by_test_id("music-refusal")
    expect(refusal).to_have_text("Choose a release or enter a search term.")
    expect(page.locator("h1")).to_have_text("Refused match")
    assert_reload_is_a_get(page, f"{live_server['url']}/music/item/{item}", refusal)


def refuse_an_add(page, base_url, data_dir):
    """Search, choose a location that is then deleted, and press **Add release**.
    Answers the address of the search."""
    with closing(sqlite3.connect(data_dir / "shelf.db")) as db:
        shelf = db.execute("INSERT INTO locations (name) VALUES ('Short-lived shelf')").lastrowid
        db.commit()
    page.goto(f"{base_url}/music")
    page.fill("#music-barcode", "5050505050531")
    with page.expect_navigation():
        page.get_by_role("button", name="Search MusicBrainz").click()
    search = page.url
    card = page.locator("article").filter(has_text="CD · 1999")
    card.locator("select[name=location_id]").select_option(str(shelf))
    with closing(sqlite3.connect(data_dir / "shelf.db")) as db:
        db.execute("DELETE FROM locations WHERE id = ?", (shelf,))
        db.commit()
    with page.expect_navigation():
        card.get_by_role("button", name="Add release").click()
    return search


def test_after_a_refused_add_reload_and_back_are_safe(live_server, authed_page):
    page = authed_page
    search = refuse_an_add(page, live_server["url"], live_server["data_dir"])
    refusal = page.get_by_test_id("music-error")
    expect(refusal).to_have_text("Selected location no longer exists")
    expect(page.locator("article")).to_have_count(0)
    assert_reload_is_a_get(page, f"{live_server['url']}/music", refusal)
    page.go_back()
    assert page.url == search
    expect(page.locator("article")).to_have_count(2)


def test_a_refused_add_is_on_the_screen_of_a_phone(live_server, authed_page):
    """The page opens at its top, so the reason must stand above the search form."""
    page = authed_page
    page.set_viewport_size({"width": 320, "height": 640})
    refuse_an_add(page, live_server["url"], live_server["data_dir"])
    refusal = page.get_by_test_id("music-error")
    expect(refusal).to_have_text("Selected location no longer exists")
    expect(refusal).to_be_in_viewport(ratio=1)


def test_a_refused_discogs_choice_says_why_on_the_items_page(live_server, authed_page):
    """The server has no Discogs token, so it lists no pressing: the panel's
    answer is routed, and the form in it reaches the real route."""
    page = authed_page
    item = insert_item(live_server["data_dir"], title="Refused pressing", media_type="cd")
    bind_release(live_server["data_dir"], item, "a-release-of-its-own")
    address = f"{live_server['url']}/music/item/{item}"
    form = (f'<section id="discogs-panel"><form method="post" action="/api/music/items/{item}/discogs/select">'
            '<input type="hidden" name="release_id" value="123"><button type="submit">Use this pressing</button>'
            "</form></section>")
    panel = f"**/api/music/items/{item}/discogs"
    page.route(panel, lambda route: route.fulfill(content_type="text/html", body=form))
    page.goto(address)
    with page.expect_navigation():
        page.get_by_role("button", name="Use this pressing").click()
    refusal = page.get_by_test_id("music-refusal")
    expect(refusal).to_have_text("Discogs is not configured")
    expect(page.locator("h1")).to_have_text("Refused pressing")
    assert_reload_is_a_get(page, address, refusal)


def _discogs_results(item, lang):
    """The answer of a Discogs search, from the real fragment."""
    env = template_env()
    if lang != "en":
        words = gettext.translation("messages", APP_DIR / "locales", languages=[lang])
        env.globals["_"] = lambda text, **values: words.gettext(text) % values if values else words.gettext(text)
    env.globals.setdefault("base_path", "")
    found = [{"title": title, "release_date": "1979", "country": "Germany", "label": "EUROPA",
              "catalog_number": "115 713.2", "format_summary": "CD, Album, Reissue", "barcodes": ["743212"],
              "discogs_url": "https://www.discogs.com/release/1", "discogs_release_id": n}
             for n, title in enumerate(("Die drei Fragezeichen - Folge 1: … und der Super-Papagei", "W" * 80, "Kid A"), 1)]
    return env.get_template("fragments/music_discogs.html").render(
        item={"id": item}, can_edit=True, configured=True, selected_id=None, selected_release=None,
        error=None, fields={}, results=found)


@pytest.mark.parametrize("lang, locale", [("en", "en-US"), ("de", "de-DE")])
def test_a_discogs_title_has_room_beside_its_button(live_server, setup_admin, browser, lang, locale):
    item = insert_item(live_server["data_dir"], title="Disc", media_type="cd")
    bind_release(live_server["data_dir"], item, f"a-release-of-its-own-{lang}")
    context = browser.new_context(locale=locale)
    try:
        page = attach_page_guard(context.new_page())
        page.goto(f"{live_server['url']}/login")
        page.fill("input[name=username]", setup_admin["username"])
        page.fill("input[name=password]", setup_admin["password"])
        page.click("button[type=submit]")
        page.wait_for_url(f"{live_server['url']}/")
        body = _discogs_results(item, lang)
        page.route(f"**/api/music/items/{item}/discogs", lambda route: route.fulfill(content_type="text/html", body=body))
        page.goto(f"{live_server['url']}/music/item/{item}")
        pick = page.locator('form[action$="/discogs/select"]')
        expect(pick).to_have_count(3)
        expect(pick.first).to_contain_text("Use this pressing" if lang == "en" else "Diese Pressung")
        for width in (320, 390, 640, 768, 1024, 1280):
            page.set_viewport_size({"width": width, "height": 800})
            rows = pick.evaluate_all("""forms => forms.map(form => {
                const text = form.previousElementSibling, row = form.parentElement.getBoundingClientRect();
                const at = form.getBoundingClientRect();
                return {cut: text.scrollWidth - text.clientWidth, wide: text.clientWidth,
                        inside: at.left >= row.left && at.right <= row.right && at.bottom <= row.bottom};
            })""")
            assert all(r["cut"] <= 0 and r["wide"] >= 180 and r["inside"] for r in rows), (width, rows)
            assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0, width
        assert_page_clean(page)
    finally:
        context.close()


@pytest.fixture
def unmatched_cd(live_server):
    """Without a barcode and gone afterwards: test_scan_music.py scans this release's
    barcode on the same server and must find nothing."""
    item = insert_item(live_server["data_dir"], title="Local title", authors="Local artist", media_type="cd")
    yield item
    with closing(sqlite3.connect(live_server["data_dir"] / "shelf.db")) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("DELETE FROM items WHERE id = ?", (item,))


def test_tick_all_then_save(live_server, authed_page, unmatched_cd):
    page, item = authed_page, unmatched_cd
    page.goto(f"{live_server['url']}/music/item/{item}")
    page.get_by_text("Match MusicBrainz release", exact=True).click()
    page.get_by_label("Release title").fill("")
    page.get_by_label("Artist", exact=True).fill("")
    page.locator('input[name="barcode"]').fill("5050505050531")
    page.get_by_role("button", name="Search MusicBrainz").click()
    results = page.locator("article").filter(has_text="Copper Orchard Hours")
    results.filter(has_text="CD · US").get_by_role("button", name="Review").click()
    boxes = page.locator('input[type=checkbox][name="fields"]')
    expect(boxes.first).to_be_visible()
    assert boxes.count() > 1
    for i in range(boxes.count()):
        expect(boxes.nth(i)).not_to_be_checked()
    page.get_by_role("button", name="Tick all boxes").click()
    for i in range(boxes.count()):
        expect(boxes.nth(i)).to_be_checked()
    page.get_by_role("button", name="Save", exact=True).click()
    page.wait_for_url(f"{live_server['url']}/music/item/{item}")
    expect(page.locator("h1")).to_have_text("Copper Orchard Hours")
    expect(page.get_by_text("The Quiet Ferrymen", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Refresh metadata")).to_be_visible()
    expect(page.get_by_test_id("music-refusal")).to_have_count(0)
    assert_page_clean(page)
