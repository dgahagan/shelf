"""E2E: a toast is seen over an open dialog, and never blocks what is under it.

`#toast-container` is a manual popover that `showToast` (static/js/app.js)
lifts to the top of the browser's top layer on every toast.

Playwright calls a toast behind a dialog's backdrop visible, and
`elementFromPoint` cannot name a toast that takes no pointer events. So the
layer is read from the painted pixel: an error toast is `239,68,68`, and the
same toast under a 60% black backdrop is `96,27,27`.

A toast fades 2.7 s after it was raised, so each test takes its screenshots at
once and decodes them at the end. Most tests read the toast that is up now,
which the DOM can say. A test that claims how many were raised counts appends
with an observer instead (G82). An aborted request is a console error, so they
end with `assert_page_clean` (G168).

The renewal tests drive `page.clock`, which moves the toast's own timers, so
"still up" and "gone" are exact. It does not move a CSS transition, which runs
in real time.
"""
import base64
import json

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_clean,
    attach_page_guard,
    insert_item,
)

pytestmark = pytest.mark.e2e

_DESKTOP = {"viewport": {"width": 1280, "height": 800}}
_PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
_BOTH = pytest.mark.parametrize("context_kwargs", [
    pytest.param(_DESKTOP, id="desktop"),
    pytest.param(_PHONE, id="phone"),
])

_ERROR = [239, 68, 68]
_SUCCESS = [34, 197, 94]
_DIMMED = [96, 27, 27]  # an error toast behind a dialog's backdrop
_LOST = "No reply from Shelf. If you made a change, reload to check whether it was saved."

_DECODE = """async (b64) => {
    const img = new Image();
    img.src = 'data:image/png;base64,' + b64;
    await img.decode();
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 2;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(img, 0, 0);
    return [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3);
}"""


# Records each toast whose text is the shortcut hint, on every page (G82). It
# observes `document`, which exists when an init script runs.
_HINT = "Press ? for keyboard shortcuts"
# The whole text must match, and only an element added to the container counts:
# a book titled with the sentence adds a node elsewhere (G82).
_COUNT_HINT = """() => {
    window.__hintAppends = 0;
    new MutationObserver((records) => {
        for (const r of records) {
            if (r.target.id !== 'toast-container') continue;
            for (const n of r.addedNodes) if (n.textContent === %s) window.__hintAppends++;
        }
    }).observe(document, {childList: true, subtree: true});
}""" % json.dumps(_HINT)
# Records every toast of any text. Only an element added to the container itself
# counts: a renewed text changes a child of the toast, and raises nothing.
_COUNT_TOASTS = """() => {
    window.__toastAppends = [];
    new MutationObserver((records) => {
        for (const r of records) {
            if (r.target.id !== 'toast-container') continue;
            for (const n of r.addedNodes) window.__toastAppends.push(n.textContent);
        }
    }).observe(document, {childList: true, subtree: true});
}"""
_HINT_SEEN = "() => localStorage.setItem('shelf-shortcuts-seen', '1')"


def _as_script(function):
    return f"({function})()"


@pytest.fixture
def sign_in(browser):
    """Return a signed-in page on Home, in a new context of the given shape."""
    contexts = []

    def _sign_in(server, credentials, context_kwargs, init_script=None):
        ctx = browser.new_context(**context_kwargs)
        contexts.append(ctx)
        if init_script:
            ctx.add_init_script(init_script)
        page = attach_page_guard(ctx.new_page())
        page.goto(f"{server['url']}/login")
        page.fill("input[name=username]", credentials["username"])
        page.fill("input[name=password]", credentials["password"])
        page.click("button[type=submit]")
        page.wait_for_url(f"{server['url']}/", timeout=10_000)
        page.wait_for_load_state("networkidle")
        return page

    yield _sign_in
    for ctx in contexts:
        ctx.close()


def _press(locator, context_kwargs):
    locator.tap() if context_kwargs.get("has_touch") else locator.click()


def _raise(page, text, kind="error"):
    page.evaluate("([text, kind]) => showToast(text, kind)", [text, kind])
    return _toast(page, text)


