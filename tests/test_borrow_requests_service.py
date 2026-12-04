"""The borrow-request service (`app/services/borrow_requests.py`): ask, approve,
decline, cancel.

Every call runs on a connection opened the way a route's is: inside the
library's household scope and the acting user's scope, so `sees_private` and
the scoped views are what that user's request would see. Seeds are committed
on their own connection before the service opens one (G48).
"""

import ast
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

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

APP = Path(__file__).resolve().parent.parent / "app"


@contextmanager
def _conn(user_id, hid=1):
    """A connection scoped as `user_id`'s request in library `hid` would be."""
    with household.household_scope(hid), household.user_scope(user_id), get_db() as db:
        yield db


@contextmanager
def _seed():
    """An unscoped-user connection in library 1 that commits on exit."""
    with household.household_scope(1), household.user_scope(None), get_db() as db:
        yield db


def _user(user_id, active=1):
    with household.household_scope(None), get_db() as db:
        return {"id": user_id, **resolve_memberships(db, user_id, active)}


def _rows(sql, params=()):
    with household.household_scope(None), get_db() as db:
        return [dict(r) for r in db.execute(sql, params).fetchall()]


def _requests():
    return _rows("SELECT * FROM borrow_requests ORDER BY id")


def _loans():
    return _rows("SELECT * FROM checkouts ORDER BY id")


def _lock_is_free():
    """True when another connection can take the write lock right now."""
    import app.config

    rival = sqlite3.connect(str(app.config.DATABASE_PATH), timeout=0)
    try:
        rival.execute("BEGIN IMMEDIATE")
        rival.rollback()
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        rival.close()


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


def _ask(viewer, item_id, note=None):
    with _conn(viewer["id"]) as db:
        return br.create(db, viewer, item_id, note)


def _approve(approver, request_id, due_days=14):
    with _conn(approver["id"]) as db:
        return br.approve(db, approver, request_id, due_days)


# --- create ---------------------------------------------------------------


class TestCreate:
    def test_a_viewer_asks_for_an_available_item(self, people, book):
        result = _ask(people["viewer"], book, "  for the trip  ")

        assert result.code == br.REQUESTED and result.ok
        assert result.info["new"] is True
        assert result.info["item_title"] == "Dune"
        assert result.info["requester_name"] == "Vic"
        assert result.info["household_id"] == 1
        [row] = _requests()
        assert (row["id"], row["status"], row["note"], row["household_id"], row["requester_id"]) == (
            result.info["request_id"], "pending", "for the trip", 1, people["viewer"]["id"])

    def test_a_note_is_cut_to_500_and_a_blank_one_is_null(self, people, book):
        with _seed() as db:
            other = _insert_item(db, title="Emma", isbn="9780000000118")
        _ask(people["viewer"], book, "x" * 600)
        _ask(people["viewer"], other, "   ")
        notes = [r["note"] for r in _requests()]
        assert notes == ["x" * 500, None]

    @pytest.mark.parametrize("case, expected", [
        ("private", br.NOT_FOUND),
        ("wishlist", br.UNAVAILABLE),
        ("on_loan", br.UNAVAILABLE),
        ("other_library", br.NOT_FOUND),
        ("trashed", br.NOT_FOUND),
    ])
    def test_an_item_that_cannot_be_asked_for_is_refused_and_writes_nothing(
        self, people, case, expected
    ):
        viewer = people["viewer"]
        with household.household_scope(None), get_db() as db:
            if case == "other_library":
                db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
                _add_member(db, viewer["id"], household_id=2, role="viewer")
        with _seed() as db:
            kw = {
                "private": {"visibility": "private"},
                "wishlist": {"owned": 0},
                "on_loan": {},
                "other_library": {"household_id": 2},
                "trashed": {"deleted_at": "2026-01-01 00:00:00"},
            }[case]
            item = _insert_item(db, title="Refused", isbn="9780000000125", **kw)
            if case == "on_loan":
                bid = _insert_borrower(db, "Pat")
                db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (item, bid))

        result = _ask(viewer, item)

        assert result.code == expected and not result.ok
        assert _requests() == []

    @pytest.mark.parametrize("who", ["owner", "member"])
    def test_an_owner_or_member_is_forbidden_on_a_real_item_and_not_found_on_a_missing_one(
        self, people, book, who
    ):
        assert _ask(people[who], book).code == br.FORBIDDEN
        assert _ask(people[who], 99999).code == br.NOT_FOUND
        assert _requests() == []

    def test_asking_twice_leaves_one_row(self, people, book):
        first = _ask(people["viewer"], book, "one")
        second = _ask(people["viewer"], book, "two")

        assert first.code == second.code == br.REQUESTED
        assert second.info["new"] is False
        assert second.info["request_id"] == first.info["request_id"]
        assert [(r["status"], r["note"]) for r in _requests()] == [("pending", "one")]

    def test_a_decided_request_frees_the_slot_for_a_new_ask(self, people, book):
        first = _ask(people["viewer"], book)
        with _conn(people["owner"]["id"]) as db:
            assert br.decline(db, people["owner"], first.info["request_id"], "").code == br.DECLINED

        assert _ask(people["viewer"], book).info["new"] is True
        assert [r["status"] for r in _requests()] == ["declined", "pending"]

    def test_a_refusal_releases_the_write_lock_before_returning(self, people, book):
        """G3: the route logs right after a refusal, still inside its block."""
        with _conn(people["owner"]["id"]) as db:
            assert br.create(db, people["owner"], book, None).code == br.FORBIDDEN
            assert _lock_is_free()


