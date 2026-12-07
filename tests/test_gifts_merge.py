"""A duplicate merge keeps the merged-away item's gift claim (gift wishlists, T7).

`item_merge.reparent_children` calls `gifts.reparent`, so the cascade that
deletes the merged row does not drop a claim while the wish moves to the keeper.
Seeds commit before requests (G48). English assertions run with `SHELF_I18N=off`.
"""

import re

import pytest

from app import household
from app.database import get_db
from app.services import item_merge
from tests.conftest import _create_user, _insert_item, signed_in


@pytest.fixture(autouse=True)
def _english(monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "off")


def _grant(user_id):
    with household.household_scope(None), get_db() as db:
        db.execute(
            "UPDATE household_members SET can_see_wishlist = 1 "
            "WHERE household_id = 1 AND user_id = ? AND role = 'viewer'", (user_id,))
        db.commit()


@pytest.fixture
def owner():
    return _create_user("own1", "password123", "Owner One", "admin")


@pytest.fixture
def gifter(owner):
    user = _create_user("gift1", "password123", "Gifter One", "viewer")
    _grant(user["id"])
    return user


@pytest.fixture
def other_gifter(owner):
    user = _create_user("gift2", "password123", "Bea Gifter", "viewer")
    _grant(user["id"])
    return user


def _claim(db, item_id, user_id):
    db.execute(
        "INSERT INTO wishlist_claims (household_id, item_id, claimed_by) VALUES (1, ?, ?)",
        (item_id, user_id))


def _merge(keep, other):
    """What the merge route does to the merged-away row, in one transaction."""
    with household.household_scope(1), get_db() as db:
        item_merge.reparent_children(db, keep, other)
        db.execute("DELETE FROM items WHERE id = ?", (other,))
        db.commit()


def _claims():
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT item_id, claimed_by FROM wishlist_claims ORDER BY id")]


def test_the_claim_moves_to_an_unclaimed_keeper(client, gifter, db):
    keep = _insert_item(db, title="Keep", isbn="9780000000301", owned=0, wishlisted=True)
    other = _insert_item(db, title="Other", isbn="9780000000302", owned=0, wishlisted=True)
    _claim(db, other, gifter["id"])
    db.commit()

    _merge(keep, other)

    assert _claims() == [(keep, gifter["id"])]
    html = signed_in(client, gifter).get("/gifts").text
    assert re.search(r'data-testid="gift-state"\s+data-state="mine"', html)


def test_a_claim_moved_onto_an_owned_keeper_shows_as_no_longer_wanted(client, gifter, db):
    keep = _insert_item(db, title="Keep Owned", isbn="9780000000303", owned=1)
    other = _insert_item(db, title="Other", isbn="9780000000304", owned=0, wishlisted=True)
    _claim(db, other, gifter["id"])
    db.commit()

    _merge(keep, other)

    assert _claims() == [(keep, gifter["id"])]
    html = signed_in(client, gifter).get("/gifts").text
    assert 'data-testid="gift-gone"' in html
    assert re.findall(r'<li id="gift-(\d+)" data-testid="gift-gone-row"', html) == [str(keep)]
    assert "Keep Owned" in html


def test_an_already_claimed_keeper_keeps_its_own_claim(client, gifter, other_gifter, db):
    keep = _insert_item(db, title="Keep", isbn="9780000000305", owned=0, wishlisted=True)
    other = _insert_item(db, title="Other", isbn="9780000000306", owned=0, wishlisted=True)
    _claim(db, keep, other_gifter["id"])
    _claim(db, other, gifter["id"])
    db.commit()

    _merge(keep, other)

    assert _claims() == [(keep, other_gifter["id"])]