def _toast(page, text):
    """The toast with this text, once it is painted (G42)."""
    toast = page.locator("#toast-container > div").filter(has_text=text)
    expect(toast).to_be_visible()
    return toast


def _shoot(page, toast):
    """A 2x2 px screenshot inside the toast's left padding, clear of its text."""
    box = toast.bounding_box()
    return page.screenshot(clip={
        "x": box["x"] + 6, "y": box["y"] + box["height"] / 2, "width": 2, "height": 2})


def _colours(page, *shots):
    """Each screenshot's [r, g, b], decoded by a blank page's canvas: no image
    library is in the requirements."""
    blank = attach_page_guard(page.context.new_page())
    colours = [blank.evaluate(_DECODE, base64.b64encode(png).decode()) for png in shots]
    assert_page_clean(blank)
    blank.close()
    return colours


def _pause_clock(page):
    """Stop the page's clock, so only `run_for` moves it. A number is seconds."""
    page.clock.pause_at(page.evaluate("Date.now()") / 1000 + 5)


def _stop_clock_before_load(page):
    """Stop the clock for every page this context loads next. `install` alone lets
    time run on, so a slow load could fire a timer the test means to hold."""
    page.clock.install(time=1_800_000_000)
    page.clock.pause_at(1_800_000_001)


def _raised(page, text):
    """How many toasts holding this text were raised since the page loaded."""
    return page.evaluate("text => window.__toastAppends.filter(t => t.includes(text)).length", text)


def _lose_a_reply(page):
    """A write whose reply never arrives, as app.js sees one."""
    page.evaluate("""() => {
        const xhr = new EventTarget();
        document.body.dispatchEvent(new CustomEvent('htmx:beforeSend',
            {detail: {requestConfig: {verb: 'post'}, xhr}}));
        xhr.dispatchEvent(new Event('error'));
    }""")


def _refuse(page, retry_after):
    page.evaluate("""(retry_after) => document.body.dispatchEvent(
        new CustomEvent('shelfRefused', {detail: {kind: 'rate', retry_after}}))""", retry_after)


def _container_open(page):
    return page.evaluate("() => document.getElementById('toast-container').matches(':popover-open')")


def _open_launcher(page, context_kwargs):
    _press(page.locator("#page-launcher-trigger"), context_kwargs)
    expect(page.locator("#page-launcher")).to_be_visible()
    expect(page.locator("#page-launcher-query")).to_be_focused()
    return page.locator("#page-launcher")


def _open_update_dialog(page, server, context_kwargs):
    """Start a read of one seeded item, then open its Update dialog on Home."""
    item = insert_item(server["data_dir"], title="Toast Layer Book",
                       reading_status="want_to_read", page_count=200)
    page.goto(f"{server['url']}/item/{item}")
    expect(page.locator(".htmx-added")).to_have_count(0)
    reading = page.locator(
        f"#reading-status-section button[hx-vals='{json.dumps({'status': 'reading'}, separators=(',', ':'))}']")
    with page.expect_response(
        lambda r: "/reading-status" in r.url and r.request.method == "POST"
    ) as resp:
        _press(reading, context_kwargs)
    assert resp.value.status == 200
    page.goto(f"{server['url']}/")
    page.wait_for_load_state("networkidle")
    _press(page.get_by_test_id("home-progress-update"), context_kwargs)
    dialog = page.get_by_test_id("journal-update-dialog")
    expect(dialog).to_be_visible()
    return dialog


