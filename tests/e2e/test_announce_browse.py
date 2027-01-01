"""E2E: sign-in, Browse, the scan modes and Store Mode with a screen reader.

Names, states and focus, and what the live regions say. How speech is recorded, and
what that proves, is explained in test_announce.py. The library is shared with other
files, so each test searches for a word that only its own books have.
"""
import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _wait_held, assert_page_clean, insert_item
from tests.e2e.test_announce import _RECORD, _heard, _hears, _hears_nothing, _record, _wait_until_heard
from tests.e2e.test_announce import _spoken as _spoken
from tests.e2e.test_store_pwa import _login

pytestmark = pytest.mark.e2e


def _seed(live_server, word, *isbns, **kwargs):
    return [insert_item(live_server["data_dir"], title=f"{word} Volume {n}", isbn=isbn, **kwargs)
            for n, isbn in enumerate(isbns, start=1)]


@pytest.fixture
def browse(live_server, authed_page):
    """Open Browse with a query, and wait until it is quiet."""
    def go(query=""):
        # Not over the page of the shortcut hint, a toast of the first visit.
        authed_page.context.add_init_script("localStorage.setItem('shelf-shortcuts-seen', '1')")
        _record(authed_page)
        authed_page.goto(f"{live_server['url']}/browse{query}")
        authed_page.wait_for_load_state("networkidle")
        _hears_nothing(authed_page)
        return authed_page
    return go


def _search(pg):
    return pg.get_by_role("searchbox", name="Search", exact=True)


# --- Sign in ---

def test_a_wrong_password_is_the_description_of_the_focused_field(live_server, page):
    page.goto(f"{live_server['url']}/login")
    expect(page.get_by_role("main")).to_be_visible()
    expect(page.get_by_label("Username")).to_have_accessible_description("")
    page.get_by_label("Username").fill("nobody")
    page.get_by_label("Password").fill("wrong-password")
    with page.expect_navigation():
        page.keyboard.press("Enter")
    field = page.get_by_role("textbox", name="Username")
    expect(field).to_be_focused()
    expect(field).to_have_accessible_description("Invalid username or password")
    expect(field).to_have_attribute("aria-invalid", "true")
    expect(page.get_by_label("Password")).to_have_attribute("aria-invalid", "true")


# --- Filters ---

def test_a_filter_keeps_its_name_after_a_choice(live_server, authed_page, browse):
    _seed(live_server, "Quillnamed", "9781710008210")
    pg = browse()
    pg.locator("button[aria-controls=filter-panel]").click()
    for name in ("Type", "Location", "Owned", "Lent Out", "Status", "Rating", "Source", "Sort"):
        expect(pg.get_by_role("combobox", name=name, exact=True)).to_be_visible()
    for name, value in (("Type", "book"), ("Owned", "1")):
        control = pg.get_by_role("combobox", name=name, exact=True)
        with pg.expect_response("**/api/search*"):
            control.select_option(value)
        expect(pg.locator(f"[data-remove-filter='{control.get_attribute('name')}']")).to_be_visible()
        expect(pg.get_by_role("combobox", name=name, exact=True)).to_have_value(value)
    expect(_search(pg)).to_be_visible()


def test_the_bulk_edit_fields_have_names(live_server, authed_page, browse):
    _seed(live_server, "Quillbulk", "9781710008227")
    pg = browse("?q=Quillbulk")
    pg.get_by_role("button", name="Select", exact=True).click()
    pg.get_by_role("button", name="Select All", exact=True).click()
    bar = pg.get_by_role("group", name="Actions")
    for name in ("Location", "Type", "Status", "Wishlist"):
        expect(bar.get_by_role("combobox", name=name, exact=True)).to_be_visible()


# --- The number of results ---

def test_a_search_says_how_many_once_the_typing_stops(live_server, authed_page, browse):
    _seed(live_server, "Quillcount", "9781710008234", "9781710008241")
    pg = browse()
    # Slower than the search waits, so each key sends one.
    _search(pg).press_sequentially("Quillcount", delay=400)
    _hears(pg, ("polite", "2 items"))
    _search(pg).press_sequentially(" Volume 1")
    _hears(pg, ("polite", "1 item"))
    _search(pg).press_sequentially("zzz")
    _hears(pg, ("polite", "No items match your filters"))
    expect(_search(pg)).to_be_focused()


