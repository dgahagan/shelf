"""E2E: an issue of a journal is added by hand, one after the other (#312).

The server is shared (G253), so each test has its own publication. An ISSN lookup
ends at the stub's 404 for both providers.
"""
import uuid

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _wait_held, assert_page_quiet
from tests.e2e.test_scan_magazine import _code, _fits, _publication, _rows

pytestmark = pytest.mark.e2e

ADD = "/api/periodicals/issues"


@pytest.fixture
def journal():
    return f"Journal {uuid.uuid4().hex[:8]}"


def _form(pg):
    return pg.locator("form[data-issue-form]")


def _fill(pg, **values):
    for name, value in values.items():
        _form(pg).locator(f"[name={name}]").fill(value)


def _save(pg, name="Add this issue"):
    with pg.expect_response(lambda r: ADD in r.url):
        _form(pg).get_by_role("button", name=name).click()


def _issues(live_server, journal):
    return _rows(live_server,
                 "SELECT pi.volume, pi.issue_number, pi.cover_date_label, i.owned, i.id FROM periodical_issues pi "
                 "JOIN items i ON i.id = pi.item_id JOIN periodical_publications p ON p.id = pi.publication_id "
                 "WHERE p.title = ? ORDER BY i.id", journal)


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_issue_after_issue(live_server, authed_page, journal, width, scheme):
    pg = authed_page
    pg.emulate_media(color_scheme=scheme)
    pg.set_viewport_size({"width": width, "height": 900})
    pg.goto(f"{live_server['url']}/periodicals")
    pg.get_by_role("link", name="Add an issue by hand").click()
    # By their names, as a screen reader has them.
    pg.get_by_label("Publication", exact=True).fill(journal)
    pg.get_by_label("Volume").fill("2")
    pg.get_by_label("Issue number").fill("1")
    pg.get_by_label("Cover date / label").fill("Spring 2024")
    pg.get_by_label("Title of a themed issue (optional)").fill("Folding chairs")
    _save(pg)

    card = pg.locator("#scan-results .scan-result").first
    expect(card).to_contain_text(f"{journal} — Vol. 2 No. 1")
    # The publication stays, the issue is empty, and typing can go on.
    expect(pg.get_by_label("Publication", exact=True)).to_have_value(journal)
    for name in ("volume", "issue_number", "issue_date", "cover_date_label", "theme"):
        expect(_form(pg).locator(f"[name={name}]")).to_have_value("")
    expect(pg.get_by_label("Volume")).to_be_focused()
    pg.keyboard.type("2")
    pg.keyboard.press("Tab")
    pg.keyboard.type("2")
    with pg.expect_response(lambda r: ADD in r.url):
        pg.keyboard.press("Enter")
    expect(pg.locator("#scan-results .scan-result")).to_have_count(2)
    assert [i[:3] for i in _issues(live_server, journal)] == [("2", "1", "Spring 2024"), ("2", "2", None)]
    _fits(pg)

    # The page of the publication opens the form with it.
    card.get_by_test_id("scan-publication").click()
    expect(pg.get_by_role("heading", level=1)).to_have_text(journal)
    expect(pg.get_by_text("Folding chairs")).to_be_visible()
    pg.get_by_role("link", name="Add an issue by hand").click()
    expect(pg.get_by_label("Publication", exact=True)).to_have_value(journal)
    assert_page_quiet(pg)


def test_enter_in_the_last_field_goes_back_to_volume(live_server, authed_page, journal):
    pg = authed_page
    pg.goto(f"{live_server['url']}/periodicals/add")
    expect(pg.get_by_label("Publication", exact=True)).to_be_focused()
    pg.keyboard.type(journal)
    volume = pg.get_by_label("Volume")
    for n, last in (("1", "issue_number"), ("2", "issue_date"), ("3", "cover_date_label")):
        _fill(pg, volume=n, issue_number=n, **({"issue_date": "2024-05-03"} if last == "issue_date" else {}))
        _form(pg).locator(f"[name={last}]").focus()
        with pg.expect_response(lambda r: ADD in r.url):
            pg.keyboard.press("Enter")
        expect(volume).to_be_focused()
        expect(volume).to_have_value("")
    assert [i[:2] for i in _issues(live_server, journal)] == [("1", "1"), ("2", "2"), ("3", "3")]


