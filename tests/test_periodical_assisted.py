import html
import re
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest

from app.services import item_write, periodical_google, periodicals, provider_result
from tests.conftest import _create_user, _insert_location, signed_in


BARCODE = "977016173700805"
SCAN_TEMPLATE = (
    Path(__file__).resolve().parents[1]
    / "app"
    / "templates"
    / "fragments"
    / "periodical_scan_result.html"
)


def test_google_periodical_parser_rejects_books_and_keeps_issue_fields():
    assert periodical_google._issue_from_item({
        "id": "book-id",
        "volumeInfo": {"printType": "BOOK", "title": "Not a magazine"},
    }) is None

    issue = periodical_google._issue_from_item({
        "id": "mag-1",
        "volumeInfo": {
            "printType": "MAGAZINE",
            "title": "Popular Science",
            "publisher": "Bonnier",
            "publishedDate": "2026-03-01",
            "language": "en",
            "industryIdentifiers": [{"type": "ISSN", "identifier": "2049-3630"}],
            "imageLinks": {"thumbnail": "http://books.google.com/preview.jpg"},
        },
    })
    assert issue["google_volume_id"] == "mag-1"
    assert issue["title"] == "Popular Science"
    assert issue["issue_date"] == "2026-03-01"
    assert issue["issn"] == "2049-3630"
    assert issue["cover_url"] == "https://books.google.com/preview.jpg"


def _magazine(**info):
    return periodical_google._issue_from_item(
        {"id": "mag-1", "volumeInfo": {"printType": "MAGAZINE", "title": "Popular Science", **info}})


def test_google_periodical_parser_drops_non_sorting_marks():
    issue = _magazine(title="\x98The \x9cNew Yorker", publisher="\x98The \x9cPress")
    assert (issue["title"], issue["publisher"]) == ("The New Yorker", "The Press")
    assert _magazine(title="\x98\x9c") is None


@pytest.mark.parametrize("publisher", [7, ["Bonnier"], "\x98\x9c", ""])
def test_google_periodical_parser_has_no_publisher_without_a_name(publisher):
    assert _magazine(publisher=publisher)["publisher"] is None


def test_google_periodical_parser_drops_lone_surrogates():
    issue = _magazine(
        title="Popular \ud800Science", publisher="Bon\udc00nier", publishedDate="\ud8002026-03\ud800",
        description="\ud800About science.", language="e\ud800n",
        industryIdentifiers=[{"type": "ISSN", "identifier": "2049-3630\ud800"}],
        imageLinks={"thumbnail": "http://books.google.com/pre\ud800view.jpg"},
    )
    assert (issue["title"], issue["publisher"]) == ("Popular Science", "Bonnier")
    assert (issue["issue_date"], issue["publish_year"]) == ("2026-03", 2026)
    assert (issue["description"], issue["language"], issue["issn"]) == ("About science.", "en", "2049-3630")
    assert issue["cover_url"] == "https://books.google.com/preview.jpg"


@pytest.mark.parametrize("odd", ["\ud800", 7, ["x"]])
def test_google_periodical_parser_leaves_out_a_field_that_is_no_text(odd):
    issue = _magazine(publishedDate=odd, description=odd, language=odd, imageLinks={"thumbnail": odd})
    assert [issue[k] for k in ("issue_date", "publish_year", "description", "language", "cover_url")] == [None] * 5


def test_confirmed_issn_is_checksum_validated():
    assert periodicals.normalise_issn("20493630") == "2049-3630"
    try:
        periodicals.normalise_issn("2049-3631")
    except ValueError as exc:
        assert "check digit" in str(exc)
    else:
        raise AssertionError("bad ISSN check digit was accepted")


def test_assisted_routes_are_registered_through_main():
    from app.main import app

    paths = {route.path for route in app.routes}
    assert "/api/periodicals/assist/search" in paths
    assert "/api/periodicals/assist/select" in paths


