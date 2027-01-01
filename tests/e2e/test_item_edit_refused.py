"""E2E: a refused save of the edit form costs nothing that was typed.

htmx sends the form. A refusal is a message above Save, on the same page, and a save
leads to the item. What each refusal says is in tests/test_item_edit_answer.py. The
message place works as on the Settings cards (`data-keep-edits`).
"""
import contextlib
import random
import re
import sqlite3
import uuid
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from app.services.isbn import isbn10_to_isbn13
from tests.e2e.conftest import _CONSOLE_ERRORS_ATTR, _SERVER_ERRORS_ATTR, _wait_held
from tests.e2e.test_page_owner import (
    IMAGE, REFUSED, SIGNED_OUT, _item_rows, _posts, _press_again_in_the_fade, _seed, _sql,
)
from tests.e2e.test_page_owner import go as go
from tests.e2e.test_page_owner import left_behind as left_behind
from tests.e2e.test_page_owner import second_library as second_library
from tests.e2e.test_page_owner import second_person as second_person
from tests.e2e.test_page_owner import signed_in as signed_in
from tests.e2e.test_refused_presses import _expect_toasts, _toasts
from tests.e2e.test_settings import TWO_FRAMES, _hidden

pytestmark = pytest.mark.e2e

BAD_ISBN = "That ISBN's check digit doesn't add up — correct it or clear the field. Nothing else you typed was saved."
BAD_UPC = "That UPC / EAN isn't a valid retail barcode — correct it or clear the field. Nothing was saved."
ROLE_GONE = ("Your role in this library no longer allows this. "
             "Nothing was saved, but what you typed is still on this page.")
NOTE = "A long note.\n" + "Typed with care, and only here. " * 40


def _isbns():
    """A valid ISBN that no other test uses, and the same one with a wrong check digit."""
    good = isbn10_to_isbn13(f"{random.randrange(10 ** 9):09d}0")
    return good, good[:-1] + str((int(good[-1]) + 1) % 10)


@pytest.fixture
def edit(live_server, go):
    """edit(query) -> the edit page of a new book, with its id and the save's path on it."""
    def open_(query=""):
        _, [item] = _seed(live_server, "Book")
        page = go(f"/item/{item}/edit{query}")
        page.evaluate("window.__samePage = true")
        page.item, page.path = item, f"/api/items/{item}"
        return page
    return open_


def _is_save(page, address):
    return urlsplit(address).path == page.path


def _save(page):
    """Press Save and wait for the answer."""
    with page.expect_response(lambda r: _is_save(page, r.url)) as answer:
        page.get_by_test_id("save-btn").click()
    page.evaluate(TWO_FRAMES)
    return answer.value


def _save_and_land(live_server, page):
    with page.expect_navigation(url=f"{live_server['url']}/item/{page.item}"):
        page.get_by_test_id("save-btn").click()


def _choose_cover(page):
    page.locator('#item-edit-form input[name="cover"]').set_input_files(IMAGE)


def _chosen_cover(page):
    return page.locator('#item-edit-form input[name="cover"]').evaluate("el => Array.from(el.files, f => f.name)")


def _change(server, statement, *args):
    with contextlib.closing(sqlite3.connect(str(server["data_dir"] / "shelf.db"))) as conn, conn:
        conn.execute(statement, args)


def _hold(page, address):
    """Keep the POSTs to `address`: the list gets their routes."""
    held = []
    page.route(address, lambda route: held.append(route) if route.request.method == "POST" else route.fallback())
    return held


@pytest.mark.firefox
def test_a_refused_save_keeps_the_text_and_the_cover_until_one_goes_through(live_server, edit):
    page = edit()
    good, bad = _isbns()
    title, before, url = f"Typed {uuid.uuid4().hex[:8]}", _item_rows(live_server, page.item), page.url
    typed = {"#title": title, "#notes": NOTE, "#isbn": bad}
    for field, value in typed.items():
        page.locator(field).fill(value)
    _choose_cover(page)
    assert _save(page).status == 200
    expect(page.locator("#item-edit-message").get_by_role("alert")).to_have_text(BAD_ISBN)
    for field, value in typed.items():
        expect(page.locator(field)).to_have_value(value)
    assert _chosen_cover(page) == [IMAGE.name]
    assert page.url == url and page.evaluate("window.__samePage") is True
    assert _item_rows(live_server, page.item) == before

    page.locator("#isbn").fill(good)
    _save_and_land(live_server, page)
    [[stored_title, notes, isbn, cover]] = _sql(
        live_server, "SELECT title, notes, isbn, cover_path FROM items WHERE id = ?", page.item)
    assert (stored_title, notes.split(), isbn) == (title, NOTE.split(), good)
    assert (live_server["data_dir"] / cover).stat().st_size > 0


