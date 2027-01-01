"""E2E: the contents of a journal on its page, and in the search (#312).

The server is shared (G253), so each test has its own issue and its own words."""
import re
import uuid

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, assert_page_quiet, attach_page_guard
from tests.e2e.test_scan_magazine import _fits, _rows

pytestmark = pytest.mark.e2e


@pytest.fixture
def word():
    return "q" + uuid.uuid4().hex[:8]


@pytest.fixture
def issue(live_server, authed_page, word):
    """An issue of a journal, made through the form for one."""
    pg = authed_page
    pg.goto(f"{live_server['url']}/periodicals/add")
    pg.get_by_label("Publication", exact=True).fill(f"Journal {word}")
    pg.get_by_label("Issue number").fill("1")
    with pg.expect_response(lambda r: "/api/periodicals/issues" in r.url):
        pg.get_by_role("button", name="Add this issue").click()
    return _rows(live_server, "SELECT id FROM items WHERE title LIKE ?", f"Journal {word}%")[0][0]


def _titles(live_server, issue):
    return [r[0] for r in _rows(
        live_server, "SELECT title FROM item_contents WHERE item_id = ? ORDER BY position, id", issue)]


def _open(pg, live_server, issue):
    pg.goto(f"{live_server['url']}/item/{issue}")
    pg.get_by_role("button", name=re.compile("(Add|Edit) contents")).click()
    expect(pg.get_by_role("button", name="Done")).to_be_visible()


def _saved(pg, press):
    with pg.expect_response(lambda r: "/contents" in r.url and r.request.method != "GET") as info:
        press()
    assert info.value.status == 200


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_the_main_path(live_server, authed_page, issue, word, width, scheme):
    pg = authed_page
    pg.emulate_media(color_scheme=scheme)
    pg.set_viewport_size({"width": width, "height": 900})
    _open(pg, live_server, issue)

    # One after the other, by keyboard alone.
    section = pg.get_by_test_id("item-contents")
    add = section.locator("form[data-contents-add]")
    add.get_by_label("Title").fill(f"First {word}")
    add.get_by_label("Author").fill("John Behr")
    add.get_by_label("Pages").fill("145-172")
    _saved(pg, lambda: pg.keyboard.press("Enter"))
    expect(add.get_by_label("Title")).to_be_focused()
    expect(add.get_by_label("Title")).to_have_value("")
    pg.keyboard.type("Second")
    _saved(pg, lambda: pg.keyboard.press("Enter"))
    rows = section.get_by_role("listitem")
    expect(rows).to_have_count(2)

    # A whole list, with one mistake that is put right first.
    section.get_by_text("Paste a list of articles").click()
    section.get_by_label("One article on each line").fill(
        "3. The Theology of St. Cyril - a study (pp. 173-198)\n4. Not wanted\nFourth - Eve\n")
    section.get_by_role("button", name="Read the list").click()
    preview = pg.get_by_test_id("contents-preview")
    expect(preview.get_by_text("3 articles found")).to_be_visible()
    first = preview.get_by_role("group", name="Article 1", exact=True)
    expect(first.get_by_label("Pages")).to_have_value("173-198")
    first.get_by_label("Title").fill("The Theology of St. Cyril: a study")
    first.get_by_label("Author").fill("Susan Wesel")
    preview.get_by_role("checkbox", name="Article 2").uncheck()
    _fits(pg)
    _saved(pg, lambda: preview.get_by_role("button", name="Add these articles").click())
    expect(rows).to_have_count(4)
    expect(preview).to_have_count(0)

    # Up, by keyboard: the button keeps the focus, for the next press.
    up = section.get_by_role("button", name="Move up: Fourth")
    up.focus()
    _saved(pg, lambda: pg.keyboard.press("Enter"))
    expect(rows.nth(2)).to_contain_text("Fourth")
    expect(up).to_be_focused()

    # Change one. Nothing else can be pressed meanwhile.
    section.get_by_role("button", name="Edit: Second").click()
    expect(add).to_be_hidden()
    expect(section.get_by_role("button", name="Done")).to_be_hidden()
    form = section.locator("form[data-contents-form]")
    form.get_by_label("Title").fill("Last one")
    form.get_by_label("Number in the list").fill("4")
    _fits(pg)
    _saved(pg, lambda: form.get_by_role("button", name="Save").click())
    expect(rows.nth(3)).to_contain_text("Last one")
    expect(add).to_be_visible()

    pg.once("dialog", lambda d: d.accept())
    _saved(pg, lambda: section.get_by_role("button", name="Delete: Last one").click())
    expect(rows).to_have_count(3)
    section.get_by_role("button", name="Done").click()
    expect(section.get_by_role("button", name="Edit contents")).to_be_visible()
    assert _titles(live_server, issue) == [f"First {word}", "Fourth", "The Theology of St. Cyril: a study"]
    _fits(pg)

    # Browse finds the issue by the article, and says which one it was.
    pg.goto(f"{live_server['url']}/browse?q=first+{word}")
    for view in ("grid", "list"):
        pg.get_by_test_id(f"view-{view}").click()
        expect(pg.locator("tr[data-item-id]:visible")).to_have_count(1 if view == "list" else 0)
        match = pg.locator("[data-content-matches]:visible")
        expect(match).to_have_count(1)
        expect(match).to_contain_text(f"First {word} — John Behr (145-172)")
        _fits(pg)
    assert_page_quiet(pg)


