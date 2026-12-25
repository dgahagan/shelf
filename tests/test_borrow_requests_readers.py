"""The borrow-request readers: pending list, counts, own request, Borrowing rows.

Seeds are committed on their own connection before a reader opens one (G48).
`app` is imported inside tests and fixtures (G14); only the service module is
imported at the top, which pulls no `app.main`.
"""

from contextlib import contextmanager

import pytest

from app import household
from app.auth import resolve_memberships
from app.database import get_db
from app.services import borrow_requests as br
from tests.conftest import (
    _add_member,
    _create_user,
    _insert_borrow_request,
    _insert_borrower,
    _insert_item,
)

ROW_KEYS = {
    "id", "title", "authors", "media_type", "status", "reply",
    "created_at", "decided_at", "due_date", "loan_state",
}
LOAN_KEYS = {"title", "authors", "media_type", "checked_out", "due_date", "overdue"}


@contextmanager
def _conn(user_id=None, hid=1):
    with household.household_scope(hid), household.user_scope(user_id), get_db() as db:
        yield db


def _user(user_id, active=1):
    with household.household_scope(None), get_db() as db:
        return {"id": user_id, **resolve_memberships(db, user_id, active)}


def _lend(db, item_id, borrower_id, due=None, checked_in=None):
    return db.execute(
        "INSERT INTO checkouts (item_id, borrower_id, due_date, checked_in) VALUES (?,?,?,?)",
        (item_id, borrower_id, due, checked_in),
    ).lastrowid


@pytest.fixture
def people():
    return {
        "owner": _create_user("olive", "password123", "Olive", "admin"),
        "viewer": _create_user("vic", "password123", "Vic", "viewer"),
        "other": _create_user("otto", "password123", "Otto", "viewer"),
    }


# --- list, count, per-item count -----------------------------------------