def _refusal_at_the_edge(page, edge):
    """Put Save at one edge of the free part of the window, press Enter on it, and say
    where the message and Save stand after the refusal."""
    save = page.locator("#item-edit-save")
    save.focus()
    place = save.evaluate(
        """(s, edge) => {
            document.body.style.paddingBottom = '100vh';  // room to scroll Save up to the bar
            const bar = document.querySelector('[data-top-bar]').getBoundingClientRect().bottom;
            const r = s.getBoundingClientRect();
            window.scrollBy(0, edge === 'bottom' ? r.bottom - innerHeight : r.top - bar);
            const now = s.getBoundingClientRect();
            return edge === 'bottom' ? innerHeight - now.bottom : now.top - bar;
        }""", edge)
    assert abs(place) < 2, place
    with page.expect_response(lambda r: _is_save(page, r.url)):
        page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    page.evaluate(TWO_FRAMES)
    expect(page.locator("#item-edit-message").get_by_role("alert")).to_have_text(BAD_ISBN)
    expect(save).to_be_focused()
    return save.evaluate(
        """s => {
            const m = document.querySelector('#item-edit-message [role="alert"]').getBoundingClientRect();
            const bar = document.querySelector('[data-top-bar]').getBoundingClientRect();
            return {bar: bar.bottom, top: m.top, save: s.getBoundingClientRect().bottom, height: innerHeight};
        }""")


@pytest.mark.parametrize("edge", ["bottom", "top"])
@pytest.mark.parametrize("width,height", [(390, 844), (1280, 800)], ids=["phone", "desktop"])
def test_a_refusal_at_the_window_edge_shows_whole_with_save(edit, width, height, edge):
    """The second message takes the place of the first, so Save does not move, and the
    message could stand under the bar."""
    page = edit()
    page.set_viewport_size({"width": width, "height": height})
    page.locator("#isbn").fill(_isbns()[1])
    seen = {n: _refusal_at_the_edge(page, edge) for n in ("first", "second")}
    assert not _hidden(seen), _hidden(seen)


@pytest.mark.parametrize("query, old", [("", BAD_ISBN), ("?error=invalid_upc", BAD_UPC)],
                         ids=["htmx refusal", "plain refusal"])
def test_an_old_message_goes_when_the_next_save_starts(live_server, edit, query, old):
    """Also after a save whose item page loads slowly, or not at all. Save works again then."""
    page = edit(query)
    good, bad = _isbns()
    messages = page.get_by_test_id("edit-error")
    page.locator("#isbn").fill(bad)
    if not query:
        _save(page)
    expect(messages).to_have_text([old])

    held = _hold(page, re.compile(rf"{page.path}\?"))
    page.get_by_test_id("save-btn").click()
    _wait_held(page, held)
    # A page whose own load is held cannot be read, and the read has no time limit.
    assert not held[0].request.is_navigation_request()
    assert messages.count() == 0
    held[0].continue_()
    expect(messages).to_have_text([BAD_ISBN])
    page.unroute(re.compile(rf"{page.path}\?"))

    # Playwright cannot read a page while its next load is held, so the page counts then.
    page.evaluate("""() => document.addEventListener('htmx:afterRequest', () => setTimeout(() => {
        window.__whileLoading = document.querySelectorAll('[data-testid="edit-error"]').length;
    }, 200), {once: true})""")
    item_page, loads = f"{live_server['url']}/item/{page.item}", []
    page.route(item_page, lambda route: loads.append(route))
    page.locator("#isbn").fill(good)
    page.get_by_test_id("save-btn").click()
    _wait_held(page, loads)
    page.wait_for_timeout(500)
    loads[0].fulfill(status=204)  # stops the load and leaves the old page
    page.wait_for_timeout(300)
    page.unroute(item_page)
    assert page.evaluate("window.__whileLoading") == 0
    assert messages.count() == 0
    stored = "SELECT isbn, notes FROM items WHERE id = ?"
    assert _sql(live_server, stored, page.item) == [(good, None)]

    page.locator("#notes").fill("Typed on the old page")
    _save_and_land(live_server, page)
    assert _sql(live_server, stored, page.item) == [(good, "Typed on the old page")]


