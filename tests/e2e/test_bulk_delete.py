"""E2E coverage for Browse's Delete Selected, where only confirmed moves are
counted, and for the selection that the other bulk actions leave.

Delete sends one DELETE per item. Its tests fake the answer to one of them and
read what the user is told, what stays selected and what is in Trash.

Every toast is recorded as it is raised (G82), with the document that raised
it: the page reloads after some endings, and where a toast shows is part of
what these tests assert. Each test searches for its own title prefix, so rows
from other files are never on the page (G34).
"""
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _CONSOLE_ERRORS_ATTR,
    _run_setup_wizard,
    _wait_held,
    assert_page_clean,
    assert_page_quiet,
    attach_page_guard,
    insert_item,
    open_bulk_actions,
)

pytestmark = pytest.mark.e2e

_WIDTHS = {
    "desktop": {"viewport": {"width": 1280, "height": 800}},
    "mobile": {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True},
}

_NO_REPLY = "No reply from Shelf. One item may have moved; you can try again."
_RATE = "Too many requests — try again in 42 s"
_ONE_OF_THREE = "Moved to Trash: 1. Not moved and still selected: 2."

_WATCH = """
new MutationObserver(function (muts) {
    muts.forEach(function (m) {
        if (!m.target || m.target.id !== 'toast-container') return;
        m.addedNodes.forEach(function (n) {
            window.__recordToast(performance.timeOrigin, n.textContent, n.className);
        });
    });
}).observe(document, { childList: true, subtree: true });
"""


