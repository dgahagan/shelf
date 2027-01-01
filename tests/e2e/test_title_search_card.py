"""The card of a book in the title search, with Open Library's answers as recorded.

The server under test reaches no provider, so the page gets the real template,
filled from the fixtures of `tests/test_one_edition.py`.
"""

import json
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

from app.services import openlibrary
from tests.e2e.conftest import attach_page_guard, template_env

pytestmark = pytest.mark.e2e

FIXTURES = Path(__file__).parents[1] / "fixtures"
CONTRAST = (Path(__file__).parent / "contrast.js").read_text(encoding="utf-8")

# Everything in the results that sticks out of its card, or a card out of the page.
STICKS_OUT = """() => {
    const page = document.documentElement;
    const out = page.scrollWidth > page.clientWidth ? ['the page'] : [];
    for (const card of document.querySelectorAll('#title-search-results .space-y-2 > div')) {
        const box = card.getBoundingClientRect();
        if (box.right > page.clientWidth) out.push('a card');
        for (const el of card.querySelectorAll('*')) {
            const r = el.getBoundingClientRect();
            if (r.width && (r.left < box.left || r.right > box.right + 0.5 || r.bottom > box.bottom + 0.5))
                out.push(el.outerHTML.slice(0, 120));
        }
    }
    return out;
}"""


def _results():
    """Dune and Dune Messiah as recorded, and three made longer or emptier than they were."""
    def docs(name):
        text = (FIXTURES / f"openlibrary_search_{name}.json").read_text(encoding="utf-8")
        return {doc["title"]: doc for doc in json.loads(text)["docs"]}

    english, german = docs("en"), docs("de")
    long = english["Go Ask Alice"]
    long["title"] = "The Mirror Crack'd from Side to Side and Other Stories of St. Mary Mead"
    long["editions"]["docs"][0]["publisher"] = ["Donaudampfschifffahrtsgesellschaftsverlagsbuchhandlung " * 2]
    results = [openlibrary._search_result(doc) for doc in (
        english["Dune"], english["Dune Messiah"], german["Dune"], long, german["Der Wüstenplanet"])]
    for result in results:  # a picture of our own: a test asks no outside host
        result["cover_url"] = result["cover_url"] and "/static/icons/icon-192.png"
    return results


@pytest.fixture
def cards(live_server, browser, setup_admin):
    """Opens the Scan page at a width and in a theme, and searches there."""
    contexts = []

    def search(width, scheme, results=None, add="Add"):
        ctx = browser.new_context(viewport={"width": width, "height": 900}, color_scheme=scheme)
        contexts.append(ctx)
        pg = attach_page_guard(ctx.new_page())
        pg.goto(f"{live_server['url']}/login")
        pg.fill("input[name=username]", setup_admin["username"])
        pg.fill("input[name=password]", setup_admin["password"])
        pg.click("button[type=submit]")
        pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
        html = template_env().get_template("fragments/book_search_results.html").render(
            media_type="book", query="dune", results=results or _results())
        html = re.sub(r">\s*Add\s*</button>", f">{add}</button>", html)
        pg.route("**/api/title-search**", lambda route: route.fulfill(
            content_type="text/html; charset=utf-8", body=html))
        pg.goto(f"{live_server['url']}/scan")
        pg.locator("#title-search-input").press_sequentially("dune")
        found = pg.locator("#title-search-results .space-y-2 > div")
        expect(found).to_have_count(len(results or _results()))
        expect(pg.locator(".htmx-added")).to_have_count(0)
        return pg, found

    yield search
    for ctx in contexts:
        ctx.close()


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_card_names_one_edition_and_fits(cards, width, scheme):
    pg, found = cards(width, scheme)
    dune, messiah, german, long, bare = (found.nth(i) for i in range(5))
    expect(dune).to_contain_text("1978")
    expect(dune).to_contain_text("Berkley")
    expect(dune.get_by_test_id("search-work")).to_have_text("First published in 1965")
    expect(messiah.get_by_test_id("search-work")).to_have_text("First published in 1969")
    expect(german.locator("p").first).to_have_text("Der Wüstenplanet")
    expect(german.get_by_test_id("search-work")).to_have_text("Edition of Dune, first published in 1965")
    expect(long.get_by_test_id("search-work")).to_contain_text("first published in 1971")
    # Neither year nor publisher is known, and nothing stands in for them.
    expect(bare.get_by_test_id("search-work")).to_have_count(0)
    expect(bare.locator("p").nth(1)).to_have_text("")

    assert pg.evaluate(STICKS_OUT) == []
    for card in (dune, messiah, german):  # a publisher of ordinary length is read whole
        assert card.locator("p").nth(1).evaluate(
            "el => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight")
    for i in range(5):
        expect(found.nth(i).get_by_role("button", name="Add", exact=True)).to_be_visible()
        line = found.nth(i).get_by_test_id("search-work")
        if line.count():  # the year at its end is never cut off
            assert line.evaluate("el => el.scrollWidth <= el.clientWidth")
    found.last.scroll_into_view_if_needed()
    assert [row for row in pg.evaluate(CONTRAST)["failures"]
            if "First published" in row or "Edition of" in row] == []


@pytest.mark.parametrize("width", [390, 1280])
def test_a_title_takes_two_lines_and_no_more(cards, width):
    """With the button as wide as it is in German, where one line held 11 letters."""
    titles = ["Der Name der Rose", "God Emperor of Dune", "Children of Dune (Dune Chronicles, Book 3)",
              "The Mirror Crack'd from Side to Side and Other Stories of St. Mary Mead " * 2,
              "Donaudampfschifffahrtsgesellschaftskapitän" * 4]
    results = [{**_results()[0], "title": title, "edition_title": None} for title in titles]
    pg, found = cards(width, "light", results, "Hinzufügen")
    assert pg.evaluate(STICKS_OUT) == []
    lines = [found.nth(i).locator("p").first.evaluate("""el => {
        const line = parseFloat(getComputedStyle(el).lineHeight);
        return [Math.round(el.clientHeight / line), Math.round(el.scrollHeight / line)];
    }""") for i in range(len(titles))]
    assert all(shown <= 2 for shown, _ in lines), lines
    for shown, needed in lines[:2]:  # an ordinary title is read whole
        assert shown == needed, lines
    if width == 390:
        assert [shown for shown, _ in lines] == [2] * 5 and lines[3][1] > 2, lines