# --- approve --------------------------------------------------------------


@pytest.fixture
def asked(people, book):
    """A pending request by the viewer for `book`; returns its id."""
    return _ask(people["viewer"], book).info["request_id"]


class TestApprove:
    def test_approval_records_one_loan_and_stamps_the_request(self, people, book, asked):
        result = _approve(people["member"], asked)

        assert result.code == br.APPROVED and result.ok
        due = (date.today() + timedelta(days=14)).isoformat()
        [loan] = _loans()
        assert (loan["item_id"], loan["lent_by"], loan["due_date"], loan["checked_in"]) == (
            book, people["member"]["id"], due, None)
        [req] = _requests()
        assert (req["status"], req["checkout_id"], req["decided_by"]) == (
            "approved", loan["id"], people["member"]["id"])
        assert req["decided_at"] is not None
        assert result.info == {
            "request_id": asked, "household_id": 1, "item_id": book, "item_title": "Dune",
            "requester_id": people["viewer"]["id"], "requester_name": "Vic",
            "due_date": due, "checkout_id": loan["id"],
        }

    def test_due_days_zero_is_no_due_date(self, people, asked):
        assert _approve(people["owner"], asked, due_days=0).info["due_date"] is None
        assert _loans()[0]["due_date"] is None

    def test_an_out_of_range_due_date_is_refused_and_leaves_the_request_pending(
        self, people, asked
    ):
        assert _approve(people["owner"], asked, due_days=10**9).code == br.BAD_DUE_DATE
        assert _loans() == [] and _requests()[0]["status"] == "pending"

    def test_a_second_approval_is_not_pending_and_adds_no_loan(self, people, asked):
        assert _approve(people["owner"], asked).code == br.APPROVED
        assert _approve(people["member"], asked).code == br.NOT_PENDING
        assert len(_loans()) == 1

    def test_approval_after_a_direct_lend_is_on_loan_and_stays_pending(self, people, book, asked):
        with _seed() as db:
            bid = _insert_borrower(db, "Pat")
            db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (book, bid))

        assert _approve(people["owner"], asked).code == br.ON_LOAN
        assert len(_loans()) == 1
        assert _requests()[0]["status"] == "pending"

    @pytest.mark.parametrize("change, expected", [
        ("UPDATE items SET deleted_at = '2026-01-01 00:00:00' WHERE id = :item", br.ITEM_GONE),
        ("UPDATE items SET visibility = 'private' WHERE id = :item", br.PRIVATE),
        ("UPDATE items SET owned = 0 WHERE id = :item", br.NOT_OWNED),
        ("DELETE FROM household_members WHERE user_id = :viewer AND household_id = 1",
         br.NOT_MEMBER),
    ])
    def test_each_recheck_refuses_and_leaves_the_request_pending(
        self, people, book, asked, change, expected
    ):
        with _seed() as db:
            db.execute(change, {"item": book, "viewer": people["viewer"]["id"]})

        assert _approve(people["owner"], asked).code == expected
        assert _loans() == []
        assert _requests()[0]["status"] == "pending"
        with _seed() as db:
            assert db.execute("SELECT COUNT(*) FROM borrowers").fetchone()[0] == 0

    def test_a_requester_promoted_to_member_cannot_approve_their_own_request(self, people, asked):
        """R6: a promotion changes the role only; the request is still theirs."""
        viewer = people["viewer"]
        with _seed() as db:
            db.execute("UPDATE household_members SET role = 'member' WHERE user_id = ?",
                       (viewer["id"],))

        assert _approve(viewer, asked).code == br.OWN_REQUEST
        assert _loans() == [] and _requests()[0]["status"] == "pending"
        # Someone else still may.
        assert _approve(people["owner"], asked).code == br.APPROVED

    def test_a_missing_or_another_librarys_request_is_not_found(self, people, asked):
        with household.household_scope(None), get_db() as db:
            db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
            _add_member(db, people["owner"]["id"], household_id=2, role="owner")

        assert _approve(people["owner"], 99999).code == br.NOT_FOUND
        with _conn(people["owner"]["id"], hid=2) as db:
            assert br.approve(db, people["owner"], asked, 14).code == br.NOT_FOUND
        assert _requests()[0]["status"] == "pending"

    def test_the_open_loan_guard_reads_under_the_write_lock(self, people, asked):
        """G18: at the open-loan read a rival writer must already be locked out.

        The probe picks the guard by its text, `checked_in IS NULL`, which in
        `approve` only the open-loan read carries (G106: a rewrite of that
        query must keep the probe matching, or this pin goes vacuous).
        """
        import app.config

        probes = []

        class LockProbingConnection:
            def __init__(self, conn):
                self._conn = conn

            def __getattr__(self, name):
                return getattr(self._conn, name)

            def execute(self, sql, *args, **kwargs):
                result = self._conn.execute(sql, *args, **kwargs)
                if "checked_in IS NULL" in sql:
                    rival = sqlite3.connect(str(app.config.DATABASE_PATH), timeout=0)
                    try:
                        rival.execute("BEGIN IMMEDIATE")
                        probes.append("acquired")
                        rival.rollback()
                    except sqlite3.OperationalError as exc:
                        probes.append(f"locked: {exc}")
                    finally:
                        rival.close()
                return result

        with _conn(people["owner"]["id"]) as db:
            result = br.approve(LockProbingConnection(db), people["owner"], asked, 14)

        assert result.code == br.APPROVED
        assert probes, "the open-loan guard never ran — the probe did not fire"
        assert all(p.startswith("locked") for p in probes), probes

    def test_a_refusal_releases_the_lock_at_once(self, people, book, asked):
        """G3: the route logs a refusal; the lock must be gone when it does."""
        with _seed() as db:
            db.execute("UPDATE items SET owned = 0 WHERE id = ?", (book,))
        with _conn(people["owner"]["id"]) as db:
            start = time.monotonic()
            assert br.approve(db, people["owner"], asked, 14).code == br.NOT_OWNED
            assert _lock_is_free(), "approve returned a refusal still holding the write lock"
            assert time.monotonic() - start < 1.0