class _Browse:
    """One signed-in page on Browse with three seeded cards selected.

    `query` is added to the address, to open Browse with a filter already set.
    """

    def __init__(self, browser, server, credentials, width, prefix, query="", **item):
        self.server = server
        self.touch = width == "mobile"
        self.ctx = browser.new_context(**_WIDTHS[width])
        self.page = page = attach_page_guard(self.ctx.new_page())
        self.toasts = []    # (document, text, class)
        self.confirms = []  # G28: recorded, then asserted
        self.deletes = []   # item ids, in the order they were sent
        self.posts = []     # the body of each other bulk action
        page.expose_binding("__recordToast",
                            lambda _src, doc, text, cls: self.toasts.append((doc, text, cls)))
        page.add_init_script(_WATCH)
        page.on("dialog", self._accept)
        page.on("request", self._on_request)
        page.goto(f"{server['url']}/login")
        page.fill("input[name=username]", credentials["username"])
        page.fill("input[name=password]", credentials["password"])
        page.click("button[type=submit]")
        page.wait_for_url(f"{server['url']}/", timeout=10_000)

        prefix = self.prefix = f"{prefix}{width}"
        self.ids = [
            insert_item(server["data_dir"], title=f"{prefix} {n}", **{"media_type": "book", **item})
            for n in ("One", "Two", "Three")
        ]
        page.goto(f"{server['url']}/browse?q={prefix}{query}")
        page.wait_for_load_state("networkidle")
        expect(page.locator("a[data-item-id]")).to_have_count(3)
        self.press(page.get_by_role("button", name="Select", exact=True))
        expect(page.get_by_role("button", name="Select All", exact=True)).to_be_visible()
        for count, item_id in enumerate(self.ids, start=1):
            self.press(page.locator(f"a[data-item-id='{item_id}']"))
            self.expect_selected(self.ids[:count])
        open_bulk_actions(page)
        self.document = self._document()

    def _accept(self, dialog):
        self.confirms.append(dialog.message)
        dialog.accept()

    def _on_request(self, request):
        match = re.search(r"/api/items/(\d+)$", request.url)
        if request.method == "DELETE" and match:
            self.deletes.append(int(match.group(1)))
        elif request.method == "POST" and re.search(r"/api/(items/bulk-|digitization/bulk$)", request.url):
            self.posts.append(request.post_data_json)

    def _document(self):
        return self.page.evaluate("() => performance.timeOrigin")

    def press(self, locator):
        locator.tap() if self.touch else locator.click()

    def delete_selected(self):
        open_bulk_actions(self.page)  # closed again if the selection was empty in between
        self.press(self.page.get_by_role("button", name="Delete Selected", exact=True))

    def route(self, answers):
        """Answer the n-th DELETE (from 0) with `answers[n]`; the rest go through."""
        sent = []

        def handle(route):
            if route.request.method != "DELETE":
                route.fallback()
                return
            sent.append(route)
            answers.get(len(sent) - 1, lambda r: r.continue_())(route)

        self.page.route("**/api/items/*", handle)

    def unroute(self):
        self.page.unroute("**/api/items/*")

    def wait(self, ready, what):
        """Poll from Python (G21) until `ready()` is true."""
        for _ in range(100):
            if ready():
                return
            self.page.wait_for_timeout(50)
        raise AssertionError(
            f"timed out waiting for {what}; toasts={self.toasts} "
            f"deletes={self.deletes} confirms={self.confirms}"
        )

    def expect_toast(self, text, kind, reloaded):
        """`text` is raised once, as `kind`, in the first document or a later one,
        and is the only word on the outcome."""
        self.wait(lambda: any(t[1] == text for t in self.toasts), repr(text))
        self.page.wait_for_load_state("load")
        self.page.wait_for_timeout(300)
        seen = [t for t in self.toasts if "keyboard shortcuts" not in t[1]]
        assert [t[1] for t in seen] == [text]
        assert f"bg-shelf-{kind}" in seen[0][2].split(), seen
        assert (seen[0][0] != self.document) == reloaded, f"raised in the wrong document: {seen}"
        assert (self._document() != self.document) == reloaded

    def expect_selected(self, ids):
        expect(self.page.get_by_text(f"{len(ids)} selected", exact=True)).to_be_visible()
        ringed = self.page.evaluate(
            "() => [...document.querySelectorAll('a[data-item-id]')]"
            ".filter(a => a.querySelector('.cover-card').classList.contains('ring-2'))"
            ".map(a => Number(a.dataset.itemId))"
        )
        assert sorted(ringed) == sorted(ids)

    def expect_label(self, text):
        """The whole count line of the bulk bar (G314)."""
        expect(self.page.locator("[x-text='selectedLabel']")).to_have_text(text)

    def expect_select_mode_off(self):
        expect(self.page.get_by_role("button", name="Select", exact=True)).to_be_visible()
        expect(self.page.get_by_role("button", name="Select All", exact=True)).to_have_count(0)

    def trashed(self):
        conn = sqlite3.connect(str(self.server["data_dir"] / "shelf.db"))
        try:
            rows = conn.execute(
                "SELECT id FROM items WHERE deleted_at IS NOT NULL AND id IN (?, ?, ?) ORDER BY id",
                self.ids,
            ).fetchall()
            return [r[0] for r in rows]
        finally:
            conn.close()

    def retry(self, unmoved):
        """A second press, with nothing faked, moves exactly `unmoved`."""
        self.unroute()
        self.toasts.clear()
        self.confirms.clear()
        self.deletes.clear()
        self.document = self._document()
        self.delete_selected()
        self.expect_toast(f"Moved {len(unmoved)} items to Trash", "success", reloaded=True)
        assert self.confirms == [f"Move {len(unmoved)} items to Trash?"]
        assert self.deletes == unmoved
        assert self.trashed() == self.ids

    def assert_only_the_faked_errors(self, want):
        """Chromium logs each faked failure itself; nothing else may be there (G224)."""
        assert_page_clean(self.page)
        logged = getattr(self.page, _CONSOLE_ERRORS_ATTR)
        assert len(logged) == want, logged
        assert all("Failed to load resource" in line for line in logged), logged


@pytest.fixture(params=list(_WIDTHS))
def browse(request, live_server, browser, setup_admin):
    opened = []

    def open_page(prefix, **item):
        opened.append(_Browse(browser, live_server, setup_admin, request.param, prefix, **item))
        return opened[-1]

    yield open_page
    for b in opened:
        b.ctx.close()


def _painted(page):
    """Two frames: Alpine changes a frame after the state does (G286)."""
    page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")


def _refuse_the_record(page):
    """The browser refuses to store the message and the ids for the next page."""
    page.evaluate("""() => {
        var real = Storage.prototype.setItem;
        Storage.prototype.setItem = function (key, value) {
            if (key === 'shelf-bulk-flash') throw new Error('storage is full');
            real.call(this, key, value);
        };
    }""")


def _rate(route):
    route.fulfill(status=429, headers={"Retry-After": "42"}, body="Rate limit exceeded")


def _status(code):
    return lambda route: route.fulfill(status=code, body="no")


