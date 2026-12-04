"""The Borrowing page and its account-menu link (borrow requests, T10).

Two libraries: Home (1) and Riverside (2). The person under test owns Home and
views Riverside, so Home is active and the page must still show Riverside's
rows. Seeds are committed on their own connection before a request (G48); the
client fixtures share one TestClient (G173), so `signed_in` switches people.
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
from tests.test_features_gate import assert_disabled_page, off

LINK = 'data-testid="account-menu-borrowing"'


@contextmanager
def _all():
    with household.household_scope(None), household.user_scope(None), get_db() as db:
        yield db


@pytest.fixture
def world():
    """Home (1), Riverside (2); `dual` owns Home and views Riverside."""
    dual = _create_user("dora", "password123", "Dora", "admin")
    approver = _create_user("amos", "password123", "ApproverAmos", "admin")
    rival = _create_user("rita", "password123", "RivalRita", "viewer")
    with _all() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Riverside')")
        _add_member(db, dual["id"], household_id=2, role="viewer")
        _add_member(db, approver["id"], household_id=2, role="owner")
        _add_member(db, rival["id"], household_id=2, role="viewer")
        dune = _insert_item(db, title="Dune", isbn="9780000000101", household_id=2)
        emma = _insert_item(db, title="Emma", isbn="9780000000118", household_id=2)
        ulysses = _insert_item(db, title="Ulysses", isbn="9780000000125", household_id=2)
        req = _insert_borrow_request(db, dune, dual["id"], household_id=2,
                                     note="DUALNOTE")
        _insert_borrow_request(db, ulysses, rival["id"], household_id=2,
                               note="RIVALNOTE-MARKER", status="declined",
                               reply="RIVALREPLY", decided_by=approver["id"])
        bid = db.execute(
            "INSERT INTO borrowers (name, household_id, user_id) VALUES ('Dora', 2, ?)",
            (dual["id"],)).lastrowid
        db.execute("INSERT INTO checkouts (item_id, borrower_id, due_date) VALUES (?,?,?)",
                   (emma, bid, "2999-01-01"))
        rbid = db.execute(
            "INSERT INTO borrowers (name, household_id, user_id) VALUES ('RivalRita', 2, ?)",
            (rival["id"],)).lastrowid
        db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?,?)", (ulysses, rbid))
    return {"dual": dual, "approver": approver, "rival": rival, "req": req,
            "dune": dune, "emma": emma}


def test_a_two_library_user_sees_their_request_and_loan_with_the_library(client, world):
    signed_in(client, world["dual"])
    resp = client.get("/borrowing")
    html = resp.text

    assert resp.status_code == 200
    assert 'data-testid="borrowing-page"' in html
    lib = html.split('data-testid="borrowing-library"', 1)[1]
    assert "Riverside" in lib.split("</h2>", 1)[0]
    assert "Dune" in lib and "Emma" in lib
    assert 'data-testid="borrowing-request"' in lib
    assert 'data-testid="borrowing-loan"' in lib
    assert "2999-01-01" in lib
    assert 'data-testid="borrowing-overdue"' not in html


def test_the_page_leaks_no_link_cover_or_other_person(client, world):
    signed_in(client, world["dual"])
    html = client.get("/borrowing").text
    body = html.split('data-testid="borrowing-page"', 1)[1]

    assert "/item/" not in body
    assert "/covers/" not in body
    for marker in ("ApproverAmos", "RivalRita", "RIVALNOTE-MARKER", "RIVALREPLY", "Ulysses"):
        assert marker not in body, marker


def test_removed_from_a_library_its_rows_vanish(client, world):
    with _all() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ? AND household_id = 2",
                   (world["dual"]["id"],))
    signed_in(client, world["dual"])
    html = client.get("/borrowing").text

    assert "Dune" not in html and "Emma" not in html and "Riverside" not in html
    assert 'data-testid="borrowing-empty"' in html


def test_an_item_made_private_while_lent_disappears(client, world):
    with _all() as db:
        db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (world["emma"],))
    signed_in(client, world["dual"])
    html = client.get("/borrowing").text

    assert "Emma" not in html
    assert "Dune" in html


def test_cancel_from_the_page_in_a_non_active_library(client, world):
    signed_in(client, world["dual"])
    page = client.get("/borrowing").text
    assert f'action="/api/borrow-requests/{world["req"]}/cancel"' in page

    resp = client.post(f'/api/borrow-requests/{world["req"]}/cancel', follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/borrowing?notice=cancelled"
    after = client.get("/borrowing?notice=cancelled").text
    assert 'data-testid="borrowing-notice"' in after
    assert "Request cancelled." in after
    assert 'data-status="cancelled"' in after
    assert 'data-testid="borrowing-cancel"' not in after


def test_an_unknown_notice_is_not_echoed(client, world):
    signed_in(client, world["dual"])
    html = client.get("/borrowing?notice=<script>zzz").text
    assert "zzz" not in html and 'data-testid="borrowing-notice"' not in html


def test_library_query_parameters_change_nothing(client, world):
    signed_in(client, world["dual"])
    plain = client.get("/borrowing").text
    for query in ("?library=1", "?household_id=1", "?library=99&household_id=2"):
        assert client.get(f"/borrowing{query}").text == plain


def test_an_approved_request_shows_its_loan_state(client, world):
    with _all() as db:
        item = _insert_item(db, title="Gone Book", isbn="9780000000132", household_id=2)
        ret = _insert_item(db, title="Back Book", isbn="9780000000149", household_id=2)
        bid = db.execute("SELECT id FROM borrowers WHERE user_id = ?",
                         (world["dual"]["id"],)).fetchone()[0]
        c_ret = db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_in) VALUES (?,?,'2026-01-01')",
            (ret, bid)).lastrowid
        _insert_borrow_request(db, item, world["dual"]["id"], household_id=2,
                               status="approved", checkout_id=None)
        _insert_borrow_request(db, ret, world["dual"]["id"], household_id=2,
                               status="approved", checkout_id=c_ret)
    signed_in(client, world["dual"])
    html = client.get("/borrowing").text

    gone = html.split("Gone Book", 1)[1].split("</li>", 1)[0]
    back = html.split("Back Book", 1)[1].split("</li>", 1)[0]
    assert 'data-loan-state="gone"' in html and 'data-loan-state="returned"' in html
    assert "on loan" not in gone.lower() and "on loan" not in back.lower()
    assert "Returned" in back


def test_an_overdue_loan_is_marked_in_text(client, world):
    with _all() as db:
        db.execute("UPDATE checkouts SET due_date = '2020-01-01' WHERE item_id = ?",
                   (world["emma"],))
    signed_in(client, world["dual"])
    html = client.get("/borrowing").text
    assert 'data-testid="borrowing-overdue"' in html and "Overdue" in html


def test_the_link_shows_to_the_right_people(client, world):
    # A two-library user.
    signed_in(client, world["dual"])
    assert LINK in client.get("/browse").text
    # A single-library viewer.
    signed_in(client, world["rival"])
    with _all() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ? AND household_id = 1",
                   (world["rival"]["id"],))
    assert LINK in client.get("/browse").text
    # A single-library owner with nothing: absent. Then with a linked borrower row: shown.
    solo = _create_user("sol", "password123", "Sol", "admin")
    signed_in(client, solo)
    assert LINK not in client.get("/browse").text
    with _all() as db:
        _insert_borrower(db, "Sol", user_id=solo["id"])
    assert LINK in client.get("/browse").text
    # Lending off: absent for everyone.
    off("lending")
    for who in (world["dual"], world["rival"], solo):
        signed_in(client, who)
        assert LINK not in client.get("/browse").text


def test_lending_off_turns_the_page_off(client, world):
    off("lending")
    signed_in(client, world["dual"])
    assert_disabled_page(client.get("/borrowing"), "Lending", enable_form=True)
