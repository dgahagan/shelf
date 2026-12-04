"""The borrow-request routes (`app/routers/borrow_requests.py`).

Each route maps the service's result code to a response. Redirects are asserted
by equality with `follow_redirects=False` (G102), and every refusal is paired
with a read of the stored rows. The client fixtures share one TestClient
(G173), so a test switches people with `signed_in` and seeds through its own
committed connection before the first request (G48).
"""

from contextlib import contextmanager

import pytest

from app import household
from app.database import get_db
from tests.conftest import (
    _add_member,
    _create_user,
    _insert_borrow_request,
    _insert_borrower,
    _insert_item,
    signed_in,
)

ROUTES = (
    ("POST", "/api/items/{id}/borrow-request", "request_item"),
    ("POST", "/api/borrow-requests/{id}/approve", "approve_request"),
    ("POST", "/api/borrow-requests/{id}/decline", "decline_request"),
    ("POST", "/api/borrow-requests/{id}/cancel", "cancel_request"),
)


@contextmanager
def _seed(hid=1):
    """A committed connection in library `hid`, no user scope."""
    with household.household_scope(hid), household.user_scope(None), get_db() as db:
        yield db


def _requests():
    with household.household_scope(None), get_db() as db:
        return [dict(r) for r in db.execute("SELECT * FROM borrow_requests ORDER BY id")]


def _loans():
    with household.household_scope(None), get_db() as db:
        return [dict(r) for r in db.execute("SELECT * FROM checkouts ORDER BY id")]


@pytest.fixture
def people():
    """An owner, a member and a viewer of library 1."""
    return {
        "owner": _create_user("olive", "password123", "Olive", "admin"),
        "member": _create_user("mia", "password123", "Mia", "editor"),
        "viewer": _create_user("vic", "password123", "Vic", "viewer"),
    }


@pytest.fixture
def book(people):
    with _seed() as db:
        return _insert_item(db, title="Dune", isbn="9780000000101")


@pytest.fixture
def pending(people, book):
    with _seed() as db:
        return _insert_borrow_request(db, book, people["viewer"]["id"], note="please")


def _post(client, path, data=None):
    return client.post(path, data=data or {}, follow_redirects=False)


# --- route order (G119) -----------------------------------------------------


def test_no_earlier_route_shadows_the_borrow_request_routes():
    from starlette.routing import Match

    from app.main import app

    for method, template, handler in ROUTES:
        path = template.format(id=5)
        scope = {"type": "http", "method": method, "path": path, "root_path": "",
                 "headers": [], "query_string": b""}
        first = next(r for r in app.router.routes if r.matches(scope)[0] == Match.FULL)
        assert (first.endpoint.__module__, first.endpoint.__name__) == (
            "app.routers.borrow_requests", handler), path


# --- request ----------------------------------------------------------------


class TestRequest:
    def test_a_viewer_requests_an_available_item(self, client, people, book):
        signed_in(client, people["viewer"])
        resp = _post(client, f"/api/items/{book}/borrow-request", {"note": "  for the trip  "})

        assert resp.status_code == 303
        assert resp.headers["location"] == f"/item/{book}?borrow=requested"
        [row] = _requests()
        assert (row["item_id"], row["requester_id"], row["status"], row["note"]) == (
            book, people["viewer"]["id"], "pending", "for the trip")

    @pytest.mark.parametrize("who", ["owner", "member"])
    def test_an_owner_or_member_gets_403_on_a_real_item(self, client, people, book, who):
        signed_in(client, people[who])
        resp = _post(client, f"/api/items/{book}/borrow-request")

        assert resp.status_code == 403
        assert resp.text == "Forbidden"
        assert _requests() == []

    @pytest.mark.parametrize("who", ["owner", "member", "viewer"])
    def test_a_missing_item_is_404(self, client, people, book, who):
        signed_in(client, people[who])
        resp = _post(client, "/api/items/999999/borrow-request")

        assert resp.status_code == 404
        assert resp.json() == {"ok": False, "message": "Item not found"}
        assert _requests() == []

    def test_a_private_item_answers_as_a_missing_one(self, client, people):
        with _seed() as db:
            item = _insert_item(db, title="Diary", isbn="9780000000202")
            db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (item,))
        signed_in(client, people["viewer"])
        resp = _post(client, f"/api/items/{item}/borrow-request")

        assert resp.status_code == 404
        assert resp.json()["ok"] is False
        assert _requests() == []

    def test_a_wishlist_row_is_unavailable(self, client, people):
        with _seed() as db:
            item = _insert_item(db, title="Wanted", isbn="9780000000303", owned=0, wishlisted=True)
        signed_in(client, people["viewer"])
        resp = _post(client, f"/api/items/{item}/borrow-request")

        assert resp.status_code == 303
        assert resp.headers["location"] == f"/item/{item}?borrow=unavailable"
        assert _requests() == []

    def test_an_item_on_loan_is_unavailable(self, client, people, book):
        with _seed() as db:
            borrower = _insert_borrower(db, "Pat")
            db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (book, borrower))
        signed_in(client, people["viewer"])
        resp = _post(client, f"/api/items/{book}/borrow-request")

        assert resp.status_code == 303
        assert resp.headers["location"] == f"/item/{book}?borrow=unavailable"
        assert _requests() == []


