"""Page through the local music list on a phone, with and without JavaScript."""

from contextlib import closing
import sqlite3
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize("javascript", [True, False], ids=["htmx", "plain-links"])
def test_page_past_250_and_back_with_the_keyboard(server_factory, browser, javascript):
    server = server_factory()
    url = server["url"]
    credentials = _run_setup_wizard(browser, url)
    with closing(sqlite3.connect(server["data_dir"] / "shelf.db")) as db:
        db.executemany("INSERT INTO items(title, authors, media_type) VALUES (?, 'One Band', 'cd')",
                       [(f"Album {i:03d}",) for i in range(1, 252)])
        db.commit()

    context = browser.new_context(viewport={"width": 375, "height": 800}, java_script_enabled=javascript)
    try:
        page = attach_page_guard(context.new_page())
        page.goto(f"{url}/login")
        page.fill("input[name=username]", credentials["username"])
        page.fill("input[name=password]", credentials["password"])
        page.click("button[type=submit]")
        page.wait_for_url(f"{url}/")
        page.goto(f"{url}/music?barcode=5050505050531")  # Local MusicBrainz stub.
        matches = page.locator("article").filter(has_text="Copper Orchard Hours")
        expect(matches).to_have_count(2)
        artist = page.locator("#music-artist")
        artist.fill("Unfinished artist")
        catalogue = page.locator("#music-catalogue")
        albums = catalogue.locator('a[href^="/music/item/"]')

        def turn(link, number, count):
            with page.expect_response(lambda r: urlsplit(r.url).path == "/music") as sent:
                link.press("Enter")
            assert sent.value.status == 200 and urlsplit(sent.value.url).query == f"page={number}"
            expect(catalogue.locator("#music-count")).to_have_text(count)
            expect(catalogue.get_by_role("heading", name="Your music")).to_be_focused()
            assert catalogue.evaluate("""el => {
                const box = el.getBoundingClientRect();
                return el.scrollWidth <= el.clientWidth && box.left >= 0 && box.right <= innerWidth;
            }""")
            if javascript:
                expect(artist).to_have_value("Unfinished artist")
                expect(matches).to_have_count(2)
            else:
                expect(page).to_have_url(f"{url}/music?page={number}#music-catalogue-title")
                expect(matches).to_have_count(0)

        expect(albums).to_have_count(250)
        expect(albums.last).to_contain_text("Album 250")
        turn(catalogue.get_by_role("link", name="Next").last, 2, "251 of 251")
        expect(albums).to_have_count(1)
        expect(albums.first).to_contain_text("Album 251")
        turn(catalogue.get_by_role("link", name="Previous").first, 1, "1–250 of 251")
        expect(albums).to_have_count(250)
        expect(albums.first).to_contain_text("Album 001")
        assert_page_clean(page)
    finally:
        context.close()
