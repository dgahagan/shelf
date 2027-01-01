"""E2E: the Kavita card, and the button that opens an ebook in Kavita.

The Shelf server talks to a small Kavita on this machine, which gives the kept
answers of a real one (tests/kavita_server.py). The Komga card is here too,
because both run on static/js/server-card.js.
"""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _boot_server, _run_setup_wizard, assert_page_clean, assert_page_quiet, attach_page_guard, insert_item,
)
from tests.kavita_server import KEY, KavitaServer

pytestmark = pytest.mark.e2e

PREFIX = "/ingress/test"


@pytest.fixture(scope="module")
def kavita():
    fake = KavitaServer()

    class Handler(BaseHTTPRequestHandler):
        def _answer(self):
            length = int(self.headers.get("content-length") or 0)
            response = fake.handle(httpx.Request(
                self.command, f"http://kavita{self.path}", headers=dict(self.headers.items()),
                content=self.rfile.read(length)))
            self.send_response(response.status_code)
            for name, value in response.headers.items():
                if name.lower() not in ("content-length", "transfer-encoding"):
                    self.send_header(name, value)
            self.send_header("content-length", str(len(response.content)))
            self.end_headers()
            self.wfile.write(response.content)

        do_GET = do_POST = _answer

        def log_message(self, *args):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    fake.url = f"http://127.0.0.1:{http.server_port}"
    yield fake
    http.shutdown()
    http.server_close()


@pytest.fixture(scope="module")
def shelf(upc_stub, browser):
    """One server under a sub-path, so that every address here proves it, too."""
    with _boot_server({"SHELF_BASE_PATH": PREFIX}, clear_env=("SHELF_I18N",), upc_stub_url=upc_stub["url"],
                      target="tests.e2e.prefix_app:app", mount=PREFIX) as server:
        server["credentials"] = _run_setup_wizard(browser, server["url"])
        yield server
        report = httpx.get(f"{server['origin']}/__report").json()
        assert report["escaped"] == []


@pytest.fixture
def page(shelf, browser):
    ctx = browser.new_context(viewport={"width": 390, "height": 800}, locale="en-US")
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{shelf['url']}/login")
    page.fill("input[name=username]", shelf["credentials"]["username"])
    page.fill("input[name=password]", shelf["credentials"]["password"])
    page.click("button[type=submit]")
    page.wait_for_url(lambda url: "/login" not in url, timeout=10_000)
    yield page
    ctx.close()


def _open_card(page, shelf):
    with page.expect_response(re.compile("/api/kavita/status")):
        page.goto(f"{shelf['url']}/settings?tab=integrations")
    card = page.get_by_test_id("kavita-panel")
    expect(card).to_be_visible()
    return card


def _set_up(page, shelf, kavita):
    csrf = page.evaluate("window.csrfToken()")
    for path, data in (("settings", {"url": kavita.url, "api_key": KEY}), ("libraries", {"libraries": []})):
        answer = page.request.post(f"{shelf['url']}/api/kavita/{path}", data=data, headers={"X-CSRF-Token": csrf})
        assert answer.json()["ok"] is True


