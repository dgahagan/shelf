"""The edit form checks the player limits before it is sent, so a wrong pair costs nothing typed."""
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, insert_item

pytestmark = pytest.mark.e2e

WRONG = "The minimum number of players is above the maximum. Nothing was saved."


def _stored(live_server, item_id):
    with sqlite3.connect(str(live_server["data_dir"] / "shelf.db")) as db:
        return db.execute("SELECT media_type, min_players, max_players, notes FROM items WHERE id = ?",
                          (item_id,)).fetchone()


@pytest.fixture
def form(live_server, authed_page):
    """Open the edit form of a new item; every save that leaves the page is recorded."""
    page = authed_page
    page.saves = []

    def open_form(**values):
        values = {"title": "Pair Check", "media_type": "board_game"} | values
        page.item_id = insert_item(live_server["data_dir"], **values)
        page.goto(f"{live_server['url']}/item/{page.item_id}/edit")
        page.on("request", lambda r: page.saves.append(r.url) if r.method == "POST" and
                r.url.split("?")[0].endswith(f"/api/items/{page.item_id}") else None)
        return page
    return open_form


def _press(page, how):
    if how == "enter":
        page.locator("#title").press("Enter")
    else:
        page.get_by_test_id("save-btn").click()


def _assert_held_back(page):
    """The browser stopped the save, and points at the maximum with our sentence."""
    limit = page.locator("#max_players")
    expect(limit).to_be_focused()
    assert limit.evaluate("e => e.validationMessage") == WRONG
    assert page.saves == [] and page.url.endswith(f"/item/{page.item_id}/edit")


def _assert_saved(live_server, page, *stored):
    page.wait_for_url(f"{live_server['url']}/item/{page.item_id}")
    assert len(page.saves) == 1
    assert _stored(live_server, page.item_id) == stored
    assert_page_clean(page)


@pytest.mark.parametrize("how", ["click", "enter"])
@pytest.mark.parametrize("field, value, saved", [("min_players", "3", (3, 4)), ("max_players", "6", (5, 6)),
                                                 ("max_players", "", (5, None))])
def test_a_wrong_pair_keeps_what_was_typed_until_one_is_corrected(live_server, form, how, field, value, saved):
    page = form()
    page.locator("#notes").fill("Typed with care")
    page.locator("#min_players").fill("5")
    page.locator("#max_players").fill("4")
    _press(page, how)
    _assert_held_back(page)
    expect(page.locator("#notes")).to_have_value("Typed with care")
    page.locator(f"#{field}").fill(value)
    assert page.locator("#max_players").evaluate("e => e.validationMessage") == ""
    _press(page, how)
    _assert_saved(live_server, page, "board_game", *saved, "Typed with care")


@pytest.mark.parametrize("how", ["click", "enter"])
@pytest.mark.parametrize("pressed_before", [False, True])
def test_a_wrong_pair_that_another_type_hides_does_not_stop_the_save(live_server, form, how, pressed_before):
    page = form()
    page.locator("#notes").fill("Typed with care")
    page.locator("#min_players").fill("5")
    page.locator("#max_players").fill("4")
    if pressed_before:
        _press(page, how)
        _assert_held_back(page)
    page.locator("#media_type").select_option("book")
    expect(page.locator("#max_players")).to_be_hidden()
    _press(page, how)
    _assert_saved(live_server, page, "book", None, None, "Typed with care")


def test_a_wrong_pair_that_stays_in_sight_is_held_back_for_every_type(live_server, form):
    page = form(min_players=2, max_players=4)
    page.locator("#min_players").fill("5")
    page.locator("#media_type").select_option("book")
    _press(page, "click")
    _assert_held_back(page)
    page.locator("#min_players").fill("2")
    _press(page, "click")
    _assert_saved(live_server, page, "book", 2, 4, None)


def test_a_wrong_pair_that_came_without_an_input_event_is_held_back(form):
    """As when the browser's Back fills the fields again."""
    page = form()
    page.evaluate("""() => { document.querySelector('#min_players').value = '5';
                             document.querySelector('#max_players').value = '4'; }""")
    _press(page, "click")
    _assert_held_back(page)


def test_a_pair_that_was_wrong_before_does_not_stop_another_edit(live_server, form):
    page = form(min_players=5, max_players=4)
    page.locator("#notes").fill("Typed with care")
    _press(page, "click")
    _assert_saved(live_server, page, "board_game", 5, 4, "Typed with care")
