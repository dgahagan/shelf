"""The connection scope's `sees_private` fact (row 14d, impl plan T1, R1).

`open_scope` writes it once, at open, from the ambient context. Every test
opens its connection through `get_db()` *inside* the scope it means (G174).
"""

import sqlite3

import pytest

from app import household
from app.database import get_db
from tests.conftest import _create_user


def _sees_private() -> int:
    """`sees_private` on a fresh connection opened in the current context."""
    with get_db() as conn:
        return conn.execute(f"SELECT {household.SEES_PRIVATE_SQL}").fetchone()[0]


@pytest.mark.parametrize("gate_role, expected", [("admin", 1), ("editor", 1), ("viewer", 0)])
def test_a_member_sees_private_by_role(gate_role, expected):
    """owner -> 1, member -> 1, viewer -> 0."""
    user = _create_user("u", "password123", "U", gate_role)
    with household.household_scope(1), household.user_scope(user["id"]):
        assert _sees_private() == expected


def test_a_user_who_is_not_a_member_of_the_scoped_library_reads_0():
    owner = _create_user("owner", "password123", "Owner", "admin")
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    with household.household_scope(2), household.user_scope(owner["id"]):
        assert _sees_private() == 0


def test_no_user_reads_1():
    with household.household_scope(1), household.user_scope(None):
        assert _sees_private() == 1


def test_public_scope_with_no_user_reads_0():
    with household.household_scope(1), household.user_scope(None), household.public_scope():
        assert _sees_private() == 0


def test_public_scope_with_an_owner_in_scope_reads_0():
    owner = _create_user("owner", "password123", "Owner", "admin")
    with household.household_scope(1), household.user_scope(owner["id"]), household.public_scope():
        assert _sees_private() == 0


def test_public_scope_is_restored_on_exit():
    with household.public_scope():
        assert household.current_public.get() is True
    assert household.current_public.get() is False


def test_the_role_is_read_once_when_the_connection_opens():
    """A role change applies to the next connection, not to one already open."""
    member = _create_user("member", "password123", "Member", "editor")
    with household.household_scope(1), household.user_scope(member["id"]):
        with get_db() as first:
            assert first.execute(f"SELECT {household.SEES_PRIVATE_SQL}").fetchone()[0] == 1
            with get_db() as second:
                second.execute(
                    "UPDATE household_members SET role = 'viewer' "
                    "WHERE household_id = 1 AND user_id = ?", (member["id"],)
                )
            assert first.execute(f"SELECT {household.SEES_PRIVATE_SQL}").fetchone()[0] == 1
        assert _sees_private() == 0


def test_a_missing_members_table_fails_closed():
    owner = _create_user("owner", "password123", "Owner", "admin")
    with get_db() as db:
        db.execute("DROP TABLE household_members")
    with household.household_scope(1), household.user_scope(owner["id"]):
        assert _sees_private() == 0


def test_any_other_lookup_error_propagates():
    """Only `no such table` reads 0; nothing else is swallowed (triage claude-R3)."""
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE household_members (household_id INTEGER, user_id INTEGER)")
    with pytest.raises(sqlite3.OperationalError, match="no such column"):
        household._sees_private(conn, 1, 5)
    conn.close()


def test_set_scope_reads_1():
    with household.household_scope(None), household.user_scope(7):
        with get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            household.set_scope(conn, 6)
            assert conn.execute(f"SELECT {household.SEES_PRIVATE_SQL}").fetchone()[0] == 1
            conn.rollback()


# --- Through the request path: an API token is viewer-capped (R1) -----------


@pytest.fixture
def scope_log(monkeypatch):
    """Every `(user_id, sees_private)` row a request's connections open with."""
    seen: list[tuple] = []
    original = household.open_scope

    def recording(conn):
        original(conn)
        seen.extend(tuple(r) for r in conn.execute("SELECT user_id, sees_private FROM temp._scope"))

    monkeypatch.setattr(household, "open_scope", recording)
    return seen


def _owner_rows(seen, owner_id):
    rows = [sp for uid, sp in seen if uid == owner_id]
    assert rows, "the request opened no connection with the owner in scope"
    return rows


def test_an_owners_token_reads_no_private_items_then_their_session_does(
    client, admin_user, db, scope_log
):
    """The token's connections read 0; the owner's next session request reads 1."""
    from app.auth import create_token
    from app.services import api_tokens

    created = api_tokens.create(db, admin_user["id"], "script", household_id=1)
    db.execute("COMMIT")
    client.cookies.clear()

    resp = client.get("/api/v1/items", headers={"Authorization": f"Bearer {created['token']}"})
    assert resp.status_code == 200
    assert set(_owner_rows(scope_log, admin_user["id"])) == {0}

    scope_log.clear()
    client.cookies.set("access_token", create_token(
        admin_user["id"], admin_user["username"], admin_user["role"], admin_user["display_name"]))
    resp = client.get("/api/v1/items")
    assert resp.status_code == 200
    assert set(_owner_rows(scope_log, admin_user["id"])) == {1}


def test_an_ambient_public_scope_never_reaches_a_session_request(admin_client, admin_user, scope_log):
    """AuthMiddleware clears `current_public` with the other two values."""
    with household.public_scope():
        resp = admin_client.get("/api/v1/items")
    assert resp.status_code == 200
    assert set(_owner_rows(scope_log, admin_user["id"])) == {1}