def test_what_was_typed_stays(live_server, authed_page, issue):
    pg = authed_page
    _open(pg, live_server, issue)
    section = pg.get_by_test_id("item-contents")
    add = section.locator("form[data-contents-add]")
    for title in ("One", "Two"):
        add.get_by_label("Title").fill(title)
        _saved(pg, lambda: pg.keyboard.press("Enter"))
        expect(add.get_by_label("Title")).to_have_value("")
    # In the form below, while the list above changes.
    add.get_by_label("Title").fill("Half a ti")
    _saved(pg, lambda: section.get_by_role("button", name="Move up: Two").click())
    expect(section.get_by_role("listitem").first).to_contain_text("Two")
    expect(add.get_by_label("Title")).to_have_value("Half a ti")
    # In the form of one article, when somebody else was faster.
    section.get_by_role("button", name="Edit: One").click()
    form = section.locator("form[data-contents-form]")
    form.get_by_label("Title").fill("Mine")
    row = _rows(live_server, "SELECT id FROM item_contents WHERE item_id = ? AND title = 'One'", issue)[0][0]
    other = attach_page_guard(pg.context.new_page())
    _open(other, live_server, issue)
    other.get_by_role("button", name="Edit: One").click()
    other.locator("form[data-contents-form]").get_by_label("Title").fill("Theirs")
    _saved(other, lambda: other.locator("form[data-contents-form]").get_by_role("button", name="Save").click())
    assert_page_clean(other)
    other.close()
    _saved(pg, lambda: form.get_by_role("button", name="Save").click())
    expect(section.get_by_role("alert")).to_contain_text("It is now: Theirs")
    expect(form.get_by_label("Title")).to_have_value("Mine")
    assert _rows(live_server, "SELECT title FROM item_contents WHERE id = ?", row) == [("Theirs",)]
    _saved(pg, lambda: form.get_by_role("button", name="Save").click())
    expect(form).to_have_count(0)
    assert _rows(live_server, "SELECT title FROM item_contents WHERE id = ?", row) == [("Mine",)]
    # Only spaces are no title: the browser says so, and nothing is sent.
    add.get_by_label("Title").fill("  ")
    add.get_by_label("Author").fill("Eve")
    pg.keyboard.press("Enter")
    expect(add.get_by_label("Title")).to_be_focused()
    expect(add.get_by_label("Author")).to_have_value("Eve")


def _type(pg, *fields):
    """Type one article by keyboard alone, from the title on, and press Enter at once."""
    for n, text in enumerate(fields):
        if n:
            pg.keyboard.press("Tab")
        pg.keyboard.type(text)
    pg.keyboard.press("Enter")


def _hold(pg):
    """Hold the answers to the add form until `release()`; `sent` is what went out."""
    held, sent = [], []

    def take(route):
        if route.request.method == "POST" and route.request.url.endswith("/contents"):
            sent.append(route.request.post_data or "")
            held.append(route)
        else:
            route.continue_()

    pg.route("**/contents", take)

    def release():
        pg.unroute("**/contents")
        while held:
            held.pop(0).continue_()

    return sent, held, release