@pytest.mark.parametrize("where", ["page", "scan"])
def test_another_title_takes_the_first_ones_issn_away(live_server, authed_page, journal, where):
    pg = authed_page
    first, issn, listed, listed_issn = journal, _publication()["publication_issn"], f"{journal} B", None
    while listed_issn in (None, issn):
        listed_issn = _publication()["publication_issn"]
    pg.goto(f"{live_server['url']}/periodicals/add")
    for title, number in ((listed, listed_issn), (first, issn)):
        _fill(pg, publication_title=title, publication_issn=number, publisher="Press", volume="1")
        _save(pg)
        expect(_form(pg).locator("[name=volume]")).to_have_value("")
    [item] = _issues(live_server, first)
    if where == "page":
        pg.goto(f"{live_server['url']}/item/{item[-1]}")
        pg.get_by_test_id("item-publication").get_by_role("link").click()
        pg.get_by_role("link", name="Add an issue by hand").click()
    else:
        pg.goto(f"{live_server['url']}/scan?add=manual&from={item[-1]}")
        pg.select_option("#manual-media-type", "magazine")
    issn_field, publisher = (_form(pg).locator(f"[name={n}]") for n in ("publication_issn", "publisher"))
    expect(issn_field).to_have_value(issn)

    _fill(pg, publication_title=listed)  # chosen from the list: with its own ISSN
    expect(issn_field).to_have_value(listed_issn)
    expect(publisher).to_have_value("")
    _fill(pg, publication_title=first)
    expect(issn_field).to_have_value(issn)
    _fill(pg, publication_title=f"{journal} C", volume="50")
    expect(issn_field).to_have_value("")
    _save(pg)
    expect(pg.locator("#scan-results .scan-result").first).to_contain_text(f"{journal} C — Vol. 50")

    # Typed by the person, it stays, and the server says whose it is.
    _fill(pg, publication_issn=issn, publication_title=f"{journal} D", volume="51")
    expect(issn_field).to_have_value(issn)
    _save(pg)
    expect(_form(pg).get_by_role("alert")).to_contain_text(f"belongs to “{first}”")
    assert len(_issues(live_server, first)) == 1


def test_a_found_title_leads_on_to_the_volume(live_server, authed_page, journal):
    pg = authed_page
    issn = _publication()["publication_issn"]
    pg.goto(f"{live_server['url']}/periodicals/add")
    _fill(pg, publication_title=journal, publication_issn=issn, volume="1")
    _save(pg)
    pg.goto(f"{live_server['url']}/periodicals/add")
    _fill(pg, publication_issn=issn)
    pg.get_by_role("button", name="Look up title").click()
    expect(_form(pg).locator("[name=publication_title]")).to_have_value(journal)
    expect(_form(pg).locator("[name=volume]")).to_be_focused()


def test_a_refusal_and_a_duplicate_keep_what_was_typed(live_server, authed_page, journal):
    pg = authed_page
    pg.goto(f"{live_server['url']}/periodicals/add")
    _fill(pg, publication_title=journal, theme="Chairs")
    _save(pg)
    expect(_form(pg).get_by_role("alert")).to_have_text("Enter a volume, an issue number or a date.")
    expect(_form(pg).locator("[name=theme]")).to_have_value("Chairs")
    expect(_form(pg).get_by_role("button", name="Add this issue")).to_be_focused()
    expect(pg.locator("#scan-results .scan-result")).to_have_count(0)

    _fill(pg, volume="2")
    _save(pg)
    expect(_form(pg).get_by_role("alert")).to_have_count(0)
    expect(pg.locator("#scan-results .scan-result")).to_have_count(1)
    _fill(pg, volume="2")
    _save(pg)
    card = pg.locator("#scan-results .scan-result").first
    expect(card).to_have_attribute("data-scan-status", "duplicate")
    expect(_form(pg).locator("[name=volume]")).to_have_value("2")
    with pg.expect_response(lambda r: "/scan-copy" in r.url):
        card.get_by_test_id("scan-add-copy").click()
    expect(card).to_have_attribute("data-scan-status", "copy_added")
    [issue] = _issues(live_server, journal)
    assert _rows(live_server, "SELECT COUNT(*) FROM item_copies WHERE item_id = ?", issue[-1])[0][0] >= 1