@pytest.mark.firefox
def test_the_card_from_the_first_key_to_the_first_sync(page, shelf, kavita):
    card = _open_card(page, shelf)
    status = page.locator("#kavita-status")
    expect(card.get_by_label("Auth key", exact=True)).to_have_attribute("placeholder", "Kavita auth key")
    expect(card.get_by_label("Auto-sync:")).to_have_value("daily")

    card.get_by_label("Kavita URL").fill(kavita.url)
    card.get_by_label("Auth key", exact=True).fill("wrong")
    card.get_by_role("button", name="Test Connection").click()
    expect(status).to_contain_text("Kavita did not accept the auth key")
    expect(status).to_have_class(re.compile("text-shelf-error"))
    card.get_by_label("Auth key", exact=True).fill(KEY)
    card.get_by_role("button", name="Test Connection").click()
    expect(status).to_have_text("Connected — 2 ebook libraries found")
    page.locator("#kavita-save").click()
    expect(status).to_have_text("Kavita settings saved")
    expect(card.get_by_label("Auth key", exact=True)).to_have_attribute("placeholder", "Saved — leave blank to keep")
    expect(card.get_by_label("Auth key", exact=True)).to_have_value("")

    card.get_by_role("button", name="Manage Libraries").click()
    expect(card.get_by_role("checkbox", name="Ebooks")).to_be_checked()
    expect(page.locator("#kavita-left-out")).to_have_text(
        "1 other library is left out. Shelf takes only the Book and Light Novel libraries.")
    expect(card.get_by_label("Sync into")).to_be_hidden()  # one library in Shelf
    card.get_by_text("Light Novels", exact=True).click()  # the name belongs to its box
    expect(card.get_by_role("checkbox", name="Light Novels")).not_to_be_checked()
    card.get_by_role("button", name="Save Library Selection").click()
    expect(page.locator("#kavita-libraries-status")).to_have_text("Kavita library selection saved")

    card.get_by_label("Auto-sync:").select_option("weekly")
    page.locator("#kavita-save-interval").click()
    expect(page.locator("#kavita-schedule-status")).to_have_text("Kavita auto-sync saved")

    card.get_by_role("button", name="Sync Now").click()
    result = page.locator("#kavita-result")
    expect(result).to_have_text(
        "Created: 14, adopted: 1, updated: 0, unchanged: 0, skipped: 0, errors: 0", timeout=30_000)
    expect(page.locator("#kavita-progress")).to_have_text("Sync complete")

    kavita.clear()
    card.get_by_role("button", name="Sync Now").click()
    expect(result).to_contain_text("Kavita shows no books in Ebooks.")
    kavita.show("first")

    card = _open_card(page, shelf)
    expect(card.get_by_label("Kavita URL")).to_have_value(kavita.url)
    expect(card.get_by_label("Auto-sync:")).to_have_value("weekly")
    card.get_by_role("button", name="Manage Libraries").click()
    expect(card.get_by_role("checkbox", name="Light Novels")).not_to_be_checked()
    assert KEY not in page.content()
    assert_page_clean(page)
    assert_page_quiet(page)


def test_the_card_says_when_the_last_sync_ran_and_why_it_failed(page, shelf, kavita):
    _set_up(page, shelf, kavita)
    status = {"ok": True, "url": kavita.url, "public_url": "", "api_key_saved": True, "interval": "daily"}
    line = page.locator("#kavita-last-run")

    def show(last_run):
        page.unroute("**/api/kavita/status")
        page.route("**/api/kavita/status", lambda route: route.fulfill(json={**status, "last_run": last_run}))
        _open_card(page, shelf)

    noon = 1798718400  # 2026-12-31 12:00 UTC: a day that every time zone shows as 31 or as 1
    when = page.evaluate("at => new Date(at * 1000).toLocaleString(undefined, "
                         "{dateStyle: 'medium', timeStyle: 'short'})", noon)
    show(None)
    expect(line).to_have_text("Not synced yet")
    show({"at": noon, "error": None, "good": noon})
    expect(line).to_have_text(f"Last sync: {when}")
    expect(line).not_to_have_class(re.compile("text-shelf-error"))
    show({"at": noon + 86400, "error": "Kavita did not accept the auth key.", "good": noon})
    expect(line).to_contain_text("Kavita did not accept the auth key.")
    expect(line).to_contain_text("failed")
    expect(line).to_contain_text(f"Last good sync: {when}")
    expect(line).to_have_class(re.compile("text-shelf-error"))
    show({"at": noon, "error": None, "good": None, "cut": True})
    expect(line).to_have_text(f"The last sync was cut off ({when}). The next one does the rest.")
    expect(line).not_to_have_class(re.compile("text-shelf-error"))

    # A sync by hand brings the line up to date, and leaves what was typed.
    page.unroute("**/api/kavita/status")
    page.locator("#kavita-public-url").fill("https://typed.example")
    page.locator("#kavita-sync").click()
    expect(page.locator("#kavita-progress")).to_have_text("Sync complete", timeout=30_000)
    expect(line).to_contain_text("Last sync: ")
    expect(line).not_to_have_class(re.compile("text-shelf-error"))
    expect(page.locator("#kavita-public-url")).to_have_value("https://typed.example")
    assert_page_clean(page)