def test_a_field_filled_in_by_a_save_can_be_cleared_on_the_old_page(live_server, edit):
    """The save went through, and the load of the item page was stopped. The form was drawn
    with empty Notes and no rating, and both blanks now mean "clear it"."""
    page = edit()
    item_page, loads = f"{live_server['url']}/item/{page.item}", []
    stored = ("SELECT notes, (SELECT max(rating) FROM user_item_state WHERE item_id = items.id), publisher"
              " FROM items WHERE id = ?")
    page.locator("#notes").fill("First draft")
    page.locator('#item-edit-form [name="rating"]').select_option(index=3)
    page.route(item_page, lambda route: loads.append(route))
    page.get_by_test_id("save-btn").click()
    _wait_held(page, loads)
    loads[0].fulfill(status=204)  # stops the load and leaves the old page
    page.wait_for_timeout(300)
    page.unroute(item_page)
    [[notes, rating, _]] = _sql(live_server, stored, page.item)
    assert notes == "First draft" and rating

    # Filled in elsewhere meanwhile: this form never showed it, so its blank drops nothing.
    _change(live_server, "UPDATE items SET publisher = 'Ace' WHERE id = ?", page.item)
    page.locator("#notes").fill("")
    page.locator('#item-edit-form [name="rating"]').select_option(index=0)
    _save_and_land(live_server, page)
    assert _sql(live_server, stored, page.item) == [(None, None, "Ace")]


@pytest.mark.parametrize("width", [390, 1280])
def test_a_long_title_in_trash_does_not_widen_the_page(live_server, edit, width):
    page = edit()
    good, _ = _isbns()
    _, [other] = _seed(live_server, "Book")
    _change(live_server, "UPDATE items SET title = ?, isbn = ?, deleted_at = '2026-12-01 10:00:00' WHERE id = ?",
         "W" * 180, good, other)
    page.set_viewport_size({"width": width, "height": 800})
    page.locator("#isbn").fill(good)
    _save(page)
    expect(page.get_by_test_id("edit-error")).to_contain_text("W" * 180)
    assert page.evaluate("document.documentElement.scrollWidth") <= width


def test_a_form_left_behind_keeps_everything_and_saves_once_it_is_its_own_again(live_server, edit, left_behind):
    leave, come_back, sentence = left_behind
    page = edit()
    page.locator("#notes").fill(NOTE)
    _choose_cover(page)
    before, url = _item_rows(live_server, page.item), page.url
    leave(page)
    sent = _posts(page)
    status = 409 if sentence == REFUSED else 401
    assert _save(page).status == status
    assert _toasts(page) == [[sentence, "bg-shelf-error"]]
    expect(page.locator("#notes")).to_have_value(NOTE)
    assert _chosen_cover(page) == [IMAGE.name]
    assert page.url == url and page.evaluate("window.__samePage") is True
    [error] = getattr(page, _CONSOLE_ERRORS_ATTR)
    assert str(status) in error and getattr(page, _SERVER_ERRORS_ATTR) == []
    assert _item_rows(live_server, page.item) == before

    come_back(page)
    _save_and_land(live_server, page)
    assert sent == [page.path] * 2  # and no /api/page-check
    [[notes, cover]] = _sql(live_server, "SELECT notes, cover_path FROM items WHERE id = ?", page.item)
    assert notes.split() == NOTE.split() and cover


def test_a_repeated_save_while_signed_out_renews_the_message(edit):
    page = edit()
    page.context.clear_cookies()

    def press():  # not _save: the page's clock is stopped, and no frame comes
        with page.expect_response(lambda r: _is_save(page, r.url)):
            page.get_by_test_id("save-btn").click()

    _press_again_in_the_fade(page, press, SIGNED_OUT)
    assert page.evaluate("window.__samePage") is True


