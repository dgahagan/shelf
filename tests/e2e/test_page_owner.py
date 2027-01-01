"""E2E: a press on a page that was opened for another person or library.

All tabs of a browser share one sign-in and one library. When either changes in
another tab, an open page keeps its old data, and the server refuses its writes with
a 409 (tests/test_page_owner.py). Here is what the page does with that: it stays as
it is, says the server's sentence once, and nothing is written.

The other person is an owner of the same library and a server admin, so nothing but
the page's owner stands in the way of the writes. Toasts are recorded from before the
first page load (G82). The refused request is the one line the browser may log.
Scan and Shelf Fill have their own tests, in test_scan_queue.py.
"""
import re
import sqlite3
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from app.auth import hash_password
from tests.e2e.conftest import (
    _CONSOLE_ERRORS_ATTR, _SERVER_ERRORS_ATTR, _run_setup_wizard, _wait_held, assert_page_clean,
    attach_page_guard, insert_item, scoped_connect,
)
from tests.e2e.test_refused_presses import _WATCH, _toasts
from tests.e2e.test_scan_queue import _fill_sign_in, _sign_in_again, _somebody_else, _switch_library
from tests.e2e.test_scan_queue import second_library as second_library

pytestmark = pytest.mark.e2e

REFUSED = ("This page is open for another person or library. Nothing was saved. "
           "Reload the page to go on as you are now.")
NOT_STARTED = REFUSED.replace("Nothing was saved.", "Nothing was started.")
SAID_ONCE = [[REFUSED, "bg-shelf-error"]]


def _add_person(data_dir):
    creds = {"username": f"page_owner_{uuid.uuid4().hex[:8]}", "password": "Page-owner-pass-1"}
    conn = scoped_connect(data_dir / "shelf.db")
    try:
        creds["id"] = conn.execute(
            "INSERT INTO users (username, password, display_name, role, is_server_admin) "
            "VALUES (?, ?, 'Second', 'admin', 1) RETURNING id",
            (creds["username"], hash_password(creds["password"]))).fetchone()[0]
        conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'owner')",
                     (creds["id"],))
        conn.commit()
    finally:
        conn.close()
    return creds


@pytest.fixture
def second_person(live_server, setup_admin):
    creds = _add_person(live_server["data_dir"])
    yield creds
    conn = scoped_connect(live_server["data_dir"] / "shelf.db")
    try:
        for table in ("user_item_state", "household_members"):
            conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (creds["id"],))
        conn.execute("DELETE FROM users WHERE id = ?", (creds["id"],))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def signed_in(browser):
    """signed_in(server, creds) -> a signed-in page, with the recorder running."""
    contexts = []

    def open_(server, creds):
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        contexts.append(ctx)
        ctx.add_init_script(_WATCH)
        # The first visit's own hint is a toast too.
        ctx.add_init_script("localStorage.setItem('shelf-shortcuts-seen', '1')")
        page = attach_page_guard(ctx.new_page())
        page.goto(f"{server['url']}/login")
        _fill_sign_in(page, server["url"], creds)
        return page

    yield open_
    for ctx in contexts:
        for page in ctx.pages:
            assert_page_clean(page)
        ctx.close()


@pytest.fixture
def go(live_server, signed_in, setup_admin):
    def open_(path):
        page = signed_in(live_server, setup_admin)
        page.goto(live_server["url"] + path)
        page.wait_for_load_state("networkidle")
        return page
    return open_


@pytest.fixture(params=["person", "library"])
def elsewhere(request, live_server):
    """elsewhere(page): in a tab beside it, somebody else signs in, or the library changes."""
    if request.param == "person":
        creds = request.getfixturevalue("second_person")
        return lambda page: _somebody_else(page, live_server["url"], creds)
    library = request.getfixturevalue("second_library")
    return lambda page: _switch_library(page, live_server["url"], library)


def _sql(server, query, *args):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        return conn.execute(query, args).fetchall()
    finally:
        conn.close()


def _item_rows(server, *items):
    """Everything a press on these items could change, for every person."""
    marks = ", ".join("?" for _ in items)
    return [_sql(server, f"SELECT * FROM {table} WHERE {column} IN ({marks}) ORDER BY 1, 2", *items)
            for table, column in (("items", "id"), ("item_copies", "item_id"), ("user_item_state", "item_id"))]


def _refused(page, part, method="POST"):
    return page.expect_response(
        lambda r: part in r.url and r.request.method == method and r.status == 409)


def _stayed(page, url, refusals=1):
    """The page is the one it was, and logged the refused requests and nothing else."""
    assert page.evaluate("window.__samePage") is True
    assert page.url == url
    page.wait_for_timeout(250)
    errors = getattr(page, _CONSOLE_ERRORS_ATTR)
    assert getattr(page, _SERVER_ERRORS_ATTR) == []
    assert len(errors) == refusals and all("409" in e for e in errors), errors


def _status_button(page, status):
    return page.locator(f'#reading-status-section button[hx-vals=\'{{"status":"{status}"}}\']')


def _select_on_browse(page, items):
    page.get_by_role("button", name="Select", exact=True).click()
    for item in items:
        page.locator(f"a[data-item-id='{item}']").click()
    expect(page.get_by_text(f"{len(items)} selected", exact=True)).to_be_visible()