def test_assisted_search_preserves_scanned_barcode(admin_client):
    found = provider_result.found("google", [{
        "google_volume_id": "candidate-1",
        "title": "Popular Science",
        "publisher": "Bonnier",
        "issue_date": "2026-03-01",
        "issn": "2049-3630",
        "cover_url": "https://books.google.com/preview.jpg",
    }])
    with patch(
        "app.routers.periodicals.periodical_google.search_issues",
        new=AsyncMock(return_value=found),
    ):
        response = admin_client.get(
            "/api/periodicals/assist/search",
            params={"q": "Popular Science", "raw_barcode": BARCODE, "mode": "add"},
        )

    assert response.status_code == 200
    assert "Popular Science" in response.text
    assert BARCODE in response.text
    assert "candidate-1" in response.text
    assert "https://books.google.com/preview.jpg" in response.text


def test_invalid_assisted_search_is_visible_to_htmx(admin_client):
    response = admin_client.get(
        "/api/periodicals/assist/search",
        params={"q": "Popular Science", "raw_barcode": "not-a-barcode"},
    )

    assert response.status_code == 200
    assert "valid periodical barcode" in response.text
    assert "HX-Retarget" not in response.headers  # its target is the slot already


def test_an_invalid_barcode_in_use_result_leaves_the_card_in_place(admin_client):
    response = admin_client.get(
        "/api/periodicals/assist/select",
        params={"volume_id": "candidate-1", "raw_barcode": "not-a-barcode"},
    )

    assert response.status_code == 200
    assert "valid periodical barcode" in response.text
    assert response.headers["HX-Retarget"] == "next [data-use-result-message]"
    assert response.headers["HX-Reswap"] == "innerHTML"


def test_selecting_candidate_refills_confirmation_without_losing_addon(admin_client):
    selected = provider_result.found("google", {
        "google_volume_id": "candidate-1",
        "title": "Popular Science",
        "publisher": "Bonnier",
        "issue_date": "2026-03-01",
        "issn": "2049-3630",
        "language": "en",
        "cover_url": "https://books.google.com/selected.jpg",
    })
    with patch(
        "app.routers.periodicals.periodical_google.lookup_issue",
        new=AsyncMock(return_value=selected),
    ):
        response = admin_client.get(
            "/api/periodicals/assist/select",
            params={"volume_id": "candidate-1", "raw_barcode": BARCODE, "mode": "add"},
        )

    assert response.status_code == 200
    assert 'name="raw_barcode" value="' + BARCODE + '"' in response.text
    assert 'name="publication_issn" value="2049-3630"' in response.text
    assert 'hx-post="/api/periodicals/confirm?page_owner=' in response.text
    assert "+ 05" in response.text
    assert "2026-03-01" in response.text
    assert 'name="cover_url" value="https://books.google.com/selected.jpg"' in response.text


def test_disappeared_selected_result_retargets_visible_message(admin_client):
    with patch(
        "app.routers.periodicals.periodical_google.lookup_issue",
        new=AsyncMock(return_value=provider_result.no_match("google")),
    ):
        response = admin_client.get(
            "/api/periodicals/assist/select",
            params={"volume_id": "candidate-1", "raw_barcode": BARCODE},
        )

    assert response.status_code == 200
    assert response.headers["HX-Retarget"] == "next [data-use-result-message]"
    assert response.headers["HX-Reswap"] == "innerHTML"
    assert "no longer available" in response.text


NO_MATCHES = "No matching Google Books"
FAILURES = [
    (provider_result.rate_limited("google"), "Google Books is rate-limiting requests."),
    (provider_result.rejected("google", status=401), "Google Books rejected the key."),
    (provider_result.transport_failed("google"), "Google Books could not be reached."),
]
FAILURE_IDS = ["rate limited", "rejected", "unreachable"]