# --- approve and decline ------------------------------------------------------


class TestApproveDecline:
    @pytest.mark.parametrize("who", ["owner", "member"])
    def test_approve_records_the_loan(self, client, people, book, pending, who):
        signed_in(client, people[who])
        resp = _post(client, f"/api/borrow-requests/{pending}/approve", {"due_days": "7"})

        assert resp.status_code == 303
        assert resp.headers["location"] == "/borrow-requests?notice=approved"
        [row] = _requests()
        [loan] = _loans()
        assert (row["status"], row["checkout_id"], row["decided_by"]) == (
            "approved", loan["id"], people[who]["id"])
        assert (loan["item_id"], loan["lent_by"], loan["checked_in"]) == (book, people[who]["id"], None)

    @pytest.mark.parametrize("who", ["owner", "member"])
    def test_decline_stamps_the_reply(self, client, people, pending, who):
        signed_in(client, people[who])
        resp = _post(client, f"/api/borrow-requests/{pending}/decline", {"reply": " not this week "})

        assert resp.status_code == 303
        assert resp.headers["location"] == "/borrow-requests?notice=declined"
        [row] = _requests()
        assert (row["status"], row["reply"], row["decided_by"]) == (
            "declined", "not this week", people[who]["id"])
        assert _loans() == []

    @pytest.mark.parametrize("action", ["approve", "decline"])
    def test_a_viewer_gets_403(self, client, people, pending, action):
        signed_in(client, people["viewer"])
        resp = _post(client, f"/api/borrow-requests/{pending}/{action}")

        assert resp.status_code == 403
        assert [r["status"] for r in _requests()] == ["pending"]
        assert _loans() == []

    @pytest.mark.parametrize("action", ["approve", "decline"])
    def test_a_decided_request_redirects_with_not_pending(self, client, people, book, action):
        with _seed() as db:
            decided = _insert_borrow_request(db, book, people["viewer"]["id"], status="declined",
                                             decided_by=people["owner"]["id"])
        signed_in(client, people["owner"])
        resp = _post(client, f"/api/borrow-requests/{decided}/{action}")

        assert resp.status_code == 303
        assert resp.headers["location"] == "/borrow-requests?notice=not_pending"
        assert [r["status"] for r in _requests()] == ["declined"]
        assert _loans() == []

    def test_an_approve_refusal_carries_the_service_code(self, client, people, book, pending):
        with _seed() as db:
            borrower = _insert_borrower(db, "Pat")
            db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (book, borrower))
        signed_in(client, people["owner"])
        resp = _post(client, f"/api/borrow-requests/{pending}/approve")

        assert resp.status_code == 303
        assert resp.headers["location"] == "/borrow-requests?notice=on_loan"
        assert [r["status"] for r in _requests()] == ["pending"]

    @pytest.mark.parametrize("action", ["approve", "decline"])
    def test_a_missing_request_is_404(self, client, people, action):
        signed_in(client, people["owner"])
        resp = _post(client, f"/api/borrow-requests/999999/{action}")

        assert resp.status_code == 404
        assert resp.json() == {"ok": False, "message": "Borrow request not found"}