def _lost(route):
    route.abort("failed")


def _lost_after_commit(route):
    route.fetch()
    route.abort("failed")


@pytest.mark.parametrize("case, answer, message, reloaded", [
    ("rate", _rate, f"{_ONE_OF_THREE} {_RATE}", True),
    ("forbidden", _status(403), f"{_ONE_OF_THREE} Shelf did not allow it.", False),
    ("signedout", None, f"{_ONE_OF_THREE} You are signed out. Sign in and try again.", False),
    ("lost", _lost, f"Confirmed moves to Trash: 1. Still selected for retry: 2. {_NO_REPLY}", False),
], ids=["429", "403", "sign-in-redirect", "lost-reply"])
def test_a_stopped_run_keeps_the_unmoved_selected(browse, case, answer, message, reloaded):
    b = browse(f"Bdstop{case}")
    saved = []

    def sign_out_after(route):
        # The next DELETE then gets Shelf's own redirect to the sign-in page.
        answer = route.fetch()
        saved.extend(b.ctx.cookies())
        b.ctx.clear_cookies()
        route.fulfill(response=answer)

    b.route({1: answer} if answer else {0: sign_out_after})
    b.delete_selected()
    b.expect_toast(message, "error", reloaded)
    assert b.confirms == ["Move 3 items to Trash?"]
    assert b.deletes == b.ids[:2], "the third request must not be sent"
    assert b.trashed() == b.ids[:1]
    b.expect_selected(b.ids[1:])

    if saved:
        b.ctx.clear_cookies()
        b.ctx.add_cookies(saved)
    b.retry(b.ids[1:])
    b.assert_only_the_faked_errors(1 if answer else 0)


def test_access_lost_partway_is_said_beside_the_true_count(browse):
    """The auth stage's 403 carries its own event. Its sentence must hold for a
    run whose first move stands, so it speaks of this request only."""
    b = browse("Bdaccess")
    gone = ("You no longer have access here. Shelf refused this request. "
            "Reload the page to see why.")
    count = f"{_ONE_OF_THREE} Shelf did not allow it."
    b.route({1: lambda route: route.fulfill(
        status=403, body="No library membership",
        headers={"HX-Trigger": '{"shelfRefused": {"target": "body", "kind": "access"}}'})})
    b.delete_selected()
    b.wait(lambda: any(t[1] == count for t in b.toasts), repr(count))
    b.page.wait_for_timeout(300)
    said = [t[1] for t in b.toasts if "keyboard shortcuts" not in t[1]]
    assert sorted(said) == sorted([gone, count])
    assert b.deletes == b.ids[:2], "the third request must not be sent"
    assert b.trashed() == b.ids[:1]
    b.expect_selected(b.ids[1:])
    b.assert_only_the_faked_errors(1)


def test_a_failed_item_does_not_stop_the_run(browse):
    b = browse("Bdfail")
    b.route({1: _status(500)})
    b.delete_selected()
    b.expect_toast("Moved to Trash: 2. Not moved and still selected: 1.", "error", reloaded=True)
    assert b.deletes == b.ids
    assert b.trashed() == [b.ids[0], b.ids[2]]
    b.expect_selected([b.ids[1]])
    b.assert_only_the_faked_errors(1)


@pytest.mark.parametrize("case, answer, message", [
    ("rate", _rate, f"No items were moved to Trash. {_RATE}"),
    ("lost", _lost, _NO_REPLY),
], ids=["429", "lost-reply"])
def test_nothing_moved_stays_on_the_page(browse, case, answer, message):
    b = browse(f"Bdnone{case}")
    b.route({0: answer})
    b.delete_selected()
    b.expect_toast(message, "error", reloaded=False)
    assert b.deletes == b.ids[:1]
    assert b.trashed() == []
    b.expect_selected(b.ids)
    b.assert_only_the_faked_errors(1)


def test_all_moved_is_said_after_the_reload(browse):
    b = browse("Bdall")
    b.delete_selected()
    b.expect_toast("Moved 3 items to Trash", "success", reloaded=True)
    assert b.confirms == ["Move 3 items to Trash?"]
    assert b.deletes == b.ids
    assert b.trashed() == b.ids
    b.expect_select_mode_off()
    assert_page_quiet(b.page)
    assert_page_clean(b.page)