def _assist(client, route, result, **params):
    """GET an assist route with the Google client answering `result`."""
    name = {"search": "search_issues", "select": "lookup_issue"}[route]
    with patch(f"app.routers.periodicals.periodical_google.{name}",
               new=AsyncMock(return_value=result)):
        response = client.get(
            f"/api/periodicals/assist/{route}",
            params={"raw_barcode": BARCODE, "q": "Popular Science", "volume_id": "x"} | params,
        )
    assert response.status_code == 200
    return response


@pytest.mark.parametrize("result, words", FAILURES, ids=FAILURE_IDS)
def test_a_failed_search_says_why(admin_client, result, words):
    text = _assist(admin_client, "search", result).text
    assert words in text
    assert NO_MATCHES not in text


@pytest.mark.parametrize("result, words", FAILURES, ids=FAILURE_IDS)
def test_a_failed_use_result_says_why_and_keeps_the_card(admin_client, result, words):
    response = _assist(admin_client, "select", result)
    assert words in response.text
    assert "no longer available" not in response.text
    assert response.headers["HX-Retarget"] == "next [data-use-result-message]"


def test_each_result_has_its_own_message_place_below_its_button(admin_client):
    found = provider_result.found("google", [
        {"google_volume_id": v, "title": f"Result {v}"} for v in ("one", "two")])
    text = _assist(admin_client, "search", found).text
    articles = re.findall(r"<article.*?</article>", text, re.S)
    assert len(articles) == 2
    assert text.count("data-use-result-message") == 2
    for article in articles:
        place = re.search(r'<div data-use-result-message class="empty:hidden mt-2"></div>', article)
        assert place and place.start() > article.index("</button>")


def test_a_search_that_matched_nothing_says_so(admin_client):
    assert NO_MATCHES in _assist(admin_client, "search", provider_result.no_match("google")).text


def test_an_empty_search_says_nothing(admin_client):
    response = admin_client.get(
        "/api/periodicals/assist/search", params={"q": "  ", "raw_barcode": BARCODE})
    assert response.status_code == 200
    assert response.text.strip() == ""


def _google_answers(body):
    """Stub the fetch only: the client's own reading of the body is under test."""
    reply = httpx.Response(200, content=body) if isinstance(body, str) else httpx.Response(200, json=body)
    return patch("app.services.periodical_google.outbound.fetch", new=AsyncMock(return_value=reply))


@pytest.mark.parametrize("body", [
    "<html>not json", [], {}, {"items": {}}, {"items": None, "totalItems": 0},
    {"totalItems": "0"}, {"items": ["x"]}, {"items": [{"id": "mag-1"}]},
    {"items": [{"id": "mag-1", "volumeInfo": []}]},
])
async def test_an_unreadable_search_answer_is_a_failure(body):
    with _google_answers(body):
        result = await periodical_google.search_issues("Popular Science", None)
    assert (result.outcome, result.status) == ("transport_failed", 200)


@pytest.mark.parametrize("odd", [
    "x", {"id": "mag-2"}, {"id": "mag-2", "volumeInfo": []},
    {"id": "mag-2", "volumeInfo": {"printType": "MAGAZINE", "title": ["Popular Science"]}},
])
async def test_an_unreadable_entry_does_not_take_the_good_one_away(odd):
    good = {"id": "mag-1", "volumeInfo": {"printType": "MAGAZINE", "title": "Popular Science"}}
    for items in ([odd, good], [good, odd]):
        with _google_answers({"items": items}):
            result = await periodical_google.search_issues("Popular Science", None)
        assert result.outcome == "found"
        assert [i["google_volume_id"] for i in result.payload] == ["mag-1"]


@pytest.mark.parametrize("odd", [["x"], "x", 7, None, {"thumbnail": ["x"]}, [{"type": "ISSN"}]])
def test_google_periodical_parser_keeps_an_entry_with_odd_links_or_numbers(odd):
    issue = _magazine(imageLinks=odd, industryIdentifiers=odd)
    assert (issue["title"], issue["cover_url"], issue["issn"]) == ("Popular Science", None, None)


