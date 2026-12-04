"""The cross-library read seam (`app/services/cross_library.py`).

Helper level: the rules every cross-library surface inherits. Libraries 2 and
3 are seeded on an unscoped connection and committed before the helper opens
its own (G48). The user dict is what `auth.resolve_memberships` builds, plus
the user's id, as AuthMiddleware hands it to a route.
"""

import logging

import pytest

from app import household
from app.auth import resolve_memberships
from app.database import get_db
from app.services import cross_library
from tests.conftest import _add_member, _create_user, _insert_item


def _titles(db):
    return [r["title"] for r in db.execute("SELECT title FROM items_live ORDER BY title")]


def _seed(user_id, *, role_in_2="member", in_3=False):
    """Libraries 2 and 3 with a public, a private and a trashed item each."""
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second'), (3, 'Third')")
        if role_in_2:
            _add_member(db, user_id, household_id=2, role=role_in_2)
        if in_3:
            _add_member(db, user_id, household_id=3, role="member")
        _insert_item(db, title="Home One", isbn="9780000000019", household_id=1)
        for hid, word in ((2, "Two"), (3, "Three")):
            _insert_item(db, title=f"Shared {word}", isbn=f"978000000{hid}001", household_id=hid)
            _insert_item(db, title=f"Private {word}", isbn=f"978000000{hid}002", household_id=hid,
                         visibility="private")
            _insert_item(db, title=f"Trashed {word}", isbn=f"978000000{hid}003", household_id=hid,
                         deleted_at="2026-01-01 00:00:00")


def _user(user_id, active=1):
    with household.household_scope(None), get_db() as db:
        return {"id": user_id, **resolve_memberships(db, user_id, active)}


@pytest.fixture
def owner():
    """Owner of library 1 and a server admin (`_create_user` with "admin")."""
    return _create_user("dana", "password123", "Dana", "admin")


def test_only_the_users_memberships_are_read(owner):
    _seed(owner["id"])
    pairs = cross_library.find(_user(owner["id"]), _titles)
    assert [lib["id"] for lib, _ in pairs] == [2]
    assert all("Three" not in t for _, rows in pairs for t in rows)


def test_other_libraries_excludes_the_active_one_in_id_order(owner):
    _seed(owner["id"], in_3=True)
    assert [lib["id"] for lib in cross_library.other_libraries(_user(owner["id"], active=2))] == [1, 3]
    assert cross_library.other_libraries(None) == []
    assert cross_library.other_libraries({"id": owner["id"], "household_id": 1}) == []


@pytest.mark.parametrize("role", ["owner", "member", "viewer"])
def test_a_private_item_never_crosses_at_any_role(owner, role):
    _seed(owner["id"], role_in_2=role)
    [(lib, rows)] = cross_library.find(_user(owner["id"]), _titles)
    assert lib["id"] == 2 and lib["role"] == role
    assert "Shared Two" in rows  # the read is not vacuous
    assert "Private Two" not in rows


def test_a_trashed_item_never_crosses(owner):
    _seed(owner["id"])
    [(_, rows)] = cross_library.find(_user(owner["id"]), _titles)
    assert rows == ["Shared Two"]


def test_a_left_library_reads_nothing(owner):
    _seed(owner["id"])
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE household_id = 2 AND user_id = ?",
                   (owner["id"],))
    assert cross_library.find(_user(owner["id"]), _titles) == []


def test_a_public_request_reads_nothing_and_never_calls_fn(owner):
    _seed(owner["id"])
    user = _user(owner["id"])
    calls = []

    def fn(db):
        calls.append(household.scope_id(db))
        return _titles(db)

    with household.public_scope():
        assert cross_library.find(user, fn) == []
    assert calls == []
    assert cross_library.find(None, fn) == []
    assert calls == []


@pytest.mark.parametrize("active,expected", [(1, [2, 3]), (2, [1, 3])])
def test_fn_runs_once_per_other_library_on_its_own_scope(owner, active, expected):
    _seed(owner["id"], in_3=True)
    seen = []

    def fn(db):
        seen.append(household.scope_id(db))
        return _titles(db)

    pairs = cross_library.find(_user(owner["id"], active=active), fn)
    assert seen == expected
    assert [lib["id"] for lib, _ in pairs] == expected


def test_the_scopes_are_restored_after_the_call(owner):
    _seed(owner["id"])
    user = _user(owner["id"])
    before = (household.current_household.get(), household.current_user.get(),
              household.current_public.get())
    assert cross_library.find(user, _titles)
    assert (household.current_household.get(), household.current_user.get(),
            household.current_public.get()) == before


