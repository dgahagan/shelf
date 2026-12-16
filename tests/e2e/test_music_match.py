"""Review a pressing on an existing item against Shelf's local MusicBrainz stub."""

from contextlib import closing
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard, insert_item

pytestmark = pytest.mark.e2e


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
    expect(form.get_by_role("button")).to_be_visible()
    fits()
