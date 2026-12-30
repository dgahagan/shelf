"""E2E: the words and counts a script builds, in the account's language.

Every stream and answer is stubbed in the browser. Each test boots its own
server, because the language is stored on the account.
"""
import json

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, insert_item
from tests.e2e.test_settings_abs_sync_guard import _login

pytestmark = pytest.mark.e2e

REFUSED = "Das Buch konnte nicht zu Hardcover hinzugefügt werden"
# Resolves once the list has finished scaling in (it starts at 95 %).
SETTLED = """el => new Promise(done => {
    const settled = () => Math.abs(el.getBoundingClientRect().width - el.offsetWidth) < 0.5
        ? done() : requestAnimationFrame(settled);
    settled();
})"""
# The component a page's root element runs, found by its name.
DATA = "name => Alpine.$data(document.querySelector(`[x-data=\"${name}\"]`))"


@pytest.fixture
def signed_in(browser, server_factory):
    server = server_factory()
    creds = _run_setup_wizard(browser, server["url"])
    ctx, page = _login(browser, server["url"], creds)
    yield server, page
    assert_page_clean(page)
    ctx.close()


def _language(server, page, code):
    """Store the language first; the next page load is then in it."""
    page.goto(f"{server['url']}/account")
    status = page.evaluate(
        """code => { const body = new FormData(); body.append('language', code);
            return fetch('/api/account/language', {method: 'POST', body,
                headers: {'X-CSRF-Token': window.csrfToken()}}).then(r => r.status); }""", code)
    assert status == 200


def _account(server, page):
    page.goto(f"{server['url']}/account")
    section = page.get_by_test_id("account-section-hardcover")
    section.get_by_test_id("account-hardcover-token").fill("e2e-personal-token")
    with page.expect_response("**/api/account/hardcover") as saved:
        section.get_by_test_id("account-hardcover-save").click()
    assert saved.value.status == 200
    page.goto(f"{server['url']}/account")  # whether a token is saved is read at load


def _log(page, kind, *rows):
    """Run the import or the export with these (count, title, status) rows; its opened list."""
    events = [{"type": "progress", "current": n, "total": len(rows), "title": title, "status": status}
              for n, title, status in rows]
    events.append({"type": "done"})
    body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
    page.unroute(f"**/api/hardcover/{kind}/stream*")
    page.route(f"**/api/hardcover/{kind}/stream*",
               lambda route: route.fulfill(status=200, content_type="text/event-stream", body=body))
    panel = page.get_by_test_id(f"hc-{kind}")
    panel.get_by_role("button").first.click()
    toggle = panel.locator(f"[x-text='{kind}LogToggle']")
    expect(toggle).to_be_visible()
    label = toggle.inner_text()
    toggle.click()
    log = panel.locator("div.font-mono")
    expect(log).to_be_visible()
    log.evaluate(SETTLED)
    return label, log


def _rows(log):
    return log.locator(":scope > div").evaluate_all(
        "rows => rows.map(row => [...row.querySelectorAll(':scope > span')].map(s => s.textContent))")


def _colour(log, word):
    names = log.get_by_text(word, exact=True).get_attribute("class").split()
    return [n for n in names if n.startswith("text-shelf-")]


def test_the_hardcover_lists_speak_the_account_language(signed_in):
    server, page = signed_in
    export = [(1, "Dune", "added"), (2, "Emma", "not found"), (3, "Solaris", REFUSED)]
    words = {"de": ("hinzugefügt", "nicht gefunden"), "": ("added", "not found")}
    colours = {}
    for code, (added, missing) in words.items():
        _language(server, page, code)
        _account(server, page)
        label, log = _log(page, "export", *export)
        assert label == ("Details anzeigen (3 Einträge)" if code else "Show details (3 items)")
        assert _rows(log) == [[added, "Dune"], [missing, "Emma"], [REFUSED, "Solaris"]]
        colours[code] = [_colour(log, added), _colour(log, missing), _colour(log, REFUSED)]
    # The colour follows the server's code, not the word on screen.
    assert colours["de"] == colours[""] == [
        ["text-shelf-success"], ["text-shelf-muted"], ["text-shelf-error"]]

    # A code this page does not know, and the one that is not English prose.
    label, log = _log(page, "import", (1, "Dune", "in_trash"), (2, "Emma", "brand_new"))
    assert _rows(log) == [["in Trash", "Dune"], ["brand_new", "Emma"]]