def _counts():
    with household.household_scope(None), get_db() as db:
        return (db.execute("SELECT COUNT(*) FROM scan_log").fetchone()[0],
                db.execute("SELECT COUNT(*) FROM log_entries").fetchone()[0])


def test_nothing_is_written(owner, caplog):
    caplog.set_level(logging.INFO, logger="app")  # G170: else an INFO write is invisible
    _seed(owner["id"], in_3=True)
    user = _user(owner["id"])
    before = _counts()
    assert len(cross_library.find(user, _titles)) == 2
    assert _counts() == before
    # The log half of "nothing is written": no record from the module at any level.
    assert not [r for r in caplog.records if r.name.startswith("app.services.cross_library")]


# ---- each_library: every membership, the active one included (borrow requests T3)


def _seed_three(user_id):
    """Owner of 1, viewer of 2, member of 3; each library holds a private item."""
    _seed(user_id, role_in_2="viewer", in_3=True)
    with household.household_scope(None), get_db() as db:
        _insert_item(db, title="Private One", isbn="9780000001002", household_id=1,
                     visibility="private")


def _scope_row(db):
    sees = db.execute("SELECT sees_private FROM temp._scope").fetchone()[0]
    return [(household.scope_id(db), sees, _titles(db))]


@pytest.mark.parametrize("active", [1, 2, 3])
def test_each_library_reads_every_membership_in_id_order(owner, active):
    _seed_three(owner["id"])
    user = _user(owner["id"], active=active)
    assert [h["role"] for h in user["households"]] == ["owner", "viewer", "member"]
    seen = []

    def fn(db):
        seen.append(household.scope_id(db))
        return _titles(db)

    pairs = cross_library.each_library(user, fn)
    assert seen == [1, 2, 3]
    assert active in seen
    assert [lib["id"] for lib, _ in pairs] == [1, 2, 3]


def test_each_library_never_sees_a_private_item_even_in_its_own_library(owner):
    _seed_three(owner["id"])
    pairs = cross_library.each_library(_user(owner["id"]), _scope_row)
    rows = {lib["id"]: row for lib, [row] in pairs}
    assert sorted(rows) == [1, 2, 3]
    for hid, (scope_id, sees_private, titles) in rows.items():
        assert scope_id == hid
        assert sees_private == 0
        assert titles  # the read is not vacuous
        assert not [t for t in titles if t.startswith("Private")]
    # The owner's own library: its public item is there, its private one is not.
    assert rows[1][2] == ["Home One"]


def test_each_library_drops_a_membership_removed_between_two_calls(owner):
    _seed_three(owner["id"])
    seen = []

    def fn(db):
        seen.append(household.scope_id(db))
        return _titles(db)

    assert [lib["id"] for lib, _ in cross_library.each_library(_user(owner["id"]), fn)] == [1, 2, 3]
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE household_id = 2 AND user_id = ?",
                   (owner["id"],))
    seen.clear()
    assert [lib["id"] for lib, _ in cross_library.each_library(_user(owner["id"]), fn)] == [1, 3]
    assert seen == [1, 3]


def test_each_library_leaves_out_a_library_with_no_rows(owner):
    _seed_three(owner["id"])
    pairs = cross_library.each_library(
        _user(owner["id"]), lambda db: [t for t in _titles(db) if "Three" in t])
    assert [lib["id"] for lib, _ in pairs] == [3]


def test_each_library_reads_nothing_for_a_public_request_or_no_user(owner):
    _seed_three(owner["id"])
    user = _user(owner["id"])
    calls = []

    def fn(db):
        calls.append(household.scope_id(db))
        return _titles(db)

    with household.public_scope():
        assert cross_library.each_library(user, fn) == []
    assert cross_library.each_library(None, fn) == []
    assert cross_library.each_library({}, fn) == []
    assert calls == []
    # The recorder works: the same fn is called once the guard does not apply.
    assert cross_library.each_library(user, fn)
    assert calls == [1, 2, 3]


def test_each_library_restores_the_scopes_and_writes_nothing(owner, caplog):
    caplog.set_level(logging.INFO, logger="app")  # G170
    _seed_three(owner["id"])
    user = _user(owner["id"])
    before_scope = (household.current_household.get(), household.current_user.get(),
                    household.current_public.get())
    before = _counts()
    assert len(cross_library.each_library(user, _titles)) == 3
    assert (household.current_household.get(), household.current_user.get(),
            household.current_public.get()) == before_scope
    assert _counts() == before
    assert not [r for r in caplog.records if r.name.startswith("app.services.cross_library")]
