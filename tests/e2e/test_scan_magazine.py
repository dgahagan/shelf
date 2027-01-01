"""E2E: a magazine is confirmed in its own card, and the page stays.

The server is shared (G253), so each issue has its own five-digit add-on, each
publication its own title and ISSN, and nothing counts the whole library. The
ISSN and Crossref lookups of a scan end at the stub's 404. Google Books is never
asked: the two assist routes are answered from the real templates.
"""
import random
import sqlite3
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _csrf_headers, assert_page_quiet, attach_page_guard, template_env
from tests.e2e.test_scan_failures import PAGES, SIGNED_OUT, _toasts
from tests.e2e.test_scan_failures import scan_at as scan_at, shelf_id as shelf_id, where as where
from tests.e2e.test_scan_queue import (
    A, B, OTHER_RELOAD, PICKER, _WRITES_REFUSED, Held, _card, _listed, _scan, _seeded,
    _sign_in_beside, _somebody_else, _switch_library, _without_storage,
)
from tests.e2e.test_scan_queue import second_library as second_library, second_user as second_user

pytestmark = pytest.mark.e2e

SCAN = PAGES["scan"]
FILL = PAGES["shelf_fill"]
CONFIRM = "/api/periodicals/confirm"
FIELDS = ("publication_title", "publication_issn", "volume", "issue_number", "issue_date",
          "cover_date_label")


@pytest.fixture
def open_page(scan_at):
    """`scan_at`, and on Scan without the history: the server's old cards would be counted."""
    def open_(where):
        pg = scan_at(where)
        if where is SCAN:
            pg.route("**/api/recent-scans**",
                     lambda route: route.fulfill(content_type="text/html", body=""))
            pg.reload()
            pg.wait_for_load_state("networkidle")
        return pg

    return open_


#: Drawn without repeats. 60066 is the add-on of other browser files.
_ADD_ONS = (n for n in random.sample(range(100_000), 1000) if n != 60066)


def _code():
    """A 977 carrier with its own add-on, so its own issue (G133)."""
    return f"9772280147904{next(_ADD_ONS):05d}"


def _publication():
    """What to type for a publication no other test has: a title and a valid ISSN."""
    digits = f"{random.randrange(10_000_000):07d}"
    check = -sum(int(d) * w for d, w in zip(digits, range(8, 1, -1))) % 11
    return {"publication_title": f"Mag {uuid.uuid4().hex[:8]}",
            "publication_issn": f"{digits[:4]}-{digits[4:]}{'X' if check == 10 else check}",
            "issue_number": "7"}


def _title(typed):
    volume = f"Vol. {typed['volume']} " if typed.get("volume") else ""
    return f"{typed['publication_title']} — {volume}No. {typed['issue_number']}"


def _cards(pg, where):
    return pg.locator(f"{where['list']} .scan-result")


def _magazine(pg, where, code=None, typed=None):
    """Scan a magazine, fill its card, and return a locator that stays on that card."""
    n = _cards(pg, where).count()
    _scan(pg, where, code or _code())
    expect(_cards(pg, where)).to_have_count(n + 1)
    card = _cards(pg, where).nth(-(n + 1))  # newer cards go in above
    expect(card).to_have_attribute("data-scan-status", "periodical_confirm")
    expect(pg.locator(".htmx-added")).to_have_count(0)
    _fill(card, typed or {})
    return card


def _fill(card, typed):
    for name, value in typed.items():
        card.locator(f"[name={name}]").fill(value)


def _keeps(card, typed):
    for name, value in typed.items():
        expect(card.locator(f"[name={name}]")).to_have_value(value)


def _press(card):
    card.get_by_role("button", name="Add confirmed issue").click()


def _confirm(pg, card):
    """Press the card's button; the toasts its answer raised."""
    pg.evaluate("window.__toasts = []")
    with pg.expect_response(lambda r: CONFIRM in r.url):
        _press(card)
    return _toasts(pg)


def _answered(pg, card, status, toast, kind="success"):
    assert _confirm(pg, card) == [[toast, f"bg-shelf-{kind}"]]
    expect(card).to_have_attribute("data-scan-status", status)
    expect(pg.locator(".htmx-added")).to_have_count(0)


