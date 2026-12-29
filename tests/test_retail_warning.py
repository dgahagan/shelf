"""Product failures are not misses: the warning buys no lookup or filing (#351)."""

import json
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
import respx

from app import features, household
from app.database import get_db
from app.routers import items_common
from app.services import fill_sessions, lists, openlibrary, provider_result, retail_book, retail_review, upcitemdb
from tests.conftest import _add_member, _create_reader, _create_user, _insert_location, personal_state, signed_in

ACK = "/api/books/retail/acknowledge"
REVIEW = "/api/books/retail/review"
CONFIRM = "/api/books/retail/confirm"
FILL = "/api/shelf-fill"
PICK = FILL + "/book-pick"
CODE = "036000291452"
EAN = "0036000291452"
ISBN = "9780306406157"
SCAN = {"media_type": "book", "isbn": CODE, "tags": "Signed"}
SESSION = "X-Shelf-Fill-Session"


@pytest.fixture(autouse=True)
def providers(monkeypatch):
    monkeypatch.setattr(upcitemdb, "lookup", AsyncMock(return_value=provider_result.rate_limited("upcitemdb")))
    monkeypatch.setattr(openlibrary, "search_books", AsyncMock(side_effect=AssertionError("unexpected title lookup")))
    monkeypatch.setattr(items_common, "_lookup_metadata", AsyncMock(side_effect=AssertionError("unexpected ISBN lookup")))
    monkeypatch.setattr(retail_review, "sign", Mock(wraps=retail_review.sign))
    monkeypatch.setattr(retail_review, "sign_warning", Mock(wraps=retail_review.sign_warning))
    with respx.mock(assert_all_mocked=True):
        yield
    openlibrary.search_books.assert_not_awaited()
    items_common._lookup_metadata.assert_not_awaited()


def _version(db):
    return db.execute("PRAGMA data_version").fetchone()[0]


def _warning(card, status=429, sid=None):
    assert card.status_code == 200 and card.headers["cache-control"] == "no-store"
    assert card.context["status"] == "not_found" and card.context["media_type"] == "book"
    assert card.context["enrich_status"] == ("quota" if status == 429 else "unavailable")
    assert ("rate-limiting us" if status == 429 else "UPC Item DB returned an error") in card.text
    assert 'hx-post="/api/items/manual"' in card.text and 'name="cover"' in card.text
    assert 'data-testid="save-unresolved"' in card.text
    assert "retail_ticket" not in card.context and "data-retail-open" not in card.text and REVIEW not in card.text
    retail_review.sign.assert_not_called()
    retail_review.sign_warning.assert_called_once()
    [button] = re.findall(r'<button type="button" data-retail-ack[^>]*>', card.text)
    assert f'hx-post="{ACK}"' in button and 'hx-target="this"' in button and "hx-include" not in button
    headers = re.findall(r"hx-headers='([^']+)'", button)
    assert [json.loads(h) for h in headers] == ([{SESSION: str(sid)}] if sid else [])
    [values] = re.findall(r"hx-vals='([^']+)'", button)
    assert json.loads(values) == {"acknowledge": "yes", "receipt": card.context["retail_warning_receipt"]}
    return json.loads(values)


def _stale(answer):
    assert answer.status_code == 200 and "Scan the book again." in answer.text
    assert "retail_ticket" not in answer.context and "data-retail-open" not in answer.text
    assert CODE not in answer.text and "Signed" not in answer.text and "data-retail-confirm" not in answer.text


def _exchange(client, db, data, sid=None):
    before = _version(db)
    with patch.object(retail_book, "review", side_effect=AssertionError("automatic preview")):
        answer = client.post(ACK, data=data, headers={SESSION: str(sid)} if sid else {})
    assert _version(db) == before
    upcitemdb.lookup.assert_awaited_once()
    assert answer.status_code == 200 and answer.headers["cache-control"] == "no-store"
    assert "data-retail-step" not in answer.text and "<form" not in answer.text and "scan-result" not in answer.text
    assert data["receipt"] not in answer.text and f'hx-post="{REVIEW}"' in answer.text
    [values] = re.findall(r"data-retail-open[^>]*hx-vals='([^']+)'", answer.text)
    assert json.loads(values) == {"step": "start", "ticket": answer.context["retail_ticket"]}
    return json.loads(values)["ticket"]