def test_a_second_press_during_a_run_is_ignored(browse):
    b = browse("Bdtwice")
    held = []
    b.route({0: held.append})
    b.delete_selected()
    b.wait(lambda: held, "the first DELETE")
    b.delete_selected()
    b.page.wait_for_timeout(300)
    assert b.confirms == ["Move 3 items to Trash?"]
    held[0].continue_()
    b.expect_toast("Moved 3 items to Trash", "success", reloaded=True)
    assert b.deletes == b.ids
    assert_page_quiet(b.page)
    assert_page_clean(b.page)


def test_the_other_bulk_actions_wait_for_the_run(browse):
    """Any of them would reload the page under the run. Changing the selection
    is allowed, and the unmoved items come back."""
    b = browse("Bdwait")
    page = b.page
    page.get_by_test_id("bulk-tag-input").fill("Bdwait Tag")
    page.locator("#bulk-visibility-select").select_option("private")
    page.locator('select[x-model="bulkTypeVal"]').select_option("dvd")
    held = []
    b.route({0: held.append})
    b.delete_selected()
    b.wait(lambda: held, "the first DELETE")

    for button in (
        page.get_by_test_id("bulk-tag-add"),
        page.get_by_test_id("bulk-visibility-apply"),
        page.locator('button[x-show="bulkTypeVal"]'),
    ):
        b.press(button)
        page.wait_for_timeout(200)
        assert b.posts == [], "a competing action was sent during the run"
    # One card off, then all: the first edits the selection in place, and the
    # run must be working from its own copy.
    b.press(page.locator(f"a[data-item-id='{b.ids[0]}']"))
    b.press(page.get_by_role("button", name="Deselect All", exact=True))
    expect(page.get_by_role("button", name="Delete Selected", exact=True)).to_be_hidden()
    assert b.posts == []

    _rate(held[0])
    b.expect_toast(f"No items were moved to Trash. {_RATE}", "error", reloaded=False)
    b.expect_selected(b.ids)
    assert b.posts == []
    assert b.deletes == b.ids[:1]
    assert b.trashed() == []
    b.retry(b.ids)
    b.assert_only_the_faked_errors(1)


@pytest.mark.parametrize("action", ["tag", "visibility", "type"])
def test_delete_waits_for_another_bulk_action(browse, action):
    """The other order: that action's reload would cut a delete run off. A
    failed one lets go, so Delete Selected works again."""
    b = browse(f"Bdafter{action}")
    page = b.page
    if action == "tag":
        url, button = "**/api/items/bulk-tags", page.get_by_test_id("bulk-tag-add")
        page.get_by_test_id("bulk-tag-input").fill("Bdafter Tag")
    elif action == "visibility":
        url, button = "**/api/items/bulk-visibility", page.get_by_test_id("bulk-visibility-apply")
        page.locator("#bulk-visibility-select").select_option("private")
    else:
        url, button = "**/api/items/bulk-update", page.locator('button[x-show="bulkTypeVal"]')
        page.locator('select[x-model="bulkTypeVal"]').select_option("dvd")
    held = []
    page.route(url, lambda route: held.append(route))

    for i, fail in enumerate((
        lambda r: r.fulfill(status=200, json={"ok": False, "message": "Refused for the test"}),
        _lost,
    )):
        b.press(button)
        b.wait(lambda: len(held) > i, "the other action's POST")
        b.delete_selected()
        page.wait_for_timeout(300)
        assert b.confirms == [] and b.deletes == [], "a delete started under another action"
        fail(held[i])
        b.wait(lambda: len([t for t in b.toasts if "bg-shelf-error" in t[2]]) > i, "its error toast")
    b.expect_selected(b.ids)
    b.retry(b.ids)
    b.assert_only_the_faked_errors(1)


def test_a_reply_lost_after_the_move_is_not_called_unmoved(browse):
    b = browse("Bdcommit")
    b.route({1: _lost_after_commit})
    b.delete_selected()
    b.expect_toast(
        f"Confirmed moves to Trash: 1. Still selected for retry: 2. {_NO_REPLY}",
        "error", reloaded=False)
    assert b.deletes == b.ids[:2]
    assert b.trashed() == b.ids[:2]
    b.expect_selected(b.ids[1:])
    b.retry(b.ids[1:])
    b.assert_only_the_faked_errors(1)