def _add_form(pg):
    return pg.get_by_test_id("item-contents").locator("form[data-contents-add]")


def test_enter_in_any_field_goes_on_with_the_next_article(live_server, authed_page, issue):
    pg = authed_page
    _open(pg, live_server, issue)
    _add_form(pg).get_by_label("Title").focus()
    add = _add_form(pg)
    for n in (1, 2, 3):
        _saved(pg, lambda n=n: _type(pg, f"Article {n}", "John Behr"))
        expect(add.get_by_label("Title")).to_be_focused()
        expect(add.get_by_label("Author")).to_have_value("")
    assert _titles(live_server, issue) == ["Article 1", "Article 2", "Article 3"]
    # The button does the same.
    add.get_by_label("Title").fill("Article 4")
    _saved(pg, lambda: add.get_by_role("button", name="Add", exact=True).click())
    expect(add.get_by_label("Title")).to_be_focused()
    expect(add.get_by_label("Title")).to_have_value("")


def test_typing_goes_on_while_the_answer_is_out(live_server, authed_page, issue):
    pg = authed_page
    _open(pg, live_server, issue)
    _add_form(pg).get_by_label("Title").focus()
    add = _add_form(pg)
    sent, held, release = _hold(pg)
    _type(pg, "Article 1", "John Behr", "1-9")
    _type(pg, "Article 2", "Eve", "10-19")
    _type(pg, "Article 3")
    pg.keyboard.type("Artic")
    expect(add.get_by_label("Title")).to_have_value("Artic")
    expect(add.get_by_label("Pages")).to_have_value("")
    assert len(sent) == 1 and "Article%201" in sent[0], "one at a time, in order"
    release()
    expect(pg.get_by_test_id("item-contents").get_by_role("listitem")).to_have_count(3)
    expect(add.get_by_label("Title")).to_have_value("Artic")
    expect(add.get_by_label("Title")).to_be_focused()
    assert _rows(live_server, "SELECT title, authors, pages FROM item_contents WHERE item_id = ? ORDER BY position",
                 issue) == [("Article 1", "John Behr", "1-9"), ("Article 2", "Eve", "10-19"), ("Article 3", None, None)]


REFUSED = {"status": 200, "body": '<p role="alert" data-contents-refused="">It is full.</p>', "content_type": "text/html",
           "headers": {"HX-Retarget": "find [data-contents-message]", "HX-Reswap": "innerHTML"}}


@pytest.mark.parametrize("quick", [True, False])
@pytest.mark.parametrize("failure, why", [
    (REFUSED, "It is full."), ({"status": 503, "body": "busy"}, "it may be saved already"),
])
def test_what_was_not_saved_waits_and_the_order_holds(live_server, authed_page, issue, quick, failure, why):
    """Quick: the refusal is there while the form is empty. If not, while the next is typed."""
    pg = authed_page
    _open(pg, live_server, issue)
    section, add = pg.get_by_test_id("item-contents"), _add_form(pg)
    title, line = add.get_by_label("Title"), add.get_by_role("status")
    title.focus()
    _saved(pg, lambda: _type(pg, "Article 1"))

    sent, held, release = _hold(pg)
    with pg.expect_request("**/contents"):
        _type(pg, "Article 2", "John Behr")
    if not quick:
        _type(pg, "Article 3", "Eve", "3-4")
        pg.keyboard.type("Art")
    else:
        expect(title).to_have_value("")
    held.pop().fulfill(**failure)
    pg.unroute("**/contents")
    expect(line).to_contain_text("Not added yet: Article 2.")
    expect(line).to_contain_text(why)
    # Nothing was written into the form, and typing goes on in it.
    expect(title).to_have_value("" if quick else "Art")
    expect(title).to_be_focused()
    if quick:
        _type(pg, "Article 3", "Eve", "3-4")
        pg.keyboard.type("Art")
    _type(pg, "icle 4")
    expect(title).to_have_value("")
    expect(line).to_contain_text("2 more articles wait behind this one.")
    assert _titles(live_server, issue) == ["Article 1"], "nothing goes ahead of it"

    # Half an article is typed when the first one is shown.
    pg.keyboard.type("Half")
    line.get_by_role("button", name="Show it in the form").click()
    expect(title).to_have_value("Article 2")
    expect(add.get_by_label("Author")).to_have_value("John Behr")
    expect(title).to_be_focused()
    pg.keyboard.press("Enter")
    expect(section.get_by_role("listitem")).to_have_count(4)
    expect(line).to_contain_text("Not added yet: Half.")
    expect(title).to_have_value("")
    line.get_by_role("button", name="Show it in the form").click()
    pg.keyboard.press("End")
    _saved(pg, lambda: _type(pg, " done"))
    expect(line).to_be_empty()
    expect(section.get_by_role("listitem")).to_have_count(5)
    assert _rows(live_server, "SELECT title, authors, pages FROM item_contents WHERE item_id = ? ORDER BY position", issue) == [
        ("Article 1", None, None), ("Article 2", "John Behr", None), ("Article 3", "Eve", "3-4"),
        ("Article 4", None, None), ("Half done", None, None)]