def _summary(client, ticket):
    return client.post(REVIEW, data={"ticket": ticket, "step": "check", "title": "New edition", "isbn": ISBN,
                                     "hardcover_book_id": "37", "cover_path": "old.jpg", "upc": "2928377166533"})


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_separate_press_then_ordinary_review_preserves_scan(editor_client, db, status, mode):
    if status == 503:
        upcitemdb.lookup.return_value = provider_result.transport_failed("upcitemdb", status=503)
    shelf = _insert_location(db)
    db.commit()
    card = editor_client.post("/api/scan", data=dict(SCAN, mode=mode, location_id=shelf, reading_status="reading"))
    before = _version(db)
    ticket = _exchange(editor_client, db, _warning(card, status))
    start = editor_client.post(REVIEW, data={"step": "start", "ticket": ticket})
    assert start.context["stage"] == "search" and 'name="query"' in start.text
    assert start.context["scan"] == retail_review.Scan(CODE, mode, shelf, "Signed", "reading")
    invalid = editor_client.post(REVIEW, data={"step": "isbn", "ticket": ticket, "isbn": "9780306406158"})
    assert invalid.context["problem"] == "isbn" and "confirmation" not in invalid.context
    summary = _summary(editor_client, ticket)
    assert summary.context["stage"] == "confirm" and _version(db) == before
    assert not db.execute("SELECT 1 FROM items").fetchone()
    saved = editor_client.post(CONFIRM, data={"ticket": summary.context["confirmation"], "confirm_book": "yes"})
    item = saved.context["item_id"]
    [row] = db.execute("SELECT media_type, source, location_id, upc, isbn, owned, hardcover_book_id, cover_path FROM items")
    assert tuple(row) == ("book", "manual", shelf, EAN, ISBN, int(mode == "add"), None, None)
    assert lists.is_member(db, lists.WISHLIST, item) == (mode == "wishlist")
    assert personal_state(db, item)["reading_status"] == "reading"
    assert db.execute("SELECT name FROM tags JOIN item_tags ON tag_id = tags.id WHERE item_id = ?", (item,)).fetchone()[0] == "Signed"


@pytest.mark.parametrize("fields", [
    {}, {"media_type": ""}, {"media_type": "auto"}, {"media_type": "kids_book"}, {"media_type": "ebook"},
    {"media_type": "dvd"}, {"media_type": ["dvd", "book"]}, dict(SCAN, mode="lookup"), dict(SCAN, mode="bogus"),
    dict(SCAN, isbn="036000291453"), dict(SCAN, isbn="0360-00291452"), dict(SCAN, isbn="078073003501"),
])
def test_not_an_explicit_eligible_book_scan(editor_client, fields):
    card = editor_client.post("/api/scan", data={"isbn": CODE, **fields})
    assert card.status_code == 200 and "data-retail-ack" not in card.text and "data-retail-open" not in card.text
    retail_review.sign_warning.assert_not_called()
    retail_review.sign.assert_not_called()


@pytest.mark.parametrize("status", [None, 500, 502, 504])
def test_offline_and_other_transport_results_are_excluded(editor_client, status):
    upcitemdb.lookup.return_value = provider_result.transport_failed("upcitemdb", status=status)
    card = editor_client.post("/api/scan", data=SCAN)
    assert "data-retail-ack" not in card.text and "data-retail-open" not in card.text
    assert ("check connectivity" in card.text) == (status is None)
    assert ('hx-post="/api/items/manual"' in card.text) == (status is not None)
    retail_review.sign_warning.assert_not_called()
    retail_review.sign.assert_not_called()