def _up(page):
    """The notices on the page now. One that is renewed goes to the end of the list,
    and the recorder behind `_toasts` counts that as another one."""
    _toasts(page)  # two frames
    return page.locator("#toast-container > div").evaluate_all(
        "els => els.map(el => [el.textContent, [...el.classList].find(c => c.startsWith('bg-shelf-'))])")


def _press_again_in_the_fade(page, press, first, second=None):
    """Press, and once more 7.8 s later, while the message fades out. One message was
    raised, it is up after its own 8 s, and it goes 8 s after the second press.

    The page's clock is stopped, so the edges are exact (G236). The fade is a CSS
    transition, which runs in real time, so a retrying matcher reads it."""
    toast = page.locator("#toast-container > div")
    page.clock.install()
    page.clock.pause_at(page.evaluate("Date.now()") / 1000 + 5)
    press()
    expect(toast).to_have_text(first)
    page.clock.run_for(7800)
    expect(toast).to_have_css("opacity", "0")
    press()
    expect(toast).to_have_css("opacity", "1")
    expect(toast).to_have_text(second or first)
    page.clock.run_for(7999)
    assert toast.count() == 1
    page.clock.run_for(1)
    assert toast.count() == 0
    # Only this sentence was ever raised. A renewed one is counted again (see `_up`).
    assert {tuple(said) for said in page.evaluate("window.__toasts")} == {(first, "bg-shelf-error")}


def _seed(live_server, *names):
    """Books that a search for the returned word finds, and no others (G34)."""
    word = f"Owner{uuid.uuid4().hex[:8]}"
    return word, [insert_item(live_server["data_dir"], title=f"{word} {name}") for name in names]


# --- the page stays, and nothing is written ---------------------------------------


def test_a_status_press_is_refused_and_the_page_stays(live_server, go, elsewhere):
    """An htmx press, twice: the second one renews the message."""
    _, [item] = _seed(live_server, "Book")
    page = go(f"/item/{item}")
    before, url = _item_rows(live_server, item), page.url
    elsewhere(page)
    for _ in range(2):
        with _refused(page, f"/api/items/{item}/reading-status"):
            _status_button(page, "read").click()
    assert _up(page) == SAID_ONCE
    expect(_status_button(page, "read")).to_be_enabled()
    _stayed(page, url, refusals=2)
    assert _item_rows(live_server, item) == before


def test_a_bulk_change_is_refused_and_the_page_stays(live_server, go, elsewhere):
    """A `fetch` press, twice."""
    word, items = _seed(live_server, "One", "Two")
    page = go(f"/browse?q={word}")
    _select_on_browse(page, items)
    page.locator('select[x-model="bulkStatusVal"]').select_option("read")
    before, url = _item_rows(live_server, *items), page.url
    elsewhere(page)
    for _ in range(2):
        with _refused(page, "/api/items/bulk-update"):
            page.locator('button[x-show="bulkStatusVal"]').click()
    assert _up(page) == SAID_ONCE
    expect(page.get_by_text("2 selected", exact=True)).to_be_visible()
    _stayed(page, url, refusals=2)
    assert _item_rows(live_server, *items) == before


def test_a_repeated_htmx_press_renews_the_message(live_server, go, second_person):
    _, [item] = _seed(live_server, "Book")
    page = go(f"/item/{item}")
    url = page.url
    _somebody_else(page, live_server["url"], second_person)

    def press():
        with _refused(page, f"/api/items/{item}/reading-status"):
            _status_button(page, "read").click()

    _press_again_in_the_fade(page, press, REFUSED)
    _stayed(page, url, refusals=2)


def test_a_repeated_fetch_press_renews_the_message(live_server, go, second_person):
    word, items = _seed(live_server, "One", "Two")
    page = go(f"/browse?q={word}")
    _select_on_browse(page, items)
    page.locator('select[x-model="bulkStatusVal"]').select_option("read")
    url = page.url
    _somebody_else(page, live_server["url"], second_person)

    def press():
        with _refused(page, "/api/items/bulk-update"):
            page.locator('button[x-show="bulkStatusVal"]').click()

    _press_again_in_the_fade(page, press, REFUSED)
    _stayed(page, url, refusals=2)


def test_a_caller_that_names_nobody_itself_is_refused(live_server, go, second_person):
    """The display name on Account sends only the token. Its message is beside the button."""
    page = go("/account")
    names = "SELECT id, display_name FROM users ORDER BY id"
    before = _sql(live_server, names)
    _somebody_else(page, live_server["url"], second_person)
    name = page.locator('input[x-model="displayName"]')
    name.fill("Not Theirs")
    with _refused(page, "/api/account/display-name"):
        page.locator('button[\\@click="saveName()"]').click()
    expect(page.get_by_test_id("account-name-result")).to_have_text(REFUSED)
    expect(name).to_have_value("Not Theirs")
    _stayed(page, f"{live_server['url']}/account")
    assert _sql(live_server, names) == before