class TestActionable:
    def _seed(self, people):
        with _conn() as db:
            a = _insert_item(db, title="Alpha", isbn="9780000000101")
            b = _insert_item(db, title="Beta", isbn="9780000000118")
            _insert_borrow_request(db, a, people["viewer"]["id"], note="please")
            _insert_borrow_request(db, a, people["other"]["id"])
            _insert_borrow_request(db, b, people["viewer"]["id"])
            _insert_borrow_request(db, b, people["other"]["id"], status="declined", reply="no")
        return a, b

    def test_the_list_the_count_and_the_item_count_agree(self, people):
        a, b = self._seed(people)
        with _conn() as db:
            rows = br.pending_for_library(db)
            assert br.pending_count(db) == len(rows) == 3
            assert br.pending_count_for_item(db, a) == 2
            assert br.pending_count_for_item(db, b) == 1
        by_id = {r["id"]: r for r in rows}
        assert {r["requester_name"] for r in rows} == {"Vic", "Otto"}
        assert any(r["note"] == "please" for r in by_id.values())
        # newest first
        assert [r["id"] for r in rows] == sorted(by_id, reverse=True)

    def test_a_trashed_or_private_item_drops_out_of_all_three_and_returns(self, people):
        a, b = self._seed(people)
        for column, hidden, shown in (
            ("deleted_at", "2026-01-01 00:00:00", None),
            ("visibility", "private", "public"),
        ):
            with _conn() as db:
                db.execute(f"UPDATE items SET {column} = ? WHERE id = ?", (hidden, a))
            with _conn() as db:
                assert [r["item_id"] for r in br.pending_for_library(db)] == [b]
                assert br.pending_count(db) == 1
                assert br.pending_count_for_item(db, a) == 0
            with _conn() as db:
                db.execute(f"UPDATE items SET {column} = ? WHERE id = ?", (shown, a))
            with _conn() as db:
                assert len(br.pending_for_library(db)) == br.pending_count(db) == 3
                assert br.pending_count_for_item(db, a) == 2

    def test_the_summary_and_any_after_follow_the_count(self, people):
        with _conn() as db:
            assert br.actionable_summary(db) == (0, 0)
            assert br.any_actionable_after(db, 0) is False
        a, b = self._seed(people)
        with _conn() as db:
            top = br.pending_for_library(db)[0]["id"]
            assert br.actionable_summary(db) == (br.pending_count(db), top) == (3, top)
            assert br.any_actionable_after(db, top - 1) is True
            # The declined request has a higher id and does not count.
            assert br.any_actionable_after(db, top) is False
        with _conn() as db:
            db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (b,))
        with _conn() as db:
            assert br.actionable_summary(db) == (2, top - 1)
            assert br.any_actionable_after(db, top - 1) is False

    def test_the_decided_list_is_capped_and_newest_first(self, people):
        with _conn() as db:
            item = _insert_item(db, title="Alpha", isbn="9780000000101")
            for n in range(12):
                _insert_borrow_request(
                    db, item, people["viewer"]["id"], status="declined",
                    reply=f"r{n}", decided_at=f"2026-01-{n + 1:02d} 00:00:00")
            _insert_borrow_request(db, item, people["viewer"]["id"])
        with _conn() as db:
            rows = br.decided_for_library(db)
            assert len(rows) == 10
            assert rows[0]["reply"] == "r11" and rows[0]["status"] == "declined"
            assert all(r["status"] != "pending" for r in rows)

    def test_the_count_uses_the_household_index_and_does_not_materialise(self, people):
        # Another library holds most rows, so `household_id = ?` is selective
        # once statistics exist (G180); with every row in one library a scan
        # is the right plan and says nothing about the index.
        self._seed(people)
        with household.household_scope(None), get_db() as db:
            db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
            uids = [
                db.execute("INSERT INTO users (username, password, role) VALUES (?, 'x', 'viewer')",
                           (f"u{n}",)).lastrowid
                for n in range(300)
            ]
            item = _insert_item(db, title="Far", isbn="9780000000200", household_id=2)
            for uid in uids:
                _insert_borrow_request(db, item, uid, household_id=2)
        with _conn() as db:
            db.execute("ANALYZE")
            plan = " | ".join(
                r["detail"] for r in db.execute(
                    "EXPLAIN QUERY PLAN SELECT COUNT(*) FROM borrow_requests_live r "
                    f"WHERE {br.ACTIONABLE_CONDITION}").fetchall())
        assert "idx_borrow_requests_household" in plan, plan
        assert "MATERIALIZE" not in plan.upper(), plan

    def test_own_request_for_item(self, people):
        a, b = self._seed(people)
        with _conn() as db:
            mine = br.own_request_for_item(db, people["viewer"]["id"], a)
            assert mine["note"] == "please"
            assert br.own_request_for_item(db, people["viewer"]["id"], 999) is None
            assert br.own_request_for_item(db, people["owner"]["id"], a) is None

    def test_has_borrowing_rows(self, people):
        with _conn() as db:
            item = _insert_item(db, title="Alpha", isbn="9780000000101")
            assert not br.has_borrowing_rows(db, people["viewer"]["id"])
            _insert_borrow_request(db, item, people["viewer"]["id"])
            _insert_borrower(db, "Otto", user_id=people["other"]["id"])
        with _conn() as db:
            assert br.has_borrowing_rows(db, people["viewer"]["id"])
            assert br.has_borrowing_rows(db, people["other"]["id"])
            assert not br.has_borrowing_rows(db, people["owner"]["id"])


# --- Borrowing -----------------------------------------------------------


def _two_libraries(user_id):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, user_id, household_id=2, role="viewer")
        one = _insert_item(db, title="One", authors="A. One", isbn="9780000000101", household_id=1)
        two = _insert_item(db, title="Two", isbn="9780000000118", household_id=2)
        priv = _insert_item(db, title="Hidden", isbn="9780000000125", household_id=2,
                            visibility="private")
        return one, two, priv