def _refused(pg, card, toast, typed):
    _answered(pg, card, "periodical_confirm", toast, "error")
    _keeps(card, typed)


def _rows(live_server, sql, *args):
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def _filed(live_server, code):
    """The items filed for one full code, in every library."""
    return _rows(live_server, "SELECT item_id FROM periodical_issues"
                              " WHERE barcode_ean = ? AND barcode_supplement = ?", code[:13], code[13:])


def _item_id(card):
    return int(card.locator("[data-scan-title] a").get_attribute("href").rsplit("/", 1)[1])


def _fits(pg):
    for width in (390, 1280):
        pg.set_viewport_size({"width": width, "height": 900})
        got = pg.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        assert got[0] <= got[1], (width, got)


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("mode, status, words", [
    (None, "added", "Added: "),
    ("Wishlist", "wishlisted", "Added to wishlist: "),
], ids=["add", "wishlist"])
def test_confirming_the_older_card_keeps_the_page(open_page, live_server, width, mode, status, words):
    pg = open_page(SCAN)
    pg.set_viewport_size({"width": width, "height": 900})
    if mode:
        pg.get_by_role("button", name=mode, exact=True).click()
    typed = _publication()
    older = _magazine(pg, SCAN, typed=typed)
    newer = _magazine(pg, SCAN, typed={"issue_number": "99"})
    pg.evaluate("window.__samePage = true")
    address = pg.url

    _answered(pg, older, status, words + _title(typed))
    assert pg.url == address and pg.evaluate("window.__samePage") is True
    expect(newer).to_have_attribute("data-scan-status", "periodical_confirm")
    _keeps(newer, {"issue_number": "99"})
    got = pg.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    assert got[0] <= got[1], got

    publication = older.get_by_test_id("scan-publication")
    expect(publication).to_have_text(f"All issues of {typed['publication_title']}")
    tab = attach_page_guard(pg.context.new_page())
    for link, heading in ((older.locator("[data-scan-title] a"), _title(typed)),
                          (publication, typed["publication_title"])):
        tab.goto(live_server["url"] + link.get_attribute("href"))
        expect(tab.locator("h1")).to_contain_text(heading)  # a wish adds its badge
    assert_page_quiet(tab)
    tab.close()
    assert_page_quiet(pg)


def test_a_second_card_and_trash(open_page, where, live_server):
    pg = open_page(where)
    code, typed = _code(), _publication()
    first, second, third = (_magazine(pg, where, code, typed) for _ in range(3))
    title = _title(typed)
    _answered(pg, first, "added", f"Added: {title}")
    _answered(pg, second, "duplicate", f"Already in Shelf: {title}", "warning")
    reply = pg.context.request.delete(f"{live_server['url']}/api/items/{_item_id(first)}",
                                      headers=_csrf_headers(pg))
    assert reply.ok, reply.status
    _answered(pg, third, "restored", f"Restored from Trash: {title}")
    assert len(_filed(live_server, code)) == 1
    assert_page_quiet(pg)


def test_a_wish_made_elsewhere_is_bought(open_page, where, live_server):
    """The wish is made after the scan: one that was there before is bought by the scan."""
    pg = open_page(where)
    code, typed = _code(), _publication()
    card = _magazine(pg, where, code, typed)
    reply = pg.context.request.post(live_server["url"] + CONFIRM, headers=_csrf_headers(pg),
                                    form={"raw_barcode": code, "mode": "wishlist", **typed})
    assert 'data-scan-status="wishlisted"' in reply.text()
    _answered(pg, card, "promoted", f"Now owned: {_title(typed)}")
    assert_page_quiet(pg)


def test_another_copy_on_shelf_fill_gets_the_shelf(open_page, live_server, shelf_id):
    pg = open_page(FILL)
    code, typed = _code(), _publication()
    first, second = (_magazine(pg, FILL, code, typed) for _ in range(2))
    _answered(pg, first, "added", f"Added: {_title(typed)}")
    _answered(pg, second, "duplicate", f"Already in Shelf: {_title(typed)}", "warning")
    second.get_by_test_id("scan-add-copy").click()
    expect(second).to_have_attribute("data-scan-status", "copy_added")
    expect(second).to_contain_text("Scan Failures Shelf")
    newest = _rows(live_server, "SELECT location_id FROM item_copies WHERE item_id = ? ORDER BY id DESC",
                   _item_id(second))[0]
    assert newest == (shelf_id,)
    assert_page_quiet(pg)