def test_a_message_that_cannot_be_stored_is_shown_in_place(browse):
    b = browse("Bdstore")
    _refuse_the_record(b.page)
    b.route({1: _rate})
    b.delete_selected()
    b.expect_toast(f"{_ONE_OF_THREE} {_RATE}", "error", reloaded=False)
    assert b.trashed() == b.ids[:1]
    b.expect_selected(b.ids[1:])
    b.assert_only_the_faked_errors(1)


# Each of the four edits: its field, its button, its address, two values, and what
# the page says after them. Digitization takes owned discs only.
_EDITS = {
    "type": ('select[x-model="bulkTypeVal"]', 'button[x-show="bulkTypeVal"]',
             "**/api/items/bulk-update", ("comic", "book"), ("Updated 3 items",) * 2),
    "tag": ("#bulk-tag", "[data-testid='bulk-tag-add']",
            "**/api/items/bulk-tags", ("Bdkeep One", "Bdkeep Two"),
            ("Added Bdkeep One to 3 item(s)", "Added Bdkeep Two to 3 item(s)")),
    "visibility": ("#bulk-visibility-select", "[data-testid='bulk-visibility-apply']",
                   "**/api/items/bulk-visibility", ("private", "household"), ("Updated 3 items",) * 2),
    "digitization": ("#bulk-digitization-select", "[data-testid='bulk-digitization-apply']",
                     "**/api/digitization/bulk", ("done", "skipped"), ("Updated 3 items.",) * 2),
}


def _open_for(browse, action, prefix):
    discs = {"media_type": "cd", "owned": 1} if action == "digitization" else {}
    return browse(f"{prefix}{action}", **discs)


def _press_edit(b, action, value):
    field, button = (b.page.locator(selector) for selector in _EDITS[action][:2])
    open_bulk_actions(b.page)
    field.fill(value) if action == "tag" else field.select_option(value)
    b.press(button)


@pytest.mark.parametrize("action", list(_EDITS))
def test_an_edit_keeps_the_selection_for_the_next_one(browse, action):
    b = _open_for(browse, action, "Bdkeep")
    for value, message in zip(*_EDITS[action][3:]):
        b.toasts.clear()
        b.posts.clear()
        b.document = b._document()
        _press_edit(b, action, value)
        b.expect_toast(message, "success", reloaded=True)
        assert [post["item_ids"] for post in b.posts] == [b.ids]
        b.expect_selected(b.ids)
        expect(b.page.get_by_role("button", name="Done", exact=True)).to_be_visible()
        if b.touch:
            expect(b.page.get_by_test_id("bulk-actions")).to_have_attribute("aria-expanded", "false")
            expect(b.page.locator("#bulk-panel")).to_be_hidden()
    assert_page_quiet(b.page)
    assert_page_clean(b.page)


@pytest.mark.parametrize("action", list(_EDITS))
def test_an_edit_that_cannot_be_stored_stays_on_the_page(browse, action):
    """A reload would lose the message and the selection."""
    b = _open_for(browse, action, "Bdfull")
    _refuse_the_record(b.page)
    for value, message in zip(*_EDITS[action][3:]):
        b.toasts.clear()
        b.posts.clear()
        _press_edit(b, action, value)
        b.expect_toast(message, "success", reloaded=False)
        assert [post["item_ids"] for post in b.posts] == [b.ids]
        b.expect_selected(b.ids)
    assert_page_quiet(b.page)
    assert_page_clean(b.page)


@pytest.mark.parametrize("action", list(_EDITS))
def test_a_card_tapped_during_an_edit_does_not_change_what_comes_back(browse, action):
    """A tap edits the selection in place, so the edit must keep its own copy."""
    b = _open_for(browse, action, "Bdtap")
    url, values, messages = _EDITS[action][2:]
    held = []
    b.page.route(url, lambda route: held.append(route))
    _press_edit(b, action, values[0])
    b.wait(lambda: held, "the POST")
    b.press(b.page.locator(f"a[data-item-id='{b.ids[0]}']"))
    expect(b.page.get_by_text("2 selected", exact=True)).to_be_visible()
    held[0].continue_()
    b.expect_toast(messages[0], "success", reloaded=True)
    b.expect_selected(b.ids)
    assert_page_quiet(b.page)
    assert_page_clean(b.page)


