"""Tests for app.routers.checkouts — borrowers, checkout, checkin, overdue."""

import os
import time
from contextlib import contextmanager

import pytest

from app.database import get_db
from tests.conftest import _insert_item, _insert_borrower


class TestBorrowers:
    def test_create_borrower(self, admin_client):
        resp = admin_client.post("/api/borrowers", data={"name": "Alice"}, follow_redirects=False)
        assert resp.status_code == 303
        with get_db() as db:
            row = db.execute("SELECT name FROM borrowers WHERE name = 'Alice'").fetchone()
        assert row is not None

    def test_create_duplicate_borrower_ignored(self, admin_client, db):
        _insert_borrower(db, "Bob")
        db.commit()
        resp = admin_client.post("/api/borrowers", data={"name": "Bob"}, follow_redirects=False)
        assert resp.status_code == 303
        with get_db() as check_db:
            count = check_db.execute("SELECT COUNT(*) as c FROM borrowers WHERE name = 'Bob'").fetchone()["c"]
        assert count == 1

    def test_a_name_held_by_an_account_linked_borrower_takes_the_suffix(self, admin_client, admin_user, db):
        """claude-m2: adding "Vic" by hand for a neighbour, while the library's
        "Vic" is an account's linked borrower, makes "Vic (2)" (decision 6's
        suffix) instead of silently landing on the account's row."""
        linked = _insert_borrower(db, "Vic", user_id=admin_user["id"])
        _insert_borrower(db, "vic (2)", user_id=admin_user["id"])
        db.commit()
        resp = admin_client.post("/api/borrowers", data={"name": "Vic"}, follow_redirects=False)
        assert resp.status_code == 303
        with get_db() as check_db:
            rows = [tuple(r) for r in check_db.execute(
                "SELECT id, name, user_id FROM borrowers ORDER BY id")]
        assert rows[0] == (linked, "Vic", admin_user["id"])
        assert [(name, uid) for _, name, uid in rows[2:]] == [("Vic (3)", None)]

    def test_a_name_held_by_an_unlinked_borrower_is_still_one_row(self, admin_client, admin_user, db):
        """The walk stops at the first name an unlinked row holds: adding "Vic"
        beside a linked "Vic" and an unlinked "Vic (2)" adds nothing, as adding
        any name an unlinked row already holds never did."""
        _insert_borrower(db, "Vic", user_id=admin_user["id"])
        _insert_borrower(db, "Vic (2)")
        db.commit()
        admin_client.post("/api/borrowers", data={"name": "Vic"}, follow_redirects=False)
        with get_db() as check_db:
            names = [r["name"] for r in check_db.execute("SELECT name FROM borrowers ORDER BY id")]
        assert names == ["Vic", "Vic (2)"]

    def test_delete_borrower(self, admin_client, db):
        bid = _insert_borrower(db, "Carol")
        db.commit()
        resp = admin_client.post(f"/api/borrowers/{bid}/delete", follow_redirects=False)
        assert resp.status_code == 303
        with get_db() as check_db:
            row = check_db.execute("SELECT id FROM borrowers WHERE id = ?", (bid,)).fetchone()
        assert row is None

    def test_delete_borrower_with_active_checkout_blocked(self, admin_client, db):
        bid = _insert_borrower(db, "Dan")
        item_id = _insert_item(db, title="Book", isbn="9780000001009")
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out) VALUES (?, ?, datetime('now'))",
            (item_id, bid),
        )
        db.commit()
        resp = admin_client.post(f"/api/borrowers/{bid}/delete", follow_redirects=False)
        # A plain form post gets a page back, not raw JSON (issue #29).
        assert resp.status_code == 303
        assert resp.headers["location"] == "/settings?borrower_error=active"
        with get_db() as check_db:
            assert check_db.execute("SELECT id FROM borrowers WHERE id = ?", (bid,)).fetchone() is not None
            assert check_db.execute(
                "SELECT COUNT(*) as c FROM checkouts WHERE borrower_id = ?", (bid,)
            ).fetchone()["c"] == 1

    def test_delete_borrower_with_returned_history_succeeds(self, admin_client, db):
        """Regression pin for issue #29: a completed loan used to 500 the delete."""
        bid = _insert_borrower(db, "Erin")
        item_id = _insert_item(db, title="Returned Book", isbn="9780000000101")
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out, checked_in) "
            "VALUES (?, ?, datetime('now'), datetime('now'))",
            (item_id, bid),
        )
        db.commit()
        resp = admin_client.post(f"/api/borrowers/{bid}/delete", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/settings"
        with get_db() as check_db:
            assert check_db.execute("SELECT id FROM borrowers WHERE id = ?", (bid,)).fetchone() is None
            assert check_db.execute(
                "SELECT COUNT(*) as c FROM checkouts WHERE borrower_id = ?", (bid,)
            ).fetchone()["c"] == 0

    def test_delete_borrower_history_is_scoped(self, admin_client, db):
        """Only the deleted borrower's rows go — a co-borrower on the same item stays."""
        item_id = _insert_item(db, title="Shared Book", isbn="9780000001023")
        a_id = _insert_borrower(db, "Aaron")
        b_id = _insert_borrower(db, "Bianca")
        for borrower_id in (a_id, b_id):
            db.execute(
                "INSERT INTO checkouts (item_id, borrower_id, checked_out, checked_in) "
                "VALUES (?, ?, datetime('now'), datetime('now'))",
                (item_id, borrower_id),
            )
        db.commit()
        resp = admin_client.post(f"/api/borrowers/{a_id}/delete", follow_redirects=False)
        assert resp.status_code == 303
        with get_db() as check_db:
            assert check_db.execute("SELECT id FROM borrowers WHERE id = ?", (a_id,)).fetchone() is None
            assert check_db.execute("SELECT id FROM borrowers WHERE id = ?", (b_id,)).fetchone() is not None
            assert check_db.execute(
                "SELECT COUNT(*) as c FROM checkouts WHERE borrower_id = ?", (a_id,)
            ).fetchone()["c"] == 0
            assert check_db.execute(
                "SELECT COUNT(*) as c FROM checkouts WHERE borrower_id = ?", (b_id,)
            ).fetchone()["c"] == 1

    def test_delete_borrower_guard_reads_under_write_lock(self, admin_client, db, monkeypatch):
        """G18: the active-loan guard must be read while holding the write lock.

        Without `BEGIN IMMEDIATE` first, sqlite3 opens no transaction for the
        guard SELECT, so another connection could commit a checkout between
        the read and the DELETE and have it destroyed as "history". Probe
        from inside the route: at the moment the guard runs, a competing
        writer must already be locked out.
        """
        import sqlite3

        import app.config
        import app.routers.checkouts as checkouts_mod

        bid = _insert_borrower(db, "Frida")
        _insert_item(db, title="Lockable", isbn="9780000001030")
        db.commit()

        probe_results = []
        real_get_db = checkouts_mod.get_db

        class LockProbingConnection:
            """Passes everything through, but probes the lock at guard time."""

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
                        probe_results.append("acquired")
                        rival.rollback()
                    except sqlite3.OperationalError as exc:
                        probe_results.append(f"locked: {exc}")
                    finally:
                        rival.close()
                return result

        @contextmanager
        def probing_get_db():
            with real_get_db() as conn:
                yield LockProbingConnection(conn)

        monkeypatch.setattr(checkouts_mod, "get_db", probing_get_db)
        resp = admin_client.post(f"/api/borrowers/{bid}/delete", follow_redirects=False)
        assert resp.status_code == 303

        assert probe_results, "guard query never ran — the probe did not fire"
        assert probe_results[0].startswith("locked"), (
            "a rival writer could take the write lock while the guard was being "
            f"read (got {probe_results[0]!r}) — the route is missing its "
            "BEGIN IMMEDIATE, or takes it after the guard SELECT (G18)"
        )

    def test_delete_borrower_rolls_back_on_failure(self, admin_client, db, monkeypatch):
        """The checkout delete must not commit unless the borrower delete does."""
        import app.routers.checkouts as checkouts_mod

        bid = _insert_borrower(db, "Gus")
        item_id = _insert_item(db, title="Rollback Book", isbn="9780000001047")
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out, checked_in) "
            "VALUES (?, ?, datetime('now'), datetime('now'))",
            (item_id, bid),
        )
        db.commit()

        real_get_db = checkouts_mod.get_db

        class FailingBorrowerDelete:
            def __init__(self, conn):
                self._conn = conn

            def __getattr__(self, name):
                return getattr(self._conn, name)

            def execute(self, sql, *args, **kwargs):
                if "DELETE FROM borrowers" in sql:
                    raise RuntimeError("boom")
                return self._conn.execute(sql, *args, **kwargs)

        @contextmanager
        def failing_get_db():
            with real_get_db() as conn:
                yield FailingBorrowerDelete(conn)

        monkeypatch.setattr(checkouts_mod, "get_db", failing_get_db)
        with pytest.raises(RuntimeError):
            admin_client.post(f"/api/borrowers/{bid}/delete", follow_redirects=False)

        with get_db() as check_db:
            assert check_db.execute(
                "SELECT COUNT(*) as c FROM checkouts WHERE borrower_id = ?", (bid,)
            ).fetchone()["c"] == 1, "checkout delete committed without the borrower delete"
            assert check_db.execute("SELECT id FROM borrowers WHERE id = ?", (bid,)).fetchone() is not None

    def test_borrower_requires_admin(self, editor_client):
        resp = editor_client.post("/api/borrowers", data={"name": "Hacker"}, follow_redirects=False)
        assert resp.status_code in (303, 401, 403)