def test_a_lookup_that_finds_nothing_keeps_the_title(live_server, authed_page, journal):
    pg = authed_page
    pg.goto(f"{live_server['url']}/periodicals/add")
    _fill(pg, publication_title=journal, publication_issn=_publication()["publication_issn"], volume="3")
    pg.get_by_role("button", name="Look up title").click()
    expect(_form(pg).get_by_role("alert")).to_contain_text("Type the title.")
    expect(_form(pg).locator("[name=publication_title]")).to_have_value(journal)
    expect(_form(pg).locator("[name=publication_issn]")).to_be_focused()
    expect(_form(pg).locator("[name=volume]")).to_have_value("3")
    _save(pg)
    expect(pg.locator("#scan-results .scan-result")).to_have_attribute("data-scan-status", "added")


def _question(within):
    return within.get_by_role("group", name="Is it one of these issues?")


def _answer(question, text):
    return question.get_by_role("radio", name=text, exact=True)


@pytest.mark.parametrize("width", [390, 1280])
def test_from_add_by_hand_then_scanned_and_joined(live_server, authed_page, journal, width):
    pg = authed_page
    pg.set_viewport_size({"width": width, "height": 900})
    pg.goto(f"{live_server['url']}/scan?add=manual")
    pg.get_by_role("button", name="Wishlist", exact=True).click()
    expect(_form(pg)).to_be_hidden()
    pg.select_option("#manual-media-type", "magazine")
    expect(_form(pg)).to_be_visible()
    expect(pg.locator("#manual-isbn")).to_be_hidden()
    # The other form stays in reach.
    pg.get_by_role("button", name="Add it without a publication").click()
    expect(_form(pg)).to_be_hidden()
    pg.get_by_role("button", name="Add it with its publication").click()
    _fill(pg, publication_title=journal, cover_date_label="Spring 2024")
    _save(pg)
    card = pg.locator("#scan-results .scan-result").first
    expect(card).to_have_attribute("data-scan-status", "wishlisted")
    _fits(pg)

    # Its barcode is scanned later, in Add: the card asks, and the wish is bought.
    pg.get_by_role("button", name="Add", exact=True).click()
    pg.fill("#isbn-input", _code())
    pg.press("#isbn-input", "Enter")
    expect(card).to_have_attribute("data-scan-status", "periodical_confirm")
    card.locator("[name=publication_title]").fill(journal)
    card.locator("[name=publication_issn]").fill(_publication()["publication_issn"])
    card.get_by_role("button", name="Add confirmed issue").click()
    ask = _question(card)
    expect(ask).to_be_visible()
    _answer(ask, f"Spring 2024 · On your wishlist · {journal}").check()
    card.get_by_role("button", name="Add confirmed issue").click()
    expect(card).to_have_attribute("data-scan-status", "promoted")
    expect(card.get_by_test_id("scan-barcode-joined")).to_be_visible()
    [issue] = _issues(live_server, journal)
    assert issue[3] == 1


def test_a_second_scan_without_an_add_on_asks(live_server, authed_page, journal):
    pg = authed_page
    pg.set_viewport_size({"width": 390, "height": 900})
    pg.goto(f"{live_server['url']}/scan")
    code, issn = _code()[:13], _publication()["publication_issn"]
    card = pg.locator("#scan-results .scan-result").first
    for label in ("February 2026", ""):
        pg.fill("#isbn-input", code)
        pg.press("#isbn-input", "Enter")
        expect(card).to_have_attribute("data-scan-status", "periodical_confirm")
        for name, value in (("publication_title", journal), ("publication_issn", issn), ("issue_number", "205"),
                            ("cover_date_label", label)):
            card.locator(f"[name={name}]").fill(value)
        card.get_by_role("button", name="Add confirmed issue").click()
        if label:
            expect(card).to_have_attribute("data-scan-status", "added")
    _answer(_question(card), f"No. 205 · February 2026 · {journal}").check()
    _fits(pg)
    card.get_by_role("button", name="Add confirmed issue").click()
    expect(card).to_have_attribute("data-scan-status", "duplicate")
    assert len(_issues(live_server, journal)) == 1


