"""E2E: a barcode scanned while the cursor is in a field of a card or a form on Scan
(scan-queue.js). It is the next scan, the field gets its own text back, and nothing
is added by the Enter that the scanner sends."""
import re

import pytest
from playwright.sync_api import expect

from tests.e2e.test_scan_magazine import _code

pytestmark = pytest.mark.e2e

ISBN = "9780306406157"
UPC = "078073003501"
MINE = "Taken as a new scan. The field you were in is unchanged."
CARD = "#scan-results [data-scan-status=periodical_confirm]"


@pytest.fixture
def scan_page(live_server, authed_page):
    """Open Scan; `sent` has the barcodes that went out and every other write."""
    pg, sent = authed_page, []

    def open_page(path="/scan", width=1280, magazine=False):
        pg.set_viewport_size({"width": width, "height": 900})
        pg.goto(live_server["url"] + path)
        if magazine:
            pg.fill("#isbn-input", _code())
            pg.press("#isbn-input", "Enter")
            expect(pg.locator(CARD)).to_have_count(1)
            expect(pg.locator(".htmx-added")).to_have_count(0)

        def answer(route):
            if route.request.method != "POST":
                return route.continue_()
            path, body = route.request.url.split("?")[0], route.request.post_data or ""
            code = re.search(r"(?:^|&)isbn=([^&]*)", body)
            sent.append(code[1] if path.endswith("/api/scan") and code else path.rsplit("/api/", 1)[1])
            return route.fulfill(content_type="text/html",
                                 body='<div class="scan-result" data-scan-status="added">ok</div>')
        pg.route(re.compile(r"/api/(scan|items/manual|periodicals/)"), answer)
        return pg, sent

    return open_page


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("name, held", [
    ("volume", "12"), ("issue_number", ""), ("cover_date_label", "May 2024"), ("issue_date", "2024-05-03"),
    ("publication_title", "My Journal"), ("publication_issn", "1234-5679")])