# --- the borrower link ----------------------------------------------------


class TestBorrowerLink:
    @pytest.fixture
    def sam(self):
        return _create_user("sam", "password123", "Sam", "viewer")

    @pytest.mark.parametrize("plain_name", ["Sam", "sam"])
    def test_a_plain_borrower_with_the_name_is_never_linked(self, people, book, sam, plain_name):
        with _seed() as db:
            plain = _insert_borrower(db, plain_name)
        request_id = _ask(sam, book).info["request_id"]

        assert _approve(people["owner"], request_id).code == br.APPROVED

        rows = {r["id"]: r for r in _rows("SELECT id, name, user_id FROM borrowers")}
        assert rows[plain]["user_id"] is None
        [linked] = [r for r in rows.values() if r["id"] != plain]
        assert (linked["name"], linked["user_id"]) == ("Sam (2)", sam["id"])
        assert _loans()[0]["borrower_id"] == linked["id"]

    def test_the_suffix_skips_every_taken_name(self, people, book, sam):
        with _seed() as db:
            _insert_borrower(db, "Sam")
            _insert_borrower(db, "SAM (2)")
        request_id = _ask(sam, book).info["request_id"]
        _approve(people["owner"], request_id)
        assert _rows("SELECT name FROM borrowers WHERE user_id = ?", (sam["id"],)) == [
            {"name": "Sam (3)"}]

    def test_a_second_approval_reuses_the_linked_row(self, people, book, sam):
        with _seed() as db:
            other = _insert_item(db, title="Emma", isbn="9780000000118")
        _approve(people["owner"], _ask(sam, book).info["request_id"])
        _approve(people["owner"], _ask(sam, other).info["request_id"])

        borrowers = _rows("SELECT id FROM borrowers")
        assert len(borrowers) == 1
        assert {loan["borrower_id"] for loan in _loans()} == {borrowers[0]["id"]}

    def test_the_lowest_linked_row_is_reused(self, people, book, sam):
        with _seed() as db:
            first = _insert_borrower(db, "Sam A", user_id=sam["id"])
            _insert_borrower(db, "Sam B", user_id=sam["id"])
        _approve(people["owner"], _ask(sam, book).info["request_id"])
        assert _loans()[0]["borrower_id"] == first

    def test_an_empty_display_name_falls_back_to_the_username(self, people, book):
        quiet = _create_user("quiet", "password123", "", "viewer")
        _approve(people["owner"], _ask(quiet, book).info["request_id"])
        assert _rows("SELECT name FROM borrowers") == [{"name": "quiet"}]


