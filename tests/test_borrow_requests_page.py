"""The Borrow requests page, its account-menu entry and the pending count (T8).

The count is `app/main.py::_BorrowNav`, injected into every render as
`borrow_nav`. A viewer's render must run no query, and neither must a fragment
that leaves out the account menu, so the pins record calls to the two readers
rather than stubbing them to raise (G115: the wrapper swallows a failure).
The client fixtures share one TestClient (G173): a test switches people with
`signed_in`, and seeds through its own committed connection first (G48).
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

COUNT = 'data-testid="borrow-requests-count"'
ENTRY = 'data-testid="account-menu-borrow_requests"'
NOTICE = 'data-testid="borrow-requests-notice"'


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
def two_pending(people):
    with _seed() as db:
        dune = _insert_item(db, title="Dune", isbn="9780000000101")
        emma = _insert_item(db, title="Emma", isbn="9780000000118")
        first = _insert_borrow_request(db, dune, people["viewer"]["id"], note="for the trip")
        _insert_borrow_request(db, emma, people["viewer"]["id"])
        db.commit()
    return {"dune": dune, "emma": emma, "first": first}


@pytest.fixture
def recorder(monkeypatch):
    """Record every call to the two readers `_BorrowNav` may run."""
    from app.services import borrow_requests as br

    calls = {"pending_count": [], "has_borrowing_rows": []}
    for name in calls:
        original = getattr(br, name)

        def wrapped(*args, _name=name, _original=original):
            calls[_name].append(args)
            return _original(*args)

        monkeypatch.setattr(br, name, wrapped)
    return calls


def _count(html: str) -> str | None:
    if COUNT not in html:
        return None
    tail = html.split(COUNT, 1)[1]
    return tail.split(">", 1)[1].split("<", 1)[0].strip()


# --- the page and the menu entry ------------------------------------------


@pytest.mark.parametrize("who", ["owner", "member"])
def test_owner_and_member_see_the_page_and_the_count(client, people, two_pending, who):
    signed_in(client, people[who])
    resp = client.get("/borrow-requests")

    assert resp.status_code == 200
    assert ENTRY in resp.text
    assert _count(resp.text) == "2"
    assert 'aria-label="2 pending"' in resp.text
    assert resp.text.count('data-testid="borrow-request-row"') == 2


def test_a_viewer_is_redirected_and_sees_no_entry(client, people, two_pending):
    signed_in(client, people["viewer"])
    resp = client.get("/borrow-requests", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/browse"

    page = client.get("/browse")
    assert page.status_code == 200
    assert ENTRY not in page.text
    assert COUNT not in page.text


def test_no_count_pill_when_nothing_is_pending(client, people):
    signed_in(client, people["member"])
    resp = client.get("/borrow-requests")

    assert ENTRY in resp.text
    assert COUNT not in resp.text
    assert 'data-testid="borrow-requests-empty"' in resp.text


def test_a_pending_row_carries_its_item_requester_note_and_both_forms(client, people, two_pending):
    signed_in(client, people["owner"])
    html = client.get("/borrow-requests").text
    row = html.split(f'data-request-id="{two_pending["first"]}"', 1)[1].split("</li>", 1)[0]

    assert f'href="/item/{two_pending["dune"]}"' in row
    assert "Dune" in row
    assert "Asked by Vic" in row
    assert "for the trip" in row
    assert f'action="/api/borrow-requests/{two_pending["first"]}/approve"' in row
    assert f'action="/api/borrow-requests/{two_pending["first"]}/decline"' in row
    assert row.count('method="post"') == 2
    assert '<option value="14" selected>' in row
    for days in ("7", "30", "0"):
        assert f'<option value="{days}">' in row
    assert 'maxlength="500"' in row
    assert row.count('type="submit"') == 2


def test_decided_requests_list_beneath(client, people):
    with _seed() as db:
        item = _insert_item(db, title="Dune", isbn="9780000000101")
        _insert_borrow_request(db, item, people["viewer"]["id"], status="declined",
                               reply="not this month", decided_by=people["owner"]["id"],
                               decided_at="2026-11-01 10:00:00")
        db.commit()
    signed_in(client, people["member"])
    html = client.get("/borrow-requests").text

    assert 'data-testid="borrow-requests-empty"' in html
    decided = html.split('data-testid="borrow-requests-decided"', 1)[1]
    assert 'data-status="declined"' in decided
    assert "not this month" in decided
    assert "2026-11-01" in decided


# --- the count: what it runs, and for whom --------------------------------


def test_a_viewers_render_runs_no_query_and_a_members_runs_one(client, people, two_pending, recorder):
    signed_in(client, people["viewer"])
    assert client.get("/browse").status_code == 200
    assert recorder == {"pending_count": [], "has_borrowing_rows": []}

    signed_in(client, people["member"])
    assert client.get("/browse").status_code == 200
    assert len(recorder["pending_count"]) == 1
    # One library, so the Borrowing test rides the same load, once.
    assert len(recorder["has_borrowing_rows"]) == 1


def test_a_fragment_without_the_account_menu_runs_no_query(client, people, two_pending, recorder):
    signed_in(client, people["member"])
    resp = client.get("/api/recent-scans")

    assert resp.status_code == 200
    assert recorder == {"pending_count": [], "has_borrowing_rows": []}


def _nav(user):
    from app.main import _BorrowNav
    return _BorrowNav(user)


def _user(people, who, households=1):
    return {**people[who], "households": [{"id": n} for n in range(1, households + 1)]}


def test_the_viewer_test_comes_before_any_read(people, two_pending, recorder):
    """The role is tested before the query, not after it (G31: the mutation
    that queries first and drops the result goes red here)."""
    with _seed():
        nav = _nav(_user(people, "viewer"))
        assert nav.pending == 0
        assert nav.borrowing is True
    assert recorder == {"pending_count": [], "has_borrowing_rows": []}


def test_both_properties_share_one_load(people, two_pending, recorder):
    with _seed():
        nav = _nav(_user(people, "member"))
        assert nav.borrowing is False
        assert nav.pending == 2
        assert nav.pending == 2
    assert len(recorder["pending_count"]) == 1
    assert len(recorder["has_borrowing_rows"]) == 1


def test_construction_runs_nothing(people, two_pending, recorder):
    _nav(_user(people, "owner"))
    assert recorder == {"pending_count": [], "has_borrowing_rows": []}


def test_borrowing_is_true_without_a_query_in_more_than_one_library(people, recorder):
    with _seed():
        nav = _nav(_user(people, "member", households=2))
        assert nav.borrowing is True
    assert recorder["has_borrowing_rows"] == []


def test_borrowing_follows_a_linked_borrower_in_one_library(people):
    with _seed() as db:
        _insert_borrower(db, name="Mia", user_id=people["member"]["id"])
        db.commit()
    with _seed():
        assert _nav(_user(people, "member")).borrowing is True
        assert _nav(_user(people, "owner")).borrowing is False


def test_lending_off_reads_nothing(people, two_pending, recorder):
    off("lending")
    with _seed():
        for who in ("owner", "viewer"):
            nav = _nav(_user(people, who, households=2))
            assert nav.pending == 0
            assert nav.borrowing is False
    assert recorder == {"pending_count": [], "has_borrowing_rows": []}


def test_a_failed_count_never_fails_the_page(client, people, two_pending, monkeypatch):
    from app.services import borrow_requests as br

    def boom(*_):
        raise RuntimeError("count failed")

    monkeypatch.setattr(br, "pending_count", boom)
    signed_in(client, people["owner"])
    resp = client.get("/borrow-requests")

    assert resp.status_code == 200
    assert ENTRY in resp.text
    assert COUNT not in resp.text


def test_the_count_drops_when_the_item_is_trashed_and_stays_down(client, people, two_pending):
    """Trashing an item declines its pending requests, so a restore brings
    none of them back (`borrow_requests.decline_pending_for_items`)."""
    from app.services import item_write

    signed_in(client, people["member"])
    assert _count(client.get("/browse").text) == "2"

    with _seed() as db:
        item_write.trash_item(db, two_pending["dune"])
        db.commit()
    assert _count(client.get("/browse").text) == "1"

    with _seed() as db:
        item_write.restore_item(db, two_pending["dune"])
        db.commit()
    assert _count(client.get("/browse").text) == "1"


def test_a_second_librarys_requests_are_not_counted(client, people, two_pending):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        db.commit()
    with _seed(2) as db:
        _add_member(db, people["viewer"]["id"], household_id=2, role="viewer")
        other = _insert_item(db, title="Other", isbn="9780000000125")
        _insert_borrow_request(db, other, people["viewer"]["id"], household_id=2)
        db.commit()
    signed_in(client, people["owner"])
    assert _count(client.get("/browse").text) == "2"


# --- notices --------------------------------------------------------------

NOTICE_COPY = {
    "approved": "Request approved. The loan is recorded.",
    "declined": "Request declined.",
    "not_pending": "That request was already decided or cancelled.",
    "own_request": "You made this request, so another owner or member must approve it.",
    "item_gone": "That item is in Trash. Restore it before you approve the request.",
    "private": "That item is private. Make it visible before you approve the request.",
    "not_owned": "That item is no longer owned, so it cannot be lent.",
    "on_loan": "That item is already on loan. Approve the request when it comes back.",
    "not_member": "The requester is no longer in this library. Decline the request to clear it.",
    "bad_due_date": "That due date could not be set. Choose another and try again.",
}


def test_every_page_notice_has_copy():
    from app.routers.borrow_requests import PAGE_NOTICES
    assert set(PAGE_NOTICES) == set(NOTICE_COPY)


@pytest.mark.parametrize("code", sorted(NOTICE_COPY))
def test_each_notice_renders_its_message(client, people, code):
    signed_in(client, people["owner"])
    html = client.get(f"/borrow-requests?notice={code}").text

    assert f'data-notice="{code}"' in html
    assert NOTICE_COPY[code] in html


def test_an_unknown_notice_renders_nothing_and_is_not_echoed(client, people):
    signed_in(client, people["owner"])
    html = client.get("/borrow-requests?notice=zqxjunk%3Cb%3E").text

    assert NOTICE not in html
    assert "zqxjunk" not in html


# --- Lending off ----------------------------------------------------------


def test_lending_off_drops_the_entry_and_refuses_the_page(client, people, two_pending):
    off("lending")
    signed_in(client, people["owner"])

    page = client.get("/browse")
    assert ENTRY not in page.text
    assert COUNT not in page.text
    assert_disabled_page(client.get("/borrow-requests"), "Lending", enable_form=True)



@pytest.mark.parametrize("positional", [False, True])
def test_the_wrapper_injects_borrow_nav_in_both_branches(monkeypatch, db, people, positional):
    import app.main as main_mod

    monkeypatch.setattr(main_mod, "_original_template_response", lambda *a, **k: None)
    request = type("R", (), {"state": type("S", (), {"user": people["viewer"]})()})()
    ctx = {}
    if positional:
        main_mod._template_response_with_user(request, "page.html", ctx)
    else:
        main_mod._template_response_with_user(request, "page.html", context=ctx)
    assert isinstance(ctx["borrow_nav"], main_mod._BorrowNav)
