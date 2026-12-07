"""The live-user re-check (app/live_user.py) and its first caller, share create.

The class: a route resolves its user, then writes that id into a column with
`REFERENCES users(id)`. A user deleted between the two must get the
expired-session answer, with nothing written and no 500 (design: gift
wishlists, "Writes that name a user deleted mid-request").
"""
import sqlite3

import pytest

from app import live_user
from tests.conftest import _create_user, signed_in


def _count(table):
    from app.database import get_db
    with get_db() as db:
        return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


class TestRequireLiveUser:
    def test_a_present_user_passes_and_leaves_the_write_lock_held(self, admin_user):
        from app.database import get_db
        with get_db() as db:
            assert not db.in_transaction
            live_user.require_live_user(db, admin_user["id"])
            # The helper took the lock itself: the caller's write that follows
            # is inside the transaction the re-read ran in (G18).
            assert db.in_transaction
            # ...and it is the *write* lock, not a deferred read transaction
            # (codex-M3): a rival writer cannot begin while it is held.
            from app import config
            rival = sqlite3.connect(str(config.DATABASE_PATH), timeout=0.1)
            try:
                with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                    rival.execute("BEGIN IMMEDIATE")
            finally:
                rival.close()

    def test_an_absent_user_raises_and_rolls_back_the_block(self, admin_user):
        from app.database import get_db
        before = _count("share_links")
        with pytest.raises(live_user.UserGone):
            with get_db() as db:
                # A write already made in this block (an implicit transaction).
                db.execute(
                    "INSERT INTO share_links (token, scope, household_id, created_by) "
                    "VALUES ('tok-rolled-back', 'wishlist', 1, ?)",
                    (admin_user["id"],),
                )
                live_user.require_live_user(db, 999_999)
        # Read on a new connection: the earlier write never committed.
        assert _count("share_links") == before
        with get_db() as db:
            assert db.execute(
                "SELECT 1 FROM share_links WHERE token = 'tok-rolled-back'").fetchone() is None

    def test_a_caller_that_already_holds_the_lock_gets_no_second_begin(self, admin_user):
        from app.database import get_db
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                live_user.require_live_user(db, admin_user["id"])
            except sqlite3.OperationalError as e:  # "cannot start a transaction within a transaction"
                pytest.fail(f"the helper began a second transaction: {e}")
            assert db.in_transaction


def _second_owner(name):
    """A second owner of library 1, so the fixture admin survives the deletion."""
    return _create_user(name, "password123", name.title(), "admin")


class TestShareCreateUserDeletedMidRequest:
    def test_form_post_answers_401_and_writes_nothing(self, client, admin_user, ghost_user):
        owner = _second_owner("owner2")
        signed_in(client, owner)
        ghost_user(owner)
        before = _count("share_links")
        # TestClient re-raises a server exception, so the call returning is
        # the "no 500" half of the contract.
        resp = client.post("/api/share", data={"scope": "wishlist", "label": "x"},
                           follow_redirects=False)
        assert resp.status_code == 401
        assert resp.text == "Unauthorized"
        assert _count("share_links") == before
        assert _count("users") == 1  # the owner really is gone; the admin remains

    def test_htmx_post_answers_401_with_the_login_redirect(self, client, admin_user, ghost_user):
        owner = _second_owner("owner3")
        signed_in(client, owner)
        ghost_user(owner)
        before = _count("share_links")
        resp = client.post("/api/share", data={"scope": "wishlist"},
                           headers={"HX-Request": "true"}, follow_redirects=False)
        assert resp.status_code == 401
        assert resp.headers.get("HX-Redirect") == "/login"
        assert _count("share_links") == before

    def test_without_the_deletion_the_link_names_its_creator(self, client, admin_user):
        owner = _second_owner("owner4")
        signed_in(client, owner)
        resp = client.post("/api/share", data={"scope": "wishlist"}, follow_redirects=False)
        assert resp.status_code == 303
        from app.database import get_db
        with get_db() as db:
            row = db.execute(
                "SELECT created_by FROM share_links ORDER BY id DESC LIMIT 1").fetchone()
        assert row["created_by"] == owner["id"]