def test_a_settings_card_keeps_its_text_and_saves_once_the_person_is_back(
        live_server, go, setup_admin, second_person):
    page = go("/settings?tab=library")
    base = live_server["url"]
    stored = "SELECT value FROM settings WHERE key = 'trash_retention_days'"
    before, url = _sql(live_server, stored), page.url
    field = page.locator("#trash_retention_days")
    typed = "365" if field.input_value() != "365" else "364"
    field.fill(typed)
    _somebody_else(page, base, second_person)
    with _refused(page, "/api/settings/trash"):
        page.locator("#trash-save").click()
    assert _toasts(page) == SAID_ONCE
    expect(field).to_have_value(typed)
    expect(page.locator("#trash-message")).to_be_empty()
    _stayed(page, url)
    assert _sql(live_server, stored) == before

    _somebody_else(page, base, setup_admin)  # the person of this page, with a new token
    try:
        with page.expect_response(lambda r: "/api/settings/trash" in r.url) as saved:
            page.locator("#trash-save").click()
        assert saved.value.ok
        assert _sql(live_server, stored) == [(typed,)]
    finally:
        conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
        conn.execute("DELETE FROM settings WHERE key = 'trash_retention_days'")
        conn.executemany("INSERT INTO settings (key, value) VALUES ('trash_retention_days', ?)", before)
        conn.commit()
        conn.close()


def test_a_stream_is_refused_at_its_own_button_and_can_be_pressed_again(live_server, go, second_person):
    """One stream of each script file that opens one. A stream answers 200 with an
    error frame, so the browser logs nothing."""
    page = go("/settings?tab=data")
    url = page.url
    _somebody_else(page, live_server["url"], second_person)
    series = page.get_by_test_id("series-backfill")

    def press(button, address, message):
        for _ in range(2):
            expect(button).to_be_enabled()
            with page.expect_response(lambda r: address in r.url and "page_owner=" in r.url) as answer:
                button.click()
            assert answer.value.status == 200
            expect(message).to_have_text(NOT_STARTED)

    press(series.get_by_role("button", name="Fetch Missing Series"),
          "/api/hardcover/series-backfill/stream", series.get_by_role("status"))
    page.get_by_test_id("tab-integrations").click()
    for name in ("komga", "kavita", "romm"):
        press(page.locator(f"#{name}-sync"), f"/api/{name}/sync/stream", page.locator(f"#{name}-result"))
    expect(page.get_by_text(re.compile("Connection( to sync stream was)? lost"))).to_have_count(0)
    assert _toasts(page) == []
    _stayed(page, url, refusals=0)


def test_a_stream_pressed_after_signing_out_elsewhere_says_why(browser, server_factory, signed_in):
    """A run that is not refused reads the whole library, so it needs its own server."""
    server = server_factory()
    creds = _run_setup_wizard(browser, server["url"])
    page = signed_in(server, creds)
    base = server["url"]
    page.goto(f"{base}/settings?tab=data")
    page.wait_for_load_state("networkidle")
    url = page.url
    page.evaluate("window.__samePage = true; window.__toasts = []")
    other = attach_page_guard(page.context.new_page())
    other.goto(f"{base}/")
    with other.expect_navigation(url=f"{base}/login"):
        other.evaluate("document.querySelector('form[action$=\"/logout\"]').submit()")
    series = page.get_by_test_id("series-backfill")
    fetch = series.get_by_role("button", name="Fetch Missing Series")

    def press(button, address, message, sentence):
        with page.expect_response(lambda r: address in r.url and "page_owner=" in r.url) as answer:
            button.click()
        assert answer.value.status == 200
        expect(message).to_have_text(sentence)

    signed_out = "You are signed out, so nothing was started. Sign in in another tab, then try again here."
    backfill = "/api/hardcover/series-backfill/stream"
    press(fetch, backfill, series.get_by_role("status"), signed_out)
    page.get_by_test_id("tab-integrations").click()
    for name in ("komga", "kavita", "romm"):
        press(page.locator(f"#{name}-sync"), f"/api/{name}/sync/stream",
              page.locator(f"#{name}-result"), signed_out)
    expect(page.get_by_text(re.compile("Connection( to sync stream was)? lost"))).to_have_count(0)
    assert _toasts(page) == []
    assert page.evaluate("window.__samePage") is True
    assert page.url.split("?")[0] == url.split("?")[0]

    _fill_sign_in(other, base, creds)
    assert_page_clean(other)
    other.close()
    page.get_by_test_id("tab-data").click()
    press(fetch, backfill, series.get_by_role("status"),
          "Shelf has no Hardcover token. A server admin can save one under Settings → Integrations.")
    assert page.evaluate("window.__samePage") is True


# --- callers that worded a refusal in their own way ---------------------------------


def _dialogs(page):
    """Accept every native dialog, and keep what each one said (G28)."""
    said = []

    def accept(dialog):
        said.append((dialog.type, dialog.message))
        dialog.accept()

    page.on("dialog", accept)
    return said


def _deletes(page):
    sent = []
    page.on("request", lambda r: sent.append(r.url) if r.method == "DELETE" else None)
    return sent


def _delete_selected(page):
    page.get_by_role("button", name="Delete Selected", exact=True).click()