@_BOTH
def test_a_lost_save_is_told_over_the_update_dialog(
        server_factory, browser, sign_in, context_kwargs):
    server = server_factory()
    page = sign_in(server, _run_setup_wizard(browser, server["url"]), context_kwargs)
    dialog = _open_update_dialog(page, server, context_kwargs)
    note = page.get_by_test_id("journal-update-body")
    number = page.get_by_test_id("journal-update-progress")
    note.fill("a draft worth keeping")
    page.route("**/api/journal/entries", lambda route: route.abort("failed"))

    save = page.get_by_test_id("journal-update-save")
    with page.expect_event("requestfailed", predicate=lambda r: r.method == "POST"):
        _press(save, context_kwargs)
    first = _toast(page, _LOST)
    by_button = _shoot(page, first)
    # The busy state disabled Save, which drops focus to <body>. The failure gives it back.
    expect(save).to_be_focused()
    expect(dialog).to_be_visible()
    expect(note).to_have_value("a draft worth keeping")

    # A second lost reply inside the first toast's life would renew that toast,
    # so wait for it to go: Enter must raise one of its own.
    expect(first).to_have_count(0, timeout=10_000)
    number.fill("40")
    with page.expect_event("requestfailed", predicate=lambda r: r.method == "POST"):
        number.press("Enter")
    by_enter = _shoot(page, _toast(page, _LOST))
    expect(number).to_be_focused()
    expect(dialog).to_be_visible()

    assert _colours(page, by_button, by_enter) == [_ERROR, _ERROR]
    assert_page_clean(page)


@_BOTH
def test_a_second_lost_save_lifts_and_renews_the_notice_behind_the_dialog(
        server_factory, browser, sign_in, context_kwargs):
    """The first notice ends up dimmed behind the dialog opened again after it."""
    server = server_factory()
    page = sign_in(server, _run_setup_wizard(browser, server["url"]), context_kwargs,
                   _as_script(_HINT_SEEN) + ";" + _as_script(_COUNT_TOASTS))
    page.clock.install()
    dialog = _open_update_dialog(page, server, context_kwargs)
    _pause_clock(page)
    note, save = page.get_by_test_id("journal-update-body"), page.get_by_test_id("journal-update-save")
    page.route("**/api/journal/entries", lambda route: route.abort("failed"))

    note.fill("a draft worth keeping")
    with page.expect_event("requestfailed", predicate=lambda r: r.method == "POST"):
        _press(save, context_kwargs)
    _toast(page, _LOST)
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    _press(page.get_by_test_id("home-progress-update"), context_kwargs)
    expect(dialog).to_be_visible()
    behind = _shoot(page, _toast(page, _LOST))

    # Late enough that the first toast's own timers would end it before the
    # last look below.
    page.clock.run_for(4000)
    note.fill("a draft worth keeping")
    with page.expect_event("requestfailed", predicate=lambda r: r.method == "POST"):
        _press(save, context_kwargs)
    # The button is free again once htmx has finished with the lost request.
    expect(save).to_be_enabled()
    page.clock.run_for(7500)
    toast = page.locator("#toast-container > div").filter(has_text=_LOST)
    assert toast.count() == 1, "the second failure did not renew the notice"
    over = _shoot(page, toast)
    assert _raised(page, _LOST) == 1
    page.clock.run_for(500)
    assert toast.count() == 0

    assert _colours(page, behind, over) == [_DIMMED, _ERROR]
    assert_page_clean(page)


@_BOTH
def test_a_second_refusal_lifts_the_notice_and_shows_its_own_wait(
        server_factory, browser, sign_in, context_kwargs):
    server = server_factory()
    page = sign_in(server, _run_setup_wizard(browser, server["url"]), context_kwargs,
                   _as_script(_HINT_SEEN) + ";" + _as_script(_COUNT_TOASTS))
    page.clock.install()
    dialog = _open_update_dialog(page, server, context_kwargs)
    _pause_clock(page)

    _refuse(page, 7)
    toast = _toast(page, "Too many requests")
    expect(toast).to_have_text("Too many requests — try again in 7 s")
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    _press(page.get_by_test_id("home-progress-update"), context_kwargs)
    expect(dialog).to_be_visible()
    behind = _shoot(page, toast)

    # 2 s later the same bucket has 5 s left: the same refusal, a new wait.
    page.clock.run_for(2000)
    _refuse(page, 5)
    page.clock.run_for(7500)
    assert toast.count() == 1, "the second refusal did not renew the notice"
    over = _shoot(page, toast)
    expect(toast).to_have_text("Too many requests — try again in 5 s")
    assert _raised(page, "Too many requests") == 1

    assert _colours(page, behind, over) == [_DIMMED, _ERROR]
    assert_page_clean(page)