def test_purposes_and_acknowledgement_are_not_interchangeable(editor_client, db):
    data = _warning(editor_client.post("/api/scan", data=SCAN))
    receipt = data["receipt"]
    before = _version(db)
    _stale(editor_client.post(REVIEW, data={"ticket": receipt, "step": "title", "query": "Book"}))
    for path in (CONFIRM, PICK):
        _stale(editor_client.post(path, data={"ticket": receipt, "confirm_book": "yes"}))
    for fields in ({"receipt": receipt}, dict(data, acknowledge="no"), dict(data, step="start"),
                   dict(data, mode="wishlist"), dict(data, receipt=[receipt, receipt]), dict(data, receipt="!" + receipt),
                   dict(data, receipt="x" * (retail_review.MAX_TOKEN + 1))):
        _stale(editor_client.post(ACK, data=fields))
    retail_review.sign.assert_not_called()
    ticket = _exchange(editor_client, db, data)
    confirmation = _summary(editor_client, ticket).context["confirmation"]
    for wrong in (ticket, confirmation):
        _stale(editor_client.post(ACK, data=dict(data, receipt=wrong)))
    assert _version(db) == before


def test_warning_and_replays_never_renew_the_two_hours(editor_client, db, monkeypatch):
    now = 4_000_000_000  # Only the review clock advances; the login remains current.
    monkeypatch.setattr(retail_review, "time", SimpleNamespace(time=lambda: now))
    data = _warning(editor_client.post("/api/scan", data=SCAN))
    ticket = _exchange(editor_client, db, data)
    now += 7199
    second = _exchange(editor_client, db, data)
    assert second == ticket
    summary = _summary(editor_client, second)
    assert summary.context["stage"] == "confirm"
    before = _version(db)
    now += 1
    _stale(editor_client.post(ACK, data=data))
    _stale(editor_client.post(REVIEW, data={"step": "start", "ticket": second}))
    _stale(editor_client.post(CONFIRM, data={"ticket": summary.context["confirmation"], "confirm_book": "yes"}))
    assert _version(db) == before


@pytest.mark.parametrize("change", ["account", "reader", "library", "version"])
def test_receipt_does_not_follow_a_switch(editor_client, editor_user, db, change):
    data = _warning(editor_client.post("/api/scan", data=SCAN))
    uid = editor_user["id"]
    if change == "account":
        signed_in(editor_client, _create_user("another", "password123", "Another", "editor"))
    elif change == "reader":
        child = _create_reader("Mia", guardians=(uid,))
        editor_client.cookies.set(household.READING_AS_COOKIE, str(child))
    elif change == "library":
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Other')")
        _add_member(db, uid, household_id=2, role="member")
        db.commit()
        editor_client.cookies.set(household.LIBRARY_COOKIE, "2")
    else:
        db.execute("UPDATE users SET token_version = token_version + 1 WHERE id = ?", (uid,))
        db.commit()
        signed_in(editor_client, editor_user)
    _stale(editor_client.post(ACK, data=data))
    retail_review.sign.assert_not_called()


def test_revocation_while_drawing_discards_the_button(editor_client, editor_user, monkeypatch):
    data = _warning(editor_client.post("/api/scan", data=SCAN))
    templates = editor_client.app.state.templates
    render = templates.TemplateResponse
    drawn = []

    def revoke(*args, **kwargs):
        answer = render(*args, **kwargs)
        if b"data-retail-open" in answer.body:
            drawn.append(answer.context["retail_ticket"])
            with get_db() as rival:
                rival.execute("UPDATE household_members SET role = 'viewer' WHERE household_id = 1 AND user_id = ?",
                              (editor_user["id"],))
        return answer

    monkeypatch.setattr(templates, "TemplateResponse", revoke)
    answer = editor_client.post(ACK, data=data)
    _stale(answer)
    assert len(drawn) == 1 and drawn[0] not in answer.text


def _headers(sid, n):
    return {SESSION: str(sid), "X-Shelf-Fill-Key": f"key-{n:016d}"} if sid else {}