# --- cancel -----------------------------------------------------------------


class TestCancel:
    def test_the_requester_cancels_while_another_library_is_active(self, client, people, pending):
        with household.household_scope(None), get_db() as db:
            db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
            _add_member(db, people["viewer"]["id"], household_id=2, role="member")
        signed_in(client, people["viewer"])
        switched = _post(client, "/api/libraries/2/switch")
        assert switched.status_code == 303

        resp = _post(client, f"/api/borrow-requests/{pending}/cancel")

        assert resp.status_code == 303
        assert resp.headers["location"] == "/borrowing?notice=cancelled"
        [row] = _requests()
        assert (row["status"], row["decided_by"]) == ("cancelled", people["viewer"]["id"])

    def test_another_user_cancelling_gets_404(self, client, people, pending):
        other = _create_user("val", "password123", "Val", "viewer")
        before = _requests()
        signed_in(client, other)
        resp = _post(client, f"/api/borrow-requests/{pending}/cancel")

        assert resp.status_code == 404
        assert resp.json() == {"ok": False, "message": "Borrow request not found"}
        assert _requests() == before

    def test_a_decided_request_redirects_with_not_pending(self, client, people, book):
        with _seed() as db:
            decided = _insert_borrow_request(db, book, people["viewer"]["id"], status="declined",
                                             decided_by=people["owner"]["id"])
        signed_in(client, people["viewer"])
        resp = _post(client, f"/api/borrow-requests/{decided}/cancel")

        assert resp.status_code == 303
        assert resp.headers["location"] == "/borrowing?notice=not_pending"
        assert [r["status"] for r in _requests()] == ["declined"]


# --- anonymous, and Lending off --------------------------------------------------


@pytest.mark.parametrize("method, template, _handler", ROUTES)
def test_an_anonymous_request_is_sent_to_login(client, people, book, pending, method, template, _handler):
    target = book if "items" in template else pending
    client.cookies.delete("access_token")
    resp = client.request(method, template.format(id=target), follow_redirects=False)

    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"
    assert [r["status"] for r in _requests()] == ["pending"]


@pytest.mark.parametrize("who, template", [
    ("viewer", "/api/items/{book}/borrow-request"),
    ("owner", "/api/borrow-requests/{pending}/approve"),
    ("owner", "/api/borrow-requests/{pending}/decline"),
    ("viewer", "/api/borrow-requests/{pending}/cancel"),
])
def test_with_lending_off_every_route_refuses_and_writes_nothing(client, people, book, pending, who, template):
    from app.features import set_feature_enabled

    with get_db() as db:
        set_feature_enabled(db, "lending", False)
    before = _requests()
    signed_in(client, people[who])
    resp = _post(client, template.format(book=book, pending=pending))

    assert resp.status_code == 403
    assert resp.json()["error"] == "feature_disabled"
    assert resp.json()["feature"] == "lending"
    assert _requests() == before
    assert _loans() == []


# --- an id SQLite cannot hold -----------------------------------------------


@pytest.mark.parametrize("who, template, message", [
    ("viewer", "/api/items/{id}/borrow-request", "Item not found"),
    ("owner", "/api/borrow-requests/{id}/approve", "Borrow request not found"),
    ("owner", "/api/borrow-requests/{id}/decline", "Borrow request not found"),
    ("viewer", "/api/borrow-requests/{id}/cancel", "Borrow request not found"),
])
@pytest.mark.parametrize("big", [2 ** 63, 10 ** 25, -(2 ** 63) - 1])
def test_an_id_too_large_for_sqlite_is_a_missing_one(client, people, pending, who, template, message, big):
    """claude-m3: an id outside SQLite's 64-bit range answers 404, as a missing
    id does, instead of a 500 from `OverflowError`."""
    signed_in(client, people[who])
    resp = _post(client, template.format(id=big))

    assert resp.status_code == 404
    assert resp.json() == {"ok": False, "message": message}
    assert [r["status"] for r in _requests()] == ["pending"]
