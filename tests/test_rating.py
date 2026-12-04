"""Reading life T1: the personal rating, its funnel check and its scope.

A rating is 1-10 half-stars on the scope user's `user_item_state` row
(`household.PERSONAL_ITEM_COLUMNS`). These pin the value rules in
`app/services/rating.py`, that the write funnel refuses a bad value before
any write (G85), and that one reader's rating is nobody else's.
"""

import pytest

from app import household
from app.database import get_db
from app.household import UserScopeMissing
from app.services import item_write, rating
from tests.conftest import _create_user, _insert_item, personal_state

ISBN = "9780441013593"


@pytest.fixture
def pair(client):
    """Two members of household 1, and one item with no state."""
    a = _create_user("alice", "password123", "Alice", "editor")
    b = _create_user("bob", "password123", "Bob", "viewer")
    with get_db() as db:
        item_id = _insert_item(db, title="Rated Book", isbn=ISBN)
    return a, b, item_id


def _as(user):
    return household.household_scope(1), household.user_scope(user["id"])


def _rate(user, item_id, value):
    hh, us = _as(user)
    with hh, us, get_db() as db:
        item_write.update_item_fields(db, item_id, {"rating": value})


def _live_rating(item_id):
    """The rating `items_live` serves on a connection opened in the caller's
    scope (G174)."""
    with get_db() as db:
        return db.execute("SELECT rating FROM items_live WHERE id = ?",
                          (item_id,)).fetchone()[0]


# --- rating.validate ------------------------------------------------------------

@pytest.mark.parametrize("value, want", [
    (1, 1), (10, 10), (7, 7), ("7", 7), (" 10 ", 10), (None, None), ("", None), ("  ", None),
])
def test_validate_accepts(value, want):
    assert rating.validate(value) == want


@pytest.mark.parametrize("value", [0, 11, -1, 7.0, 7.5, "7.5", "0", "11", "x", "007",
                                   True, False, "٧", [7]])
def test_validate_refuses(value):
    with pytest.raises(rating.InvalidRating):
        rating.validate(value)


def test_invalid_rating_is_an_item_value_error():
    assert item_write.InvalidRating is rating.InvalidRating
    assert issubclass(rating.InvalidRating, item_write.ItemValueError)
    assert (rating.InvalidRating.code, rating.InvalidRating.field) == ("invalid_rating", "rating")


# --- rating.from_stars and stars_text --------------------------------------------

@pytest.mark.parametrize("value, want", [
    ("5", 10), ("3.5", 7), ("0", None), ("", None), ("4.25", 9), ("4.75", 10),
    ("0.25", 1), ("5.5", None), ("-1", None), ("4 stars", None), ("1e1", None),
    (None, None), (4.5, 9), (True, None), ("0.1", 1), (" 2.5 ", 5),
])
def test_from_stars(value, want):
    assert rating.from_stars(value) == want


@pytest.mark.parametrize("value, want", [(7, "3½"), (10, "5"), (1, "½"), (2, "1"), (None, "")])
def test_stars_text(value, want):
    assert rating.stars_text(value) == want


# --- the funnel -------------------------------------------------------------------

@pytest.mark.parametrize("value, want", [(1, 1), (10, 10), ("7", 7)])
def test_the_funnel_accepts(pair, value, want):
    a, _, item_id = pair
    _rate(a, item_id, value)
    with get_db() as db:
        assert personal_state(db, item_id, a["id"])["rating"] == want


@pytest.mark.parametrize("value", [None, ""])
def test_the_funnel_clears(pair, value):
    a, _, item_id = pair
    _rate(a, item_id, 6)
    _rate(a, item_id, value)
    with get_db() as db:
        assert personal_state(db, item_id, a["id"])["rating"] is None


@pytest.mark.parametrize("value", [0, 11, 7.0, "7.5", True, False, "x"])
def test_the_funnel_refuses_before_any_write(pair, value):
    a, _, item_id = pair
    _rate(a, item_id, 4)
    with get_db() as db:
        db.execute("UPDATE items SET updated_at = '2000-01-01 00:00:00' WHERE id = ?", (item_id,))
    with pytest.raises(item_write.InvalidRating):
        _rate(a, item_id, value)
    with get_db() as db:
        assert personal_state(db, item_id, a["id"])["rating"] == 4
        # The item statement did not run either: nothing was stamped.
        assert db.execute("SELECT updated_at FROM items WHERE id = ?",
                          (item_id,)).fetchone()[0] == "2000-01-01 00:00:00"


def test_insert_with_a_rating_lands_on_the_scope_user(pair):
    a, b, _ = pair
    hh, us = _as(a)
    with hh, us, get_db() as db:
        new_id = item_write.insert_item(db, {"title": "Rated On Add",
                                             "isbn": "9780000000729", "rating": 8})
    with get_db() as db:
        assert personal_state(db, new_id, a["id"])["rating"] == 8
        assert personal_state(db, new_id, b["id"])["rating"] is None
        assert db.execute("SELECT rating FROM items WHERE id = ?", (new_id,)).fetchone()[0] is None


def test_insert_with_a_rating_and_no_user_writes_nothing(pair):
    with household.household_scope(1), household.user_scope(None), get_db() as db:
        before = db.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        with pytest.raises(UserScopeMissing):
            item_write.insert_item(db, {"title": "Nobody's", "isbn": "9780000000729",
                                        "rating": 8})
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == before


# --- isolation --------------------------------------------------------------------

def test_a_rating_is_its_owners_alone(pair):
    a, b, item_id = pair
    _rate(a, item_id, 7)
    hh, us = _as(a)
    with hh, us:
        assert _live_rating(item_id) == 7
    hh, us = _as(b)
    with hh, us:
        assert _live_rating(item_id) is None
    with household.household_scope(1), household.public_scope():
        assert _live_rating(item_id) is None
    with household.household_scope(1), household.user_scope(None):
        assert _live_rating(item_id) is None
    with get_db() as db:
        # The frozen `items` column is never written.
        assert db.execute("SELECT rating FROM items WHERE id = ?", (item_id,)).fetchone()[0] is None


# --- independence from reading status ---------------------------------------------

def test_a_rating_leaves_status_and_dates_alone(pair):
    a, _, item_id = pair
    hh, us = _as(a)
    with hh, us, get_db() as db:
        item_write.update_item_fields(db, item_id, {
            "reading_status": "reading", "date_started": "2026-03-01"})
    _rate(a, item_id, 9)
    with get_db() as db:
        assert personal_state(db, item_id, a["id"]) == {
            "reading_status": "reading", "date_started": "2026-03-01",
            "date_finished": None, "hardcover_user_book_id": None, "rating": 9}


def test_marking_read_leaves_a_rating_alone(pair):
    a, _, item_id = pair
    _rate(a, item_id, 5)
    hh, us = _as(a)
    with hh, us, get_db() as db:
        item_write.update_item_fields(db, item_id, {
            "reading_status": "read", "date_finished": "2026-04-02"})
    with get_db() as db:
        state = personal_state(db, item_id, a["id"])
    assert (state["reading_status"], state["date_finished"], state["rating"]) == (
        "read", "2026-04-02", 5)