@pytest.mark.parametrize("body", [
    "<html>not json", [], {}, {"id": "mag-1"}, {"id": "mag-1", "volumeInfo": "x"},
])
async def test_an_unreadable_issue_answer_is_a_failure(body):
    with _google_answers(body):
        result = await periodical_google.lookup_issue("mag-1", None)
    assert (result.outcome, result.status) == ("transport_failed", 200)


@pytest.mark.parametrize("body", [
    {"items": []}, {"totalItems": 0}, {"totalItems": 12},
    {"items": [{"id": "book-id", "volumeInfo": {"printType": "BOOK", "title": "Science"}}]},
])
async def test_an_answer_with_no_magazine_is_a_miss(body):
    with _google_answers(body):
        result = await periodical_google.search_issues("Popular Science", None)
    assert result.outcome == "no_match"


@pytest.mark.parametrize("call", [periodical_google.search_issues, periodical_google.lookup_issue])
@pytest.mark.parametrize("status, api_key, outcome", [
    (401, None, "transport_failed"), (403, None, "transport_failed"),
    (401, "key", "rejected"), (403, "key", "rejected"),
    (400, None, "no_match"), (404, None, "no_match"), (404, "key", "no_match"),
])
async def test_a_refusal_without_a_key_is_not_a_miss(call, status, api_key, outcome):
    reply = AsyncMock(return_value=httpx.Response(status, json={}))
    with patch("app.services.periodical_google.outbound.fetch", new=reply):
        result = await call("mag-1", None, api_key=api_key)
    assert (result.outcome, result.status) == (outcome, status)


def test_an_issn_that_is_not_text_does_not_break_use_result(admin_client):
    volume = {"id": "mag-1", "volumeInfo": {
        "printType": "MAGAZINE", "title": "Popular Science",
        "industryIdentifiers": [{"type": "ISSN", "identifier": 123}]}}
    with _google_answers(volume):
        response = admin_client.get(
            "/api/periodicals/assist/select",
            params={"volume_id": "mag-1", "raw_barcode": BARCODE})
    assert response.status_code == 200
    scanned = periodicals.parse_barcode(BARCODE).issn
    assert f'name="publication_issn" value="{scanned}"' in response.text


def test_bad_provider_issn_falls_back_to_scanned_carrier_hint(admin_client):
    selected = provider_result.found("google", {
        "google_volume_id": "candidate-1",
        "title": "Popular Science",
        "issn": "2049-3631",
    })
    with patch(
        "app.routers.periodicals.periodical_google.lookup_issue",
        new=AsyncMock(return_value=selected),
    ):
        response = admin_client.get(
            "/api/periodicals/assist/select",
            params={"volume_id": "candidate-1", "raw_barcode": BARCODE},
        )

    serial = periodicals.parse_barcode(BARCODE)
    assert response.status_code == 200
    assert serial is not None
    assert f'name="publication_issn" value="{serial.issn}"' in response.text


def test_assisted_confirm_can_override_barcode_hint_issn(admin_client, db):
    response = admin_client.post(
        "/api/periodicals/confirm",
        data={
            "raw_barcode": BARCODE,
            "publication_title": "Popular Science",
            "publication_issn": "2049-3630",
            "publisher": "Bonnier",
            "issue_number": "3",
            "issue_date": "2026-03-01",
            "mode": "add",
        },
    )
    assert response.status_code == 200
    assert 'data-scan-status="added"' in response.text
    publication = db.execute(
        "SELECT title, issn FROM periodical_publications WHERE title = ?",
        ("Popular Science",),
    ).fetchone()
    issue = db.execute(
        "SELECT barcode_ean, barcode_supplement FROM periodical_issues ORDER BY item_id DESC LIMIT 1"
    ).fetchone()
    assert publication["issn"] == "2049-3630"
    assert issue["barcode_ean"] == BARCODE[:13]
    assert issue["barcode_supplement"] == "05"


