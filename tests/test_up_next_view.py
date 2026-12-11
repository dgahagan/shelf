"""The queue seam: `user_up_next_live` (Up Next, T1).

The view shows the scope user's own queue rows, on items of the scope
household that are not trashed and that the connection may see
(`household.visible_sql`). With no user in scope it is empty (G187).

Every read enters its scopes *around* `get_db()`, because the scope is fixed
when the connection opens (G174). Every seed names its library explicitly
(G200), and is committed before the first read.
"""

import pytest

from app import household
from app.database import get_db
from tests.conftest import _add_member, _create_user, _insert_item


def _queue_row(db, user_id, item_id, position):
    db.execute(
        "INSERT INTO user_up_next (user_id, item_id, position) VALUES (?, ?, ?)",
        (user_id, item_id, position),
    )


@pytest.fixture
def world():
    """Library 1 with an owner, a member and a viewer, and library 2 whose
    owner is also the owner of library 1. Each user queues a shown item; the
    owner also a trashed item, a private item and library 2's item; the
    viewer the private item."""
    owner = _create_user("owner", "password123", "Owner", "admin")["id"]
    member = _create_user("member", "password123", "Member", "editor")["id"]
    viewer = _create_user("viewer", "password123", "Viewer", "viewer")["id"]
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, owner, household_id=2, role="owner")
        items = {
            "shown": _insert_item(db, title="Shown", isbn="9780000000101", household_id=1),
            "trashed": _insert_item(db, title="Trashed", isbn="9780000000202",
                                    household_id=1, deleted_at="2026-12-01T00:00:00"),
            "private": _insert_item(db, title="Private", isbn="9780000000303",
                                    household_id=1, visibility="private"),
            "elsewhere": _insert_item(db, title="Elsewhere", isbn="9780000000404",
                                      household_id=2),
        }
        for position, (user, key) in enumerate((
            (owner, "shown"), (owner, "trashed"), (owner, "private"),
            (owner, "elsewhere"), (member, "shown"), (viewer, "shown"),
            (viewer, "private"),
        ), start=1):
            _queue_row(db, user, items[key], position)
        db.commit()
    return {"owner": owner, "member": member, "viewer": viewer, **items}


def _visible(household_id, user_id, public=False):
    """The (user, item) pairs `user_up_next_live` shows to this scope."""
    with household.household_scope(household_id), household.user_scope(user_id):
        if public:
            with household.public_scope(), get_db() as db:
                return sorted(tuple(r) for r in db.execute(
                    "SELECT user_id, item_id FROM user_up_next_live"))
        with get_db() as db:
            return sorted(tuple(r) for r in db.execute(
                "SELECT user_id, item_id FROM user_up_next_live"))


def test_the_seed_holds_seven_rows(world):
    """Guards every exclusion below against an empty seed (G108)."""
    with household.household_scope(None), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM user_up_next").fetchone()[0] == 7


def test_the_owner_sees_their_own_live_visible_rows_here(world):
    """The control for every exclusion below: shown and private appear."""
    o = world["owner"]
    assert _visible(1, o) == sorted([(o, world["shown"]), (o, world["private"])])


def test_one_members_queue_is_invisible_to_another(world):
    assert _visible(1, world["member"]) == [(world["member"], world["shown"])]


def test_no_user_sees_nothing(world):
    """`sees_private` is 1 with no user; the view is still empty (G187)."""
    assert _visible(1, None) == []
    assert _visible(1, None, public=True) == []


def test_no_household_sees_nothing(world):
    assert _visible(None, world["owner"]) == []


def test_a_trashed_item_is_hidden(world):
    assert (world["owner"], world["trashed"]) not in _visible(1, world["owner"])


def test_a_private_item_the_user_cannot_see_is_hidden(world):
    """A viewer sees only their own shown row here: the private item is out
    of reach even though they queued it."""
    assert _visible(1, world["viewer"]) == [(world["viewer"], world["shown"])]
    assert (world["owner"], world["private"]) not in _visible(
        1, world["owner"], public=True)


def test_another_librarys_rows_are_hidden(world):
    assert (world["owner"], world["elsewhere"]) not in _visible(1, world["owner"])
    assert _visible(2, world["owner"]) == [(world["owner"], world["elsewhere"])]