def test_an_article_whose_answer_was_lost_is_stored_once(live_server, authed_page, issue):
    pg = authed_page
    _open(pg, live_server, issue)
    add = _add_form(pg)
    add.get_by_label("Title").focus()

    def lose(route):
        route.fetch()
        route.fulfill(status=502, body="")

    pg.route("**/contents", lose)
    _type(pg, "Article 1", "Eve")
    show = add.get_by_role("button", name="Show it in the form")
    expect(show).to_be_visible()
    pg.unroute("**/contents")
    assert _titles(live_server, issue) == ["Article 1"]
    show.click()
    _saved(pg, lambda: pg.keyboard.press("Enter"))
    expect(pg.get_by_test_id("item-contents").get_by_role("listitem")).to_have_count(1)
    _saved(pg, lambda: _type(pg, "Article 2"))
    assert _titles(live_server, issue) == ["Article 1", "Article 2"]


def _lose_answers(pg):
    """The add form is saved, and the answer never arrives."""
    def lose(route):
        route.fetch()
        route.fulfill(status=502, body="")
    pg.route("**/contents", lose)


def test_a_correction_of_an_article_whose_answer_was_lost_is_no_second_one(live_server, authed_page, issue):
    pg = authed_page
    _open(pg, live_server, issue)
    add = _add_form(pg)
    title, show = add.get_by_label("Title"), add.get_by_role("button", name="Show it in the form")
    title.focus()
    _lose_answers(pg)
    _type(pg, "Artcile 1", "Eve")
    for text in ("Artikle 1", "Article 1"):  # the first correction is lost as well
        show.click()
        title.fill(text)
        if text == "Article 1":
            pg.unroute("**/contents")
            _saved(pg, lambda: pg.keyboard.press("Enter"))
        else:
            pg.keyboard.press("Enter")
            expect(add.get_by_role("status")).to_contain_text(f"Not added yet: {text}")
    expect(pg.get_by_test_id("item-contents").get_by_role("listitem")).to_have_count(1)
    assert _titles(live_server, issue) == ["Article 1"]

    # Emptied first: what is typed then is another article, and both stay.
    _lose_answers(pg)
    _type(pg, "Article 2")
    show.click()
    pg.unroute("**/contents")
    title.press("ControlOrMeta+a")
    title.press("Delete")
    _saved(pg, lambda: _type(pg, "Article 3"))
    assert _titles(live_server, issue) == ["Article 1", "Article 2", "Article 3"]


def test_a_form_emptied_by_hand_offers_the_next_article(live_server, authed_page, issue):
    pg = authed_page
    _open(pg, live_server, issue)
    section, add = pg.get_by_test_id("item-contents"), _add_form(pg)
    title, line = add.get_by_label("Title"), add.get_by_role("status")
    title.focus()
    pg.route("**/contents", lambda route: route.fulfill(**REFUSED))
    for n in (1, 2, 3):
        _type(pg, f"Article {n}")
    expect(line).to_contain_text("2 more articles wait behind this one.")
    pg.unroute("**/contents")
    line.get_by_role("button", name="Show it in the form").click()
    expect(line.get_by_role("button")).to_have_count(0)
    title.press("ControlOrMeta+a")
    title.press("Delete")
    expect(line).to_contain_text("Not added yet: Article 2. 1 more article waits behind this one.")
    # Typing again takes the offer back: the article is the one in the form.
    pg.keyboard.type("A")
    expect(line.get_by_role("button")).to_have_count(0)
    title.press("Backspace")
    line.get_by_role("button", name="Show it in the form").click()
    expect(title).to_have_value("Article 2")
    pg.keyboard.press("Enter")
    expect(section.get_by_role("listitem")).to_have_count(2)
    expect(line).to_be_empty()
    assert _titles(live_server, issue) == ["Article 2", "Article 3"]