def test_a_second_press_does_not_disturb_the_running_sync(page, shelf, kavita):
    """And the time after the last book, when the links are made, has a word."""
    _set_up(page, shelf, kavita)
    _open_card(page, shelf)
    page.evaluate("""() => {
        window.__opened = [];
        window.shelfStream = function (url) {
            const stream = {url: url, close: function () { stream.closed = true; }};
            window.__opened.push(stream);
            return stream;
        };
    }""")
    send = "([n, data]) => window.__opened[n].onmessage({data: JSON.stringify(data)})"
    button, result = page.locator("#kavita-sync"), page.locator("#kavita-result")
    progress = page.locator("#kavita-progress")
    button.click()
    page.evaluate(send, [0, {"type": "progress", "current": 1, "total": 2, "title": "One", "status": "created"}])
    expect(button).to_have_attribute("aria-disabled", "true")
    button.click(force=True)
    button.press("Enter")
    assert page.evaluate("window.__opened.length") == 1
    expect(progress).to_have_text("1 / 2 — One (created)")
    page.evaluate(send, [0, {"type": "progress", "current": 50, "total": 70, "title": "", "status": "linking"}])
    expect(progress).to_have_text("Linking the new ebooks to your other books: 50 / 70")
    done = {"type": "done", "created": 2, "adopted": 0, "updated": 0, "unchanged": 0, "skipped": 0, "in_trash": 0,
            "missing": 0, "errors": 0, "notes": []}
    page.evaluate(send, [0, done])
    expect(result).to_contain_text("Created: 2")
    expect(result).to_have_attribute("data-announce", "status")
    expect(result).not_to_have_class(re.compile("text-shelf-error"))
    expect(button).not_to_have_attribute("aria-disabled", "true")

    # Another tab has a sync running: this one says so, and can try again.
    button.click()
    page.evaluate(send, [1, {"type": "error", "message": "A Kavita sync is already running."}])
    expect(result).to_have_text("A Kavita sync is already running.")
    button.click()
    page.evaluate("window.__opened[2].onerror()")
    expect(result).to_have_text("Connection to sync stream was lost")
    button.click()
    assert page.evaluate("window.__opened.length") == 4
    page.evaluate(send, [3, done])
    expect(result).not_to_have_class(re.compile("text-shelf-error"))
    assert_page_clean(page)


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_card_fits(page, shelf, kavita, width, scheme):
    page.emulate_media(color_scheme=scheme)
    page.set_viewport_size({"width": width, "height": 800})
    _set_up(page, shelf, kavita)
    page.route("**/api/kavita/libraries", lambda route: route.fulfill(json={
        "ok": True, "libraries": [{"id": 1, "name": "Books" * 30, "included": True}], "left_out": 2,
        "households": [{"id": 1, "name": "Home"}, {"id": 2, "name": "Second" * 20}], "household": 1}))
    card = _open_card(page, shelf)
    card.get_by_role("button", name="Manage Libraries").click()
    expect(card.get_by_label("Sync into")).to_have_value("1")
    assert card.evaluate("el => el.scrollWidth - el.clientWidth") <= 0
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    expect(page.locator("#kavita-left-out")).to_contain_text("2 other libraries are left out.")
    assert_page_clean(page)


def test_the_library_of_shelf_that_is_filled(page, shelf, kavita):
    _set_up(page, shelf, kavita)
    sent = []

    def answer(route):
        if route.request.method == "POST":
            sent.append(json.loads(route.request.post_data))
            route.fulfill(json={"ok": False, "message": "No such library"})
        else:
            route.fulfill(json={
                "ok": True, "libraries": [{"id": 1, "name": "Ebooks", "included": True}], "left_out": 0,
                "households": [{"id": 1, "name": "Home"}, {"id": 2, "name": "Second"}], "household": None})

    page.route("**/api/kavita/libraries", answer)
    card = _open_card(page, shelf)
    card.get_by_role("button", name="Manage Libraries").click()
    card.get_by_label("Sync into").select_option("Second")
    card.get_by_role("button", name="Save Library Selection").click()
    expect(page.locator("#kavita-libraries-status")).to_have_text("No such library")
    assert sent == [{"libraries": [{"id": 1, "included": True}], "household": 2}]
    assert_page_clean(page)