def test_assisted_confirm_queues_selected_google_cover(admin_client, db):
    cover_url = "https://books.google.com/selected.jpg"
    with patch("app.routers.periodicals.cover_queue.enqueue") as enqueue:
        response = admin_client.post(
            "/api/periodicals/confirm",
            data={
                "raw_barcode": BARCODE,
                "publication_title": "Popular Science",
                "publication_issn": "2049-3630",
                "issue_number": "3",
                "issue_date": "2026-03-01",
                "cover_url": cover_url,
                "mode": "add",
            },
        )

    assert response.status_code == 200
    assert 'data-scan-status="added"' in response.text
    item_id = db.execute(
        "SELECT item_id FROM periodical_issues ORDER BY item_id DESC LIMIT 1"
    ).fetchone()["item_id"]
    enqueue.assert_called_once_with(
        item_id,
        hints={"cover_url": cover_url, "skip_title_search": True},
    )


def test_assisted_confirm_preserves_0451_trash_restore(admin_client, db):
    first = admin_client.post(
        "/api/periodicals/confirm",
        data={
            "raw_barcode": BARCODE,
            "publication_title": "Private Eye",
            "issue_number": "1600",
            "issue_date": "2026-03-01",
            "mode": "add",
        },
    )
    assert 'data-scan-status="added"' in first.text
    item_id = db.execute(
        "SELECT item_id FROM periodical_issues ORDER BY item_id DESC LIMIT 1"
    ).fetchone()["item_id"]
    item_write.trash_item(db, item_id)
    db.commit()

    second = admin_client.post(
        "/api/periodicals/confirm",
        data={
            "raw_barcode": BARCODE,
            "publication_title": "Private Eye",
            "issue_number": "1600",
            "issue_date": "2026-03-01",
            "mode": "add",
        },
    )

    assert second.status_code == 200
    assert 'data-scan-status="restored"' in second.text
    assert f'href="/item/{item_id}"' in second.text
    row = db.execute("SELECT deleted_at FROM items WHERE id = ?", (item_id,)).fetchone()
    assert row["deleted_at"] is None
    assert db.execute(
        "SELECT COUNT(*) FROM periodical_issues WHERE item_id = ?", (item_id,)
    ).fetchone()[0] == 1


def test_same_title_different_issn_stay_separate_publications(admin_client, db):
    """Two same-titled magazines (Wired US/UK) must not merge ISSNs (issue #138)."""
    first = admin_client.post(
        "/api/periodicals/confirm",
        data={
            "raw_barcode": BARCODE,
            "publication_title": "Wired",
            "issue_number": "1",
            "issue_date": "2026-01-01",
            "mode": "add",
        },
    )
    assert 'data-scan-status="added"' in first.text

    # Same EAN, different add-on supplement: a different physical issue, so
    # this must not trip the barcode-identity duplicate check (which is
    # blind to publication) the way reusing BARCODE outright would.
    second_barcode = BARCODE[:13] + "07"
    second = admin_client.post(
        "/api/periodicals/confirm",
        data={
            "raw_barcode": second_barcode,
            "publication_title": "Wired",
            "publication_issn": "2049-3630",
            "issue_number": "2",
            "issue_date": "2026-02-01",
            "mode": "add",
        },
    )
    assert 'data-scan-status="added"' in second.text

    serial = periodicals.parse_barcode(BARCODE)
    publications = db.execute(
        "SELECT id, issn FROM periodical_publications WHERE title = 'Wired' ORDER BY id"
    ).fetchall()
    assert len(publications) == 2
    issns = {row["issn"] for row in publications}
    assert issns == {serial.issn, "2049-3630"}

    second_publication_id = next(row["id"] for row in publications if row["issn"] == "2049-3630")
    newest_issue = db.execute(
        "SELECT publication_id FROM periodical_issues ORDER BY item_id DESC LIMIT 1"
    ).fetchone()
    assert newest_issue["publication_id"] == second_publication_id