def test_an_error_stays_eight_seconds_and_the_others_three(live_server, setup_admin, sign_in):
    page = sign_in(live_server, setup_admin, _DESKTOP, _as_script(_HINT_SEEN))
    page.clock.install()
    page.goto(f"{live_server['url']}/")
    page.wait_for_load_state("networkidle")
    _pause_clock(page)
    for kind in ("success", "info", "warning", "error"):
        _raise(page, f"a {kind} notice", kind)
    up = page.locator("#toast-container > div")
    page.clock.run_for(2999)
    assert up.count() == 4
    page.clock.run_for(1)
    assert up.all_text_contents() == ["a error notice"]
    page.clock.run_for(4999)
    assert up.count() == 1
    page.clock.run_for(1)
    assert up.count() == 0
    assert_page_clean(page)


def test_an_equal_error_renews_the_one_that_is_up(live_server, setup_admin, sign_in):
    """Nine scans refused for the same reason show one notice, not a column of nine."""
    page = sign_in(live_server, setup_admin, _DESKTOP, _as_script(_HINT_SEEN))
    page.clock.install()
    page.goto(f"{live_server['url']}/")
    page.wait_for_load_state("networkidle")
    _pause_clock(page)
    up = page.locator("#toast-container > div")
    for _ in range(9):
        _raise(page, "Select a location first", "error")
        page.clock.run_for(1000)
    assert up.all_text_contents() == ["Select a location first"]
    _raise(page, "Another error", "error")
    page.evaluate("showToast('Saved', 'success'); showToast('Saved', 'success')")
    assert up.all_text_contents() == ["Select a location first", "Another error", "Saved", "Saved"]
    page.clock.run_for(3000)
    page.evaluate("showToast('Select a location first', 'error')")
    assert up.all_text_contents() == ["Another error", "Select a location first"]
    page.clock.run_for(5000)
    assert up.all_text_contents() == ["Select a location first"]
    page.clock.run_for(3000)
    assert up.count() == 0
    assert_page_clean(page)


def test_a_repeat_during_the_fade_restores_the_toast_and_a_later_one_raises_another(
        live_server, setup_admin, sign_in):
    page = sign_in(live_server, setup_admin, _DESKTOP,
                   _as_script(_HINT_SEEN) + ";" + _as_script(_COUNT_TOASTS))
    page.clock.install()
    page.goto(f"{live_server['url']}/")
    page.wait_for_load_state("networkidle")
    _pause_clock(page)
    toast = page.locator("#toast-container > div").filter(has_text=_LOST)

    _lose_a_reply(page)
    page.clock.run_for(7800)
    expect(toast).to_have_css("opacity", "0")
    _lose_a_reply(page)
    expect(toast).to_have_css("opacity", "1")
    page.clock.run_for(7999)   # 15,799 ms after the first
    assert toast.count() == 1
    page.clock.run_for(1)
    assert toast.count() == 0
    assert _raised(page, _LOST) == 1

    _lose_a_reply(page)
    assert toast.count() == 1
    assert _raised(page, _LOST) == 2
    assert_page_clean(page)


@_BOTH
def test_a_toast_over_the_page_launcher_leaves_focus_and_escape_alone(
        live_server, setup_admin, sign_in, context_kwargs):
    page = sign_in(live_server, setup_admin, context_kwargs)
    dialog = _open_launcher(page, context_kwargs)
    toast = _raise(page, "Over the launcher")
    shot = _shoot(page, toast)
    expect(page.locator("#page-launcher-query")).to_be_focused()
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    assert toast.is_visible(), "the toast went before Escape was pressed, or Escape closed it"
    assert _colours(page, shot) == [_ERROR]
    assert_page_clean(page)