def test_a_filter_says_how_many_and_a_restored_one_does_not(live_server, authed_page, browse):
    _seed(live_server, "Quillfilter", "9781710008258")
    pg = browse("?q=Quillfilter")
    pg.locator("button[aria-controls=filter-panel]").click()
    pg.get_by_role("combobox", name="Owned", exact=True).select_option("1")
    _hears(pg, ("polite", "1 item"))
    # A bare Browse sends the last search again by itself.
    with pg.expect_response("**/api/search*"):
        pg.goto(f"{live_server['url']}/browse")
    expect(pg.locator("[data-remove-filter='q']")).to_be_visible()
    _hears_nothing(pg)


# --- Filter pills ---

def test_a_pill_says_its_filter_and_hands_the_focus_on(live_server, authed_page, browse):
    _seed(live_server, "Quillpill", "9781710008265")
    pg = browse("?q=Quillpill&media_type_filter=book&owned=1")
    pg.get_by_role("button", name="Remove filter: Type: Book", exact=True).press("Enter")
    expect(pg.get_by_role("button", name="Remove filter: Owned", exact=True)).to_be_focused()
    _hears(pg, ("polite", "1 item"))
    # The last in the row: the one before it.
    pg.keyboard.press("Enter")
    expect(pg.get_by_role("button", name="Remove filter: Search: Quillpill", exact=True)).to_be_focused()
    pg.keyboard.press("Enter")
    expect(_search(pg)).to_be_focused()
    expect(_search(pg)).to_have_value("")


def test_clear_all_goes_to_the_search_field_and_a_mouse_does_not(live_server, authed_page, browse):
    _seed(live_server, "Quillclear", "9781710008272")
    pg = browse("?q=Quillclear")
    pg.get_by_role("button", name="Clear all", exact=True).press("Enter")
    expect(_search(pg)).to_be_focused()

    pg.goto(f"{live_server['url']}/browse?q=Quillclear")
    pg.wait_for_load_state("networkidle")
    pill = pg.get_by_role("button", name="Remove filter: Search: Quillclear", exact=True)
    pill.click()
    expect(pill).to_have_count(0)
    pg.wait_for_timeout(300)
    expect(_search(pg)).not_to_be_focused()


# --- Views, cards and rows ---

def test_the_view_buttons_say_which_is_chosen(live_server, authed_page, browse):
    _seed(live_server, "Quillview", "9781710008289")
    pg = browse("?q=Quillview")
    grid = pg.get_by_role("button", name="Grid view")
    rows = pg.get_by_role("button", name="List view")
    expect(grid).to_have_attribute("aria-pressed", "true")
    expect(rows).to_have_attribute("aria-pressed", "false")
    rows.press("Enter")
    expect(rows).to_have_attribute("aria-pressed", "true")
    expect(grid).to_have_attribute("aria-pressed", "false")
    expect(pg.get_by_role("columnheader").first).to_be_visible()
    # The state says it. It was no search, so no number.
    _hears_nothing(pg)
    expect(pg.get_by_role("columnheader", name="Cover", exact=True)).to_be_visible()
    pg.get_by_role("button", name="Select", exact=True).click()
    expect(pg.get_by_role("columnheader", name="Select", exact=True)).to_be_visible()


@pytest.mark.parametrize("cover", [None, "static/icons/icon-192.png"], ids=["no cover", "cover"])
def test_a_card_says_its_title_once_and_the_status(live_server, authed_page, browse, cover):
    word = "Quillcard" if cover else "Quillbare"
    long_title = f"{word} " + "and the very long road home " * 3
    insert_item(live_server["data_dir"], title=long_title.strip(), authors="Ann Quillwright", cover_path=cover,
                reading_status="reading", isbn="9781710008296" if cover else "9781710008302",
                created_at="2020-01-01 00:00:00")
    pg = browse(f"?q={word}")
    expect(pg.locator("#item-grid [data-item-id]")).to_have_accessible_name(f"{long_title.strip()} Status: Reading")


