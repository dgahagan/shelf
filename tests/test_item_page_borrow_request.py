"""Request to borrow on the item page (`item_detail.html`, `pages.item_detail`).

Seeds through committed connections before the first request (G48); the client
fixtures share one TestClient, so a test switches people with `signed_in` (G173).
"""

from contextlib import contextmanager

import pytest

from app import household
from app.database import get_db
from tests.conftest import (
    _create_user,
    _insert_borrow_request,
    _insert_borrower,
    _insert_item,
    signed_in,
)

FORM = 'data-testid="borrow-request-form"'
ASKED = 'data-testid="borrow-request-asked"'
PENDING = 'data-testid="borrow-pending-link"'
NOTICE = 'data-testid="borrow-notice"'


@contextmanager
def _seed(hid=1):
    with household.household_scope(hid), household.user_scope(None), get_db() as db:
        yield db


@pytest.fixture
def people():
    return {
        "owner": _create_user("olive", "password123", "Olive", "admin"),
        "member": _create_user("mia", "password123", "Mia", "editor"),
        "viewer": _create_user("vic", "password123", "Vic", "viewer"),
    }


@pytest.fixture
def book(people):
    with _seed() as db:
        return _insert_item(db, title="Dune", isbn="9780000000101", owned=1)


def _page(client, who, people, item, query=""):
    signed_in(client, people[who])
    resp = client.get(f"/item/{item}{query}")
    assert resp.status_code == 200
    return resp.text


def _lend(item):
    with _seed() as db:
        b = _insert_borrower(db, name="Pat")
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out) "
            "VALUES (?, ?, datetime('now'))", (item, b))


def test_a_viewer_sees_the_form_on_an_available_owned_item(client, people, book):
    body = _page(client, "viewer", people, book)
    assert FORM in body
    assert f'action="/api/items/{book}/borrow-request"' in body
    assert 'maxlength="500"' in body
    assert "Request to borrow" in body


def test_no_form_on_a_wishlist_row(client, people):
    with _seed() as db:
        wish = _insert_item(db, title="Wish", isbn="9780000000202", owned=0)
    assert FORM not in _page(client, "viewer", people, wish)


def test_no_form_on_an_item_on_loan_but_the_lent_line_stays(client, people, book):
    _lend(book)
    body = _page(client, "viewer", people, book)
    assert FORM not in body
    assert "Lent to" in body


def test_no_form_with_lending_off(client, people, book):
    from app.features import set_feature_enabled

    with get_db() as db:
        set_feature_enabled(db, "lending", False)
    body = _page(client, "viewer", people, book)
    assert FORM not in body
    assert "borrow-request" not in body


@pytest.mark.parametrize("who", ["owner", "member"])
def test_an_owner_or_member_never_sees_the_form(client, people, book, who):
    assert FORM not in _page(client, who, people, book)


def test_after_a_request_the_viewer_sees_the_asked_line_and_no_form(client, people, book):
    with _seed() as db:
        _insert_borrow_request(db, book, people["viewer"]["id"])
    body = _page(client, "viewer", people, book)
    assert ASKED in body
    assert "You asked to borrow this on" in body
    assert 'href="/borrowing"' in body
    assert FORM not in body


def test_an_owner_sees_the_pending_count_link(client, people, book):
    with _seed() as db:
        _insert_borrow_request(db, book, people["viewer"]["id"])
    for who in ("owner", "member"):
        body = _page(client, who, people, book)
        assert PENDING in body
        assert "1 pending request" in body
        assert 'href="/borrow-requests"' in body


def test_the_pending_link_survives_an_open_loan(client, people, book):
    with _seed() as db:
        _insert_borrow_request(db, book, people["viewer"]["id"])
    _lend(book)
    assert PENDING in _page(client, "owner", people, book)


def test_no_pending_link_when_none_or_decided(client, people, book):
    assert PENDING not in _page(client, "owner", people, book)
    with _seed() as db:
        _insert_borrow_request(db, book, people["viewer"]["id"], status="declined")
    assert PENDING not in _page(client, "owner", people, book)


def test_requested_and_unavailable_notices_render_and_others_do_not(client, people, book):
    assert "Your request was sent." in _page(client, "viewer", people, book, "?borrow=requested")
    assert "not available to borrow" in _page(client, "viewer", people, book, "?borrow=unavailable")
    assert NOTICE not in _page(client, "viewer", people, book, "?borrow=other")


def test_unavailable_notice_renders_on_a_now_unowned_item_without_history(client, people):
    """gemini-R2: the block's guard opens on the notice alone."""
    with _seed() as db:
        wish = _insert_item(db, title="Gone", isbn="9780000000303", owned=0)
    body = _page(client, "viewer", people, wish, "?borrow=unavailable")
    assert NOTICE in body
    assert FORM not in body


def test_unavailable_notice_renders_on_an_item_on_loan(client, people, book):
    """gemini-R2: the notice sits outside the current_checkout chain."""
    _lend(book)
    assert NOTICE in _page(client, "viewer", people, book, "?borrow=unavailable")


def test_the_borrowers_card_marks_a_linked_borrower_only(client, people):
    with _seed() as db:
        _insert_borrower(db, name="Linked Lou", user_id=people["viewer"]["id"])
        _insert_borrower(db, name="Plain Pat")
    signed_in(client, people["owner"])
    body = client.get("/settings").text
    assert body.count('data-testid="borrower-account"') == 1
    assert "Shelf account" in body


def test_a_viewer_never_sees_the_pending_count_link(client, people, book):
    """claude-M1: only owners and members see pending requests (design fork 6).
    Another viewer's pending request is on the item; this viewer sees no count."""
    other = _create_user("val", "password123", "Val", "viewer")
    with _seed() as db:
        _insert_borrow_request(db, book, other["id"])
    body = _page(client, "viewer", people, book)
    assert PENDING not in body
    assert "pending request" not in body
    assert 'href="/borrow-requests"' not in body


def test_the_lend_select_marks_an_account_linked_borrower(client, people, book):
    """claude-m2: a linked borrower reads "(Shelf account)" where a loan is made."""
    with _seed() as db:
        _insert_borrower(db, name="Vic", user_id=people["viewer"]["id"])
        _insert_borrower(db, name="Plain Pat")
    body = _page(client, "owner", people, book)
    assert ">Vic (Shelf account)</option>" in body
    assert ">Plain Pat</option>" in body
    signed_in(client, people["owner"])
    scan = client.get("/scan").text
    assert ">Vic (Shelf account)</option>" in scan
    assert ">Plain Pat</option>" in scan