class TestCheckout:
    def test_checkout_item(self, admin_client, db):
        item_id = _insert_item(db, title="Checkout Book", isbn="9780000001108")
        bid = _insert_borrower(db, "Eve")
        db.commit()
        resp = admin_client.post(f"/api/items/{item_id}/checkout", data={
            "borrower_id": str(bid),
            "due_days": "14",
            "notes": "Be careful",
        }, follow_redirects=False)
        assert resp.status_code == 303

        with get_db() as check_db:
            checkout = check_db.execute(
                "SELECT * FROM checkouts WHERE item_id = ? AND checked_in IS NULL", (item_id,)
            ).fetchone()
        assert checkout is not None
        assert checkout["borrower_id"] == bid
        assert checkout["due_date"] is not None
        assert checkout["notes"] == "Be careful"

    def test_the_loan_records_its_lender_until_the_lender_is_deleted(self, admin_client, admin_user, db):
        """T12 (D19): the item page's loan stamps `lent_by` with the request
        user; deleting that user keeps the loan and forgets the lender."""
        item_id = _insert_item(db, title="Lent Book", isbn="9780000001122")
        bid = _insert_borrower(db, "Lena")
        db.commit()
        admin_client.post(f"/api/items/{item_id}/checkout", data={"borrower_id": str(bid), "due_days": "14"},
                          follow_redirects=False)

        with get_db() as conn:
            assert conn.execute("SELECT lent_by FROM checkouts WHERE item_id = ?",
                                (item_id,)).fetchone()["lent_by"] == admin_user["id"]
        with get_db() as conn:
            conn.execute("DELETE FROM users WHERE id = ?", (admin_user["id"],))
        with get_db() as conn:
            row = conn.execute("SELECT lent_by, borrower_id FROM checkouts WHERE item_id = ?",
                               (item_id,)).fetchone()
        assert row is not None and row["borrower_id"] == bid
        assert row["lent_by"] is None

    def test_checkout_already_checked_out(self, admin_client, db):
        item_id = _insert_item(db, title="Already Out", isbn="9780000001115")
        bid = _insert_borrower(db, "Frank")
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out) VALUES (?, ?, datetime('now'))",
            (item_id, bid),
        )
        db.commit()
        resp = admin_client.post(f"/api/items/{item_id}/checkout", data={
            "borrower_id": str(bid), "due_days": "14",
        })
        assert resp.json()["ok"] is False
        assert "Already checked out" in resp.json()["message"]