@pytest.mark.parametrize("view", ["Grid view", "List view"])
def test_select_mode_says_how_many_and_names_the_chosen(live_server, authed_page, browse, view):
    word = "Quillselect" + view[:4].lower()
    isbns = ("9781710008319", "9781710008326") if view == "Grid view" else ("9781710008333", "9781710008340")
    _seed(live_server, word, *isbns, created_at="2020-01-01 00:00:00")
    pg = browse(f"?q={word}")
    pg.get_by_role("button", name=view).click()
    pg.get_by_role("button", name="Select", exact=True).press("Enter")
    _hears(pg, ("polite", "0 selected"))
    pg.get_by_role("link", name=f"{word} Volume 1", exact=True).press("Enter")
    _hears(pg, ("polite", "1 selected"))
    chosen = pg.get_by_role("link", name=f"Selected {word} Volume 1", exact=True)
    expect(chosen).to_be_focused()
    expect(pg.get_by_role("link", name=f"{word} Volume 2", exact=True)).to_be_visible()
    pg.get_by_role("button", name="Select All", exact=True).press("Enter")
    _hears(pg, ("polite", "2 selected"))


# --- Scan modes ---

def test_the_scan_mode_is_a_state_and_is_said_when_it_is_remembered(live_server, authed_page):
    pg = authed_page
    _record(pg)
    pg.goto(f"{live_server['url']}/scan")
    pg.wait_for_load_state("networkidle")
    add = pg.get_by_role("button", name="Add", exact=True).and_(pg.locator("[aria-pressed]"))
    lend = pg.get_by_role("button", name="Lend", exact=True)
    expect(add).to_have_attribute("aria-pressed", "true")
    expect(lend).to_have_attribute("aria-pressed", "false")
    _hears_nothing(pg)
    lend.press("Enter")
    expect(lend).to_be_focused()
    expect(lend).to_have_attribute("aria-pressed", "true")
    expect(add).to_have_attribute("aria-pressed", "false")

    pg.reload()
    expect(pg.get_by_role("textbox", name="Barcode", exact=True)).to_be_focused()
    _hears(pg, ("polite", "Lend Items"))
    pg.evaluate("localStorage.removeItem('shelf_scan_mode')")


def test_the_barcode_field_has_its_name_before_the_scripts_run(live_server, authed_page):
    """The focus is in it at once, and Alpine starts later."""
    html = authed_page.request.get(f"{live_server['url']}/scan").text()
    label = re.search(r'<label for="isbn-input".*?</label>', html, re.S).group(0)
    assert re.sub(r"<[^>]*>", "", label).strip() == "ISBN / UPC"


# --- Store Mode ---

@pytest.fixture
def store(live_server, browser, setup_admin):
    ctx = browser.new_context()
    ctx.add_init_script(_RECORD)
    pg = _login(live_server, ctx, setup_admin)

    def go():
        pg.goto(f"{live_server['url']}/store")
        expect(pg.get_by_test_id("status-line")).to_contain_text("cached", timeout=10_000)
        _hears_nothing(pg)
        return pg
    yield go
    assert_page_clean(pg)
    ctx.close()


def test_store_mode_says_how_many_titles_match(live_server, store):
    _seed(live_server, "Quillstore", *("97817100083%02d" % n for n in (57, 64, 71, 88, 95)))
    _seed(live_server, "Quillstore", *("97817100084%02d" % n for n in (1, 18, 25, 32, 49, 56, 63)))
    pg = store()
    search = pg.get_by_test_id("title-search")
    # Slower than the list is drawn, so it is drawn at each key.
    search.press_sequentially("quillstore", delay=300)
    expect(pg.get_by_test_id("title-search-note")).to_have_text("and 2 more")
    _hears(pg, ("polite", "12 items"))
    search.press_sequentially(" 7")
    _hears(pg, ("polite", "1 item"))
    search.fill("quillnowhere")
    _hears(pg, ("polite", "No title on this device matches. Check the spelling."))
    search.fill("")
    _hears_nothing(pg)