def test_reconfirming_an_owned_issue_with_another_issn_writes_no_publication(admin_client, db):
    """A duplicate re-confirm answers before any publication write (issue #138)."""
    data = {
        "raw_barcode": BARCODE,
        "publication_title": "Wired",
        "issue_number": "1",
        "issue_date": "2026-01-01",
        "mode": "add",
    }
    first = admin_client.post("/api/periodicals/confirm", data=data)
    assert 'data-scan-status="added"' in first.text
    first_item = db.execute("SELECT item_id FROM periodical_issues").fetchone()["item_id"]

    again = admin_client.post(
        "/api/periodicals/confirm",
        data={**data, "publication_issn": "2049-3630"},
    )

    serial = periodicals.parse_barcode(BARCODE)
    assert 'data-scan-status="duplicate"' in again.text
    assert f'href="/item/{first_item}"' in again.text
    publications = db.execute("SELECT issn FROM periodical_publications").fetchall()
    assert [row["issn"] for row in publications] == [serial.issn]


def test_invalid_confirmed_issn_refuses_write(admin_client, db):
    response = admin_client.post(
        "/api/periodicals/confirm",
        data={
            "raw_barcode": BARCODE,
            "publication_title": "Popular Science",
            "publication_issn": "2049-3631",
            "mode": "add",
        },
    )

    assert response.status_code == 200
    assert re.search(r"<p[^>]*data-scan-error>ISSN check digit is invalid</p>", response.text)
    assert db.execute("SELECT COUNT(*) FROM periodical_publications").fetchone()[0] == 0


def test_periodical_assist_has_no_always_on_marketplace_link():
    source = SCAN_TEMPLATE.read_text()
    assert "google.com/search" in source
    assert "ebay." not in source.casefold()


# --- the card belongs to the page, not to whoever is signed in now ------------


class _Forms(HTMLParser):
    """Every form of a fragment as (its attributes, its input values)."""

    def __init__(self, text):
        super().__init__()
        self.forms = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.forms.append((attrs, {}))
        elif tag == "input" and self.forms:
            self.forms[-1][1][attrs["name"]] = attrs.get("value") or ""


def _get(client, url, **fields):
    parts = urlsplit(url)
    return client.get(parts.path, params=dict(parse_qsl(parts.query, keep_blank_values=True)) | fields)


def _scan_card(client, location):
    with patch("app.routers.periodicals.periodical_scan.resolve_barcode",
               new=AsyncMock(return_value=provider_result.no_match("crossref"))):
        resp = client.post("/api/scan", data={"isbn": BARCODE, "media_type": "auto", "mode": "add",
                                              "location_id": str(location)})
    assert 'data-scan-status="periodical_confirm"' in resp.text, resp.text[:300]
    return resp.text


def _search(client, card):
    attrs, fields = _Forms(card).forms[0]
    found = provider_result.found("google", [{"google_volume_id": "candidate-1", "title": "Popular Science"}])
    with patch("app.routers.periodicals.periodical_google.search_issues", new=AsyncMock(return_value=found)):
        resp = _get(client, attrs["hx-get"], **(fields | {"q": "Popular Science"}))
    assert resp.status_code == 200
    return resp.text


def _use_result(client, results):
    [url] = [html.unescape(part.split('"')[0]) for part in results.split('hx-get="')[1:]]
    selected = provider_result.found("google", {"google_volume_id": "candidate-1", "title": "Popular Science"})
    with patch("app.routers.periodicals.periodical_google.lookup_issue", new=AsyncMock(return_value=selected)):
        resp = _get(client, url)
    assert resp.status_code == 200
    return resp.text