class TestCheckin:
    def test_checkin_item(self, admin_client, db):
        item_id = _insert_item(db, title="Return Book", isbn="9780000001207")
        bid = _insert_borrower(db, "Grace")
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out) VALUES (?, ?, datetime('now'))",
            (item_id, bid),
        )
        db.commit()
        with get_db() as check_db:
            checkout = check_db.execute(
                "SELECT id FROM checkouts WHERE item_id = ? AND checked_in IS NULL", (item_id,)
            ).fetchone()
        resp = admin_client.post(f"/api/checkouts/{checkout['id']}/checkin", follow_redirects=False)
        assert resp.status_code == 303

        with get_db() as check_db:
            row = check_db.execute("SELECT checked_in FROM checkouts WHERE id = ?", (checkout["id"],)).fetchone()
        assert row["checked_in"] is not None

    def test_checkin_nonexistent(self, admin_client):
        resp = admin_client.post("/api/checkouts/99999/checkin")
        assert resp.json()["ok"] is False


class TestOverdue:
    def test_overdue_list_empty(self, admin_client):
        resp = admin_client.get("/api/checkouts/overdue")
        assert resp.status_code == 200
        assert resp.json() == []

    def test_overdue_list_with_overdue_items(self, admin_client, db):
        item_id = _insert_item(db, title="Overdue Book", isbn="9780000001306")
        bid = _insert_borrower(db, "Hank")
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out, due_date) VALUES (?, ?, datetime('now', '-30 days'), date('now', '-1 day'))",
            (item_id, bid),
        )
        db.commit()
        resp = admin_client.get("/api/checkouts/overdue")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["title"] == "Overdue Book"
        assert data[0]["borrower_name"] == "Hank"


