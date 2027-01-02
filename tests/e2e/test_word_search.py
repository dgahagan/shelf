"""The Browse sort follows a search: best match while there is one, newest without (#347)."""

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import insert_item

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def books(live_server):
    insert_item(live_server["data_dir"], title="Wordprobe & Willow", media_type="book", isbn="9780009980114")
    insert_item(live_server["data_dir"], title="Willow Trees of the Wordprobe Valley", media_type="book", isbn="9780009980121")


@pytest.fixture
def browse(live_server, books, authed_page):
    authed_page.goto(f"{live_server['url']}/browse")
    authed_page.evaluate("() => { localStorage.removeItem('shelf-sort'); sessionStorage.removeItem('shelf-browse-qs'); }")
    authed_page.goto(f"{live_server['url']}/browse")
    yield authed_page
    authed_page.evaluate("() => { localStorage.removeItem('shelf-sort'); sessionStorage.removeItem('shelf-browse-qs'); }")


def _search(page, text):
    box = page.locator("[data-testid=search-input]:visible")
    with page.expect_response(lambda r: "/api/search" in r.url) as reply:
        box.click()
        box.press("ControlOrMeta+a")
        box.press_sequentially(text) if text else box.press("Delete")
    return reply.value.url


@pytest.mark.firefox
def test_a_search_is_ranked_and_clearing_it_goes_back(browse):
    sort = browse.locator("select[name=sort]")
    expect(sort).to_have_value("newest")
    expect(sort.locator("option[value=best]")).to_be_disabled()

    assert "sort=best" in _search(browse, "wordprobe and willow")
    expect(sort).to_have_value("best")
    expect(browse.locator("#item-grid")).to_contain_text(re.compile("Wordprobe & Willow.*Willow Trees", re.S))
    expect(browse).to_have_url(re.compile(r"\?q=[^&]*$"))  # the default for a search stays out of the address
    browse.reload()
    expect(sort).to_have_value("best")

    assert "sort=newest" in _search(browse, "")
    expect(sort).to_have_value("newest")
    expect(browse).to_have_url(re.compile(r"/browse$"))


def test_most_recent_picked_during_a_search_stays(browse):
    sort = browse.locator("select[name=sort]")
    _search(browse, "wordprobe")
    expect(sort).to_have_value("best")
    with browse.expect_response(lambda r: "/api/search" in r.url):
        sort.select_option("newest")
    expect(browse).to_have_url(re.compile("sort=newest"))
    chip = browse.get_by_text("Sort: Most Recent")
    expect(chip).to_be_visible()
    assert "sort=newest" in _search(browse, "wordprobe willow")
    browse.reload()
    expect(sort).to_have_value("newest")


@pytest.mark.parametrize("device_sort", ["newest", "title_asc"])
def test_clear_all_brings_the_ranking_back(browse, device_sort):
    sort = browse.locator("select[name=sort]")
    if device_sort != "newest":
        with browse.expect_response(lambda r: "/api/search" in r.url):
            sort.select_option(device_sort)
    _search(browse, "wordprobe")
    if device_sort == "newest":
        with browse.expect_response(lambda r: "/api/search" in r.url):
            sort.select_option("newest")
        expect(browse).to_have_url(re.compile("sort=newest"))
    with browse.expect_response(lambda r: "/api/search" in r.url):
        browse.locator("button:visible", has_text="Clear all").first.click()
    expect(sort).to_have_value("newest")
    assert "sort=best" in _search(browse, "wordprobe and willow")
    expect(sort).to_have_value("best")


@pytest.mark.parametrize("width", [1280, 390])
def test_the_search_chip_clears_the_results_too(browse, width):
    """The chip stands outside the search box."""
    browse.set_viewport_size({"width": width, "height": 800})
    media_type = browse.locator("select[name=media_type_filter]")
    if width == 1280:
        with browse.expect_response(lambda r: "/api/search" in r.url):
            media_type.select_option("book")
    _search(browse, "wordprobe valley")
    expect(browse.locator("#item-grid")).not_to_contain_text("Wordprobe & Willow")
    chip = browse.locator("span", has_text=re.compile("^Search: ")).locator("visible=true").last
    with browse.expect_response(lambda r: "/api/search" in r.url) as reply:
        chip.locator("xpath=following-sibling::button").click()
    assert "wordprobe" not in reply.value.url and "sort=best" not in reply.value.url
    if width == 1280:
        assert "media_type_filter=book" in reply.value.url  # the other filters stay
    expect(browse.locator("#item-grid")).to_contain_text("Wordprobe & Willow")
    expect(browse.locator("[data-testid=search-input]:visible")).to_have_value("")
    expect(browse).not_to_have_url(re.compile("q="))