def test_move_to_trash_stops_at_the_first_refusal(live_server, go, elsewhere):
    word, items = _seed(live_server, "One", "Two", "Three")
    page = go(f"/browse?q={word}")
    _select_on_browse(page, items)
    said, sent = _dialogs(page), _deletes(page)
    before, url = _item_rows(live_server, *items), page.url
    elsewhere(page)
    with _refused(page, f"/api/items/{items[0]}", "DELETE"):
        _delete_selected(page)
    expect(page.locator("#toast-container")).to_contain_text(REFUSED)
    assert _toasts(page) == [[f"No items were moved to Trash. {REFUSED}", "bg-shelf-error"]]
    assert said == [("confirm", "Move 3 items to Trash?")]
    expect(page.get_by_text("3 selected", exact=True)).to_be_visible()
    _stayed(page, url)
    assert len(sent) == 1
    assert _item_rows(live_server, *items) == before


@pytest.mark.parametrize("answer, cause", [
    ({"json": {"ok": False, "message": "Said by Shelf"}}, "Said by Shelf"),
    ({"json": None}, REFUSED),
    ({"body": "not json"}, REFUSED),
], ids=["its sentence", "null", "not json"])
def test_move_to_trash_counts_what_moved_before_the_refusal(live_server, go, answer, cause):
    """The person changed between two of its requests. No reload, which would bring a
    page of the other person."""
    word, items = _seed(live_server, "One", "Two", "Three")
    page = go(f"/browse?q={word}")
    _select_on_browse(page, items)
    page.evaluate("window.__samePage = true")
    said, sent = _dialogs(page), _deletes(page)
    answers = [{"status": 200, "body": ""}, {"status": 409, **answer}]
    page.route(re.compile(r"/api/items/\d+$"), lambda route: route.fulfill(**answers[len(sent) - 1]))
    with _refused(page, f"/api/items/{items[1]}", "DELETE"):
        _delete_selected(page)
    expect(page.locator("#toast-container")).to_contain_text(cause)
    assert _toasts(page) == [
        [f"Moved to Trash: 1. Not moved and still selected: 2. {cause}", "bg-shelf-error"]]
    assert said == [("confirm", "Move 3 items to Trash?")]
    expect(page.get_by_text("2 selected", exact=True)).to_be_visible()
    assert len(sent) == 2
    assert page.evaluate("window.__samePage") is True


def test_a_repeated_move_to_trash_renews_its_message_with_the_new_count(live_server, go):
    """The first run moves one item and is then refused. The second is refused at once."""
    word, items = _seed(live_server, "One", "Two", "Three")
    page = go(f"/browse?q={word}")
    _select_on_browse(page, items)
    page.evaluate("window.__samePage = true")
    _dialogs(page)
    sent, url = _deletes(page), page.url
    refusal = {"status": 409, "json": {"ok": False, "message": REFUSED}}
    answers = [{"status": 200, "body": ""}, refusal, refusal]
    page.route(re.compile(r"/api/items/\d+$"), lambda route: route.fulfill(**answers[len(sent) - 1]))

    def press():
        with _refused(page, f"/api/items/{items[1]}", "DELETE"):
            _delete_selected(page)

    _press_again_in_the_fade(
        page, press, f"Moved to Trash: 1. Not moved and still selected: 2. {REFUSED}",
        f"No items were moved to Trash. {REFUSED}")
    assert len(sent) == 3
    expect(page.get_by_text("2 selected", exact=True)).to_be_visible()
    _stayed(page, url, refusals=2)


def _held_answer(page, part, method="POST"):
    """Let the request reach Shelf, and keep its answer: the list gets (route, answer)."""
    held = []

    def hold(route):
        if route.request.method == method:
            held.append((route, route.fetch()))
        else:
            route.fallback()

    page.route(part, hold)
    return held


def _reload_with(page, held):
    """Give the kept answer. The page then reloads, as the owner of the moment."""
    [(route, answer)] = held
    assert answer.status == 200
    with page.expect_navigation():
        route.fulfill(response=answer)


def _said_and_nothing_selected(page, message, kind):
    expect(page.locator("#toast-container")).to_contain_text(message)
    assert _toasts(page) == [[message, kind]]
    expect(page.get_by_role("button", name="Select", exact=True)).to_be_visible()
    expect(page.get_by_test_id("bulk-bar")).to_be_hidden()


def test_a_bulk_change_does_not_hand_its_selection_to_somebody_else(live_server, go, elsewhere):
    """The change went through, and then the owner changed before the reload."""
    word, items = _seed(live_server, "One", "Two")
    page = go(f"/browse?q={word}")
    _select_on_browse(page, items)
    page.locator('select[x-model="bulkTypeVal"]').select_option("comic")
    held = _held_answer(page, "**/api/items/bulk-update")
    page.locator('button[x-show="bulkTypeVal"]').click()
    _wait_held(page, held)
    elsewhere(page)
    _reload_with(page, held)
    _said_and_nothing_selected(page, "Updated 2 items", "bg-shelf-success")


