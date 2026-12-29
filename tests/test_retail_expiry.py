"""#351: the original retail scan sets one deadline, including for Shelf Fill.

Only an eligible refused check carries X-Shelf-Retail-Expired: 1. The body
is the ordinary stale warning. No receipt, recovery markup or right to file.
"""

from contextlib import contextmanager
from datetime import datetime
from html import unescape
import re
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import respx

from app import database, household
from app.routers import items_common
from app.services import provider_result, retail_review, upcitemdb
from tests.conftest import _create_reader, _insert_location, signed_in

REVIEW = "/api/books/retail/review"
CONFIRM = "/api/books/retail/confirm"
FILL = "/api/shelf-fill"
EXPIRED_HEADER = "X-Shelf-Retail-Expired"
WARNING = "This review is no longer available. Scan the book again."
CODE = "2928377166533"
ISBN = "9780306406157"
SHELF = "Juniper alcove"
TAGS = "Festival copy"
SOURCE = "Publisher's provisional title"
EDITS = {"title": "Corrected <Quay> & Co", "subtitle": "Second crossing", "authors": "Iris Flint", "publisher": "Fjord Press",
         "language": "Cornish", "isbn": ISBN, "publish_year": "1987", "series_name": "Salt charts",
         "series_position": "173.5", "description": "Handwritten dedication\n\nInside the back cover"}


@contextmanager
def _at(second):
    """Advance both expiry checks. Keep the real signer, decoder and access checks.

    Enter after signing in. The session lasts days; the review lasts hours.
    Record PyJWT's actual clock reads so a change to its time source fails here.
    """
    from jwt import api_jwt

    clock = SimpleNamespace(second=second, jwt_seconds=set())

    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            now = cls.fromtimestamp(clock.second, tz)
            clock.jwt_seconds.add(now.timestamp())
            return now

    with patch.object(retail_review, "time", SimpleNamespace(time=lambda: clock.second)), \
            patch.object(api_jwt, "datetime", Now):
        yield clock


@pytest.fixture(autouse=True)
def providers(monkeypatch):
    book = {"title": SOURCE}
    miss = AsyncMock(return_value=provider_result.no_match("upcitemdb"))
    lookup = AsyncMock(return_value=(book, "openlibrary", {}, provider_result.found("openlibrary", book)))
    monkeypatch.setattr(upcitemdb, "lookup", miss)
    monkeypatch.setattr(items_common, "_lookup_metadata", lookup)
    with respx.mock(assert_all_mocked=True):
        yield lookup


def _version(db):
    # The app commits on another connection; even a stray history entry counts.
    return db.execute("PRAGMA data_version").fetchone()[0]


def _signal(response, *, local=False):
    assert response.headers.get_list(EXPIRED_HEADER) == (["1"] if local else [])
    assert EXPIRED_HEADER not in response.text
    assert "data-retail-expired" not in response.text and "data-retail-copy" not in response.text


def _scan(client, db, where):
    data = {"isbn": CODE, "media_type": "book", "tags": TAGS}
    headers = {}
    session = None
    if where != "scan":
        data["location_id"] = _insert_location(db, SHELF)
        db.commit()
        if where == "session":
            opened = client.post(FILL + "/sessions", data={"location_id": data["location_id"]})
            assert opened.status_code == 200
            session = int(opened.headers["HX-Redirect"].split("session=")[1])
            headers = {"X-Shelf-Fill-Session": str(session), "X-Shelf-Fill-Key": "key-0000000000000001"}
    issued = int(time())
    with _at(issued):
        response = client.post("/api/scan" if where == "scan" else FILL + "/scan", data=data, headers=headers)
        assert response.status_code == 200 and "data-retail-open" in response.text
        _signal(response)
        ticket = response.context["retail_ticket"]
        assert ticket in response.text
        before = _version(db)
        # The shared /review endpoint gets the signed scan, not the scan's headers.
        edit = client.post(REVIEW, data={"ticket": ticket, "step": "isbn", "isbn": ISBN})
        assert edit.status_code == 200 and edit.context["stage"] == "edit"
        assert edit.context["edition"]["title"] == SOURCE and edit.context["ticket"] == ticket
        assert f'data-retail-editor="{session or ""}"' in edit.text and "data-retail-text" in edit.text
        _signal(edit)
        assert _version(db) == before
    return SimpleNamespace(ticket=ticket, issued=issued, session=session,
                           save=CONFIRM if where == "scan" else FILL + "/book-pick")