def test_leaving_asks_only_while_articles_are_not_saved(live_server, authed_page, issue):
    pg = authed_page
    asked = []

    def on_dialog(dialog):
        asked.append(dialog.type)
        dialog.dismiss()

    pg.on("dialog", on_dialog)
    _open(pg, live_server, issue)
    add = _add_form(pg)
    title = add.get_by_label("Title")
    browse = pg.locator('a[href="/browse"]:visible').first
    title.focus()
    sent, held, release = _hold(pg)
    with pg.expect_request("**/contents"):
        _type(pg, "Article 1")
    _type(pg, "Article 2")
    browse.click()  # on their way
    expect(title).to_be_visible()
    assert asked == ["beforeunload"]
    held.pop().fulfill(status=503, body="busy")
    pg.unroute("**/contents")
    expect(add.get_by_role("status")).to_contain_text("Not added yet")
    browse.click()  # waiting
    expect(title).to_be_visible()
    assert asked == ["beforeunload"] * 2
    add.get_by_role("button", name="Show it in the form").click()
    pg.keyboard.press("Enter")
    expect(pg.get_by_test_id("item-contents").get_by_role("listitem")).to_have_count(2)
    pg.keyboard.type("Never entered")
    browse.click()
    pg.wait_for_url("**/browse")
    assert asked == ["beforeunload"] * 2
    assert _titles(live_server, issue) == ["Article 1", "Article 2"]


def test_a_button_pressed_while_articles_are_on_their_way_works_after_them(live_server, authed_page, issue):
    pg = authed_page
    _open(pg, live_server, issue)
    section, add = pg.get_by_test_id("item-contents"), _add_form(pg)
    add.get_by_label("Title").focus()
    for title in ("One", "Two"):
        _saved(pg, lambda title=title: _type(pg, title))
    rows = section.get_by_role("listitem")
    expect(rows).to_have_count(2)
    pg.on("dialog", lambda d: d.accept())
    sent, held, release = _hold(pg)
    _type(pg, "Three")
    _type(pg, "Four")
    section.get_by_role("button", name="Move down: One").click()
    section.get_by_role("button", name="Delete: Two").click()
    section.get_by_role("button", name="Edit: One").click()
    release()
    expect(section.locator("form[data-contents-form]").get_by_label("Title")).to_have_value("One")
    expect(rows).to_have_count(3)
    assert _titles(live_server, issue) == ["One", "Three", "Four"]


def test_an_answer_does_not_close_the_form_of_an_article(live_server, authed_page, issue):
    pg = authed_page
    _open(pg, live_server, issue)
    section, add = pg.get_by_test_id("item-contents"), _add_form(pg)
    add.get_by_label("Title").focus()
    _saved(pg, lambda: _type(pg, "Article 1"))
    edit = section.get_by_role("button", name="Edit: Article 1")

    # One is typed before the form is there.
    opened = []
    pg.route("**/edit", lambda route: opened.append(route))
    edit.click()
    add.get_by_label("Title").fill("Article 4")
    pg.keyboard.press("Enter")
    with pg.expect_response(lambda r: r.url.endswith("/contents")):
        opened[0].continue_()
    form = section.locator("form[data-contents-form]")
    form.get_by_label("Title").fill("Article one")
    _saved(pg, lambda: pg.keyboard.press("Enter"))
    expect(section.get_by_role("listitem")).to_have_count(2)
    assert _titles(live_server, issue) == ["Article one", "Article 4"]