class TestBorrowing:
    def test_two_libraries_named_with_exactly_the_allowed_keys(self, people):
        uid = people["viewer"]["id"]
        one, two, _ = _two_libraries(uid)
        with household.household_scope(None), get_db() as db:
            _insert_borrow_request(db, one, uid, household_id=1)
            _insert_borrow_request(db, two, uid, household_id=2, status="declined", reply="no")
            bid = db.execute(
                "INSERT INTO borrowers (name, household_id, user_id) VALUES ('Vic', 1, ?)",
                (uid,)).lastrowid
            third = _insert_item(db, title="Three", isbn="9780000000132", household_id=1)
            db.execute("INSERT INTO checkouts (item_id, borrower_id, due_date) VALUES (?,?,?)",
                       (third, bid, "2020-01-01"))
        groups = br.borrowing(_user(uid))
        assert [g["id"] for g in groups] == [1, 2]
        assert groups[1]["name"] == "Second" and groups[0]["name"]
        assert all(set(r) == ROW_KEYS for g in groups for r in g["requests"])
        assert all(set(r) == LOAN_KEYS for g in groups for r in g["loans"])
        assert set(groups[0]) == {"id", "name", "requests", "loans"}
        [loan] = groups[0]["loans"]
        assert loan["title"] == "Three" and loan["overdue"]
        assert groups[1]["requests"][0]["reply"] == "no" and groups[1]["loans"] == []

    def test_a_library_the_user_left_contributes_nothing(self, people):
        uid = people["viewer"]["id"]
        _, two, _ = _two_libraries(uid)
        with household.household_scope(None), get_db() as db:
            _insert_borrow_request(db, two, uid, household_id=2)
        assert [g["id"] for g in br.borrowing(_user(uid))] == [2]
        with household.household_scope(None), get_db() as db:
            db.execute("DELETE FROM household_members WHERE user_id = ? AND household_id = 2", (uid,))
        # Membership is re-resolved per request: the dict a fresh request builds
        # no longer lists library 2.
        assert br.borrowing(_user(uid)) == []

    @pytest.mark.parametrize("role", ["viewer", "owner"])
    def test_a_private_items_request_and_loan_are_absent_even_for_an_owner(self, people, role):
        uid = people["viewer"]["id"]
        _, _, priv = _two_libraries(uid)
        with household.household_scope(None), get_db() as db:
            db.execute("UPDATE household_members SET role = ? WHERE user_id = ? "
                       "AND household_id = 2", (role, uid))
            _insert_borrow_request(db, priv, uid, household_id=2)
            bid = db.execute(
                "INSERT INTO borrowers (name, household_id, user_id) VALUES ('Vic', 2, ?)",
                (uid,)).lastrowid
            db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (priv, bid))
        assert br.borrowing(_user(uid)) == []

    def test_loan_state_open_returned_and_gone(self, people):
        uid = people["viewer"]["id"]
        with _conn() as db:
            items = [_insert_item(db, title=t, isbn=f"97800000001{n}8")
                     for n, t in enumerate(["Open", "Back", "Lost"])]
            bid = _insert_borrower(db, "Vic", user_id=uid)
            open_ = _lend(db, items[0], bid, due="2099-01-01")
            back = _lend(db, items[1], bid, checked_in="2026-01-01 00:00:00")
            lost = _lend(db, items[2], bid, checked_in="2026-01-01 00:00:00")
            for item, co in zip(items, (open_, back, lost)):
                _insert_borrow_request(db, item, uid, status="approved", checkout_id=co,
                                       decided_at="2026-01-01 00:00:00")
        with _conn() as db:
            # The checkout row is deleted (a borrower's returned loans are):
            # ON DELETE SET NULL leaves checkout_id NULL.
            db.execute("DELETE FROM checkouts WHERE id = ?", (lost,))
        [group] = br.borrowing(_user(uid))
        states = {r["title"]: r["loan_state"] for r in group["requests"]}
        assert states == {"Open": "open", "Back": "returned", "Lost": "gone"}
        assert {r["title"]: r["due_date"] for r in group["requests"]}["Open"] == "2099-01-01"
        assert [l["title"] for l in group["loans"]] == ["Open"]

    def test_pending_come_first_then_twenty_most_recent_others(self, people):
        uid = people["viewer"]["id"]
        with _conn() as db:
            item = _insert_item(db, title="Alpha", isbn="9780000000101")
            for n in range(25):
                _insert_borrow_request(db, item, uid, status="declined",
                                       decided_at=f"2026-02-{n + 1:02d} 00:00:00", reply=f"r{n}")
            _insert_borrow_request(db, item, uid)
        [group] = br.borrowing(_user(uid))
        reqs = group["requests"]
        assert len(reqs) == 21 and reqs[0]["status"] == "pending"
        assert {r["reply"] for r in reqs[1:]} == {f"r{n}" for n in range(5, 25)}

    def test_no_user_reads_nothing(self):
        assert br.borrowing(None) == []