def _shelf(client, db, kind):
    shelf = _insert_location(db, "Top")
    other = _insert_location(db, "Bottom")
    db.commit()
    sid = entry = None
    fields = dict(SCAN, location_id=shelf, platform="Switch")
    if kind != "plain":
        created = client.post(FILL + "/sessions", data={"location_id": other, "tags": "Old"})
        sid = int(created.headers["HX-Redirect"].split("session=")[1])
    if kind == "deferred":
        client.post(f"{FILL}/sessions/{sid}/defer", headers=_headers(sid, 0), data=fields)
        [pending] = db.execute("SELECT id, result FROM fill_entries WHERE session_id = ?", (sid,))
        assert pending["result"] == "deferred"
        entry = fields["fill_entry"] = pending["id"]
    upcitemdb.lookup.return_value = provider_result.transport_failed("upcitemdb", status=503)
    card = client.post(FILL + "/scan", headers=_headers(sid, 1), data=fields)
    assert ("data-fill-decide-later" in card.text) == (kind == "session")
    if entry:
        assert card.context["fill_entry"] == entry and card.context["fill_snapshot"]["tags"] == "Signed"
    return _warning(card, 503, sid), shelf, sid, entry


@pytest.mark.parametrize("kind", ["plain", "session", "deferred"])
def test_shelf_context_is_signed_once_and_filed_only_by_book_pick(editor_client, db, kind):
    data, shelf, sid, entry = _shelf(editor_client, db, kind)
    before = _version(db)
    if sid:
        _stale(editor_client.post(ACK, data=data))
    _stale(editor_client.post(ACK, data=data, headers={SESSION: str((sid or 0) + 1)}))
    ticket = _exchange(editor_client, db, data, sid)
    summary = _summary(editor_client, ticket)
    assert summary.context["scan"] == retail_review.Scan(CODE, "add", shelf, "Signed", "", shelf_fill=True,
                                                       session_id=sid, entry=entry, picker="book", platform="Switch")
    assert f'hx-post="{PICK}"' in summary.text and "Top" in summary.text
    confirm = {"ticket": summary.context["confirmation"], "confirm_book": "yes"}
    _stale(editor_client.post(CONFIRM, data=confirm))
    assert before == _version(db) and not db.execute("SELECT 1 FROM items").fetchone()
    filed = editor_client.post(PICK, headers=_headers(sid, 2), data=confirm)
    assert 'data-testid="shelf-fill-position"' in filed.text
    [copy] = db.execute("SELECT id, location_id, position_order FROM item_copies")
    assert (copy["location_id"], copy["position_order"]) == (shelf, 1)
    if sid:
        [claim] = db.execute("SELECT * FROM fill_entries WHERE session_id = ?", (sid,))
        assert (claim["result"], claim["copy_id"], claim["tags"], claim["platform"]) == ("added", copy["id"], "Signed", "Switch")
        if entry:
            assert claim["id"] == entry and claim["resolved_at"] is not None


@pytest.mark.parametrize("change", ["closed", "disabled", "changed"])
def test_a_stale_deferred_decision_cannot_be_exchanged(editor_client, db, change):
    data, _, sid, entry = _shelf(editor_client, db, "deferred")
    if change == "closed":
        assert fill_sessions.finish(db, sid)
    elif change == "disabled":
        features.set_feature_enabled(db, "shelf_fill", False)
    else:
        db.execute("UPDATE fill_entries SET tags = 'Different' WHERE id = ?", (entry,))
    db.commit()
    before = _version(db)
    _stale(editor_client.post(ACK, data=data, headers={SESSION: str(sid)}))
    retail_review.sign.assert_not_called()
    assert before == _version(db)


@pytest.mark.parametrize("provider,outcome,status", [
    ("openlibrary", "rate_limited", 429), ("openlibrary", "transport_failed", 503),
    ("upcitemdb", "transport_failed", 429), ("upcitemdb", "rate_limited", 503),
    ("upcitemdb", "no_match", 429), ("upcitemdb", "no_match", 503),
    ("upcitemdb", "rejected", 429), ("upcitemdb", "rejected", 503),
])
def test_only_the_two_product_lookup_failures_offer_acknowledgement(editor_client, db, provider, outcome, status):
    upcitemdb.lookup.return_value = provider_result.ProviderResult(outcome, provider, status=status)
    response = editor_client.post("/api/scan", data=SCAN)
    upcitemdb.lookup.assert_awaited_once()
    assert response.status_code == 200 and response.context["status"] == "not_found"
    assert 'hx-post="/api/items/manual"' in response.text and 'name="cover"' in response.text
    assert not {"retail_warning_receipt", "retail_ticket"}.intersection(response.context)
    assert "data-retail-ack" not in response.text and "data-retail-open" not in response.text
    retail_review.sign_warning.assert_not_called()
    retail_review.sign.assert_not_called()
    assert not db.execute("SELECT 1 FROM items").fetchone()


