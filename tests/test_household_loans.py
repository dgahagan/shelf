"""Loans and borrowers behind the household scope (Households 1a, T9; decisions 4, 10).

Borrowers carry `household_id`. A loan has none: it belongs to its item's
household, trashed item or not. Reads go through `borrowers_live` and
`checkouts_live`; a loan is only written after its item and its borrower are
both confirmed through the views, in the same transaction.
"""

import pytest

from app import household
from app.database import get_db
from app.routers import checkouts as checkouts_router
from app.routers import items_scan_modes
from tests.conftest import _create_user, _insert_item


@pytest.fixture
def h2(db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.commit()
    return 2


@pytest.fixture
def h2_client(client, h2):
    from app.auth import create_token

    user = _create_user("second", "password123", "Second", "admin")
    with get_db() as db:
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (user["id"],))
    client.cookies.set("access_token", create_token(
        user["id"], user["username"], user["role"], user["display_name"]))
    return client


def _borrower(db, hid, name):
    return db.execute(
        "INSERT INTO borrowers (name, household_id) VALUES (?, ?)", (name, hid)
    ).lastrowid


def _loan(db, item_id, borrower_id, overdue=False):
    due = "2000-01-01" if overdue else None
    return db.execute(
        "INSERT INTO checkouts (item_id, borrower_id, due_date) VALUES (?, ?, ?)",
        (item_id, borrower_id, due),
    ).lastrowid


@pytest.fixture
def world(db, h2):
    """One item, one borrower and one overdue loan in each household."""
    w = {}
    for hid, tag in ((1, "One"), (2, "Two")):
        item = _insert_item(db, title=f"Book {tag}", isbn=f"97800000000{hid}9"[:13],
                            household_id=hid)
        b = _borrower(db, hid, f"Borrower {tag}")
        w[hid] = {"item": item, "borrower": b, "loan": _loan(db, item, b, overdue=True)}
    db.commit()
    return w


def _raw(sql, params=()):
    with household.household_scope(None), get_db() as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


def _snapshot():
    return (_raw("SELECT * FROM checkouts ORDER BY id"),
            _raw("SELECT * FROM borrowers ORDER BY id"))


# --- reads -------------------------------------------------------------------

def test_the_views_show_only_the_scoped_household(world):
    with household.household_scope(2), get_db() as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM checkouts_live")] == [world[2]["loan"]]
        assert [r[0] for r in conn.execute("SELECT id FROM borrowers_live")] == [world[2]["borrower"]]
        loans = checkouts_router.get_overdue_loans(conn)
        assert [r["borrower_name"] for r in loans] == ["Borrower Two"]
        assert [r["borrower_name"] for r in checkouts_router.get_open_loans(conn)] == ["Borrower Two"]
        assert checkouts_router.count_overdue(conn) == 1


def test_the_pages_and_api_show_only_household_two(world, h2_client):
    r = h2_client.get("/api/checkouts/overdue")
    assert [x["borrower_name"] for x in r.json()] == ["Borrower Two"]

    r = h2_client.get("/api/v1/loans")
    assert r.status_code == 200
    assert [x["borrower"] for x in r.json()["loans"]] == ["Borrower Two"]

    r = h2_client.get("/settings")
    assert "Borrower Two" in r.text and "Borrower One" not in r.text

    home = h2_client.get("/")
    assert home.status_code == 200
    assert "Book One" not in home.text

    r = h2_client.get("/browse?lent_out=1")
    assert "Book Two" in r.text and "Book One" not in r.text


def test_a_trashed_items_open_loan_stays_with_its_own_household(db, world):
    db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (world[2]["item"],))
    db.commit()
    with household.household_scope(2), get_db() as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM checkouts_live")] == [world[2]["loan"]]
    with household.household_scope(1), get_db() as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM checkouts_live")] == [world[1]["loan"]]


# --- writes ------------------------------------------------------------------

def test_checking_out_another_households_item_or_borrower_writes_nothing(db, world, h2_client):
    free_one = _insert_item(db, title="Free One", isbn="9780000000100", household_id=1)
    free_two = _insert_item(db, title="Free Two", isbn="9780000000101", household_id=2)
    db.commit()
    before = _snapshot()

    r = h2_client.post(f"/api/items/{free_one}/checkout",
                       data={"borrower_id": world[2]["borrower"]})
    assert r.status_code == 404
    r = h2_client.post(f"/api/items/{free_two}/checkout",
                       data={"borrower_id": world[1]["borrower"]})
    assert r.status_code == 404
    assert _snapshot() == before


def test_checkout_inside_the_household_still_works(db, world, h2_client):
    free_two = _insert_item(db, title="Free Two", isbn="9780000000101", household_id=2)
    db.commit()
    r = h2_client.post(f"/api/items/{free_two}/checkout",
                       data={"borrower_id": world[2]["borrower"]}, follow_redirects=False)
    assert r.status_code == 303
    assert _raw("SELECT COUNT(*) FROM checkouts WHERE item_id = ?", (free_two,)) == [(1,)]


def test_checking_in_another_households_loan_changes_nothing(world, h2_client):
    before = _snapshot()
    r = h2_client.post(f"/api/checkouts/{world[1]['loan']}/checkin")
    assert r.status_code == 404
    assert _snapshot() == before


def test_deleting_another_households_borrower_deletes_nothing(world, h2_client):
    before = _snapshot()
    h2_client.post(f"/api/borrowers/{world[1]['borrower']}/delete", follow_redirects=False)
    assert _snapshot() == before


def test_a_new_borrower_belongs_to_the_scoped_household(h2_client):
    h2_client.post("/api/borrowers", data={"name": "Newcomer"}, follow_redirects=False)
    assert _raw("SELECT household_id FROM borrowers WHERE name = 'Newcomer'") == [(2,)]


# --- the lend scan mode ------------------------------------------------------

class _Req:
    pass


class _Templates:
    def TemplateResponse(self, request, name, ctx):
        return ctx


def test_the_already_lent_branch_does_not_raise(world):
    item = {"id": world[1]["item"], "title": "Book One", "media_type": "book"}
    with household.household_scope(1):
        ctx = items_scan_modes._scan_mode_lend(
            _Req(), _Templates(), item, world[1]["borrower"], "978")
    assert ctx["status"] == "already_checked_out"


def test_lend_refuses_another_households_borrower_and_item(db, world):
    free_one = _insert_item(db, title="Free One", isbn="9780000000100", household_id=1)
    db.commit()
    before = _snapshot()
    item = {"id": free_one, "title": "Free One", "media_type": "book"}
    with household.household_scope(1):
        ctx = items_scan_modes._scan_mode_lend(
            _Req(), _Templates(), item, world[2]["borrower"], "978")
    assert ctx["status"] == "error"
    with household.household_scope(2):
        ctx = items_scan_modes._scan_mode_lend(
            _Req(), _Templates(), item, world[2]["borrower"], "978")
    assert ctx["status"] == "error"
    assert _snapshot() == before