def test_a_partial_move_to_trash_does_not_hand_its_selection_to_somebody_else(
        live_server, go, second_person):
    word, items = _seed(live_server, "One", "Two")
    page = go(f"/browse?q={word}")
    _select_on_browse(page, items)
    _dialogs(page)
    page.route(f"**/api/items/{items[0]}", lambda route: route.fulfill(status=500, body="no"))
    held = _held_answer(page, f"**/api/items/{items[1]}", "DELETE")
    _delete_selected(page)
    _wait_held(page, held)
    _somebody_else(page, live_server["url"], second_person)
    _reload_with(page, held)
    _said_and_nothing_selected(
        page, "Moved to Trash: 1. Not moved and still selected: 1.", "bg-shelf-error")
    expect(page.locator(f"a[data-item-id='{items[0]}']")).to_be_visible()


def test_the_features_panel_says_the_sentence(live_server, go, second_person):
    page = go("/settings?tab=features")
    said = _dialogs(page)
    toggle = page.get_by_test_id("feature-toggle-series")
    label, url = toggle.inner_text(), page.url
    flags = "SELECT key, value FROM settings WHERE key LIKE '%series%' ORDER BY key"
    before = _sql(live_server, flags)
    _somebody_else(page, live_server["url"], second_person)
    with _refused(page, "/api/settings/features/series"):
        toggle.click()
    expect(toggle).to_be_enabled()
    expect(toggle).to_have_text(label)
    assert said == [("alert", REFUSED)]
    _stayed(page, url)
    assert _sql(live_server, flags) == before


@pytest.mark.parametrize("with_a_sentence", [True, False])
def test_a_clean_up_whose_save_is_refused_says_why_and_does_not_run(
        browser, server_factory, signed_in, with_a_sentence):
    """The card shows only with an Audiobookshelf address, so it needs its own server."""
    server = server_factory({"ABS_URL": "http://abs-env.invalid:13378", "ABS_TOKEN": "env-token"})
    page = signed_in(server, _run_setup_wizard(browser, server["url"]))
    libraries = "**/api/sync/audiobookshelf/libraries"

    def answer(route):
        if route.request.method == "GET":
            route.fulfill(json={"ok": True, "households": [{"id": 1, "name": "Home"}], "libraries": [
                {"id": "a", "name": "Audio Alpha", "media_type": "book", "included": True, "household_id": 1},
                {"id": "b", "name": "Audio Beta", "media_type": "book", "included": False, "household_id": 1}]})
        elif with_a_sentence:
            route.continue_()  # the real refusal
        else:
            route.fulfill(status=409, body="")

    page.route(libraries, answer)
    cleaned = []
    page.route(f"{libraries}/cleanup", lambda route: (cleaned.append(1), route.fulfill(json={"ok": True})))
    said = _dialogs(page)
    page.goto(f"{server['url']}/settings")
    page.wait_for_load_state("networkidle")
    page.get_by_test_id("tab-integrations").click()
    page.locator('div[x-data="absLibraries"]').get_by_role("button", name="Manage Libraries").click()
    expect(page.get_by_text("Audio Alpha")).to_be_visible()
    button = page.get_by_test_id("abs-cleanup")
    url = page.url
    _somebody_else(page, server["url"], _add_person(server["data_dir"]))
    with _refused(page, "/api/sync/audiobookshelf/libraries"):
        button.click()
    expect(button).to_be_enabled()
    assert _toasts(page) == [[REFUSED if with_a_sentence else "Cleanup failed", "bg-shelf-error"]]
    assert len(said) == 1 and said[0][0] == "confirm"
    assert said[0][1].startswith("Move to Trash the Shelf items from unchecked libraries")
    _stayed(page, url)
    assert cleaned == []


# --- plain forms: the page asks before it lets one go --------------------------------

SIGNED_OUT = "You are signed out. Sign in and try again."
IMAGE = Path(__file__).resolve().parents[2] / "static" / "icons" / "icon-192.png"


def _posts(page):
    """The path of every POST this page sends, in order."""
    sent = []
    page.on("request", lambda r: sent.append(urlsplit(r.url).path) if r.method == "POST" else None)
    return sent


@pytest.fixture
def plain_form(live_server, go):
    """A plain form with typed text, on an open page: the page, the form, its text field,
    its button, its path, and stored(), the rows that it changes."""
    typed = f"Typed {uuid.uuid4().hex[:8]}"
    page = go("/settings?tab=library")
    form = page.get_by_test_id("borrower-add")
    field = form.locator("input[name=name]")
    field.fill(typed)
    yield {"page": page, "form": form, "field": field, "button": form.get_by_role("button", name="Add"),
           "path": "/api/borrowers", "typed": typed,
           "stored": lambda: _sql(live_server, "SELECT name FROM borrowers WHERE name = ?", typed)}
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    conn.execute("DELETE FROM borrowers WHERE name = ?", (typed,))
    conn.commit()
    conn.close()


@pytest.fixture
def edit_form(live_server, go):
    """The edit form, which htmx sends, in the same shape. More is in test_item_edit_refused.py."""
    typed = f"Typed {uuid.uuid4().hex[:8]}"
    _, [item] = _seed(live_server, "Book")
    page = go(f"/item/{item}/edit")
    field = page.locator("#notes")
    field.fill(typed)
    return {"page": page, "field": field, "button": page.get_by_test_id("save-btn"),
            "path": f"/api/items/{item}", "typed": typed,
            "stored": lambda: _sql(live_server, "SELECT notes FROM items WHERE id = ?", item)}