def _confirm(client, card, headers=None):
    """Confirm as the card's own form does. No page-owner header, so only the
    address says whom the card was drawn for."""
    attrs, fields = _Forms(card).forms[-1]
    fields = fields | {"publication_title": "Popular Science", "issue_number": "3"}
    return client.post(attrs["hx-post"], data=fields, headers=headers, follow_redirects=False)


class _Labels(HTMLParser):
    """The names of the inputs inside a label, and every `id` and `for` of a card."""

    def __init__(self, text):
        super().__init__()
        self.labelled, self.pairs, self.open = [], [], 0
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.pairs += [(tag, key) for key in ("id", "for") if key in attrs]
        if tag == "label":
            self.open += 1
        elif tag == "input" and self.open:
            self.labelled.append(attrs["name"])

    def handle_endtag(self, tag):
        self.open -= tag == "label"


def test_two_cards_of_one_barcode_share_no_id(client, db):
    signed_in(client, _create_user("ada", "password123", "Ada", "editor"))
    card = _scan_card(client, "")
    labels = _Labels(card)
    assert labels.pairs == []
    assert labels.labelled == ["publication_title", "publication_issn", "volume",
                               "issue_number", "issue_date", "cover_date_label"]
    assert _Forms(card).forms[0][0]["hx-target"] == "next [data-periodical-results]"
    assert card.count("<div data-periodical-results") == 1


@pytest.mark.parametrize("switch", ["before confirm", "before search", "before use result", "never"])
def test_a_magazine_is_filed_only_by_the_person_its_page_was_drawn_for(client, db, switch):
    """Somebody else signs in at each point of the way. Every step in between
    redraws part of the card, and none may put the newcomer's name on it."""
    first = _create_user("ada", "password123", "Ada", "editor")
    second = _create_user("bob", "password123", "Bob", "editor")
    location = _insert_location(db, "Rack")
    db.commit()
    signed_in(client, first)
    card = _scan_card(client, location)
    if switch == "before search":
        signed_in(client, second)
    if switch != "before confirm":
        results = _search(client, card)
        if switch == "before use result":
            signed_in(client, second)
        card = _use_result(client, results)
        assert f'name="page_owner" value="1:{first["id"]}:"' in card  # and the next search
    else:
        signed_in(client, second)
    resp = _confirm(client, card, {"HX-Request": "true"})
    issues = db.execute("SELECT COUNT(*) FROM periodical_issues").fetchone()[0]
    if switch == "never":
        assert 'data-scan-status="added"' in resp.text and issues == 1
    else:
        assert resp.status_code == 409 and issues == 0
        assert resp.headers["HX-Refresh"] == "true"


def test_a_refused_magazine_is_explained_in_the_language_of_who_is_signed_in(client, db):
    first = _create_user("ada", "password123", "Ada", "editor")
    second = _create_user("bob", "password123", "Bob", "editor")
    db.execute("UPDATE users SET language = 'de' WHERE id = ?", (second["id"],))
    db.commit()
    signed_in(client, first)
    card = _scan_card(client, "")
    signed_in(client, second)
    resp = _confirm(client, card)
    assert resp.status_code == 409
    assert ("Diese Seite war für eine andere Person oder Bibliothek geöffnet, deshalb ist nichts "
            "passiert. Öffne sie in Shelf neu und versuche es noch einmal.") in resp.text


@pytest.mark.parametrize("with_shelf", [False, True], ids=["no shelf", "a shelf"])
def test_a_magazine_search_keeps_the_choice_of_shelf(admin_client, db, with_shelf):
    """"No shelf" must not go into an address as an empty number: the route refuses
    that, and htmx shows nothing."""
    location = _insert_location(db, "Rack") if with_shelf else ""
    db.commit()  # the scan opens a transaction of its own (G48)
    card = _use_result(admin_client, _search(admin_client, _scan_card(admin_client, location)))
    assert 'data-scan-status="added"' in _confirm(admin_client, card).text
    [item] = db.execute("SELECT location_id FROM items_live").fetchall()
    assert item["location_id"] == (location or None)