@_BOTH
def test_a_second_toast_lifts_the_stack_over_a_dialog_opened_since_the_first(
        live_server, setup_admin, sign_in, context_kwargs):
    """The first message is one long unbroken title, which must wrap (G195).
    The boxes are compared, not the document's scrollWidth: that misses an
    overflow to the left, the side this stack grows to."""
    page = sign_in(live_server, setup_admin, context_kwargs)
    first = _raise(page, "Added: " + "W" * 50)
    _open_launcher(page, context_kwargs)
    second = _raise(page, "Raised over the dialog")
    upper, lower = first.bounding_box(), second.bounding_box()
    # Before the screenshots: one cannot be taken outside the viewport.
    viewport = context_kwargs["viewport"]
    for box in (upper, lower):
        assert box["x"] >= 0 and box["x"] + box["width"] <= viewport["width"], box
        assert box["y"] >= 0 and box["y"] + box["height"] <= viewport["height"], box
    assert upper["y"] + upper["height"] <= lower["y"], (upper, lower)
    assert _colours(page, _shoot(page, first), _shoot(page, second)) == [_ERROR, _ERROR]
    assert_page_clean(page)


def test_a_toast_raised_as_its_dialog_closes_is_still_shown(
        server_factory, browser, sign_in):
    server = server_factory()
    page = sign_in(server, _run_setup_wizard(browser, server["url"]), _DESKTOP)
    dialog = _open_update_dialog(page, server, _DESKTOP)
    page.get_by_test_id("journal-update-progress").fill("40")
    with page.expect_response(
        lambda r: "/api/journal/entries" in r.url and r.request.method == "POST"
    ) as resp:
        page.get_by_test_id("journal-update-save").click()
    assert resp.value.status == 200
    expect(dialog).not_to_be_visible()
    shot = _shoot(page, _toast(page, "Entry saved"))
    assert _colours(page, shot) == [_SUCCESS]
    assert_page_clean(page)


def test_a_toast_is_painted_over_the_shortcuts_help(live_server, setup_admin, sign_in):
    """The help is a fixed overlay with a higher z-index, not a <dialog>."""
    page = sign_in(live_server, setup_admin, _DESKTOP)
    page.locator("#shortcut-help-trigger").click()
    expect(page.locator("#shortcut-modal")).to_be_visible()
    shot = _shoot(page, _raise(page, "Over the help"))
    assert _colours(page, shot) == [_ERROR]
    assert_page_clean(page)


def test_the_container_closes_with_its_last_toast_and_not_before(
        live_server, setup_admin, sign_in):
    page = sign_in(live_server, setup_admin, _DESKTOP)
    first = _raise(page, "First of two")
    page.wait_for_timeout(1000)
    second = _raise(page, "Second of two")
    expect(first).to_have_count(0, timeout=10_000)
    assert _container_open(page) is True
    assert second.is_visible()
    expect(second).to_have_count(0, timeout=10_000)
    assert _container_open(page) is False
    assert_page_clean(page)


def test_a_browser_without_popovers_still_shows_toasts(live_server, setup_admin, sign_in):
    """Such a browser has no showPopover, ignores the attribute, and throws on
    the selector. All three are imitated: with the attribute left on, this
    browser would hide the container, which no real one does."""
    page = sign_in(live_server, setup_admin, _DESKTOP)
    page.evaluate("""() => {
        delete HTMLElement.prototype.showPopover;
        document.getElementById('toast-container').removeAttribute('popover');
        const matches = Element.prototype.matches;
        Element.prototype.matches = function (selector) {
            if (String(selector).includes(':popover-open')) throw new SyntaxError(selector);
            return matches.call(this, selector);
        };
    }""")
    toast = _raise(page, "No popovers here")
    shot = _shoot(page, toast)
    # A renewal lifts the container too, and must not throw here either.
    assert page.evaluate("""() => {
        window.__renewed = showToast('Wait 60 s', 'error');
        return window.__renewed.renew('Wait 10 s');
    }""") is True
    expect(_toast(page, "Wait 10 s")).to_have_count(1)
    # Blank text renews the toast and keeps its sentence.
    assert page.evaluate("() => window.__renewed.renew('   ')") is True
    expect(_toast(page, "Wait 10 s")).to_have_count(1)
    expect(page.locator("#toast-container > div")).to_have_count(0, timeout=10_000)
    assert page.evaluate("() => [window.__renewed.isUp(), window.__renewed.renew()]") == [False, False]
    assert _colours(page, shot) == [_ERROR]
    assert_page_clean(page)