@pytest.fixture
def asked(live_server, authed_page, journal, request):
    """Scan with two issues of this journal here, up to the question."""
    pg = authed_page
    pg.goto(f"{live_server['url']}/periodicals/add")
    for label in getattr(request, "param", ("Spring 2024", "Summer 2024")):
        _fill(pg, publication_title=journal, cover_date_label=label)
        _save(pg)
        expect(_form(pg).locator("[name=cover_date_label]")).to_have_value("")
    pg.goto(f"{live_server['url']}/scan")

    def ask(before_answer=lambda: None):
        cards = pg.locator("#scan-results [data-scan-status=periodical_confirm]")
        n = cards.count()
        pg.fill("#isbn-input", _code())
        pg.press("#isbn-input", "Enter")
        expect(cards).to_have_count(n + 1)
        card = cards.first
        expect(pg.locator(".htmx-added")).to_have_count(0)
        card.locator("[name=publication_title]").fill(journal)
        card.locator("[name=publication_issn]").fill(_publication()["publication_issn"])
        held = []
        pg.route("**/api/periodicals/confirm**", lambda route: held.append(route))
        card.locator("[name=issue_number]").press("5")
        card.get_by_role("button", name="Add confirmed issue").click()
        _wait_held(pg, held)
        before_answer()
        pg.unroute("**/api/periodicals/confirm**")
        held[0].continue_()
        expect(card.locator("[data-scan-error]")).to_contain_text("Say below whether")
        expect(pg.locator(".htmx-added")).to_have_count(0)
        return _question(card)

    return ask


NO = "No, it is another issue"


@pytest.mark.parametrize("width", [390, 1280])
def test_the_question_has_the_focus(live_server, authed_page, journal, asked, width):
    """By keyboard alone: one Tab stop, the arrows choose, and Enter works on the button."""
    pg = authed_page
    pg.set_viewport_size({"width": width, "height": 700})
    question = asked()
    expect(_answer(question, NO)).to_be_focused()
    expect(_answer(question, NO)).to_be_in_viewport()
    expect(question.get_by_role("radio", checked=True)).to_have_count(0)
    pg.keyboard.press("Space")
    expect(_answer(question, NO)).to_be_checked()
    for label, key in (("Summer 2024", "ArrowDown"), ("Spring 2024", "ArrowDown"), ("Summer 2024", "ArrowUp")):
        pg.keyboard.press(key)  # the newest one comes first
        expect(_answer(question, f"{label} · {journal}")).to_be_checked()
        expect(_answer(question, f"{label} · {journal}")).to_be_focused()
    pg.keyboard.press("Tab")
    expect(pg.get_by_role("button", name="Add confirmed issue")).to_be_focused()
    pg.keyboard.press("Enter")
    expect(pg.locator("#scan-results .scan-result").first).to_have_attribute("data-scan-status", "duplicate")
    assert len(_issues(live_server, journal)) == 2
    assert_page_quiet(pg)


@pytest.mark.parametrize("picked", [None, "keyboard", "mouse"])
@pytest.mark.parametrize("prefix", ["", "s", "B"])
def test_a_scan_typed_into_the_question_is_a_scan(live_server, authed_page, journal, asked, picked, prefix):
    """It is sent whole, changes no answer, and two cards do not share their answers."""
    pg = authed_page
    question = asked()
    expect(_answer(question, NO)).to_be_focused()
    summer = _answer(question, f"Summer 2024 · {journal}")
    if picked == "mouse":
        question.get_by_text(f"Summer 2024 · {journal}").click()
    elif picked:
        pg.keyboard.press("ArrowDown")
    if picked:
        expect(summer).to_be_checked()
        expect(summer).to_be_focused()
    code = prefix + _code()
    with pg.expect_response(lambda r: r.url.endswith("/api/scan")) as reply:
        pg.keyboard.type(code)
        pg.keyboard.press("Enter")
    assert f"isbn={code}&" in reply.value.request.post_data + "&"
    cards = pg.locator("#scan-results [data-scan-status=periodical_confirm]")
    expect(cards).to_have_count(2)
    expect(pg.locator(".htmx-added")).to_have_count(0)
    older = _question(cards.last)
    expect(older.get_by_role("radio", checked=True)).to_have_count(1 if picked else 0)
    if picked:
        expect(_answer(older, f"Summer 2024 · {journal}")).to_be_checked()
    assert len(_issues(live_server, journal)) == 2


def test_two_cards_keep_their_own_answers(authed_page, journal, asked):
    pg = authed_page
    _answer(asked(), f"Summer 2024 · {journal}").check()
    second = asked()
    expect(_answer(second, NO)).to_be_focused()  # the other card's answer is not this one's
    _answer(second, NO).check()
    cards = pg.locator("#scan-results [data-scan-status=periodical_confirm]")
    expect(cards).to_have_count(2)
    expect(_answer(_question(cards.first), NO)).to_be_checked()
    expect(_answer(_question(cards.last), f"Summer 2024 · {journal}")).to_be_checked()