def test_done_and_read_again_ask_before_something_is_lost(live_server, authed_page, issue):
    pg = authed_page
    asked = []
    answer = {"accept": False}

    def on_dialog(dialog):
        asked.append(dialog.message)
        dialog.accept() if answer["accept"] else dialog.dismiss()

    pg.on("dialog", on_dialog)
    _open(pg, live_server, issue)
    _add_form(pg).get_by_label("Title").focus()
    section, add = pg.get_by_test_id("item-contents"), _add_form(pg)
    done = section.get_by_role("button", name="Done")

    # Nothing typed, or everything added: no question.
    _saved(pg, lambda: _type(pg, "Article 1"))
    done.click()
    section.get_by_role("button", name="Edit contents").click()
    assert asked == []

    # Half an article.
    add.get_by_label("Pages").fill("12")
    done.click()
    assert len(asked) == 1 and "did not add" in asked[0]
    expect(add.get_by_label("Pages")).to_have_value("12")
    add.get_by_label("Pages").fill("")

    # A pasted text, and its corrections.
    section.get_by_text("Paste a list of articles").click()
    section.get_by_label("One article on each line").fill("One - A\nTwo - B")
    done.click()
    assert len(asked) == 2
    read = section.get_by_role("button", name="Read the list")
    preview = pg.get_by_test_id("contents-preview")
    read.click()
    expect(preview.get_by_text("2 articles found")).to_be_visible()
    with pg.expect_response(lambda r: r.url.endswith("/read")):
        read.click()  # nothing corrected yet
    assert len(asked) == 2
    title = preview.get_by_role("group", name="Article 1", exact=True).get_by_label("Title")
    title.fill("The one")
    read.click()
    assert len(asked) == 3 and "replaces what you corrected" in asked[2]
    expect(title).to_have_value("The one")
    answer["accept"] = True
    with pg.expect_response(lambda r: r.url.endswith("/read")):
        read.click()
    expect(title).to_have_value("One")
    done.click()
    expect(section.get_by_role("button", name="Edit contents")).to_be_visible()
    assert len(asked) == 5

    # Done while one is on its way waits for it, and then nothing is lost.
    section.get_by_role("button", name="Edit contents").click()
    expect(done).to_be_visible()
    sent, held, release = _hold(pg)
    add.get_by_label("Title").fill("Article 2")
    pg.keyboard.press("Enter")
    add.get_by_label("Title").fill("Article 3")
    pg.keyboard.press("Enter")
    done.click()
    release()
    expect(section.get_by_role("button", name="Edit contents")).to_be_visible()
    expect(section.get_by_role("listitem")).to_have_count(3)
    assert len(asked) == 5
    assert _titles(live_server, issue) == ["Article 1", "Article 2", "Article 3"]


def test_a_refusal_puts_the_focus_in_its_field(live_server, authed_page, issue):
    pg = authed_page
    warnings = []
    pg.on("console", lambda m: warnings.append(m.text) if m.type == "warning" else None)
    _open(pg, live_server, issue)
    _add_form(pg).get_by_label("Title").focus()
    section = pg.get_by_test_id("item-contents")
    _saved(pg, lambda: _type(pg, "Article 1"))
    section.get_by_role("button", name="Edit: Article 1").click()
    form = section.locator("form[data-contents-form]")
    form.get_by_label("Number in the list").fill("x")
    _saved(pg, lambda: form.get_by_role("button", name="Save").click())
    expect(form.get_by_role("alert")).to_contain_text("whole number")
    expect(form.get_by_label("Number in the list")).to_be_focused()
    form.get_by_role("button", name="Cancel").click()
    expect(form).to_have_count(0)

    section.get_by_text("Paste a list of articles").click()
    section.get_by_label("One article on each line").fill("One - A\nTwo - B\nThree")
    section.get_by_role("button", name="Read the list").click()
    preview = pg.get_by_test_id("contents-preview")
    second = preview.get_by_role("group", name="Article 2", exact=True)
    second.get_by_label("Title").fill("")
    _saved(pg, lambda: preview.get_by_role("button", name="Add these articles").click())
    expect(second.get_by_label("Title")).to_be_focused()
    second.get_by_label("Title").fill("Two")

    # Titles that begin with numbers, taken for pages.
    assert preview.get_by_role("button", name="Put these numbers back").count() == 0
    # Title and author the wrong way round on every line that has both.
    preview.get_by_role("button", name="Swap title and author").click()
    expect(second.get_by_label("Title")).to_have_value("B")
    expect(second.get_by_label("Author")).to_have_value("Two")
    expect(preview.get_by_role("group", name="Article 3", exact=True).get_by_label("Title")).to_have_value("Three")

    # Somebody else adds one of them first.
    other = attach_page_guard(pg.context.new_page())
    _open(other, live_server, issue)
    _add_form(other).get_by_label("Title").focus()
    other.keyboard.type("Three")
    _saved(other, lambda: other.keyboard.press("Enter"))
    assert_page_clean(other)
    other.close()
    _saved(pg, lambda: preview.get_by_role("button", name="Add these articles").click())
    expect(preview.get_by_role("alert")).to_contain_text("1 of these articles is in the contents by now")
    others = preview.get_by_role("button", name="Add only the others")
    expect(others).to_be_focused()
    _saved(pg, lambda: others.click())
    expect(preview).to_have_count(0)
    assert _titles(live_server, issue) == ["Article 1", "Three", "A", "B"]
    assert warnings == []