def test_a_click_goes_through_a_toast_to_the_control_under_it(
        live_server, setup_admin, sign_in):
    """On a phone a long toast covers what stands in the other corner. The button
    is the test's own: Shelf shows none there on a touch screen."""
    page = sign_in(live_server, setup_admin, _PHONE)
    page.evaluate("""() => {
        const b = document.createElement('button');
        b.id = 'under-the-toast';
        b.style.cssText = 'position:fixed;left:16px;bottom:16px;width:32px;height:32px;z-index:40';
        b.addEventListener('click', () => { b.dataset.pressed = 'yes'; });
        document.body.appendChild(b);
    }""")
    under = page.locator("#under-the-toast")
    button = under.bounding_box()
    x, y = button["x"] + button["width"] / 2, button["y"] + button["height"] / 2
    toast = _raise(page, "A long notice that fills the width of a phone. " * 3)
    box = toast.bounding_box()
    assert box["x"] <= x <= box["x"] + box["width"], (box, button)
    assert box["y"] <= y <= box["y"] + box["height"], (box, button)
    # The raw mouse: a locator's click would wait until the toast had gone.
    page.mouse.click(x, y)
    expect(under).to_have_attribute("data-pressed", "yes", timeout=1_000)
    assert toast.is_visible(), "the toast went before the click, so nothing was under it"
    assert page.locator("#toast-container").evaluate("e => getComputedStyle(e).pointerEvents") == "none"
    assert_page_clean(page)


def _overlap(a, b):
    return a["x"] < b["x"] + b["width"] and b["x"] < a["x"] + a["width"] \
        and a["y"] < b["y"] + b["height"] and b["y"] < a["y"] + a["height"]


@_BOTH
def test_a_toast_on_browse_clears_the_add_button_and_add_still_opens(
        live_server, setup_admin, sign_in, context_kwargs):
    # The hint is marked seen, so the one toast on the page is the one raised here.
    page = sign_in(live_server, setup_admin, context_kwargs, _as_script(_HINT_SEEN))
    page.goto(f"{live_server['url']}/browse")
    add = page.get_by_test_id("browse-add")
    expect(add).to_be_visible()
    toast = _raise(page, _HINT, "info")
    assert not _overlap(toast.bounding_box(), add.bounding_box()), (
        toast.bounding_box(), add.bounding_box())
    box = add.bounding_box()
    # The raw mouse: a locator's click would wait until the toast had gone.
    with page.expect_navigation(url="**/scan?mode=add"):
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    assert_page_clean(page)


@pytest.mark.parametrize("width", [320, 390])
def test_a_long_message_keeps_off_the_edges_of_a_phone(live_server, setup_admin, sign_in, width):
    page = sign_in(live_server, setup_admin,
                   {"viewport": {"width": width, "height": 844}, "is_mobile": True, "has_touch": True})
    _pause_clock(page)
    text = ("Nothing was saved because this shelf was changed on another device. " * 5)[:300].strip()
    toast = _raise(page, text)
    expect(toast).to_have_text(text)
    box = toast.evaluate("""e => { const b = e.getBoundingClientRect();
        return {left: b.left, right: innerWidth - b.right, top: b.top, cut: [e.scrollWidth - e.clientWidth, e.scrollHeight - e.clientHeight]}; }""")
    assert box["cut"] == [0, 0]
    assert box["left"] >= 16 and box["right"] >= 16 and box["top"] >= 0, box
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    assert_page_clean(page)


def _hint_count(page):
    return page.evaluate("() => window.__hintAppends")


def _shortcuts_seen(page):
    return page.evaluate("() => localStorage.getItem('shelf-shortcuts-seen')")


