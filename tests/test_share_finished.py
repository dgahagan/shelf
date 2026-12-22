"""Sharing what you have finished: `finished_by_live` and its account switch.

The rule is in the view: a name shows only for a person who turned sharing on
in this library, and only to its owners and members.
"""

from contextlib import nullcontext

import pytest

from app import household
from app.database import get_db
from app.services import membership
from tests.conftest import _add_member, _create_user, _insert_item

URL = "/api/account/share-finished/"


def _finish(db, user_id, item_id, outcome="finished"):
    db.execute("INSERT INTO user_reads (user_id, item_id, outcome) VALUES (?, ?, ?)",
               (user_id, item_id, outcome))


def _share(user_id, household_id=1, on=True):
    with get_db() as db:
        membership.set_share_finished(db, household_id, user_id, on)


@pytest.fixture
def world():
    """Library 1: an owner, a member and a viewer have finished `book`, the
    owner twice; `other` was abandoned by the member and is open for the
    viewer. Library 2 holds the same three people's second book."""
    ids = {name: _create_user(name, "password123", name.title(), role)["id"]
           for name, role in (("owner", "admin"), ("member", "editor"), ("viewer", "viewer"))}
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, ids["owner"], household_id=2, role="viewer")
        _add_member(db, ids["member"], household_id=2, role="owner")
        ids["book"] = _insert_item(db, title="Book", isbn="9780000000101", household_id=1)
        ids["other"] = _insert_item(db, title="Other", isbn="9780000000102", household_id=1)
        ids["second"] = _insert_item(db, title="Second", isbn="9780000000103", household_id=2)
        for name in ("owner", "owner", "member", "viewer"):
            _finish(db, ids[name], ids["book"])
        _finish(db, ids["member"], ids["other"], "dnf")
        _finish(db, ids["viewer"], ids["other"], None)
        for name in ("owner", "member"):
            _finish(db, ids[name], ids["second"])
    return ids


def _names(world, item, reader, household_id=1, public=False):
    with household.household_scope(household_id), \
            household.user_scope(world[reader] if reader else None), \
            (household.public_scope() if public else nullcontext()), get_db() as db:
        return membership.finished_by(db, world[item])


def test_nobody_is_named_until_they_turn_it_on(world):
    assert _names(world, "book", "owner") == []
    _share(world["member"])
    assert _names(world, "book", "owner") == ["Member"]
    _share(world["owner"])
    _share(world["viewer"])
    # The owner finished it twice and is named once.
    assert _names(world, "book", "member") == ["Member", "Owner", "Viewer"]


def test_turning_it_off_hides_it_at_once(world):
    _share(world["member"])
    _share(world["member"], on=False)
    assert _names(world, "book", "owner") == []


def test_only_finished_reads_are_shared(world):
    for name in ("owner", "member", "viewer"):
        _share(world[name])
    assert _names(world, "other", "owner") == []


def test_viewers_public_pages_and_strangers_read_nothing(world):
    _share(world["member"])
    assert _names(world, "book", "viewer") == []
    assert _names(world, "book", None) == []
    assert _names(world, "book", "owner", public=True) == []
    assert _names(world, "book", None, public=True) == []
    assert _names(world, "book", "owner", household_id=None) == []


def test_it_covers_one_library_only(world):
    _share(world["owner"], household_id=1)
    assert _names(world, "second", "member", household_id=2) == []
    _share(world["owner"], household_id=2)
    assert _names(world, "second", "member", household_id=2) == ["Owner"]
    # Library 2's item is not named from library 1.
    assert _names(world, "second", "member", household_id=1) == []


def test_a_trashed_item_and_a_member_who_left_show_nothing(world):
    _share(world["member"])
    _share(world["viewer"])
    with household.household_scope(None), get_db() as db:
        membership_rows = "DELETE FROM household_members WHERE user_id = ? AND household_id = 1"
        db.execute(membership_rows, (world["viewer"],))
    assert _names(world, "book", "owner") == ["Member"]
    with household.household_scope(1), get_db() as db:
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (world["book"],))
    assert _names(world, "book", "owner") == []


def test_the_switch_and_the_item_page(admin_client, admin_user, db):
    item = _insert_item(db, title="Shared Book", isbn="9780000000104")
    _finish(db, admin_user["id"], item)
    db.commit()
    assert "finished-by" not in admin_client.get(f"/item/{item}").text
    page = admin_client.get("/account").text
    assert 'data-testid="share-finished-1"' in page

    assert admin_client.post(f"{URL}1", data={"on": "1"}).json()["ok"]
    assert 'data-testid="finished-by"' in admin_client.get(f"/item/{item}").text
    assert admin_client.post(f"{URL}1").json()["ok"]
    assert "finished-by" not in admin_client.get(f"/item/{item}").text


def test_the_switch_reaches_the_callers_own_membership_only(viewer_client, viewer_user, admin_user, db):
    """Another person's id in the request changes nothing."""
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.commit()
    assert viewer_client.post(f"{URL}2", data={"on": "1"}).json()["ok"] is False
    assert viewer_client.post(
        f"{URL}1", data={"on": "1", "user_id": admin_user["id"]}).json()["ok"]
    with get_db() as conn:
        assert membership.share_finished_in(conn, viewer_user["id"]) == {1}
        assert membership.share_finished_in(conn, admin_user["id"]) == set()


def test_reading_as_a_reader_keeps_the_signed_in_persons_view(world):
    """While a guardian reads as a managed reader the scope user is the child.
    Who may see the names still follows the guardian's own role."""
    child = _create_user("child", "password123", "Child", "viewer")["id"]
    _share(world["member"])
    for guardian, expected in (("owner", ["Member"]), ("viewer", [])):
        with household.household_scope(1), \
                household.acting_scope(child, world[guardian]), get_db() as db:
            assert membership.finished_by(db, world["book"]) == expected