@pytest.fixture(params=["person", "library", "signed out"])
def left_behind(request, live_server, setup_admin):
    """(leave(page), come_back(page), sentence): the page is no longer the browser's own,
    and then it is again."""
    base = live_server["url"]
    if request.param == "library":
        library = request.getfixturevalue("second_library")
        return (lambda page: _switch_library(page, base, library),
                lambda page: _switch_library(page, base, 1), REFUSED)

    def come_back(page):
        _sign_in_again(page, base, setup_admin)

    if request.param == "person":
        creds = request.getfixturevalue("second_person")
        return lambda page: _somebody_else(page, base, creds), come_back, REFUSED

    def sign_out(page):
        page.context.clear_cookies()
        page.evaluate("window.__samePage = true")

    return sign_out, come_back, SIGNED_OUT


def test_a_plain_form_keeps_its_text_and_saves_once_the_page_is_its_own_again(plain_form, left_behind):
    form = plain_form
    leave, come_back, sentence = left_behind
    page, before, url = form["page"], form["stored"](), form["page"].url
    leave(page)
    sent = _posts(page)
    with page.expect_response(lambda r: r.url.endswith("/api/page-check")):
        form["button"].click()
    expect(page.locator("#toast-container")).to_contain_text(sentence)
    assert _toasts(page) == [[sentence, "bg-shelf-error"]]
    expect(form["field"]).to_have_value(form["typed"])
    # The answer to a signed-out question is the sign-in page, which is no error.
    _stayed(page, url, refusals=1 if sentence == REFUSED else 0)
    assert sent == ["/api/page-check"]
    assert form["stored"]() == before

    come_back(page)
    with page.expect_navigation():
        form["button"].click()
    assert sent == ["/api/page-check", "/api/page-check", form["path"]]
    assert form["stored"]() == [(form["typed"],)]


def test_a_repeated_press_on_a_plain_form_renews_the_message(plain_form, left_behind):
    form = plain_form
    leave, _, sentence = left_behind
    page, url = form["page"], form["page"].url
    leave(page)
    sent = _posts(page)

    def press():
        with page.expect_response(lambda r: r.url.endswith("/api/page-check")):
            form["button"].click()

    _press_again_in_the_fade(page, press, sentence)
    assert sent == ["/api/page-check"] * 2
    expect(form["field"]).to_have_value(form["typed"])
    _stayed(page, url, refusals=2 if sentence == REFUSED else 0)


def test_an_edit_form_of_another_person_is_refused_without_a_question(live_server, edit_form, second_person):
    form = edit_form
    page, before, url = form["page"], form["stored"](), form["page"].url
    _somebody_else(page, live_server["url"], second_person)
    sent = _posts(page)
    with _refused(page, form["path"]):
        form["button"].click()
    assert _toasts(page) == SAID_ONCE
    expect(form["field"]).to_have_value(form["typed"])
    _stayed(page, url)
    assert sent == [form["path"]]
    assert form["stored"]() == before


def test_a_chosen_cover_file_goes_out_with_the_edit_form(live_server, edit_form):
    form = edit_form
    page, item = form["page"], form["path"].rsplit("/", 1)[1]
    page.locator('#item-edit-form input[type="file"][name="cover"]').set_input_files(IMAGE)
    with page.expect_navigation(url=f"{live_server['url']}/item/{item}"):
        form["button"].click()
    assert form["stored"]() == [(form["typed"],)]
    [[cover]] = _sql(live_server, "SELECT cover_path FROM items WHERE id = ?", item)
    assert cover and (live_server["data_dir"] / cover).stat().st_size > 0


def test_two_quick_presses_ask_once_and_save_once(plain_form):
    form = plain_form
    page, sent, held = form["page"], _posts(form["page"]), []
    page.route("**/api/page-check", lambda route: held.append(route))
    with page.expect_request("**/api/page-check"):
        form["button"].click()
    form["button"].click()
    _toasts(page)  # two frames: a second question would be out
    assert sent == ["/api/page-check"]
    with page.expect_navigation():
        held[0].continue_()
    assert sent == ["/api/page-check", form["path"]]
    assert form["stored"]() == [(form["typed"],)]


def test_a_cancel_in_a_delete_question_sends_nothing(live_server, go):
    name = f"Kept {uuid.uuid4().hex[:8]}"
    conn = scoped_connect(live_server["data_dir"] / "shelf.db")
    borrower = conn.execute("INSERT INTO borrowers (name, household_id) VALUES (?, 1) RETURNING id",
                            (name,)).fetchone()[0]
    conn.commit()
    conn.close()
    page = go("/settings?tab=library")
    page.evaluate("window.__samePage = true")
    said, sent, url = [], _posts(page), page.url

    def dismiss(dialog):
        said.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", dismiss)
    page.locator(f'form[action="/api/borrowers/{borrower}/delete"] button').click()
    assert said == [f"Remove borrower '{name}'?"]
    _stayed(page, url, refusals=0)
    assert sent == []
    assert _sql(live_server, "SELECT name FROM borrowers WHERE id = ?", borrower) == [(name,)]
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    conn.execute("DELETE FROM borrowers WHERE id = ?", (borrower,))
    conn.commit()
    conn.close()