@pytest.fixture(params=["scan", "fill"])
def card(editor_client, db, request):
    return _scan(editor_client, db, request.param)


def _check(client, ticket, step="check"):
    return client.post(REVIEW, data={"ticket": ticket, "step": step, **EDITS})


def _private(response, *tickets):
    assert response.status_code == 200 and WARNING in response.text
    text = unescape("\n".join([response.text, *response.headers.values()]))
    for value in (CODE, SHELF, TAGS, SOURCE, *tickets, *EDITS.values()):
        for line in value.splitlines():
            if line:
                assert line not in text
    assert 'name="ticket"' not in text and "data-retail-confirm" not in text


def _warning_body(body):
    # Check the wire response before the browser can add a local copy.
    assert 'data-retail-step="stale"' in body and "data-retail-focus" in body
    assert re.fullmatch(r'\s*<div\b[^>]*>\s*<p\b[^>]*>\s*' + re.escape(WARNING) + r'\s*</p>\s*</div>\s*', body)
    assert all(part not in body for part in ("<form", "<input", "<textarea", "hx-post", "submit",
                                             "data-retail-expired", "data-retail-copy", EXPIRED_HEADER))


def _stale(response, ticket, *, local):
    _private(response, ticket)
    _signal(response, local=local)
    _warning_body(response.text)
    assert "no-store" in response.headers["cache-control"]


@pytest.mark.parametrize("elapsed", [7199, 7200, 7201])
def test_the_last_second_is_shared_with_the_confirmation(card, editor_client, db, elapsed):
    before = _version(db)
    with _at(card.issued + 7199) as clock:
        panel = _check(editor_client, card.ticket)
        assert panel.status_code == 200 and panel.context["stage"] == "confirm"
        _signal(panel)
        assert f'hx-post="{card.save}"' in panel.text and _version(db) == before
        confirmation = panel.context["confirmation"]
        request = panel.context["request"]
        clock.jwt_seconds.clear()  # exclude the login middleware's token checks
        scan, draft, deadline = retail_review.read(request, card.ticket, confirming=False)
        assert draft is None and deadline == card.issued + 7200
        assert retail_review.read(request, confirmation, confirming=True) == (scan, EDITS, deadline)
        assert clock.jwt_seconds == {deadline - 1} and not retail_review.expired(deadline)

        assert retail_review.read_preview(request, card.ticket) == (scan, deadline)
        assert retail_review.read_preview(request, confirmation) is None
        clock.second = card.issued + elapsed
        answer = editor_client.post(card.save, data={"ticket": confirmation, "confirm_book": "yes"})
        _signal(answer)
        if elapsed == 7199:
            assert answer.status_code == 200
            status = "added" if card.save == CONFIRM else "moved"
            assert f'data-scan-status="{status}"' in answer.text
            assert [r[0] for r in db.execute("SELECT title FROM items WHERE upc = ?", (CODE,))] == [EDITS["title"]]
        else:
            _private(answer, confirmation, card.ticket)
            assert 'data-scan-status="error"' in answer.text and 'data-scan-error>' + WARNING in answer.text
            assert answer.context["isbn"] == "" and answer.context["message"] == WARNING
            assert retail_review.expired(deadline)
            clock.jwt_seconds.clear()
            assert retail_review.read(request, confirmation, confirming=True) is None
            assert retail_review.read(request, card.ticket, confirming=False) is None
            assert clock.jwt_seconds == {clock.second}
            assert retail_review.read_preview(request, card.ticket) is None
            assert _version(db) == before


@pytest.mark.parametrize("when", ["before check", "during render"])
def test_expiry_alone_allows_a_local_copy(card, editor_client, db, providers, monkeypatch, when):
    before = _version(db)
    deadline = card.issued + 7200
    templates = editor_client.app.state.templates
    render = templates.TemplateResponse
    drawn = []

    def draw(*args, **kwargs):
        panel = render(*args, **kwargs)
        if panel.context.get("stage") == "confirm":
            drawn.append(clock.second)
            clock.second = deadline
        return panel

    monkeypatch.setattr(templates, "TemplateResponse", draw)
    with _at(deadline if when == "before check" else deadline - 1) as clock:
        eligible = _check(editor_client, card.ticket)
        _stale(eligible, card.ticket, local=True)
        assert drawn == ([] if when == "before check" else [deadline - 1])
        for step in ("start", "isbn", "edit", "choose", "title"):
            refused = _check(editor_client, card.ticket, step)
            _stale(refused, card.ticket, local=False)
            assert eligible.content == refused.content
    providers.assert_awaited_once()
    assert _version(db) == before