def test_a_save_after_the_role_was_taken_away_keeps_everything(live_server, signed_in, second_person):
    """The answer would lead away, to Home. A role given back lets the same form go through."""
    _, [item] = _seed(live_server, "Book")
    page = signed_in(live_server, second_person)
    page.goto(f"{live_server['url']}/item/{item}/edit")
    page.wait_for_load_state("networkidle")
    page.evaluate("window.__samePage = true")
    page.item, page.path = item, f"/api/items/{item}"
    page.locator("#notes").fill(NOTE)
    _choose_cover(page)
    before, url = _item_rows(live_server, page.item), page.url
    me = second_person["id"]
    [[role]] = _sql(live_server, "SELECT role FROM household_members WHERE user_id = ?", me)
    _change(live_server, "UPDATE household_members SET role = 'viewer' WHERE user_id = ?", me)
    for _ in range(2):
        assert _save(page).status == 403
        # The second press renews the message.
        assert _toasts(page) == [[ROLE_GONE, "bg-shelf-error"]]
        expect(page.locator("#notes")).to_have_value(NOTE)
        assert _chosen_cover(page) == [IMAGE.name]
        assert page.url == url and page.evaluate("window.__samePage") is True
        assert _item_rows(live_server, page.item) == before
    _change(live_server, "UPDATE household_members SET role = ? WHERE user_id = ?", role, me)
    _save_and_land(live_server, page)


@pytest.mark.parametrize("first", ["save", "cover"])
def test_a_save_and_a_cover_from_a_url_do_not_cancel_each_other(live_server, edit, first):
    page = edit()
    page.locator("#notes").fill("Typed with care")
    page.locator("#edit-cover-url").fill("https://covers.invalid/cover.jpg")
    cancelled = []
    page.on("requestfailed", lambda r: cancelled.append(r.url))
    saves, covers = _hold(page, re.compile(rf"{page.path}\?")), _hold(page, f"**{page.path}/cover-url")
    presses = [(page.get_by_test_id("save-btn"), saves), (page.get_by_test_id("edit-cover-url-submit"), covers)]
    for button, held in presses if first == "save" else reversed(presses):
        button.click()
        _wait_held(page, held)
        assert not held[0].request.is_navigation_request()
    page.wait_for_timeout(250)
    assert cancelled == []
    covers[0].fulfill(status=200, body="")
    with page.expect_navigation(url=f"{live_server['url']}/item/{page.item}"):
        saves[0].continue_()
    assert _sql(live_server, "SELECT notes FROM items WHERE id = ?", page.item) == [("Typed with care",)]


def test_player_limits_in_the_wrong_order_send_nothing(edit):
    """The browser holds the save back before htmx sees it."""
    page = edit()
    page.locator("#media_type").select_option("board_game")
    page.locator("#min_players").fill("5")
    page.locator("#max_players").fill("4")
    sent = _posts(page)
    page.get_by_test_id("save-btn").click()
    expect(page.locator("#max_players")).to_be_focused()
    page.wait_for_timeout(250)
    assert sent == []
    expect(page.locator("#item-edit-message")).to_be_empty()


def test_a_change_on_a_series_page_after_the_role_was_taken_away_stays_there(live_server, signed_in, second_person):
    """Its tags and default location are sent by htmx too, and the answer would lead Home."""
    word, [item] = _seed(live_server, "Book")
    _change(live_server, "UPDATE items SET series_name = ? WHERE id = ?", word, item)
    page = signed_in(live_server, second_person)
    page.goto(f"{live_server['url']}/series/{word}")
    page.wait_for_load_state("networkidle")
    page.evaluate("window.__samePage = true")
    _change(live_server, "UPDATE household_members SET role = 'viewer' WHERE user_id = ?", second_person["id"])
    url, field = page.url, page.locator("#series-tags input[name=name]")
    field.fill("Fantasy")
    with page.expect_response(lambda r: r.url.endswith("/tags")) as answer:
        field.press("Enter")
    assert answer.value.status == 403
    page.evaluate(TWO_FRAMES)
    assert _toasts(page) == [[ROLE_GONE, "bg-shelf-error"]]
    expect(field).to_have_value("Fantasy")
    assert page.url == url and page.evaluate("window.__samePage") is True


def test_restore_after_the_role_was_taken_away_keeps_trash_open(live_server, signed_in, second_person):
    """The page lists what is in Trash, and the answer would lead Home without a word."""
    _, [item] = _seed(live_server, "Book")
    _change(live_server, "UPDATE items SET deleted_at = datetime('now') WHERE id = ?", item)
    page = signed_in(live_server, second_person)
    page.goto(f"{live_server['url']}/trash")
    page.wait_for_load_state("networkidle")
    page.evaluate("window.__samePage = true")
    _change(live_server, "UPDATE household_members SET role = 'viewer' WHERE user_id = ?", second_person["id"])
    url, restore = page.url, page.get_by_test_id(f"trash-restore-item-{item}")
    with page.expect_response(lambda r: r.url.endswith("/restore")) as answer:
        restore.click()
    assert answer.value.status == 403
    page.evaluate(TWO_FRAMES)
    assert _toasts(page) == [["Your role in this library no longer allows this. Nothing was changed.", "bg-shelf-error"]]
    expect(restore).to_be_enabled()
    assert page.url == url and page.evaluate("window.__samePage") is True
    _change(live_server, "DELETE FROM items WHERE id = ?", item)