def _keep_the_page(page, path):
    """Answer the form itself with a 204, on which a browser stays where it is."""
    forms = []

    def answer(route):
        forms.append(route.request)
        route.fulfill(status=204)

    page.route(re.compile(re.escape(path) + r"(\?|$)"), answer)
    return forms


def _own_address(page, form):
    """The form went to its own address, with the page's owner added to the query."""
    owner = page.locator('meta[name="shelf-page-owner"]').get_attribute("content")
    assert owner.startswith("1:")
    return urlsplit(form.url).query, {"page_owner": [owner]}


@pytest.mark.parametrize("answer", [
    lambda route: route.fulfill(status=429, headers={"Retry-After": "9"}, body="Too many requests"),
    lambda route: route.fulfill(status=500, body="broken"),
    lambda route: route.abort(),
], ids=["429", "500", "cut connection"])
def test_a_question_that_fails_lets_the_form_go_out(plain_form, answer):
    """Twice, because the page may stay after a form, as it does for Download Backup."""
    form = plain_form
    page = form["page"]
    action = form["form"].get_attribute("action")
    page.route("**/api/page-check", answer)
    forms = _keep_the_page(page, form["path"])
    for n in (1, 2):
        with page.expect_response(lambda r: urlsplit(r.url).path == form["path"]):
            form["button"].click()
        assert len(forms) == n
        query, expected = _own_address(page, forms[-1])
        assert parse_qs(query) == expected
        assert parse_qs(forms[-1].post_data_buffer.decode())["name"] == [form["typed"]]
        # Scripts and tests find a form by its address.
        assert form["form"].get_attribute("action") == action
    assert _toasts(page) == []


def test_an_unanswered_question_lets_the_form_go_out_after_four_seconds(plain_form):
    form = plain_form
    page, held = form["page"], []
    page.route("**/api/page-check", lambda route: held.append(route))
    forms = _keep_the_page(page, form["path"])
    page.clock.install()
    page.clock.pause_at(page.evaluate("Date.now()") / 1000 + 5)
    with page.expect_request("**/api/page-check"):
        form["button"].click()
    page.clock.run_for(3900)
    page.evaluate("0")
    assert forms == []
    with page.expect_response(lambda r: urlsplit(r.url).path == form["path"]):
        page.clock.run_for(200)
    assert len(forms) == len(held) == 1


def test_download_backup_works_twice_in_a_row(go):
    page = go("/settings?tab=data")
    page.evaluate("window.__samePage = true")
    sent, url = _posts(page), page.url
    for _ in range(2):
        with page.expect_download() as download:
            page.get_by_role("button", name="Download Backup").click()
        assert download.value.path().stat().st_size > 0
    assert sent == ["/api/page-check", "/api/settings/backup"] * 2
    _stayed(page, url, refusals=0)


@pytest.fixture
def stale_reader_page(live_server, go, setup_admin, second_person, second_library):
    """A page the admin opened while reading as a reader. Then the second person, a member
    of both libraries, signed in. It offers every way out, under a token that has gone."""
    db_path = live_server["data_dir"] / "shelf.db"
    conn = scoped_connect(db_path)
    reader = conn.execute("INSERT INTO users (username, password, display_name, role, managed) "
                          "VALUES (?, '!', 'Way Out', 'viewer', 1) RETURNING id",
                          (f"~reader-{uuid.uuid4().hex[:8]}",)).fetchone()[0]
    conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'viewer')", (reader,))
    conn.execute("INSERT INTO reader_guardians (household_id, reader_id, guardian_id) "
                 "SELECT 1, ?, id FROM users WHERE username = ?", (reader, setup_admin["username"]))
    conn.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, 'member')",
                 (second_library, second_person["id"]))
    conn.commit()
    conn.close()
    page = go("/")
    page.get_by_test_id("account-menu-button").click()
    with page.expect_navigation():
        page.locator(f'[data-testid="reading-as-option"][data-reader-id="{reader}"]').click()
    expect(page.get_by_test_id("reading-as-banner")).to_be_visible()
    _somebody_else(page, live_server["url"], second_person)
    yield page
    conn = sqlite3.connect(str(db_path))
    conn.execute("DELETE FROM reader_guardians WHERE reader_id = ?", (reader,))
    conn.execute("DELETE FROM household_members WHERE user_id = ?", (reader,))
    conn.execute("DELETE FROM users WHERE id = ?", (reader,))
    conn.commit()
    conn.close()


@pytest.mark.parametrize("way", ["switch library", "back to me", "sign out"])
def test_the_ways_out_of_a_page_work_and_do_not_ask(live_server, stale_reader_page, second_person,
                                                    second_library, way):
    page, base = stale_reader_page, live_server["url"]
    sent = _posts(page)
    if way != "back to me":
        page.get_by_test_id("account-menu-button").click()
    button, path, lands = {
        "switch library": (page.locator(f'[data-testid="account-menu-switch"][data-library-id="{second_library}"]'),
                           f"/api/libraries/{second_library}/switch", "/"),
        "back to me": (page.get_by_test_id("reading-as-back"), "/reading-as", "/"),
        "sign out": (page.get_by_test_id("account-menu-logout"), "/logout", "/login"),
    }[way]
    with page.expect_navigation(url=base + lands):
        button.click()
    assert sent == [path]
    if way != "sign out":
        library = second_library if way == "switch library" else 1
        assert page.locator('meta[name="shelf-page-owner"]').get_attribute(
            "content") == f"{library}:{second_person['id']}:"