def test_the_expired_request_must_identify_one_editor_check(card, editor_client, db):
    before = _version(db)
    with _at(card.issued + 7201):
        form = {"step": "check", "ticket": card.ticket}
        for data in (form, {**form, **EDITS, "step": ["start", "check"]},
                     {**form, **EDITS, "ticket": [card.ticket, card.ticket]}):
            _stale(editor_client.post(REVIEW, data=data), card.ticket, local=False)
    assert _version(db) == before


@pytest.mark.parametrize("change", ["signature", "confirmation", "account", "reader", "session version"])
def test_expiry_does_not_excuse_an_invalid_card(card, editor_user, editor_client, admin_user, db, change):
    ticket = card.ticket
    if change == "signature":
        body, signature = ticket.rsplit(".", 1)
        ticket = body + "." + ("A" if signature[0] != "A" else "B") + signature[1:]
    elif change == "confirmation":
        with _at(card.issued + 60):
            panel = _check(editor_client, ticket)
            _signal(panel)
            ticket = panel.context["confirmation"]
    elif change == "account":
        signed_in(editor_client, admin_user)
    elif change == "reader":
        reader = _create_reader("Mia", guardians=(editor_user["id"],))
        editor_client.cookies.set(household.READING_AS_COOKIE, str(reader))
    else:
        db.execute("UPDATE users SET token_version = token_version + 1 WHERE id = ?", (editor_user["id"],))
        db.commit()
        signed_in(editor_client, editor_user)
    before = _version(db)
    with _at(card.issued + 7201):
        _stale(_check(editor_client, ticket), ticket, local=False)
    assert _version(db) == before


@pytest.mark.parametrize("stage", ["confirm", "stale"])
def test_expiry_and_loss_of_permission_together_do_not_offer_a_copy(
        card, editor_client, editor_user, db, monkeypatch, stage):
    # The user and receipt still match. Permissions can change while drawing
    # either the last valid summary or the refusal itself.
    templates = editor_client.app.state.templates
    render = templates.TemplateResponse
    revoked = []

    def draw(*args, **kwargs):
        panel = render(*args, **kwargs)
        if panel.context.get("stage") == stage:
            with database.get_db() as rival:
                revoked.append(rival.execute(
                    "UPDATE household_members SET role = 'viewer' WHERE household_id = 1 AND user_id = ?",
                    (editor_user["id"],)).rowcount)
            clock.second += 1
        return panel

    monkeypatch.setattr(templates, "TemplateResponse", draw)
    with _at(card.issued + (7199 if stage == "confirm" else 7200)) as clock:
        _stale(_check(editor_client, card.ticket), card.ticket, local=False)
    assert revoked == [1]
    assert not db.execute("SELECT 1 FROM items WHERE upc = ? OR isbn = ?", (CODE, ISBN)).fetchone()


def test_expiry_cannot_reopen_a_finished_shelf_fill(editor_client, db):
    card = _scan(editor_client, db, "session")
    before = _version(db)
    with _at(card.issued + 7201):
        # No session header is needed on /review. A contradictory one vetoes recovery.
        eligible = _check(editor_client, card.ticket)
        _stale(eligible, card.ticket, local=True)
        mismatch = editor_client.post(REVIEW, data={"ticket": card.ticket, "step": "check", **EDITS},
                                      headers={"X-Shelf-Fill-Session": str(card.session + 1)})
        _stale(mismatch, card.ticket, local=False)
        assert mismatch.content == eligible.content and _version(db) == before
        assert editor_client.post(f"{FILL}/sessions/{card.session}/finish").status_code == 200
        assert db.execute("SELECT finished_at FROM fill_sessions WHERE id = ?", (card.session,)).fetchone()[0]
        before = _version(db)
        closed = _check(editor_client, card.ticket)
        _stale(closed, card.ticket, local=False)
        assert closed.content == eligible.content
    assert _version(db) == before