@pytest.mark.parametrize("shelf", [False, True], ids=["confirm", "book-pick"])
@pytest.mark.parametrize("field", ["ticket", "confirm_book"])
@pytest.mark.parametrize("order", ["both-valid", "valid-first", "valid-last"])
def test_duplicate_filing_fields_never_consume_or_renew_confirmation(editor_client, db, monkeypatch, shelf, field, order):
    now = 4_000_000_000
    monkeypatch.setattr(retail_review, "time", SimpleNamespace(time=lambda: now))
    sid = None
    if shelf:
        data, _, sid, entry = _shelf(editor_client, db, "deferred")
    else:
        data = _warning(editor_client.post("/api/scan", data=SCAN))
    before = _version(db)
    now += 7199
    ticket = _exchange(editor_client, db, data, sid)
    summary = _summary(editor_client, ticket)
    assert summary.context["stage"] == "confirm" and summary.context["scan"].shelf_fill is shelf
    fields = {"ticket": summary.context["confirmation"], "confirm_book": "yes"}
    pair = [fields[field], fields[field]]
    if order != "both-valid":
        pair[0 if order == "valid-last" else 1] = ticket if field == "ticket" else "no"
    path, headers = (PICK if shelf else CONFIRM), _headers(sid, 2)
    retail_review.sign.reset_mock()
    retail_review.sign_warning.reset_mock()
    refused = editor_client.post(path, headers=headers, data={**fields, field: pair})
    _stale(refused)
    assert not {"confirmation", "retail_warning_receipt", "ticket"}.intersection(refused.context)
    now += 1  # Even the original, unambiguous confirmation expires with the warning.
    _stale(editor_client.post(path, headers=headers, data=fields))
    retail_review.sign.assert_not_called()
    retail_review.sign_warning.assert_not_called()
    assert _version(db) == before and not db.execute("SELECT 1 FROM items").fetchone()
    if shelf:
        assert db.execute("SELECT result FROM fill_entries WHERE id = ?", (entry,)).fetchone()[0] == "deferred"


def test_acknowledged_ean_allows_title_and_isbn_preview_without_filing(editor_client, db):
    data = _warning(editor_client.post("/api/scan", data=dict(SCAN, isbn=EAN)))
    before = _version(db)
    ticket = _exchange(editor_client, db, data)
    book = {"title": "Stone Harbour", "authors": "Alice Bell", "isbn": ISBN}
    search = AsyncMock(return_value=provider_result.found("openlibrary", [book]))
    with patch.object(openlibrary, "search_books", search):
        results = editor_client.post(REVIEW, data={"ticket": ticket, "step": "title", "query": book["title"]})
    search.assert_awaited_once()
    assert results.context["scan"].raw == EAN
    [choice] = results.context["choices"]
    assert choice["isbn"] == ISBN and choice["title"] == book["title"]
    edition = dict(book, publisher="Island Press")
    lookup = AsyncMock(return_value=(edition, "openlibrary", {}, provider_result.found("openlibrary", edition)))
    with patch.object(items_common, "_lookup_metadata", lookup):
        preview = editor_client.post(REVIEW, data={"ticket": ticket, "step": "isbn", "isbn": choice["isbn"]})
    lookup.assert_awaited_once()
    assert lookup.await_args.args[0] == ISBN and lookup.await_args.kwargs["preview"] is True
    assert preview.context["stage"] == "edit" and preview.context["details"]["publisher"] == "Island Press"
    assert "confirmation" not in preview.context
    retail_review.sign.assert_called_once()
    upcitemdb.lookup.assert_awaited_once()
    assert upcitemdb.lookup.await_args.args[0] == EAN
    assert _version(db) == before and not db.execute("SELECT 1 FROM items").fetchone()