@pytest.fixture
def lowered(live_server, signed_in, second_person):
    """lowered(path) -> a page of somebody who was made a viewer after it opened."""
    def open_(path):
        page = signed_in(live_server, second_person)
        page.goto(live_server["url"] + path)
        page.wait_for_load_state("networkidle")
        page.evaluate("window.__samePage = true")
        _change(live_server, "UPDATE household_members SET role = 'viewer' WHERE user_id = ?", second_person["id"])
        return page
    return open_


def test_a_tag_typed_after_the_role_was_taken_away_stays_in_its_field(live_server, lowered):
    _, [item] = _seed(live_server, "Book")
    page = lowered(f"/item/{item}")
    field = page.locator("#item-tag-name")
    field.fill("Fantasy")
    with page.expect_response(lambda r: r.url.endswith("/tags")) as answer:
        field.press("Enter")
    assert answer.value.status == 403
    page.evaluate(TWO_FRAMES)
    assert _toasts(page) == [[ROLE_GONE, "bg-shelf-error"]]
    expect(field).to_have_value("Fantasy")
    assert page.evaluate("window.__samePage") is True
    # It was said here, so the next page does not say it again.
    page.goto(f"{live_server['url']}/")
    page.wait_for_load_state("networkidle")
    assert _toasts(page) == []


def test_a_scan_after_the_role_was_taken_away_says_why_on_home(live_server, lowered):
    page = lowered("/scan")
    page.locator("#isbn-input").fill("9780000194022")
    with page.expect_navigation(url=f"{live_server['url']}/"):
        page.locator("#isbn-input").press("Enter")
    said = ["Your role in this library no longer allows this. Nothing was changed.", "bg-shelf-error"]
    _expect_toasts(page, [said])
    page.reload()
    page.wait_for_load_state("networkidle")
    assert _toasts(page) == []


ROLE = "Your role in this library no longer allows this. Nothing was changed."


@pytest.mark.parametrize("kind", ["item", "series"])
def test_removing_a_tag_after_the_role_was_taken_away_speaks_of_no_text(live_server, lowered, kind):
    word, [item] = _seed(live_server, "Book")
    _change(live_server, "UPDATE items SET series_name = ? WHERE id = ?", word, item)
    _change(live_server, "INSERT INTO tags (household_id, name) VALUES (1, ?)", word)
    [[tag]] = _sql(live_server, "SELECT id FROM tags WHERE name = ?", word)
    if kind == "item":
        _change(live_server, "INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", item, tag)
    else:
        _change(live_server, "INSERT INTO series_tags (household_id, series_name, tag_id) VALUES (1, ?, ?)", word, tag)
    page = lowered(f"/item/{item}" if kind == "item" else f"/series/{word}")
    page.locator(f"#{kind}-tag-remove-{tag}").click()
    _expect_toasts(page, [[ROLE, "bg-shelf-error"]])
    assert page.evaluate("window.__samePage") is True


def test_a_plain_form_after_the_role_was_taken_away_says_why_on_home(live_server, lowered):
    word, [item] = _seed(live_server, "Book")
    _change(live_server, "INSERT INTO borrowers (household_id, name) VALUES (1, ?)", word)
    page = lowered(f"/item/{item}")
    page.get_by_text("Lend this item").first.click()
    form = page.locator('form[action*="/checkout"]')
    form.locator("select[name=borrower_id]").select_option(label=word)
    with page.expect_navigation(url=f"{live_server['url']}/"):
        form.get_by_role("button", name="Check Out").click()
    _expect_toasts(page, [[ROLE, "bg-shelf-error"]])
    assert _sql(live_server, "SELECT id FROM checkouts WHERE item_id = ?", item) == []


@pytest.mark.parametrize("path, data", [("/scan", "scanPage"), ("/shelf-fill", "shelfFillPage")])
def test_a_camera_scan_after_the_role_was_taken_away_says_why(live_server, lowered, path, data):
    page = lowered(path)
    page.evaluate("""async name => {
        const data = Alpine.$data(document.querySelector(`[x-data="${name}"]`));
        data.cameraActive = true;
        if ('location' in data && name === 'shelfFillPage') data.location = '1';
        await data.onScan('9780000194022');
    }""", data)
    expect(page.get_by_test_id("overlay-title")).to_have_text(ROLE)
    assert page.evaluate("window.__samePage") is True