def _stop_loads(b):
    """Stop the page's clock and every load of Browse; returns the stopped loads."""
    stopped = []

    def stop_load(route):
        # A 204 cancels the page load, as the browser's Stop button does.
        stopped.append(route)
        route.fulfill(status=204)

    b.page.route("**/browse?*", stop_load)
    b.page.clock.install()
    b.page.clock.pause_at(b.page.evaluate("Date.now()") / 1000 + 5)
    # The installed clock has a `timeOrigin` of its own, so mark the page as well.
    b.document = b._document()
    b.page.evaluate("window.__samePage = true")
    return stopped


@pytest.mark.parametrize("action", ["tag", "delete"])
def test_the_buttons_work_again_after_a_stopped_reload(browse, action):
    """The old page stays when its reload is stopped. Until 10 seconds have passed a
    press does nothing, because the reload would cut it off (G287). Then the page
    shows the message itself.

    The page's clock is stopped, so nothing that Alpine has to show appears. The tag
    button is always there."""
    b = browse(f"Bdhalt{action}")
    page = b.page

    if action == "delete":
        b.route({0: _status(500)})
        press, sent, left = b.delete_selected, b.deletes, b.ids[:1]
        message, kind = "Moved to Trash: 2. Not moved and still selected: 1.", "error"
    else:
        def press():
            _press_edit(b, "tag", "Bdhalt Tag")
        sent, left = b.posts, b.ids
        message, kind = "Added Bdhalt Tag to 3 item(s)", "success"

    stopped = _stop_loads(b)
    press()
    b.wait(lambda: stopped, "the reload")
    b.expect_selected(left)
    first = len(sent)

    page.clock.run_for(9900)
    press()
    page.wait_for_timeout(300)
    assert len(sent) == first, "a press while the page may still go was sent"
    assert message not in [t[1] for t in b.toasts]
    page.clock.run_for(200)
    b.expect_toast(message, kind, reloaded=False)
    press()
    b.wait(lambda: len(stopped) == 2, "the second reload")
    if action == "delete":
        assert sent[first:] == left
        assert b.trashed() == b.ids
    else:
        assert [post["item_ids"] for post in sent] == [b.ids, b.ids]
    assert page.evaluate("window.__samePage") is True
    assert_page_clean(page)


def test_done_after_a_stopped_reload_lets_the_items_go(browse):
    """A later visit to Browse in the same tab must not select them again."""
    b = browse("Bddone")
    page = b.page
    stopped = _stop_loads(b)
    _press_edit(b, "tag", "Bddone Tag")
    b.wait(lambda: stopped, "the reload")
    page.clock.run_for(10_100)
    b.expect_toast("Added Bddone Tag to 3 item(s)", "success", reloaded=False)
    assert page.evaluate("window.__samePage") is True
    page.clock.resume()
    page.unroute("**/browse?*")

    b.press(page.get_by_role("button", name="Done", exact=True))
    b.expect_select_mode_off()
    page.goto(f"{b.server['url']}/browse?q={b.prefix}+One")
    expect(page.locator("a[data-item-id]")).to_have_count(1)
    _painted(page)
    b.expect_select_mode_off()
    assert [t[1] for t in b.toasts if "keyboard shortcuts" not in t[1]] == ["Added Bddone Tag to 3 item(s)"]
    assert_page_quiet(page)
    assert_page_clean(page)


def test_a_slow_reload_does_not_cut_off_the_next_edit(browse):
    """The reload is ended before the buttons work again. In real time: a stopped
    clock is moved with `evaluate`, which waits while a page load is out (G287)."""
    b = browse("Bdslow")
    page = b.page
    loads, edits = [], []
    page.route("**/browse?*", lambda route: loads.append(route))
    page.route("**/api/items/bulk-update", lambda route: edits.append(route))
    _press_edit(b, "tag", "Bdslow Tag")
    _wait_held(page, loads)
    page.wait_for_timeout(10_000)
    # First, because with the load still out the calls below wait without a limit.
    b.wait(lambda: loads[0].request.failure, "the end of the slow load")
    b.expect_toast("Added Bdslow Tag to 3 item(s)", "success", reloaded=False)
    b.expect_selected(b.ids)

    b.toasts.clear()
    _press_edit(b, "type", "comic")
    _wait_held(page, edits)
    page.unroute("**/browse?*")
    edits[0].continue_()
    b.expect_toast("Updated 3 items", "success", reloaded=True)
    b.expect_selected(b.ids)
    assert_page_quiet(page)
    assert_page_clean(page)


