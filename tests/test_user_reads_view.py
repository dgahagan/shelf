"""The reads seam: `user_reads_live` (reading life, T1).

The view shows the scope user's own reads, on items of the scope household
that are not trashed and that the connection may see
(`household.visible_sql`). With no user in scope it is empty, so a share page
or a background connection reads no one's reads (G187).

Every read enters its scopes *around* `get_db()`, because the scope is fixed
when the connection opens (G174). Every seed names its library explicitly,
and is committed before the first read (G48).
"""

import pytest

from app import household
from app.database import get_db
from tests.conftest import _add_member, _create_user, _insert_item


def _read_row(db, user_id, item_id, outcome="finished"):
    return db.execute(
        "INSERT INTO user_reads (user_id, item_id, outcome) VALUES (?, ?, ?) RETURNING id",
        (user_id, item_id, outcome),
    ).fetchone()[0]


@pytest.fixture
def world():
    """Library 1 with an owner, a member and a viewer, and library 2 whose
    owner is also the owner of library 1. Each user holds reads on a shown
    item; the owner also on a trashed item and on a private item, the viewer
    on that private item, and the owner on library 2's item."""
    owner = _create_user("owner", "password123", "Owner", "admin")["id"]
    member = _create_user("member", "password123", "Member", "editor")["id"]
    viewer = _create_user("viewer", "password123", "Viewer", "viewer")["id"]
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, owner, household_id=2, role="owner")
        shown = _insert_item(db, title="Shown", isbn="9780000000101", household_id=1)
        trashed = _insert_item(db, title="Trashed", isbn="9780000000202", household_id=1,
                               deleted_at="2026-12-01T00:00:00")
        private = _insert_item(db, title="Private", isbn="9780000000303", household_id=1,
                               visibility="private")
        elsewhere = _insert_item(db, title="Elsewhere", isbn="9780000000404",
                                 household_id=2)
        reads = {
            "owner_shown": _read_row(db, owner, shown),
            # An open read beside a closed one: both are reads.
            "owner_shown_open": _read_row(db, owner, shown, None),
            "owner_trashed": _read_row(db, owner, trashed),
            "owner_private": _read_row(db, owner, private),
            "owner_elsewhere": _read_row(db, owner, elsewhere),
            "member_shown": _read_row(db, member, shown, "dnf"),
            "viewer_shown": _read_row(db, viewer, shown),
            "viewer_private": _read_row(db, viewer, private),
        }
        db.commit()
    return {"owner": owner, "member": member, "viewer": viewer, **reads}


def _visible(household_id, user_id, public=False):
    """The read ids `user_reads_live` shows to this scope."""
    with household.household_scope(household_id), household.user_scope(user_id):
        if public:
            with household.public_scope(), get_db() as db:
                return sorted(r[0] for r in db.execute("SELECT id FROM user_reads_live"))
        with get_db() as db:
            return sorted(r[0] for r in db.execute("SELECT id FROM user_reads_live"))


def _physical_count():
    with household.household_scope(None), get_db() as db:
        return db.execute("SELECT COUNT(*) FROM user_reads").fetchone()[0]


def test_the_seed_holds_eight_reads(world):
    """Guards every exclusion below against an empty seed (G108)."""
    assert _physical_count() == 8


def test_the_owner_reads_only_their_own_live_visible_reads_here(world):
    """The control for every exclusion below: shown and private appear."""
    assert _visible(1, world["owner"]) == sorted(
        [world["owner_shown"], world["owner_shown_open"], world["owner_private"]]
    )


def test_one_members_reads_are_invisible_to_another(world):
    assert _visible(1, world["member"]) == [world["member_shown"]]
    assert world["owner_shown"] not in _visible(1, world["member"])
    assert world["member_shown"] not in _visible(1, world["owner"])


def test_no_user_reads_none(world):
    """`sees_private` is 1 with no user; the view is still empty (G187)."""
    assert _visible(1, None) == []
    assert _visible(1, None, public=True) == []


def test_no_household_reads_none(world):
    assert _visible(None, world["owner"]) == []


def test_a_trashed_items_reads_are_hidden(world):
    assert world["owner_trashed"] not in _visible(1, world["owner"])


def test_a_private_item_the_user_cannot_see_hides_their_reads(world):
    assert _visible(1, world["viewer"]) == [world["viewer_shown"]]
    # The owner's read of the same private item shows only while they see it.
    assert world["owner_private"] not in _visible(1, world["owner"], public=True)


def test_another_households_reads_are_hidden(world):
    assert world["owner_elsewhere"] not in _visible(1, world["owner"])
    assert _visible(2, world["owner"]) == [world["owner_elsewhere"]]
