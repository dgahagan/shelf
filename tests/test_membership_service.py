"""The membership service and its per-scope guards (Households 2a, T5)."""

import pytest

from app import household
from app.auth import TOKEN_VERSION_HIGH_WATER
from app.database import get_db
from app.services import membership
from tests.conftest import _create_user


def _tx(fn, *args, **kwargs):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        return fn(db, *args, **kwargs)


def _role(user_id, household_id):
    with get_db() as db:
        row = db.execute("SELECT role FROM household_members WHERE household_id = ? AND user_id = ?",
                         (household_id, user_id)).fetchone()
    return row[0] if row else None


def _legacy(user_id):
    with get_db() as db:
        return db.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()[0]


@pytest.fixture
def library2():
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    return 2


@pytest.fixture
def owner():
    return _create_user("own1", "password123", "Owner One", "admin")


@pytest.fixture
def editor():
    return _create_user("ed1", "password123", "Editor One", "editor")


# --- transactions ------------------------------------------------------------

@pytest.mark.parametrize("call", [
    lambda db, u: membership.add_member(db, 1, u, "viewer"),
    lambda db, u: membership.set_role(db, 1, u, "viewer"),
    lambda db, u: membership.remove_member(db, 1, u),
    lambda db, u: membership.set_server_admin(db, u, False),
    lambda db, u: membership.delete_user(db, u, high_water_key=TOKEN_VERSION_HIGH_WATER),
    lambda db, u: membership.create_household(db, "X"),
    lambda db, u: membership.is_current_member_library(db, "1"),
])
def test_a_guarded_call_outside_a_transaction_raises(editor, call):
    with get_db() as db:
        with pytest.raises(RuntimeError, match="BEGIN IMMEDIATE"):
            call(db, editor["id"])


# --- this library, and still a member of it ----------------------------------

def _is_current(user_id, posted, household_id=1):
    with household.household_scope(household_id), household.user_scope(user_id):
        return _tx(membership.is_current_member_library, posted)


def test_a_member_posting_this_library_is_current(editor):
    assert _is_current(editor["id"], "1") is True


@pytest.mark.parametrize("posted", ["2", "", " 1", "01", "abc"])
def test_any_other_posted_library_is_not_current(library2, editor, posted):
    _tx(membership.add_member, library2, editor["id"], "viewer")
    assert _is_current(editor["id"], posted) is False


def test_a_user_who_is_not_a_member_is_not_current(library2, editor):
    assert _is_current(editor["id"], "2", household_id=library2) is False


def test_a_connection_with_no_user_is_not_current(owner):
    assert _is_current(None, "1") is False


# --- the last-owner guard, per library --------------------------------------

def test_the_last_owner_cannot_be_demoted(owner):
    with pytest.raises(membership.LastOwner):
        _tx(membership.set_role, 1, owner["id"], "member")
    assert _role(owner["id"], 1) == "owner"


def test_the_last_owner_cannot_be_removed(owner):
    with pytest.raises(membership.LastOwner):
        _tx(membership.remove_member, 1, owner["id"])
    assert _role(owner["id"], 1) == "owner"


def test_the_owner_count_is_per_library(library2, owner):
    others = [_create_user(f"o{i}", "password123", f"O{i}", "admin") for i in range(2)]
    assert sum(1 for u in [owner, *others] if _role(u["id"], 1) == "owner") == 3
    _tx(membership.add_member, library2, owner["id"], "owner")
    with pytest.raises(membership.LastOwner) as info:
        _tx(membership.set_role, library2, owner["id"], "viewer")
    assert info.value.household_id == library2
    # Library 1 has three owners, so the same demotion there is fine.
    _tx(membership.set_role, 1, owner["id"], "member")
    assert _role(owner["id"], 1) == "member"


def test_a_second_owner_can_be_demoted(owner, editor):
    _tx(membership.set_role, 1, editor["id"], "owner")
    _tx(membership.set_role, 1, owner["id"], "viewer")
    assert (_role(owner["id"], 1), _role(editor["id"], 1)) == ("viewer", "owner")


# --- the last-server-admin guard --------------------------------------------

def test_the_last_server_admin_keeps_the_flag(owner):
    with get_db() as db:
        db.execute("UPDATE users SET is_server_admin = 0 WHERE id != ?", (owner["id"],))
    with pytest.raises(membership.LastServerAdmin):
        _tx(membership.set_server_admin, owner["id"], False)


def test_a_second_server_admin_can_lose_the_flag(owner, editor):
    _tx(membership.set_server_admin, editor["id"], True)
    _tx(membership.set_server_admin, owner["id"], False)
    with get_db() as db:
        assert db.execute("SELECT is_server_admin FROM users WHERE id = ?", (owner["id"],)).fetchone()[0] == 0


# --- deleting an account -----------------------------------------------------

def test_deleting_the_last_owner_of_any_library_is_refused_and_names_it(library2, owner, editor):
    _tx(membership.add_member, library2, editor["id"], "owner")
    with pytest.raises(membership.LastOwner) as info:
        _tx(membership.delete_user, editor["id"], high_water_key=TOKEN_VERSION_HIGH_WATER)
    assert (info.value.household_id, info.value.household_name) == (library2, "Second")


def test_deleting_the_last_server_admin_is_refused(owner):
    with get_db() as db:
        db.execute("UPDATE users SET is_server_admin = 0 WHERE id != ?", (owner["id"],))
    with pytest.raises(membership.LastServerAdmin):
        _tx(membership.delete_user, owner["id"], high_water_key=TOKEN_VERSION_HIGH_WATER)


def test_deleting_a_member_removes_every_membership(library2, owner, editor):
    _tx(membership.add_member, library2, editor["id"], "viewer")
    _tx(membership.delete_user, editor["id"], high_water_key=TOKEN_VERSION_HIGH_WATER)
    with get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM household_members WHERE user_id = ?",
                          (editor["id"],)).fetchone()[0] == 0


# --- the legacy mirror -------------------------------------------------------

def test_users_role_follows_the_lowest_membership(library2, editor):
    assert _legacy(editor["id"]) == "editor"
    _tx(membership.add_member, library2, editor["id"], "owner")
    assert _legacy(editor["id"]) == "editor"   # library 1 is still the lowest
    _tx(membership.set_role, 1, editor["id"], "viewer")
    assert _legacy(editor["id"]) == "viewer"
    _tx(membership.remove_member, 1, editor["id"])
    assert _legacy(editor["id"]) == "admin"    # now library 2, as owner


def test_add_member_refuses_a_duplicate_and_unknown_role(editor):
    with pytest.raises(membership.AlreadyMember):
        _tx(membership.add_member, 1, editor["id"], "viewer")
    with pytest.raises(ValueError):
        _tx(membership.set_role, 1, editor["id"], "admin")


def test_members_lists_owners_first(owner, editor):
    with get_db() as db:
        rows = membership.members(db, 1)
    assert [r["role"] for r in rows][:1] == ["owner"]
    assert {r["id"] for r in rows} >= {owner["id"], editor["id"]}