def test_a_scan_in_a_magazine_card_is_the_next_scan(scan_page, width, name, held):
    pg, sent = scan_page(width=width, magazine=True)
    field = pg.locator(CARD).locator(f"[name={name}]")
    field.fill(held)
    field.focus()
    pg.keyboard.type(ISBN)
    pg.keyboard.press("Enter")
    pg.keyboard.press("Enter")  # many scanners send CR and LF
    expect(pg.locator("#toast-container")).to_contain_text(MINE)
    expect(pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    expect(pg.locator(CARD)).to_have_count(1)
    expect(field).to_have_value(held)
    expect(pg.locator("#isbn-input")).to_be_focused()
    assert sent == [ISBN]
    assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_a_scan_that_replaces_selected_text_gives_it_back(scan_page):
    pg, sent = scan_page(magazine=True)
    field = pg.locator(CARD).locator("[name=volume]")
    field.fill("12")
    field.press("Control+a")
    code = _code()
    pg.keyboard.type(code)
    pg.keyboard.press("Enter")
    expect(field).to_have_value("12")
    expect(pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    assert sent == [code]


@pytest.mark.parametrize("code", [ISBN, UPC, "0306406152", "080442957X", "SHF-000012"])
def test_what_was_typed_just_before_the_scan_stays(scan_page, code):
    """Also where both together are a code by chance, as 10 and 0306406152 are."""
    pg, sent = scan_page(magazine=True)
    field = pg.locator(CARD).locator("[name=volume]")
    field.click()
    pg.keyboard.type("10")
    pg.wait_for_timeout(300)
    pg.keyboard.type(code)
    pg.keyboard.press("Enter")
    expect(field).to_have_value("10")
    expect(pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    assert sent == [code]


@pytest.mark.parametrize("name, text", [
    ("volume", "12"), ("issue_number", "20270101"), ("issue_number", "9780306406158"),
    ("issue_number", "2027010112"), ("cover_date_label", "2023/2024")])
def test_enter_in_a_field_does_not_add_the_magazine(scan_page, name, text):
    """The text stays, and the page says why nothing happened."""
    pg, sent = scan_page(magazine=True)
    field = pg.locator(CARD).locator(f"[name={name}]")
    field.click()
    pg.keyboard.type(text)
    pg.keyboard.press("Enter")
    expect(pg.locator("#toast-container")).to_contain_text("Not added yet. Press Add confirmed issue")
    expect(field).to_have_value(text)
    expect(field).to_be_focused()
    assert sent == []
    pg.locator(CARD).locator("[name=publication_title]").fill("My Journal")
    pg.locator(CARD).get_by_role("button", name="Add confirmed issue").click()
    expect(pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    assert sent == ["periodicals/confirm"]


def test_a_scan_in_the_search_of_a_magazine_card(scan_page):
    pg, sent = scan_page(magazine=True)
    pg.locator(CARD).locator("summary").click()
    field = pg.locator(CARD).locator("[name=q]")
    field.click()
    pg.keyboard.type(ISBN)
    pg.keyboard.press("Enter")
    expect(pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    expect(field).to_have_value("")
    assert sent == [ISBN]


@pytest.mark.parametrize("kind, where", [
    ("book", "#manual-media-type >> xpath=ancestor::form >> [name=title]"),
    ("book", "#manual-media-type >> xpath=ancestor::form >> [name=authors]"),
    ("book", "[x-model=copyQuery]"),
    ("magazine", "form[data-issue-form] [name=volume]"),
    ("magazine", "form[data-issue-form] [name=theme]"),
    ("book", "#default-tags")])
def test_a_scan_in_the_form_by_hand_and_in_the_tags(scan_page, kind, where):
    pg, sent = scan_page("/scan?add=manual")
    if kind == "magazine":
        pg.select_option("#manual-media-type", "magazine")
    field = pg.locator(where).first
    field.fill("Dune")
    field.focus()
    pg.keyboard.press("End")
    pg.keyboard.type(ISBN)
    pg.keyboard.press("Enter")
    expect(pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    expect(field).to_have_value("Dune")
    assert sent == [ISBN]


def test_enter_still_saves_the_form_by_hand(scan_page):
    """And its own barcode field keeps a code that is scanned there."""
    pg, sent = scan_page("/scan?add=manual")
    pg.fill("#manual-isbn", "")
    pg.locator("#manual-isbn").focus()
    pg.keyboard.type(ISBN)
    pg.keyboard.press("Enter")
    expect(pg.locator("#manual-isbn")).to_have_value(ISBN)
    title = pg.locator("#manual-media-type >> xpath=ancestor::form >> [name=title]")
    title.click()
    pg.keyboard.type("1984")
    pg.keyboard.press("Enter")
    expect(pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    assert sent == ["items/manual"]


@pytest.mark.parametrize("where", ["#default-tags", "#fill-start-name"])
def test_a_scan_in_a_field_of_shelf_fill(scan_page, where):
    """Without a shelf the page refuses the scan. The code is then in the barcode field."""
    pg, sent = scan_page("/shelf-fill", width=390)
    field = pg.locator(where)
    field.fill("Attic")
    field.focus()
    pg.keyboard.press("End")
    pg.keyboard.type(ISBN)
    pg.keyboard.press("Enter")
    expect(pg.locator("#shelf-fill-barcode")).to_have_value(ISBN)
    expect(pg.locator("#shelf-fill-barcode")).to_be_focused()
    expect(field).to_have_value("Attic")
    assert sent == []


@pytest.mark.parametrize("title", ["Apollo-123456", "lot-202612", "shf-000012"])
def test_a_title_that_only_looks_like_a_copy_label_is_a_title(scan_page, title):
    pg, sent = scan_page("/scan?add=manual")
    field = pg.locator("#manual-media-type >> xpath=ancestor::form >> [name=title]")
    field.click()
    pg.keyboard.type(title)
    pg.keyboard.press("Enter")
    expect(pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    assert sent == ["items/manual"]


def test_a_number_that_only_ends_in_a_code_is_left_whole(scan_page):
    """Its check digit is wrong, but the last twelve digits are a UPC-A by chance."""
    pg, sent = scan_page(magazine=True)
    field = pg.locator(CARD).locator("[name=volume]")
    field.click()
    pg.keyboard.type("9780000118003")
    pg.keyboard.press("Enter")
    expect(pg.locator("#toast-container")).to_contain_text("Not added yet. Press Add confirmed issue")
    expect(field).to_have_value("9780000118003")
    assert sent == []
