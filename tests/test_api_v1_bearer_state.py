"""A token's request carries every value a page's request does.

Code that a page and `/api/v1` share reads `request.state`. A value that only the
cookie path set made a magazine scan with a token answer 500 (0.181.0).
"""

from unittest.mock import AsyncMock

import pytest

from app.routers import api_v1_write
from app.services import borrow_notify, periodical_scan, periodicals, provider_result
from tests.conftest import _create_reader
from tests.test_api_v1_write import SCAN, _token

CARRIER = "9770317847001"
ISSUE = CARRIER + "12"


@pytest.fixture
def seen():
    """The `request.state` of each request, as its route finds it."""
    from app.main import app

    states = []

    async def record(request: api_v1_write.Request):
        states.append(dict(request.state._state))

    app.dependency_overrides[borrow_notify.collect_response_tasks] = record
    yield states
    del app.dependency_overrides[borrow_notify.collect_response_tasks]


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/api/v1/token", None), ("POST", SCAN, {"code": "9780000000026", "mode": "lookup"})])
def test_a_token_a_session_and_a_page_set_the_same_values(editor_client, editor_user, db, seen, method, path, body):
    headers = _token(db, editor_user, can_write=True)
    assert editor_client.get("/account").status_code == 200
    assert editor_client.request(method, path, json=body).status_code == 200
    assert editor_client.request(method, path, json=body, headers=headers).status_code == 200
    page, session, token = seen
    assert set(token) == set(session) == set(page)
    users = [state.pop("user") for state in (session, token)]
    assert users[0]["id"] == users[1]["id"] == editor_user["id"]
    assert (session.pop("auth_via"), token.pop("auth_via")) == ("cookie", "bearer")
    # Nobody else's rights: no managed reader, and no proxy or resolver answer.
    assert token == session == {"identity": None, "proxy_peer": False, "reading_as": None}


def test_a_reading_as_cookie_does_not_reach_a_token(editor_client, editor_user, db, seen):
    from app import household

    reader = _create_reader("Mia", guardians=(editor_user["id"],))
    headers = _token(db, editor_user, can_write=True)
    editor_client.cookies.set(household.READING_AS_COOKIE, str(reader))
    editor_client.get("/api/v1/token")
    editor_client.get("/api/v1/token", headers=headers)
    assert [state["reading_as"] and state["reading_as"]["id"] for state in seen] == [reader, None]


@pytest.fixture
def writer(client, editor_user, db):
    client.cookies.clear()
    return _token(db, editor_user, can_write=True)


@pytest.mark.parametrize("code", [CARRIER, ISSUE])
@pytest.mark.parametrize("title", ["Internazionale", None])
@pytest.mark.parametrize("mode", api_v1_write.SCAN_MODES)
def test_a_magazine_scan_in_every_mode(client, db, writer, monkeypatch, code, title, mode):
    payload = periodical_scan._scan_payload(periodicals.parse_barcode(code), {"title": title})
    answer = provider_result.found("issn", payload) if title else (
        provider_result.no_match("issn").with_payload(payload))
    monkeypatch.setattr(periodical_scan, "resolve_barcode", AsyncMock(return_value=answer))
    resp = client.post(SCAN, json={"code": code, "mode": mode}, headers=writer)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["ok"], body["status"]) == (False, "needs_choice" if mode in ("add", "wishlist") else "not_owned")
    assert body["message"]
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


def _issue(db, title, *, visibility="household"):
    item_id = db.execute("INSERT INTO items (title, media_type, source, visibility) "
                         "VALUES (?, 'magazine', 'test', ?) RETURNING id", (title, visibility)).fetchone()[0]
    pub = db.execute("INSERT INTO periodical_publications (title) VALUES (?) RETURNING id", (title,)).fetchone()[0]
    db.execute("INSERT INTO periodical_issues (item_id, publication_id, barcode_ean, barcode_supplement) "
               "VALUES (?, ?, ?, '12')", (item_id, pub, CARRIER))
    db.commit()
    return item_id


def test_a_filed_issue_is_a_duplicate_and_a_private_one_gives_way_to_it(client, db, writer):
    _issue(db, "Secret Weekly", visibility="private")
    resp = client.post(SCAN, json={"code": ISSUE, "mode": "add"}, headers=writer)
    assert (resp.json()["status"], resp.json()["item_id"]) == ("duplicate", None)
    assert "Secret" not in resp.text
    mine = _issue(db, "Internazionale")
    body = client.post(SCAN, json={"code": ISSUE, "mode": "add"}, headers=writer).json()
    assert (body["status"], body["item_id"], body["title"]) == ("duplicate", mine, "Internazionale")
