"""The claim-secrecy seam: `wishlist_claims_live` (gift wishlists, T2).

The view's invariant is that owners and members never read a claim, and that
with no user in scope it is empty. Only a person who is, in the library in
scope, a viewer with `can_see_wishlist = 1` reads that library's claims.

Every read enters its scopes *around* `get_db()`, because the scope is fixed
when the connection opens (G174). Every seed names its library explicitly
(G200).
"""

from contextlib import nullcontext

import pytest

from app import household
from app.database import get_db
from tests.conftest import _add_member, _create_user, _insert_item


@pytest.fixture
def world():
    """Library 1 with an owner, a member, an unflagged viewer and two flagged
    viewers (A and B), each holding one claim; library 2 with its own flagged
    viewer and its own claim. The owner of library 1 is also a flagged viewer
    of library 2. Everything is committed before the first read (G48).
    """
    owner = _create_user("owner", "password123", "Owner", "admin")["id"]
    member = _create_user("member", "password123", "Member", "editor")["id"]
    plain = _create_user("plain", "password123", "Plain Viewer", "viewer")["id"]
    a = _create_user("gifta", "password123", "Gifter A", "viewer")["id"]
    b = _create_user("giftb", "password123", "Gifter B", "viewer")["id"]
    c = _create_user("giftc", "password123", "Gifter C", "viewer")["id"]
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        # giftc is a viewer of library 2 only.
        db.execute("DELETE FROM household_members WHERE user_id = ?", (c,))
        _add_member(db, c, household_id=2, role="viewer")
        _add_member(db, owner, household_id=2, role="viewer")
        db.execute(
            "UPDATE household_members SET can_see_wishlist = 1 "
            "WHERE (household_id = 1 AND user_id IN (?, ?)) "
            "OR (household_id = 2 AND user_id IN (?, ?))",
            (a, b, c, owner),
        )
        i1 = _insert_item(db, title="Wanted One", isbn="9780000000101", household_id=1)
        i2 = _insert_item(db, title="Wanted Two", isbn="9780000000102", household_id=1)
        i3 = _insert_item(db, title="Wanted Three", isbn="9780000000103", household_id=2)
        claims = {}
        for key, hid, item, user in (("a", 1, i1, a), ("b", 1, i2, b), ("c", 2, i3, c)):
            claims[key] = db.execute(
                "INSERT INTO wishlist_claims (household_id, item_id, claimed_by) "
                "VALUES (?, ?, ?) RETURNING id",
                (hid, item, user),
            ).fetchone()[0]
        db.commit()
    return {
        "owner": owner, "member": member, "plain": plain, "a": a, "b": b, "c": c,
        "lib1": sorted([claims["a"], claims["b"]]), "lib2": [claims["c"]],
    }


def _read(household_id, user_id, public=False):
    """The claim ids `wishlist_claims_live` shows to this scope."""
    with household.household_scope(household_id), household.user_scope(user_id), \
            (household.public_scope() if public else nullcontext()), get_db() as db:
        return sorted(r[0] for r in db.execute("SELECT id FROM wishlist_claims_live"))


def _physical_count():
    with household.household_scope(None), get_db() as db:
        return db.execute("SELECT COUNT(*) FROM wishlist_claims").fetchone()[0]


def test_the_seed_holds_three_claims(world):
    """Guards every zero below against an empty seed (G108)."""
    assert _physical_count() == 3
    assert len(world["lib1"]) == 2 and len(world["lib2"]) == 1


def test_no_household_in_scope_reads_nothing(world):
    assert _read(None, world["a"]) == []
    assert _read(None, None) == []


def test_no_user_reads_nothing(world):
    """`sees_private` is 1 with no user; that open default must not open
    this view (G187)."""
    assert _read(1, None) == []


@pytest.mark.parametrize("who", ["owner", "member", "plain"])
def test_owners_members_and_unflagged_viewers_read_nothing(world, who):
    assert _read(1, world[who]) == []


def test_a_flagged_viewer_reads_every_claim_of_this_library_only(world):
    assert _read(1, world["a"]) == world["lib1"]
    assert _read(1, world["b"]) == world["lib1"]
    assert _read(2, world["c"]) == world["lib2"]


@pytest.mark.parametrize("who", [None, "owner"])
def test_public_scope_reads_nothing_for_no_user_or_an_owner(world, who):
    """Decision 4: a flagged viewer in scope under `public_scope()` still
    reads the claims they are entitled to; no user, or an owner, reads none."""
    assert _read(1, world[who] if who else None, public=True) == []


def test_revoking_the_flag_hides_claims_next_connection_and_keeps_them(world):
    assert _read(1, world["a"]) == world["lib1"]
    with household.household_scope(None), get_db() as db:
        db.execute(
            "UPDATE household_members SET can_see_wishlist = 0 "
            "WHERE household_id = 1 AND user_id = ?",
            (world["a"],),
        )
    assert _read(1, world["a"]) == []
    assert _physical_count() == 3
    assert _read(1, world["b"]) == world["lib1"]


def test_a_flagged_viewer_elsewhere_reads_nothing_where_they_own(world):
    """The owner of library 1 is a flagged viewer of library 2."""
    assert _read(2, world["owner"]) == world["lib2"]
    assert _read(1, world["owner"]) == []


def test_a_stray_flag_on_a_member_row_opens_nothing(world):
    """The role test lives in the view, not only in `membership.set_role`."""
    with household.household_scope(None), get_db() as db:
        db.execute(
            "UPDATE household_members SET can_see_wishlist = 1 "
            "WHERE household_id = 1 AND user_id IN (?, ?)",
            (world["member"], world["owner"]),
        )
    assert _read(1, world["member"]) == []
    assert _read(1, world["owner"]) == []