def test_the_shelfs_summary_counts_a_confirmed_magazine(open_page, live_server):
    shelf = _seeded(live_server, "locations", f"Magazine Shelf {uuid.uuid4().hex[:8]}")
    pg = open_page(FILL)
    pg.select_option(PICKER[FILL["data"]], shelf)
    summary = pg.locator("#shelf-fill-summary")
    expect(summary).to_contain_text("Empty shelf")
    typed = _publication()
    card = _magazine(pg, FILL, typed=typed)
    _answered(pg, card, "added", f"Added: {_title(typed)}")
    expect(summary).to_contain_text("1 item on this shelf")
    expect(pg.locator("#shelf-fill-summary")).to_have_count(1)
    assert_page_quiet(pg)


def test_a_wrong_issn_keeps_what_was_typed(open_page, where, live_server):
    """The 200-letter title has no place to break (G195)."""
    pg = open_page(where)
    code = _code()
    typed = {**_publication(), "publication_title": "W" * 200, "publication_issn": "1234-5678",
             "volume": "3", "issue_date": "2026-09-01", "cover_date_label": "Summer Special"}
    card = _magazine(pg, where, code, typed)
    reason = "ISSN check digit is invalid"
    _refused(pg, card, reason, typed)
    error = card.locator("[data-scan-error]")
    expect(error).to_have_text(reason)
    assert error.bounding_box()["y"] < card.locator("[name=publication_title]").bounding_box()["y"]
    _fits(pg)

    corrected = _publication()
    _fill(card, corrected)
    _answered(pg, card, "added", f"Added: {_title({**typed, **corrected})[:50]}")
    assert len(_filed(live_server, code)) == 1
    assert_page_quiet(pg)


def test_a_deleted_shelf_is_dropped_from_the_card(open_page, where, live_server):
    name = f"Magazine Shelf {uuid.uuid4().hex[:8]}"
    shelf = _seeded(live_server, "locations", name)  # before the page draws its picker
    pg = open_page(where)
    pg.select_option(PICKER[where["data"]], shelf)
    if where is FILL:
        expect(pg.locator("#shelf-fill-summary")).to_have_attribute("data-location-id", shelf)
        expect(pg.locator(".htmx-added")).to_have_count(0)
    code, typed = _code(), _publication()
    card = _magazine(pg, where, code, typed)
    expect(card.locator("form[hx-post] [name=location_id]")).to_have_value(shelf)
    pg.context.request.post(f"{live_server['url']}/api/locations/{shelf}/delete",
                            headers=_csrf_headers(pg))
    assert _rows(live_server, "SELECT 1 FROM locations WHERE id = ?", shelf) == []

    _refused(pg, card, "Selected location no longer exists", typed)
    expect(card.locator("[data-scan-error]")).to_have_text("Selected location no longer exists")
    expect(card).to_contain_text("Confirm again to add the issue without a location")
    expect(card.locator("form[hx-post] [name=location_id]")).to_have_value("")
    assert _filed(live_server, code) == []

    _answered(pg, card, "added", f"Added: {_title(typed)}")
    (item,), = _filed(live_server, code)
    assert _rows(live_server, "SELECT location_id FROM items WHERE id = ?", item) == [(None,)]
    assert_page_quiet(pg)


