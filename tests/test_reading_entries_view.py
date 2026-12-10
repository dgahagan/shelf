"""The journal seam: `reading_entries_live` (reading journal, T1).

The view shows an entry exactly when its read is in `user_reads_live`: the
scope user's own read, on an item of the scope household that is not trashed
and that the connection may see. With no user in scope it is empty (G187).

Each read opens `get_db()` inside both its household and user scopes, one
connection per viewer, because the scope and the TEMP views are fixed when
the connection opens (G174, G175, codex-R7). Every seed names its library
explicitly and is committed before the first read (G48).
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


def _entry_row(db, read_id, body):
    return db.execute(
        "INSERT INTO reading_entries (read_id, entered_on, body)"
        " VALUES (?, '2026-12-01', ?) RETURNING id",
        (read_id, body),
    ).fetchone()[0]


@pytest.fixture
def world():
    """Library 1 with an owner, a member and a viewer, and library 2 whose
    owner is also the owner of library 1. Each user holds an entry on a read
    of a shown item; the owner also on a trashed item, a private item and
    library 2's item, and the viewer on that private item."""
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
        owner_read = _read_row(db, owner, shown)
        entries = {
            "owner_shown": _entry_row(db, owner_read, "owner shown"),
            # A second entry on the same read, and one on an open read.
            "owner_shown_2": _entry_row(db, owner_read, "owner shown again"),
            "owner_shown_open": _entry_row(db, _read_row(db, owner, shown, None), "open"),
            "owner_trashed": _entry_row(db, _read_row(db, owner, trashed), "trashed"),
            "owner_private": _entry_row(db, _read_row(db, owner, private), "private"),
            "owner_elsewhere": _entry_row(db, _read_row(db, owner, elsewhere), "elsewhere"),
            "member_shown": _entry_row(db, _read_row(db, member, shown, "dnf"), "member"),
            "viewer_shown": _entry_row(db, _read_row(db, viewer, shown), "viewer"),
            "viewer_private": _entry_row(db, _read_row(db, viewer, private), "viewer priv"),
        }
        db.commit()
    return {"owner": owner, "member": member, "viewer": viewer,
            "trashed_item": trashed, **entries}


def _visible(household_id, user_id, public=False):
    """The entry ids `reading_entries_live` shows to this scope, read on a
    connection of its own."""
    with household.household_scope(household_id), household.user_scope(user_id):
        if public:
            with household.public_scope(), get_db() as db:
                return sorted(r[0] for r in db.execute("SELECT id FROM reading_entries_live"))
        with get_db() as db:
            return sorted(r[0] for r in db.execute("SELECT id FROM reading_entries_live"))


def _physical_count():
    with household.household_scope(None), get_db() as db:
        return db.execute("SELECT COUNT(*) FROM reading_entries").fetchone()[0]


def test_the_seed_holds_nine_entries(world):
    """Guards every exclusion below against an empty seed (G108)."""
    assert _physical_count() == 9


def test_the_owner_reads_only_their_own_live_visible_entries_here(world):
    """The control for every exclusion below: shown, open and private appear."""
    assert _visible(1, world["owner"]) == sorted([
        world["owner_shown"], world["owner_shown_2"],
        world["owner_shown_open"], world["owner_private"],
    ])


def test_one_members_entries_are_invisible_to_another(world):
    assert _visible(1, world["member"]) == [world["member_shown"]]
    assert world["member_shown"] not in _visible(1, world["owner"])
    assert world["owner_shown"] not in _visible(1, world["viewer"])


def test_no_user_reads_none(world):
    """`sees_private` is 1 with no user; the view is still empty (G187)."""
    assert _visible(1, None) == []
    assert _visible(1, None, public=True) == []


def test_no_household_reads_none(world):
    assert _visible(None, world["owner"]) == []


def test_a_trashed_items_entries_are_hidden_and_come_back_on_restore(world):
    assert world["owner_trashed"] not in _visible(1, world["owner"])
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE items SET deleted_at = NULL WHERE id = ?",
                   (world["trashed_item"],))
    assert world["owner_trashed"] in _visible(1, world["owner"])


def test_a_private_item_the_user_cannot_see_hides_their_entries(world):
    assert _visible(1, world["viewer"]) == [world["viewer_shown"]]
    # The owner's entry on the same private item shows only while they see it.
    assert world["owner_private"] not in _visible(1, world["owner"], public=True)


def test_another_households_entries_are_hidden(world):
    assert world["owner_elsewhere"] not in _visible(1, world["owner"])
    assert _visible(2, world["owner"]) == [world["owner_elsewhere"]]