def test_open_in_kavita_on_the_ebook_and_on_its_paper_copy(page, shelf, kavita):
    _set_up(page, shelf, kavita)
    # Not a title of the first test: this file shares one server.
    kavita.add(900, 901, "Paper and Screen", authors=("Ann Birch",))
    paper = insert_item(shelf["data_dir"], title="Paper and Screen", authors="Ann Birch", isbn=None)
    card = _open_card(page, shelf)
    card.get_by_role("button", name="Sync Now").click()
    expect(page.locator("#kavita-progress")).to_have_text("Sync complete", timeout=30_000)
    address = f"{kavita.url}/library/1/series/900/chapter/901"

    page.goto(f"{shelf['url']}/item/{paper}")
    row = page.get_by_test_id("edition-row").filter(has_text="eBook")
    expect(row.get_by_role("link", name="Open in Kavita")).to_have_attribute("href", address)
    expect(page.get_by_test_id("kavita-open")).to_have_count(0)
    row.get_by_role("link", name="eBook").click()
    button = page.get_by_test_id("kavita-open").get_by_role("link", name="Open in Kavita", exact=True)
    for scheme in ("light", "dark"):
        for width in (390, 1280):
            page.emulate_media(color_scheme=scheme)
            page.set_viewport_size({"width": width, "height": 800})
            expect(button).to_be_visible()
            box = button.bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= width
    expect(button).to_have_attribute("href", address)
    expect(button).to_have_attribute("target", "_blank")
    assert_page_clean(page)


def test_the_komga_card_still_works_on_the_shared_script(page, shelf):
    sent = {}

    def answer(route):
        name = route.request.url.split("/api/komga/")[1].split("?")[0]
        if route.request.method == "POST":
            sent[name] = json.loads(route.request.post_data)
            route.fulfill(json={"ok": True, "message": f"{name} done"})
        elif name == "status":
            route.fulfill(json={"ok": True, "url": "http://komga:1", "public_url": "", "api_key_saved": False})
        elif name == "libraries":
            route.fulfill(json={"ok": True, "libraries": [
                {"id": "a", "name": "Strips", "kind": "comic", "included": True},
                {"id": "b", "name": "Old Manga", "kind": "manga", "included": False}]})
        else:
            events = [{"type": "progress", "current": 1, "total": 2, "title": "One", "status": "created"},
                      {"type": "done", "created": 1, "adopted": 0, "updated": 1, "skipped": 0, "in_trash": 2,
                       "errors": 0}]
            route.fulfill(content_type="text/event-stream",
                          body="".join(f"data: {json.dumps(event)}\n\n" for event in events))

    page.route("**/api/komga/**", answer)
    _open_card(page, shelf)
    status = page.locator("#komga-status")
    expect(page.locator("#komga-url")).to_have_value("http://komga:1")
    expect(page.locator("#komga-api-key")).to_have_attribute("placeholder", "Komga API key")
    page.fill("#komga-api-key", "typed")
    page.click("#komga-test")
    expect(status).to_have_text("test done")
    page.click("#komga-save")
    expect(status).to_have_text("settings done")
    assert sent["test"] == {"url": "http://komga:1", "api_key": "typed"}
    assert sent["settings"] == {"url": "http://komga:1", "public_url": "", "api_key": "typed", "clear_api_key": False}

    page.click("#komga-load-libraries")
    page.get_by_role("combobox", name="Kind: Strips").select_option("manga")
    page.get_by_role("checkbox", name="Old Manga").check()
    page.click("#komga-save-libraries")
    expect(status).to_have_text("libraries done")
    assert sent["libraries"] == {"libraries": [
        {"id": "a", "included": True, "kind": "manga"}, {"id": "b", "included": True, "kind": "manga"}]}

    page.click("#komga-sync")
    expect(page.locator("#komga-result")).to_have_text(
        "Created: 1, adopted: 0, updated: 1, skipped: 0, in Trash: 2, errors: 0")
    expect(page.locator("#komga-progress")).to_have_text("Sync complete")
    assert_page_clean(page)