# --- The count of selected items that are not in the list ---------------------


def test_the_bar_counts_what_a_filter_no_longer_shows(browse):
    """Under a Book filter the books become comics and leave the list. They stay
    selected, so they can be made books again from there."""
    b = browse("Bdgone", query="&media_type_filter=book")
    for value, label, shown in (
        ("comic", "3 selected, 3 not in the list", []),
        ("book", "3 selected", b.ids),
    ):
        b.toasts.clear()
        b.document = b._document()
        _press_edit(b, "type", value)
        b.expect_toast("Updated 3 items", "success", reloaded=True)
        expect(b.page.locator("a[data-item-id]")).to_have_count(len(shown))
        _painted(b.page)
        b.expect_label(label)
    b.expect_selected(b.ids)
    assert_page_quiet(b.page)
    assert_page_clean(b.page)


def test_the_count_follows_a_search_and_the_view(browse):
    b = browse("Bdfind")
    page = b.page
    search = page.locator("input[name=q]:visible")
    b.expect_label("3 selected")

    search.press("End")
    search.press_sequentially(" One")
    expect(page.locator("a[data-item-id]")).to_have_count(1)
    b.expect_label("3 selected, 2 not in the list")

    for view, shown in (("view-list", "tr[data-item-id]"), ("view-grid", "a[data-item-id]")):
        b.press(page.get_by_test_id(view))
        expect(page.locator(shown)).to_have_count(1)
        _painted(page)
        b.expect_label("3 selected, 2 not in the list")

    # A view button had the focus since, so say where the caret is.
    search.press("End")
    for _ in " One":
        search.press("Backspace")
    expect(page.locator("a[data-item-id]")).to_have_count(3)
    b.expect_label("3 selected")

    for view, shown in (("view-list", "tr[data-item-id]"), ("view-grid", "a[data-item-id]")):
        b.press(page.get_by_test_id(view))
        expect(page.locator(shown)).to_have_count(3)
        _painted(page)
        b.expect_label("3 selected")
    assert_page_quiet(page)
    assert_page_clean(page)


@pytest.mark.parametrize("width", list(_WIDTHS))
def test_an_item_in_a_batch_not_loaded_yet_is_counted(server_factory, browser, width):
    """A library of its own: the list must be long enough for a second batch (G34)."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    ids = [insert_item(server["data_dir"], title=f"Bdpage {n:02d}", media_type="book")
           for n in range(65)]
    ctx = browser.new_context(**_WIDTHS[width])
    try:
        page = attach_page_guard(ctx.new_page())
        page.goto(f"{server['url']}/login")
        page.fill("input[name=username]", credentials["username"])
        page.fill("input[name=password]", credentials["password"])
        page.click("button[type=submit]")
        page.wait_for_url(f"{server['url']}/", timeout=10_000)
        page.goto(f"{server['url']}/browse?sort=title_asc")
        page.wait_for_load_state("networkidle")
        cards = page.locator("a[data-item-id]")
        label = page.locator("[x-text='selectedLabel']")
        second_batch = page.locator(f"a[data-item-id='{ids[63]}']")

        def scroll_to_end():
            page.evaluate("() => scrollTo(0, document.documentElement.scrollHeight)")

        expect(cards).to_have_count(60)
        scroll_to_end()
        expect(cards).to_have_count(65)
        page.get_by_role("button", name="Select", exact=True).click()
        second_batch.click()
        expect(label).to_have_text("1 selected")

        held = []
        page.route(re.compile(r"/api/search\?.*page=2"), lambda route: held.append(route))
        open_bulk_actions(page)
        page.get_by_test_id("bulk-tag-input").fill("Bdpage Tag")
        with page.expect_navigation():
            page.get_by_test_id("bulk-tag-add").click()
        expect(cards).to_have_count(60)
        scroll_to_end()
        _wait_held(page, held)
        _painted(page)
        expect(label).to_have_text("1 selected, 1 not in the list")

        held[0].continue_()
        expect(cards).to_have_count(65)
        expect(label).to_have_text("1 selected")
        expect(second_batch.locator(".ring-shelf-accent")).to_have_count(1)
        assert_page_quiet(page)
        assert_page_clean(page)
    finally:
        ctx.close()