@pytest.fixture
def clock_in_utc():
    """The process clock moved to UTC, so the local day is the UTC day. Restored after."""
    old = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()


class TestOpenLoans:
    @staticmethod
    def _loan(db, item_id, bid, out="-1 days", due=None, checked_in=None):
        return db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out, due_date, checked_in) "
            f"VALUES (?, ?, datetime('now', '{out}'), "
            + ("date('now', ?)" if due else "NULL")
            + ", "
            + ("datetime('now')" if checked_in else "NULL")
            + ")",
            (item_id, bid) + ((due,) if due else ()),
        ).lastrowid

    def test_only_open_loans(self, db):
        from app.routers.checkouts import get_open_loans

        bid = _insert_borrower(db, "Ida")
        a = _insert_item(db, title="A", isbn="9780000002001")
        b = _insert_item(db, title="B", isbn="9780000002002")
        open_id = self._loan(db, a, bid)
        self._loan(db, b, bid, checked_in=True)
        db.commit()
        rows = get_open_loans(db)
        assert [r["id"] for r in rows] == [open_id]
        assert rows[0]["title"] == "A"
        assert rows[0]["borrower_name"] == "Ida"
        assert rows[0]["item_id"] == a

    def test_overdue_flag(self, db):
        from app.routers.checkouts import get_open_loans

        bid = _insert_borrower(db, "Jo")
        ids = {}
        for n, (key, out, due) in enumerate([
            ("past_due", "-30 days", "-1 days"),
            ("future_due", "-30 days", "+5 days"),
            ("old_nodue", "-60 days", None),
            ("new_nodue", "-1 days", None),
        ]):
            it = _insert_item(db, title=key, isbn=f"978000000210{n}")
            ids[key] = self._loan(db, it, bid, out=out, due=due)
        db.commit()
        flags = {r["id"]: r["overdue"] for r in get_open_loans(db)}
        assert flags[ids["past_due"]] is True
        assert flags[ids["future_due"]] is False
        assert flags[ids["old_nodue"]] is True
        assert flags[ids["new_nodue"]] is False

    def test_a_loan_is_overdue_from_the_day_after_its_due_date(self, db, clock_in_utc):
        """Due yesterday is overdue; due today or tomorrow is not.

        The process clock is held to UTC, where the local day and the UTC day
        are the same. In another zone they differ for some hours of each day,
        and this test would fail then if OVERDUE_CONDITION read the UTC one.
        """
        from app.routers.checkouts import count_overdue, get_open_loans, get_overdue_loans

        bid = _insert_borrower(db, "Kay")
        ids = {}
        for n, (key, shift) in enumerate([
            ("yesterday", "-1 days"), ("today", "+0 days"), ("tomorrow", "+1 days"),
        ]):
            due = db.execute("SELECT date('now', 'localtime', ?)", (shift,)).fetchone()[0]
            it = _insert_item(db, title=f"Due {key}", isbn=f"978000000215{n}")
            ids[key] = db.execute(
                "INSERT INTO checkouts (item_id, borrower_id, checked_out, due_date) "
                "VALUES (?, ?, datetime('now', '-10 days'), ?)", (it, bid, due),
            ).lastrowid
        db.commit()

        flags = {r["id"]: r["overdue"] for r in get_open_loans(db)}
        assert {key: flags[loan] for key, loan in ids.items()} == {
            "yesterday": True, "today": False, "tomorrow": False}
        assert [r["id"] for r in get_overdue_loans(db)] == [ids["yesterday"]]
        assert count_overdue(db) == 1

    def test_setting_zero_disables_no_due_fallback(self, db):
        from app.routers.checkouts import get_open_loans

        bid = _insert_borrower(db, "Kim")
        it = _insert_item(db, title="Old", isbn="9780000002201")
        lid = self._loan(db, it, bid, out="-400 days")
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('lending_overdue_days', '0')")
        db.commit()
        assert {r["id"]: r["overdue"] for r in get_open_loans(db)}[lid] is False

    def test_overdue_at_a_moment(self, db):
        """Each branch: overdue at a later moment, not at an earlier one, and
        at this moment the same loans as `count_overdue`."""
        from app.routers.checkouts import (OVERDUE_AT_CONDITION, count_overdue,
                                           get_overdue_days, get_overdue_loans)

        bid = _insert_borrower(db, "Kit")
        ids = {}
        for n, (key, out, due) in enumerate([
            ("due", "-10 days", "-3 days"), ("window", "-30 days", None), ("fine", "-1 days", None),
        ]):
            it = _insert_item(db, title=key, isbn=f"978000000225{n}")
            ids[key] = self._loan(db, it, bid, out=out, due=due)
        self._loan(db, it, bid, out="-90 days", checked_in=True)
        db.commit()

        def at(shift):
            moment = db.execute("SELECT strftime('%Y-%m-%d %H:%M:%f', 'now', ?)", (shift,)).fetchone()[0]
            return {r[0] for r in db.execute(
                f"SELECT c.id FROM checkouts_live c WHERE {OVERDUE_AT_CONDITION}",
                (moment, moment, get_overdue_days(db)))}

        assert at("-5 days") == set()
        assert at("+0 days") == {ids["due"], ids["window"]} == {r["id"] for r in get_overdue_loans(db)}
        assert count_overdue(db) == 2
        assert at("+40 days") == set(ids.values())

    def test_overdue_subset_matches_overdue_loans(self, db):
        from app.routers.checkouts import get_open_loans, get_overdue_loans

        bid = _insert_borrower(db, "Lee")
        for n, (out, due) in enumerate([
            ("-30 days", "-1 days"), ("-30 days", "+5 days"),
            ("-60 days", None), ("-1 days", None),
        ]):
            it = _insert_item(db, title=f"T{n}", isbn=f"978000000230{n}")
            self._loan(db, it, bid, out=out, due=due)
        db.commit()
        subset = {r["id"] for r in get_open_loans(db) if r["overdue"]}
        assert subset
        assert subset == {r["id"] for r in get_overdue_loans(db)}

    def test_trashed_item_absent(self, db):
        from app.routers.checkouts import get_open_loans
        from app.services.item_write import trash_item

        bid = _insert_borrower(db, "Mo")
        keep = _insert_item(db, title="Keep", isbn="9780000002401")
        gone = _insert_item(db, title="Gone", isbn="9780000002402")
        keep_loan = self._loan(db, keep, bid)
        self._loan(db, gone, bid)
        trash_item(db, gone)
        db.commit()
        assert [r["id"] for r in get_open_loans(db)] == [keep_loan]

    def test_order_is_checked_out_then_id(self, db):
        from app.routers.checkouts import get_open_loans

        bid = _insert_borrower(db, "Ned")
        a = _insert_item(db, title="A", isbn="9780000002501")
        b = _insert_item(db, title="B", isbn="9780000002502")
        c = _insert_item(db, title="C", isbn="9780000002503")
        db.execute("INSERT INTO checkouts (item_id, borrower_id, checked_out) VALUES (?, ?, '2024-03-01 00:00:00')", (a, bid))
        db.execute("INSERT INTO checkouts (item_id, borrower_id, checked_out) VALUES (?, ?, '2024-01-01 00:00:00')", (b, bid))
        db.execute("INSERT INTO checkouts (item_id, borrower_id, checked_out) VALUES (?, ?, '2024-01-01 00:00:00')", (c, bid))
        db.commit()
        rows = get_open_loans(db)
        assert [r["title"] for r in rows] == ["B", "C", "A"]
        assert rows[0]["id"] < rows[1]["id"]