_BORROWERS_UPDATE = re.compile(r"\bUPDATE\s+(?:OR\s+\w+\s+)?borrowers\b", re.I)


def _string_texts(tree):
    """Every string literal and f-string in a module, rendered as text."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value
        elif isinstance(node, ast.JoinedStr):
            yield node.lineno, "".join(
                v.value if isinstance(v, ast.Constant) else "{}" for v in node.values
            )


def _account_link_writes(source: str):
    """Statements in `source` that update borrowers and name the account column."""
    return [
        lineno for lineno, text in _string_texts(ast.parse(source))
        if _BORROWERS_UPDATE.search(text) and re.search(r"\buser_id\b", text)
    ]


class TestNoBorrowerIsLinkedAfterTheFact:
    """Design fork 4: a borrower gets an account only by being inserted with it.

    Scans string literals, docstrings included, so prose that quotes the
    banned statement trips it too (G53): describe it in words.
    """

    def test_the_scan_finds_a_planted_statement(self):
        planted = 'db.execute(\n    "UPDATE borrowers SET name = ?, "\n    "user_id = ? WHERE id = ?")\n'
        assert _account_link_writes(planted) == [2]
        assert _account_link_writes('db.execute("UPDATE borrowers SET name = ?")') == []

    def test_no_statement_in_app_relinks_a_borrower(self):
        hits = [
            f"{path.relative_to(APP.parent)}:{line}"
            for path in sorted(APP.rglob("*.py"))
            for line in _account_link_writes(path.read_text())
        ]
        assert hits == []


# --- an approved request's loan is an ordinary loan -----------------------


class TestTheLoanIsOrdinary:
    def test_open_loans_browse_badge_and_check_in_all_see_it(self, admin_client, people, book):
        from app.routers import checkouts
        from app.services import browse_query

        request_id = _ask(people["viewer"], book).info["request_id"]
        checkout_id = _approve(people["member"], request_id).info["checkout_id"]

        with _conn(people["owner"]["id"]) as db:
            [loan] = checkouts.get_open_loans(db)
            assert (loan["id"], loan["item_id"], loan["borrower_name"]) == (checkout_id, book, "Vic")
            assert browse_query.row_by_id(db, book)["lent_to"] == "Vic"

        resp = admin_client.post(f"/api/checkouts/{checkout_id}/checkin")
        assert resp.status_code < 400, resp.text
        assert _loans()[0]["checked_in"] is not None


# --- decline --------------------------------------------------------------


class TestDecline:
    def test_decline_stamps_the_reply_cut_to_500(self, people, asked):
        result = None
        with _conn(people["member"]["id"]) as db:
            result = br.decline(db, people["member"], asked, "  " + "n" * 600)

        assert result.code == br.DECLINED
        assert result.info["reply"] == "n" * 500
        assert result.info["requester_id"] == people["viewer"]["id"]
        [req] = _requests()
        assert (req["status"], req["reply"], req["decided_by"]) == (
            "declined", "n" * 500, people["member"]["id"])

    def test_decline_of_a_decided_or_missing_request(self, people, asked):
        _approve(people["owner"], asked)
        with _conn(people["member"]["id"]) as db:
            assert br.decline(db, people["member"], asked, "").code == br.NOT_PENDING
            assert br.decline(db, people["member"], 99999, "").code == br.NOT_FOUND
        assert _requests()[0]["status"] == "approved"


# --- cancel ---------------------------------------------------------------


class TestCancel:
    @pytest.fixture
    def away(self, people):
        """Library 2, where the viewer is a viewer and holds a pending request.

        The viewer's active library stays 1, so the cancel crosses libraries.
        """
        viewer = people["viewer"]
        with household.household_scope(None), get_db() as db:
            db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
            _add_member(db, viewer["id"], household_id=2, role="viewer")
            item = _insert_item(db, title="Far", isbn="9780000000200", household_id=2)
            return _insert_borrow_request(db, item, viewer["id"], household_id=2)

    def test_the_requester_cancels_in_a_library_that_is_not_active(self, people, away):
        viewer = people["viewer"]
        user = _user(viewer["id"], active=1)
        assert user["household_id"] == 1

        result = br.cancel(user, away)

        assert result.code == br.CANCELLED
        assert result.info == {"request_id": away, "household_id": 2}
        [req] = _requests()
        assert (req["status"], req["decided_by"]) == ("cancelled", viewer["id"])
        assert req["decided_at"] is not None

    def test_another_users_request_is_not_found(self, people, away):
        other = _create_user("otto", "password123", "Otto", "viewer")
        with household.household_scope(None), get_db() as db:
            _add_member(db, other["id"], household_id=2, role="viewer")

        assert br.cancel(_user(other["id"]), away).code == br.NOT_FOUND
        assert _requests()[0]["status"] == "pending"

    def test_a_decided_request_is_not_pending(self, people, away):
        with household.household_scope(None), get_db() as db:
            db.execute("UPDATE borrow_requests SET status = 'declined' WHERE id = ?", (away,))

        assert br.cancel(_user(people["viewer"]["id"]), away).code == br.NOT_PENDING
        assert _requests()[0]["status"] == "declined"

    def test_a_left_library_is_not_read(self, people, away):
        with household.household_scope(None), get_db() as db:
            db.execute("DELETE FROM household_members WHERE household_id = 2")

        assert br.cancel(_user(people["viewer"]["id"]), away).code == br.NOT_FOUND
        assert _requests()[0]["status"] == "pending"

    def test_a_membership_removed_after_the_lookup_changes_nothing(
        self, people, away, monkeypatch
    ):
        """codex-R6: the write re-checks membership in its own statement.

        The membership goes between the holding-library read and the write,
        so only the guarded `UPDATE`'s own membership test can refuse it.
        """
        user = _user(people["viewer"]["id"])
        real = br.cross_library.each_library

        def then_leave(u, fn):
            found = real(u, fn)
            with household.household_scope(None), get_db() as db:
                db.execute("DELETE FROM household_members WHERE household_id = 2")
            return found

        monkeypatch.setattr(br.cross_library, "each_library", then_leave)

        assert br.cancel(user, away).code == br.NOT_PENDING
        assert _requests()[0]["status"] == "pending"