def _press_clear_all(page):
    with page.expect_response(lambda r: "/api/search" in r.url):
        page.locator("button:visible", has_text="Clear all").first.click()


@pytest.mark.parametrize("way", ["reload", "back", "home"])
def test_a_cleared_sort_is_no_chosen_one_after_leaving_the_page(browse, way):
    """The address names newest then, or the device's own sort would come back."""
    sort = browse.locator("select[name=sort]")
    with browse.expect_response(lambda r: "/api/search" in r.url):
        sort.select_option("title_asc")
    _search(browse, "wordprobe")
    _press_clear_all(browse)
    expect(browse).to_have_url(re.compile("sort=newest"))
    if way == "reload":
        browse.reload()
    else:
        base = browse.url.split("/browse")[0]
        browse.goto(f"{base}/")
        browse.go_back() if way == "back" else browse.goto(f"{base}/browse")
    browse.wait_for_load_state("networkidle")
    expect(sort).to_have_value("newest")
    assert "sort=best" in _search(browse, "wordprobe and willow")
    expect(sort).to_have_value("best")
    # A sort picked from now on counts as chosen again, also after a reload.
    with browse.expect_response(lambda r: "/api/search" in r.url):
        sort.select_option("newest")
    expect(browse).to_have_url(re.compile("sort=newest"))
    browse.reload()
    browse.wait_for_load_state("networkidle")
    assert "sort=newest" in _search(browse, "wordprobe valley")


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("clear", ["chip", "clear all"])
@pytest.mark.firefox
def test_the_same_word_pasted_after_a_clear_searches_again(browse, width, clear):
    """`keyup changed` still knew the word, and a paste with the mouse has no key."""
    browse.set_viewport_size({"width": width, "height": 800})
    _search(browse, "wordprobe valley")
    grid = browse.locator("#item-grid")
    expect(grid).not_to_contain_text("Wordprobe & Willow")
    if clear == "clear all":
        _press_clear_all(browse)
    else:
        chip = browse.locator("span", has_text=re.compile("^Search: ")).locator("visible=true").last
        with browse.expect_response(lambda r: "/api/search" in r.url):
            chip.locator("xpath=following-sibling::button").click()
    expect(grid).to_contain_text("Wordprobe & Willow")

    browse.locator("[data-testid=search-input]:visible").click()
    with browse.expect_response(lambda r: "/api/search" in r.url) as reply:
        browse.keyboard.insert_text("wordprobe valley")  # one input event and no key, as a paste
    assert "q=wordprobe" in reply.value.url
    expect(grid).not_to_contain_text("Wordprobe & Willow")


def test_newest_named_in_the_address_stays(browse):
    browse.goto(browse.url.split("?")[0] + "?sort=newest")
    assert "sort=newest" in _search(browse, "wordprobe")
    expect(browse.locator("select[name=sort]")).to_have_value("newest")
    expect(browse).to_have_url(re.compile("sort=newest"))


def test_a_chosen_sort_is_kept_by_a_search(browse):
    sort = browse.locator("select[name=sort]")
    with browse.expect_response(lambda r: "/api/search" in r.url):
        sort.select_option("title_asc")
    assert "sort=title_asc" in _search(browse, "wordprobe")
    expect(sort).to_have_value("title_asc")
    assert "sort=title_asc" in _search(browse, "")


@pytest.mark.parametrize("reload", [False, True])
def test_best_match_leaves_the_device_sort_alone(browse, reload):
    sort = browse.locator("select[name=sort]")
    with browse.expect_response(lambda r: "/api/search" in r.url):
        sort.select_option("title_asc")
    _search(browse, "wordprobe")
    with browse.expect_response(lambda r: "/api/search" in r.url and "sort=best" in r.url):
        sort.select_option("best")
    assert browse.evaluate("localStorage.getItem('shelf-sort')") == "title_asc"
    if reload:
        expect(browse).to_have_url(re.compile("sort=best"))
        browse.reload()
        expect(sort).to_have_value("best")
    assert "sort=title_asc" in _search(browse, "")
    expect(sort).to_have_value("title_asc")


def test_close_matches_come_and_go_with_the_typing(browse):
    close = browse.get_by_test_id("close-matches")
    _search(browse, "wordprobe zebra willow")
    expect(close.get_by_role("link")).to_have_text(["Wordprobe & Willow", "Willow Trees of the Wordprobe Valley"])
    _search(browse, "wordprobe willow")
    expect(close).to_have_count(0)
    _search(browse, "wordprobe zebra willow")
    close.get_by_role("link", name="Wordprobe & Willow").click()
    expect(browse.get_by_role("heading", name="Wordprobe & Willow")).to_be_visible()