def test_store_mode_says_a_new_isbn_once_when_the_answer_comes_at_once(live_server, store):
    pg = store()
    code = "9781710008470"
    pg.route("**/api/store/queue", lambda route: route.fulfill(json=_saved(code)))
    pg.fill("#isbn-input", code)
    pg.get_by_test_id("check-button").click()
    _wait_until_heard(pg, 1)
    pg.wait_for_timeout(700)  # longer than the card waits for the answer
    assert _heard(pg) == [("polite", f"ON WISHLIST. ISBN {code}. Just added to your wishlist.")]
    expect(pg.locator("#verdict-note")).to_have_text("Just added to your wishlist.")
    # Checked again, it was there before.
    pg.fill("#isbn-input", code)
    pg.get_by_test_id("check-button").click()
    _wait_until_heard(pg, 2)
    assert _heard(pg)[1] == ("polite", f"ON WISHLIST. ISBN {code}")


def test_store_mode_does_not_call_an_older_wish_new(live_server, store):
    """Somebody else wished for it since this device fetched its list."""
    pg = store()
    code = "9781710008487"
    pg.route("**/api/store/queue", lambda route: route.fulfill(json=_saved(code, status="duplicate")))
    pg.fill("#isbn-input", code)
    pg.get_by_test_id("check-button").click()
    _wait_until_heard(pg, 1)
    assert _heard(pg) == [("polite", f"ON WISHLIST. ISBN {code}")]


def test_store_mode_says_a_new_isbn_before_a_late_answer(live_server, store):
    pg = store()
    code = "9781710008470"
    held = []
    pg.route("**/api/store/queue", lambda route: held.append(route))
    pg.fill("#isbn-input", code)
    pg.get_by_test_id("check-button").click()
    _wait_until_heard(pg, 1)
    [(_, text)] = _heard(pg)
    assert text.startswith(f"NOT IN LIBRARY. ISBN {code}.")
    held[0].fulfill(json=_saved(code))
    _wait_until_heard(pg, 2)
    assert [text for _, text in _heard(pg)][1:] == ["ON WISHLIST. Just added to your wishlist."]


def _saved(code, status="wishlisted"):
    return {"results": [{"code": code, "isbn": code, "status": status, "owned": False, "title": f"ISBN {code}"}]}


def test_an_older_store_script_still_says_that_nothing_matches(live_server, store):
    """The page keeps the mark that the previous store.js relies on; the new one takes it off."""
    pg = store()
    html = pg.request.get(f"{live_server['url']}/store").text()
    assert re.search(r'id="title-search-note"[^>]*data-announce="status"', html)
    assert pg.get_by_test_id("title-search-note").get_attribute("data-announce") is None


@pytest.mark.parametrize("late", [False, True])
def test_store_mode_asks_the_server_before_it_says_in_trash(live_server, store, late):
    """The item was restored after the page was opened. A late answer is said as well."""
    pg = store()
    code = "5010000000059"
    pg.wait_for_load_state("networkidle")
    lists, held = [{"items": [], "trashed": [code]}], []

    def answer(route):
        held.append(route)
        if not (late and len(held) == 2):
            route.fulfill(json={"generated_at": "2026-12-31T00:00:00Z", "count": 0, "barcodes": True, **lists[-1]})

    pg.route("**/api/store/data", answer)
    pg.evaluate("window.dispatchEvent(new Event('online'))")  # asks for the list again
    _wait_held(pg, held)
    pg.wait_for_load_state("networkidle")
    lists.append({"items": [{"title": "Quillback", "authors": None, "owned": True, "kind": "DVD", "codes": [code]}],
                  "trashed": []})
    pg.fill("#isbn-input", code)
    pg.get_by_test_id("check-button").click()
    _wait_until_heard(pg, 1)
    if late:
        assert _heard(pg)[0][1].startswith("IN TRASH.")
        held[1].fulfill(json={"generated_at": "2026-12-31T00:00:00Z", "count": 1, "barcodes": True, **lists[-1]})
        _wait_until_heard(pg, 2)
    pg.wait_for_timeout(700)  # longer than the card waits for the answer
    assert _heard(pg)[-1] == ("polite", "OWNED. Quillback. DVD")
    assert len(_heard(pg)) == (2 if late else 1)