def test_book_rows_and_cover_rows_are_all_shown(signed_in):
    """The covers are counted from 1 again; those rows must not replace the books'."""
    server, page = signed_in
    _language(server, page, "de")
    _account(server, page)
    label, log = _log(page, "import", (1, "Dune", "added"), (0, "Emma", "loading"), (1, "Dune", "covers"))
    assert _rows(log) == [["hinzugefügt", "Dune"], ["Cover", "Dune"]]
    assert label == "Details anzeigen (2 Einträge)"
    page.reload()
    label, log = _log(page, "import", (1, "Dune", "added"))
    assert label == "Details anzeigen (1 Eintrag)"


@pytest.mark.parametrize("kind", ["export", "import"])
def test_a_long_refusal_wraps_on_a_small_phone(signed_in, kind):
    server, page = signed_in
    page.set_viewport_size({"width": 320, "height": 700})
    _language(server, page, "de")
    _account(server, page)
    _, log = _log(page, kind, (1, "Dune", REFUSED), (2, "A rather long title for so narrow a list", "skipped"))
    assert _rows(log)[0] == [REFUSED, "Dune"]
    cell = log.get_by_text(REFUSED, exact=True)
    size = cell.evaluate("""el => ({height: el.getBoundingClientRect().height,
        line: parseFloat(getComputedStyle(el).lineHeight)})""")
    assert size["height"] > size["line"] * 1.5, size
    for box in (cell, log, page.locator("html")):
        assert box.evaluate("el => el.scrollWidth - el.clientWidth") <= 0


COUNTS = {
    "de": {
        "ask": ("1 Eintrag in den Papierkorb legen?", "2 Einträge in den Papierkorb legen?"),
        "moved": ("1 Eintrag in den Papierkorb gelegt", "2 Einträge in den Papierkorb gelegt"),
        "updated": ("1 Eintrag geändert", "2 Einträge geändert"),
        "badge": ("1 fehlt", "2 fehlen"), "found": ("1 fehlt:", "2 fehlen:"),
        "intake": ("1 Eintrag hinzugefügt", "2 Einträge hinzugefügt"),
        "skipped": ("1 Eintrag hinzugefügt, 3 übersprungen", "2 Einträge hinzugefügt, 3 übersprungen"),
        "games": ("1 Spiel", "2 Spiele"),
        "library": ("1 Mitglied · 1 mit Verwaltungsrolle", "2 Mitglieder · 2 mit Verwaltungsrolle"),
        "cleaned": ("1 Eintrag in den Papierkorb gelegt.", None),
        "cached": ("1 Titel zwischengespeichert", "2 Titel zwischengespeichert"),
    },
    "": {
        "ask": ("Move 1 item to Trash?", "Move 2 items to Trash?"),
        "moved": ("Moved 1 item to Trash", "Moved 2 items to Trash"),
        "updated": ("Updated 1 item", "Updated 2 items"),
        "badge": ("1 missing", "2 missing"), "found": ("1 missing:", "2 missing:"),
        "intake": ("Added 1 item", "Added 2 items"),
        "skipped": ("Added 1 item, skipped 3", "Added 2 items, skipped 3"),
        "games": ("1 game", "2 games"),
        "library": ("1 member · 1 owner", "2 members · 2 owners"),
        "cleaned": ("Moved 1 item to Trash.", "Moved 2 items to Trash."),
        "cached": ("1 title cached", "2 titles cached"),
    },
}


def _browse(server, page, n, words):
    page.goto(f"{server['url']}/browse")
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.accept()))
    page.route("**/api/items/9000*", lambda route: route.fulfill(json={"ok": True}))
    ids = [90001, 90002][:n]
    with page.expect_navigation():
        page.evaluate(f"ids => {{ const p = ({DATA})('browsePage'); p.selectedIds = ids; p.bulkDelete(); }}", ids)
    assert asked == [words["ask"][n - 1]]
    expect(page.locator("#toast-container")).to_have_text(words["moved"][n - 1])
    page.route("**/api/items/bulk-update", lambda route: route.fulfill(json={"ok": True, "updated": n}))
    with page.expect_navigation():
        page.evaluate(f"ids => {{ const p = ({DATA})('browsePage'); p.selectedIds = ids; p.bulkUpdate({{}}); }}", ids)
    expect(page.locator("#toast-container")).to_have_text(words["updated"][n - 1])
    page.route("**/api/items/bulk-visibility", lambda route: route.fulfill(json={"ok": True, "updated": n}))
    with page.expect_navigation():
        page.evaluate(f"ids => {{ const p = ({DATA})('browsePage'); p.selectedIds = ids;"
                      " p.bulkVisibilityVal = 'private'; p.bulkVisibility(); }", ids)
    expect(page.locator("#toast-container")).to_have_text(words["updated"][n - 1])