def test_a_long_list_has_the_way_to_the_form_on_top(live_server, authed_page, issue):
    pg = authed_page
    _open(pg, live_server, issue)
    _add_form(pg).get_by_label("Title").focus()
    section = pg.get_by_test_id("item-contents")
    up = section.get_by_role("button", name="Add an article")
    expect(up).to_have_count(0)
    section.get_by_text("Paste a list of articles").click()
    section.get_by_label("One article on each line").fill("\n".join(f"Article {n}" for n in range(1, 41)))
    section.get_by_role("button", name="Read the list").click()
    _saved(pg, lambda: section.get_by_role("button", name="Add these articles").click())
    up.click()
    title = _add_form(pg).get_by_label("Title")
    expect(title).to_be_focused()
    expect(title).to_be_in_viewport()


def test_numbers_in_front_go_back_into_the_titles(live_server, authed_page, issue):
    pg = authed_page
    _open(pg, live_server, issue)
    section = pg.get_by_test_id("item-contents")
    section.get_by_text("Paste a list of articles").click()
    section.get_by_label("One article on each line").fill("3 Ways to Prune - Eve\n10 Best Cameras\n25 Recipes")
    section.get_by_role("button", name="Read the list").click()
    preview = pg.get_by_test_id("contents-preview")
    first = preview.get_by_role("group", name="Article 1", exact=True)
    expect(first.get_by_label("Pages")).to_have_value("3")
    preview.get_by_role("button", name="Put these numbers back").click()
    expect(preview.get_by_text("Shelf took the numbers")).to_have_count(0)
    expect(first.get_by_label("Pages")).to_have_value("")
    expect(first.get_by_label("Author")).to_have_value("Eve")
    _saved(pg, lambda: preview.get_by_role("button", name="Add these articles").click())
    assert _titles(live_server, issue) == ["3 Ways to Prune", "10 Best Cameras", "25 Recipes"]


@pytest.mark.parametrize("swap_first", [True, False])
def test_numbers_go_back_to_their_own_text_after_a_swap(live_server, authed_page, issue, swap_first):
    pg = authed_page
    _open(pg, live_server, issue)
    section = pg.get_by_test_id("item-contents")
    section.get_by_text("Paste a list of articles").click()
    section.get_by_label("One article on each line").fill("3 Ways to Prune - Eve\n10 Best Cameras\n25 Recipes - Bob")
    section.get_by_role("button", name="Read the list").click()
    preview = pg.get_by_test_id("contents-preview")

    def row(n):
        group = preview.get_by_role("group", name=f"Article {n}", exact=True)
        return [group.get_by_label(name).input_value() for name in ("Title", "Author", "Pages")]

    preview.get_by_role("group", name="Article 3", exact=True).get_by_label("Pages").fill("25-30")
    swap = preview.get_by_role("button", name="Swap title and author")
    back = preview.get_by_role("button", name="Put these numbers back")
    (swap if swap_first else back).click()
    (back if swap_first else swap).click()
    assert row(1) == ["Eve", "3 Ways to Prune", ""]
    assert row(2) == ["10 Best Cameras", "", ""]  # it has no author, so it is not swapped
    assert row(3) == ["Bob", "Recipes", "25-30"]
    expect(preview.get_by_text("so their numbers were not put back: 3")).to_be_visible()
    expect(back).to_have_count(0)
    swap.click()
    assert row(1) == ["3 Ways to Prune", "Eve", ""]