def _assist(pg):
    """Answer the two Google Books routes: one result that is gone, one that is good."""
    env = template_env()

    def query(route):
        return {k: v[0] for k, v in parse_qs(urlsplit(route.request.url).query).items()}

    def search(route):
        results = [{"google_volume_id": v, "title": f"Result {v}"} for v in ("gone", "good")]
        route.fulfill(content_type="text/html", body=env.get_template(
            "fragments/periodical_assisted_results.html").render(candidates=results, **query(route)))

    def select(route):
        asked = query(route)
        if asked["volume_id"] == "gone":
            from app.routers.periodicals import _assist_message

            reply = _assist_message("That result is gone.", from_result=True)
            return route.fulfill(headers=dict(reply.headers), body=reply.body)
        code = asked["raw_barcode"]
        candidate = {"publication_title": "Result good", "barcode_ean": code[:13],
                     "barcode_supplement": code[13:]}
        route.fulfill(content_type="text/html", body=env.get_template(
            "fragments/periodical_scan_result.html").render(candidate=candidate, typed={}, **asked))

    pg.route("**/api/periodicals/assist/search**", search)
    pg.route("**/api/periodicals/assist/select**", select)


def _search(pg, card):
    card.locator("summary").click()
    card.locator("input[name=q]").fill("result")
    card.get_by_role("button", name="Search", exact=True).click()
    slot = card.locator("[data-periodical-results]")
    expect(slot.locator("article")).to_have_count(2)
    expect(pg.locator(".htmx-added")).to_have_count(0)
    return slot


def test_two_cards_of_one_barcode_keep_to_themselves(open_page, where):
    pg = open_page(where)
    _assist(pg)
    code = _code()
    older = _magazine(pg, where, code, {"issue_number": "1"})
    newer = _magazine(pg, where, code, {"issue_number": "2"})

    slot = _search(pg, older)
    expect(newer.locator("[data-periodical-results] article")).to_have_count(0)
    slot.get_by_role("button", name="Use result").first.click()
    messages = slot.locator("[data-use-result-message]")
    expect(messages.first).to_have_text("That result is gone.")
    expect(slot.locator("article")).to_have_count(2)
    expect(messages.last).to_have_text("")
    expect(newer.locator("[data-periodical-results]")).to_have_text("")
    _keeps(older, {"issue_number": "1"})

    slot.get_by_role("button", name="Use result").last.click()  # no new search
    expect(older.locator("[data-scan-title]")).to_have_text("Result good")
    expect(pg.locator(".htmx-added")).to_have_count(0)
    expect(_cards(pg, where)).to_have_count(2)
    _keeps(newer, {"issue_number": "2"})

    for card in (older, newer):
        labels = card.locator("label")
        expect(labels).to_have_count(len(FIELDS))
        for n, name in enumerate(FIELDS):
            labels.nth(n).locator("span").click()
            expect(card.locator(f"[name={name}]")).to_be_focused()

    _search(pg, newer)
    expect(older.locator("[data-periodical-results] article")).to_have_count(0)
    assert_page_quiet(pg)


def test_a_second_failure_replaces_the_first(open_page, where):
    pg = open_page(where)
    pg.set_viewport_size({"width": 390, "height": 900})
    _assist(pg)
    slot = _search(pg, _magazine(pg, where))
    use = slot.get_by_role("button", name="Use result").first
    message = slot.locator("[data-use-result-message] p")
    use.click()
    expect(message).to_have_text("That result is gone.")
    message.evaluate("p => p.dataset.first = '1'")
    use.click()
    expect(slot.locator("[data-first]")).to_have_count(0)
    expect(message).to_have_count(1)
    expect(message).to_have_text("That result is gone.")
    expect(message).to_be_visible()
    expect(slot.locator("article")).to_have_count(2)
    got = pg.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    assert got[0] <= got[1], got
    assert_page_quiet(pg)