def test_the_shortcut_hint_shows_once_on_a_desktop(live_server, setup_admin, sign_in):
    page = sign_in(live_server, setup_admin, _DESKTOP, _as_script(_COUNT_HINT))
    page.goto(f"{live_server['url']}/browse")
    # The hint is raised 1.5 s after load. (wait_for_function is a CSP eval.)
    page.wait_for_timeout(2500)
    assert _hint_count(page) == 1
    assert _shortcuts_seen(page) == "1"
    page.goto(f"{live_server['url']}/browse")
    expect(page.get_by_test_id("browse-add")).to_be_visible()
    page.wait_for_timeout(2500)
    assert _hint_count(page) == 0
    assert_page_clean(page)


def test_the_shortcut_hint_never_shows_on_a_touch_phone(live_server, setup_admin, sign_in):
    page = sign_in(live_server, setup_admin, _PHONE, _as_script(_COUNT_HINT))
    page.goto(f"{live_server['url']}/browse")
    expect(page.get_by_test_id("browse-add")).to_be_visible()
    page.wait_for_timeout(2500)
    assert _hint_count(page) == 0
    assert _shortcuts_seen(page) is None
    # The recorder is alive: a hint raised by hand is counted.
    _raise(page, _HINT, "info")
    assert _hint_count(page) == 1
    assert_page_clean(page)


def test_leaving_browse_early_keeps_the_hint_for_the_next_visit(live_server, setup_admin, sign_in):
    page = sign_in(live_server, setup_admin, _DESKTOP, _as_script(_COUNT_HINT))
    _stop_clock_before_load(page)
    page.goto(f"{live_server['url']}/browse")
    expect(page.get_by_test_id("browse-add")).to_be_visible()
    page.goto(f"{live_server['url']}/")
    assert _shortcuts_seen(page) is None
    assert _hint_count(page) == 0
    # The next visit stays: the hint comes once and the flag is written with it.
    page.goto(f"{live_server['url']}/browse")
    expect(page.get_by_test_id("browse-add")).to_be_visible()
    page.clock.run_for(1500)
    _toast(page, _HINT)
    assert _hint_count(page) == 1
    assert _shortcuts_seen(page) == "1"
    assert_page_clean(page)


def test_two_tabs_opened_together_raise_the_hint_once(live_server, setup_admin, sign_in):
    """The second tab opens 0.5 s after the first, while the first's 1.5 s timer
    is pending. The clock belongs to the context, so a step moves both tabs: with
    no gap both timers would fire at one instant, and the tabs would race."""
    first = sign_in(live_server, setup_admin, _DESKTOP, _as_script(_COUNT_HINT))
    _stop_clock_before_load(first)
    second = attach_page_guard(first.context.new_page())
    for tab in (first, second):
        tab.goto(f"{live_server['url']}/browse")
        expect(tab.get_by_test_id("browse-add")).to_be_visible()
        if tab is first:
            first.clock.run_for(500)
    assert _shortcuts_seen(second) is None

    first.clock.run_for(1000)
    assert (_hint_count(first), _hint_count(second)) == (1, 0)
    # One tab's write reaches another tab a little later (G205).
    for _ in range(100):
        if _shortcuts_seen(second) == "1":
            break
        second.wait_for_timeout(20)
    assert _shortcuts_seen(second) == "1"

    first.clock.run_for(500)
    assert (_hint_count(first), _hint_count(second)) == (1, 0)
    assert_page_clean(first)
    assert_page_clean(second)


def test_a_book_titled_with_the_hint_is_not_counted_as_one(server_factory, browser, sign_in):
    server = server_factory()
    page = sign_in(server, _run_setup_wizard(browser, server["url"]), _DESKTOP,
                   _as_script(_HINT_SEEN) + ";" + _as_script(_COUNT_HINT))
    insert_item(server["data_dir"], title=_HINT)
    page.goto(f"{server['url']}/browse")
    expect(page.get_by_text(_HINT).first).to_be_visible()
    assert _hint_count(page) == 0
    # The recorder is alive: the same sentence raised as a toast is counted.
    _raise(page, _HINT, "info")
    assert _hint_count(page) == 1
    assert_page_clean(page)