def _series(server, page, n, words):
    page.goto(f"{server['url']}/series")
    card = page.locator('[x-data="seriesCard"]').first
    card.evaluate("""(el, n) => { const card = Alpine.$data(el); card.hcMissing = n;
        card.result = {total: 5, missing: n, wishlisted: 0, books: []}; }""", n)
    expect(card.get_by_test_id("series-missing-badge")).to_have_text(words["badge"][n - 1])
    line = card.locator("span.text-shelf-warning:visible", has_text=words["found"][n - 1])
    expect(line).to_have_text(words["found"][n - 1])


def _intake(server, page, n, words):
    added = [{"title": f"Book {i}", "id": i, "matched": True} for i in range(n)]
    for skipped, told in ((0, "intake"), (3, "skipped")):
        page.goto(f"{server['url']}/intake")
        body = json.dumps({"ok": True, "added": added, "skipped": [{"title": "x", "reason": "y"}] * skipped,
                           "to_check": []})
        page.unroute("**/api/intake/confirm")
        page.route("**/api/intake/confirm",
                   lambda route: route.fulfill(content_type="application/json", body=body))
        page.evaluate(f"() => ({DATA})('intakePage').confirm()")
        expect(page.locator("#toast-container")).to_have_text(words[told][n - 1])


def _settings(server, page, n, words):
    page.unroute("**/api/romm/platforms")
    page.route("**/api/romm/platforms", lambda route: route.fulfill(json={
        "ok": True, "platforms": [{"id": 1, "name": "PS4", "rom_count": n}]}))
    page.unroute("**/api/libraries")
    page.route("**/api/libraries", lambda route: route.fulfill(json=[
        {"id": 1, "name": "Home", "members": n, "owners": n}]))
    page.goto(f"{server['url']}/settings")
    expect(page.get_by_test_id("libraries-row").locator("span.whitespace-nowrap")).to_have_text(
        words["library"][n - 1])
    page.locator("#romm-load-platforms").evaluate("el => el.click()")
    expect(page.locator("#romm-platforms label > span").last).to_have_text(words["games"][n - 1])
    page.unroute("**/api/sync/audiobookshelf/libraries")
    page.route("**/api/sync/audiobookshelf/libraries", lambda route: route.fulfill(json={"ok": True}))
    page.unroute("**/api/sync/audiobookshelf/libraries/cleanup")
    page.route("**/api/sync/audiobookshelf/libraries/cleanup",
               lambda route: route.fulfill(json={"ok": True, "deleted": n}))
    page.once("dialog", lambda d: d.accept())
    page.get_by_test_id("tab-integrations").click()
    page.evaluate(f"() => {{ const p = ({DATA})('absLibraries'); p.libs = p.libs || []; p.cleanup(); }}")
    expect(page.locator("#toast-container")).to_have_text(words["moved"][n - 1])
    if words["cleaned"][n - 1]:
        shown = page.locator('[x-data="absLibraries"] p.text-shelf-success > span')
        texts = shown.evaluate_all(
            "els => els.filter(el => el.style.display !== 'none').map(el => el.textContent)")
        assert [" ".join(text.split()) for text in texts] == [words["cleaned"][n - 1]]


def test_one_and_many_read_correctly(signed_in):
    server, page = signed_in
    for n in (1, 2):
        insert_item(server["data_dir"], title=f"Cached {n}", isbn=f"978030640615{n}", series_name="Saga",
                    series_position=n)
        for code, words in COUNTS.items():
            _language(server, page, code)
            for look in (_browse, _series, _intake, _settings):
                look(server, page, n, words)
            page.goto(f"{server['url']}/store")
            expect(page.get_by_test_id("status-line")).to_contain_text(words["cached"][n - 1])