@pytest.mark.parametrize("first", ["confirm", "lookup"])
def test_a_confirm_wins_over_use_result(open_page, where, live_server, first):
    """Both replace the card, so a lookup must never take the place of the confirm's answer."""
    pg = open_page(where)
    _assist(pg)
    code, typed = _code(), _publication()
    card = _magazine(pg, where, code, typed)
    slot = _search(pg, card)
    confirms, lookups = [], []
    pg.route(f"**{CONFIRM}**", lambda route: confirms.append(route))
    pg.route("**/api/periodicals/assist/select**", lambda route: lookups.append(route))
    pg.evaluate("window.__toasts = []")
    use = slot.get_by_role("button", name="Use result").last
    if first == "confirm":
        _press(card)
        use.click()
    else:
        use.click()
        _press(card)
    pg.wait_for_timeout(300)  # both presses have had their chance to send
    assert (len(confirms), len(lookups)) == (1, 0 if first == "confirm" else 1)
    for route in lookups:  # answered first, it would take the card from the confirm
        route.fulfill(content_type="text/html", body='<div class="scan-result">Result good</div>')
    pg.wait_for_timeout(300)  # an answer that still counted would be on the page now
    expect(card).to_have_attribute("data-scan-status", "periodical_confirm")
    with pg.expect_response(lambda r: CONFIRM in r.url):
        confirms[0].continue_()
    assert _toasts(pg) == [[f"Added: {_title(typed)}", "bg-shelf-success"]]
    expect(card).to_have_attribute("data-scan-status", "added")
    expect(card.locator("[data-scan-title] a")).to_have_text(_title(typed))
    assert len(_filed(live_server, code)) == 1
    assert_page_quiet(pg)


def test_a_list_in_memory_outlasts_a_confirm_and_a_sign_in(open_page, where, live_server, setup_admin):
    pg = open_page(where)
    _without_storage(pg, _WRITES_REFUSED)
    if where is FILL:  # the reload dropped the shelf, and a scan needs one
        pg.select_option(PICKER[where["data"]], index=1)
        expect(pg.locator(".htmx-added")).to_have_count(0)
    typed, code = _publication(), _code()
    first = _magazine(pg, where, typed=_publication())
    card = _magazine(pg, where, code, typed)
    pg.route("**" + where["api"], lambda route: route.fulfill(status=500, body=""))
    _scan(pg, where, A)
    _listed(pg, A)

    assert _confirm(pg, first)[0][1] == "bg-shelf-success"
    expect(first).to_have_attribute("data-scan-status", "added")
    _listed(pg, A)

    pg.context.clear_cookies()
    _refused(pg, card, SIGNED_OUT, typed)
    assert _filed(live_server, code) == []
    expect(pg.get_by_test_id("scan-queue-sign-in")).to_be_visible()
    _sign_in_beside(pg, live_server["url"], setup_admin)
    _answered(pg, card, "added", f"Added: {_title(typed)}")
    _listed(pg, A)


@pytest.mark.parametrize("who", ["signed_out", "another_person", "another_library"])
def test_a_refused_confirm_keeps_the_card(open_page, where, live_server, request, who):
    """Storage works and nothing is unsent, so a signed-out page offers no link."""
    pg = open_page(where)
    code, typed = _code(), _publication()
    card = _magazine(pg, where, code, typed)
    if who == "signed_out":
        pg.context.clear_cookies()
        words = SIGNED_OUT
    else:
        words = OTHER_RELOAD
        if who == "another_person":
            _somebody_else(pg, live_server["url"], request.getfixturevalue("second_user"))
        else:
            _switch_library(pg, live_server["url"], request.getfixturevalue("second_library"))
    address = pg.url
    _refused(pg, card, words, typed)
    assert pg.url == address
    assert _filed(live_server, code) == []
    expect(pg.get_by_test_id("scan-queue-sign-in")).to_be_hidden()


def test_a_scanner_goes_on_during_and_after_a_confirm(open_page, where):
    pg = open_page(where)
    card = _magazine(pg, where, typed=_publication())
    held = Held(pg, where)  # the scans from here on
    confirms = []
    pg.route(f"**{CONFIRM}**", lambda route: confirms.append(route))
    _press(card)
    expect(pg.locator(where["field"])).to_be_focused()
    pg.keyboard.type(A)
    pg.keyboard.press("Enter")
    held.wait(1)
    assert len(confirms) == 1
    held.answer(content_type="text/html", body=_card(A))
    confirms[0].continue_()
    expect(_cards(pg, where).last).to_have_attribute("data-scan-status", "added")
    expect(pg.locator(where["field"])).to_be_focused()
    pg.keyboard.type(B)
    pg.keyboard.press("Enter")
    held.wait(2)
    held.answer()
    assert held.sent() == [A, B]
    assert_page_quiet(pg)