@pytest.mark.parametrize("picked", [False, True])
def test_a_bare_enter_answers_nothing(live_server, authed_page, journal, asked, picked):
    """In a radio button it would send the whole card."""
    pg = authed_page
    question = asked()
    sent = []
    pg.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
    if picked:
        pg.keyboard.press("ArrowDown")
    pg.keyboard.press("Enter")
    pg.keyboard.press("NumpadEnter")
    pg.wait_for_timeout(300)
    assert sent == []
    expect(question.get_by_role("radio", checked=True)).to_have_count(1 if picked else 0)
    assert len(_issues(live_server, journal)) == 2


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("asked", [[f"Autumn {y}" for y in range(2001, 2013)]], indirect=True)
def test_a_long_list_scrolls_in_itself(authed_page, journal, asked, width):
    pg = authed_page
    pg.set_viewport_size({"width": width, "height": 700})
    question = asked()
    box = question.locator("[data-issue-choices]")
    size = box.evaluate("el => [el.clientHeight, el.scrollHeight, el.clientWidth, el.scrollWidth]")
    assert size[0] < 310 < size[1] and size[2] == size[3]
    assert all(h >= 44 for h in question.locator("label").evaluate_all("all => all.map(el => el.offsetHeight)"))

    # The chosen one is marked by more than colour, and a refusal brings it back in view.
    last = question.get_by_role("radio").last
    last.check()
    name = question.locator("label").last.inner_text()
    card = pg.locator("#scan-results .scan-result").first
    card.locator("[name=publication_issn]").fill("1")
    card.get_by_role("button", name="Add confirmed issue").click()
    expect(pg.locator("[data-scan-error]")).to_contain_text("ISSN")
    expect(pg.locator(".htmx-added")).to_have_count(0)
    again = _answer(_question(card), name)
    expect(again).to_be_checked()
    assert again.evaluate("""el => { const a = el.getBoundingClientRect(),
        b = el.closest('[data-issue-choices]').getBoundingClientRect();
        return a.top >= b.top && a.bottom <= b.bottom; }""")
    _fits(pg)  # last: it changes the width


@pytest.mark.parametrize("how", ["half a code", "elsewhere", "camera"])
def test_the_question_takes_no_focus_from_who_went_on(authed_page, asked, how):
    pg = authed_page

    def go_on():
        if how == "half a code":
            pg.keyboard.type("978")
        elif how == "elsewhere":
            pg.get_by_test_id("account-menu-button").focus()
        else:
            pg.evaluate("document.activeElement.blur()")
            pg.evaluate("document.dispatchEvent(new CustomEvent('shelf:camera-scan'))")

    question = asked(go_on)
    expect(_answer(question, NO)).not_to_be_focused()
    if how == "half a code":
        expect(pg.locator("#isbn-input")).to_be_focused()
        expect(pg.locator("#isbn-input")).to_have_value("978")


def test_on_scan_the_form_never_takes_the_focus_back(live_server, authed_page, journal):
    """With the camera in use a focused field would open a phone's keyboard."""
    pg = authed_page
    pg.goto(f"{live_server['url']}/scan?add=manual")
    pg.select_option("#manual-media-type", "magazine")
    _fill(pg, publication_title=journal, volume="1")
    _save(pg)
    expect(pg.locator("#isbn-input")).to_be_focused()

    pg.evaluate("document.dispatchEvent(new CustomEvent('shelf:camera-scan'))")
    for values in ({"volume": "2"}, {"volume": ""}):  # added, then refused
        _fill(pg, **values)
        _save(pg)
        if not values["volume"]:
            expect(_form(pg).get_by_role("alert")).to_be_visible()
        expect(_form(pg).locator("[name=volume]")).to_have_value("")
        assert pg.evaluate("document.activeElement === document.body")
    assert len(_issues(live_server, journal)) == 2


def test_a_plain_magazine_gets_its_publication(live_server, authed_page, journal):
    from tests.e2e.conftest import insert_item

    item_id = insert_item(live_server["data_dir"], title=journal, isbn=None, media_type="magazine")
    pg = authed_page
    pg.goto(f"{live_server['url']}/item/{item_id}")
    pg.get_by_role("link", name="Publication and issue").click()
    _fill(pg, publication_title=journal, volume="5")
    _save(pg, "Save")
    expect(pg.get_by_role("heading", level=1)).to_contain_text(f"{journal} — Vol. 5")
    expect(pg.get_by_test_id("item-publication")).to_contain_text("Vol. 5")