def test_a_synopsis_typed_after_the_role_was_taken_away_stays_and_says_why(live_server, lowered):
    word, [item] = _seed(live_server, "Book")
    _change(live_server, "UPDATE items SET series_name = ? WHERE id = ?", word, item)
    page = lowered(f"/series/{word}")
    page.get_by_test_id("edit-synopsis").click()
    page.get_by_test_id("synopsis-input").fill("Typed with care")
    page.get_by_test_id("save-synopsis").click()
    expect(page.get_by_text(ROLE, exact=True)).to_be_visible()
    expect(page.get_by_test_id("synopsis-input")).to_have_value("Typed with care")


def _select_on_browse(page, item):
    page.get_by_role("button", name="Select", exact=True).click()
    page.locator(f'[data-item-id="{item}"]').first.click()
    expect(page.get_by_text("1 selected", exact=True)).to_be_visible()
    page.get_by_test_id("bulk-tag-input").fill("Typed tag")


@pytest.mark.parametrize("how, said", [
    ("role", "Tag update failed: Shelf did not allow it."),
    ("signed-out", "Tag update failed: You are signed out. Sign in and try again."),
    ("500", "That did not work. Reload the page to see what is saved, then try again."),
    ("limit", "Tag update failed: Too many requests — try again in 13 s"),
    ("lost", "No reply from Shelf. If you made a change, reload to check whether it was saved."),
])
def test_a_refused_bulk_tag_says_why_and_keeps_the_tag(live_server, lowered, signed_in, second_person, how, said):
    word, [item] = _seed(live_server, "Book")
    _change(live_server, "UPDATE items SET title = ? WHERE id = ?", word, item)
    path = f"/browse?q={word}"
    if how == "role":
        page = lowered(path)
    else:
        page = signed_in(live_server, second_person)
        page.goto(live_server["url"] + path)
        page.wait_for_load_state("networkidle")
    _select_on_browse(page, item)
    if how == "signed-out":
        page.context.clear_cookies()
    elif how == "lost":
        page.route("**/api/items/bulk-tags", lambda route: route.abort("failed"))
    elif how != "role":
        page.route("**/api/items/bulk-tags", lambda route: route.fulfill(
            status=500 if how == "500" else 429, body="Internal Server Error", headers={"Retry-After": "13"}))
    page.get_by_test_id("bulk-tag-add").click()
    _expect_toasts(page, [[said, "bg-shelf-error"]])
    expect(page.get_by_test_id("bulk-tag-input")).to_have_value("Typed tag")
    expect(page.get_by_text("1 selected", exact=True)).to_be_visible()


def test_a_new_series_name_after_the_role_was_taken_away_says_why(live_server, lowered):
    word, [item] = _seed(live_server, "Book")
    _change(live_server, "UPDATE items SET series_name = ? WHERE id = ?", word, item)
    page = lowered(f"/series/{word}")
    page.get_by_role("button", name="Series actions").click()
    page.locator('button[\\@click="startRename"]').click()
    page.locator('input[x-model="renameDraft"]').fill(f"{word} new")
    page.locator('button[\\@click="submitRename"]').click()
    expect(page.get_by_text(ROLE, exact=True)).to_be_visible()
    expect(page.locator('input[x-model="renameDraft"]')).to_have_value(f"{word} new")


@pytest.mark.parametrize("answer, said", [
    ({"status": 403, "body": "Forbidden"}, "Your account no longer allows this. Nothing was changed."),
    ({"status": 401, "body": "Unauthorized"}, "You are signed out. Sign in and try again."),
    ({"status": 500, "body": "Internal Server Error"}, "Connection failed"),
])
def test_a_refused_key_test_in_settings_says_why(go, answer, said):
    page = go("/settings?tab=integrations")
    page.route("**/api/tmdb/test-key", lambda route: route.fulfill(**answer))
    said_by_card = page.evaluate("""async () => {
        const card = Alpine.$data(document.querySelector('[x-data="tmdbPanel"]'));
        card.tmdbKey = 'x';
        card.testTmdb();
        while (card.tmdbTesting) await new Promise(r => setTimeout(r, 20));
        return [card.tmdbStatus.ok, card.tmdbStatus.message];
    }""")
    assert said_by_card == [False, said]