def test_a_change_between_the_question_and_the_form_is_refused_by_the_server(
        live_server, plain_form, second_person):
    form = plain_form
    page, before, held = form["page"], form["stored"](), []
    page.route("**/api/page-check", lambda route: held.append(route))
    with page.expect_request("**/api/page-check"):
        form["button"].click()
    _somebody_else(page, live_server["url"], second_person)
    with page.expect_response(lambda r: urlsplit(r.url).path == form["path"]) as answer:
        held[0].fulfill(status=204)
    assert answer.value.status == 409
    # A notice page that links home and never says to reload: a reload would send the
    # refused form again.
    notice = page.get_by_test_id("reading-as-stale")
    expect(notice).to_be_visible()
    expect(notice).not_to_contain_text(re.compile("reload", re.I))
    expect(page.get_by_test_id("reading-as-stale-home")).to_have_attribute("href", "/")
    assert form["stored"]() == before


# --- the `fetch` wrapper ------------------------------------------------------------

# Stands where the browser's own fetch is, so it sees what the wrapper in app.js hands on.
_RECORD_FETCH = """
(() => {
    const real = window.fetch;
    window.fetch = function (input, init) {
        const url = input instanceof Request ? input.url : String(input);
        if (!url.includes('/probe')) return real.apply(this, arguments);
        window.__handed = {input, init, count: arguments.length};
        return Promise.resolve(new Response(null, {status: 204}));
    };
})();
"""

_WRAPPED = """async () => {
    const args = ARGS;
    const before = JSON.stringify(args[1]);
    await fetch(...args);
    const {input, init, count} = window.__handed;
    const request = new Request(input, init);
    return {
        owner: request.headers.get('X-Shelf-Page-Owner'), person: request.headers.get('X-Shelf-Reading-As'),
        own: request.headers.get('X-Own'), method: request.method, body: await request.text(),
        sameInput: input === args[0], sameOptions: init === args[1] && count === args.length,
        unchanged: JSON.stringify(args[1]) === before &&
            !(args[1] && args[1].headers instanceof Headers && args[1].headers.has('X-Shelf-Page-Owner')) &&
            !(args[0] instanceof Request && args[0].headers.has('X-Shelf-Page-Owner')),
    };
}"""


@pytest.fixture
def wrapped(go):
    """wrapped(code) -> what the browser's fetch gets for `fetch(...code)`, and the page's owner."""
    page = go("/account")
    page.add_init_script(_RECORD_FETCH)
    page.reload()
    page.wait_for_load_state("networkidle")
    owner = page.locator('meta[name="shelf-page-owner"]').get_attribute("content")
    assert owner.startswith("1:")

    def call(code):
        return page.evaluate(_WRAPPED.replace("ARGS", code))

    return call, owner


@pytest.mark.parametrize("code, method, body", [
    ("['/probe', {method: 'POST', headers: {'X-Own': '1'}, body: 'b'}]", "POST", "b"),
    ("['/probe', {method: 'PUT', headers: {'X-Own': '1'}}]", "PUT", ""),
    ("['/probe', {method: 'PATCH', headers: {'X-Own': '1'}}]", "PATCH", ""),
    ("['/probe', {method: 'delete', headers: {'X-Own': '1'}}]", "DELETE", ""),
    ("[new URL('/probe', location.href), {method: 'POST', headers: new Headers({'X-Own': '1'}), body: 'b'}]",
     "POST", "b"),
    ("[location.origin + '/probe', {method: 'POST', headers: [['X-Own', '1']]}]", "POST", ""),
    ("[new Request('/probe', {method: 'POST', headers: {'X-Own': '1'}, body: 'b'})]", "POST", "b"),
    ("[new Request('/probe', {method: 'POST', headers: {'X-Old': '1'}}), {headers: {'X-Own': '1'}}]", "POST", ""),
], ids=["post", "put", "patch", "small letters", "Headers", "pairs", "Request", "Request and options"])
def test_a_write_by_fetch_names_the_pages_owner(wrapped, code, method, body):
    call, owner = wrapped
    assert call(code) == {"owner": owner, "person": "self", "own": "1", "method": method, "body": body,
                          "sameInput": True, "sameOptions": False, "unchanged": True}


def test_a_write_without_headers_names_the_owner_too(wrapped):
    call, owner = wrapped
    got = call("['/probe', {method: 'POST'}]")
    assert (got["owner"], got["person"]) == (owner, "self")


@pytest.mark.parametrize("code", [
    "['/probe']",
    "['/probe', {headers: {'X-Own': '1'}}]",
    "[new Request('/probe')]",
    "['https://elsewhere.invalid/probe', {method: 'POST', headers: {'X-Own': '1'}}]",
], ids=["read", "read with options", "Request", "another origin"])
def test_every_other_fetch_goes_out_as_it_came(wrapped, code):
    got = wrapped[0](code)
    assert (got["owner"], got["person"]) == (None, None)
    assert got["sameInput"] and got["sameOptions"]
