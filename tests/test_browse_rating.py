"""Browse by your rating (reading-life T6): the `rating` filter, the
"Your Rating" sort and the optional list column.

A rating is personal state, read through `items_live` as `i.rating`, so each
reader filters and sorts by their own. The ids below are half-stars: 7 is
3½ stars, 8 is 4, 10 is 5.
"""

import re

import pytest

from app import browse_filters as bf
from tests.conftest import _create_user, _insert_item, signed_in


def _ids_in_html(html: str) -> list[int]:
    seen: list[int] = []
    for m in re.finditer(r'data-item-id="(\d+)"', html):
        if int(m.group(1)) not in seen:
            seen.append(int(m.group(1)))
    return seen


@pytest.fixture
def rated(client, db):
    """Two members of one library; `alice` rated four items, `bob` rated one."""
    alice = _create_user("alice", "password123", "Alice", "editor")
    bob = _create_user("bob", "password123", "Bob", "viewer")
    ids = {
        "seven": _insert_item(db, "Seven", isbn="9780000700001", rating=7, state_user=alice["id"]),
        "eight": _insert_item(db, "Eight", isbn="9780000700002", rating=8, state_user=alice["id"]),
        "ten": _insert_item(db, "Ten", isbn="9780000700003", rating=10, state_user=alice["id"]),
        "nine": _insert_item(db, "Nine", isbn="9780000700004", rating=9, state_user=alice["id"]),
        "none_b": _insert_item(db, "Banana", isbn="9780000700005"),
        "none_a": _insert_item(db, "Apple", isbn="9780000700006"),
    }
    # Bob rates only the item alice left unrated, so the two sets differ.
    from tests.conftest import _write_state
    _write_state(db, bob["id"], ids["none_a"], {"rating": 10})
    db.commit()  # G48
    return {"alice": alice, "bob": bob, **ids}


def _search(client, user, qs):
    resp = signed_in(client, user).get(f"/api/search?{qs}&per_page=200")
    assert resp.status_code == 200, resp.text
    return _ids_in_html(resp.text)


class TestCondition:
    @pytest.mark.parametrize("value,floor", [("1", 2), ("2", 4), ("3", 6), ("4", 8), ("5", 10)])
    def test_n_stars_means_at_least_two_n_half_stars(self, value, floor):
        assert bf._rating(value) == ("i.rating >= ?", [floor])

    def test_none_is_unrated(self):
        assert bf._rating("none") == ("i.rating IS NULL", [])

    @pytest.mark.parametrize("value", ["abc", "0", "6", "-1", "4.5", "9" * 22, "4,5"])
    def test_junk_contributes_nothing(self, value):
        assert bf._rating(value) is None
        assert bf.build_where({"rating": value}) == ("", [])


class TestFilter:
    def test_four_stars_returns_eight_nine_and_ten_not_seven(self, client, rated):
        got = set(_search(client, rated["alice"], "rating=4"))
        assert got == {rated["eight"], rated["nine"], rated["ten"]}
        assert rated["seven"] not in got

    def test_unrated_returns_only_unrated(self, client, rated):
        got = set(_search(client, rated["alice"], "rating=none"))
        assert got == {rated["none_a"], rated["none_b"]}

    def test_a_junk_value_is_ignored_not_a_500(self, client, rated):
        everything = set(_search(client, rated["alice"], "rating="))
        assert len(everything) == 6
        assert set(_search(client, rated["alice"], "rating=banana")) == everything
        assert set(_search(client, rated["alice"], "rating=99")) == everything

    def test_each_reader_filters_by_their_own_rating(self, client, rated):
        assert set(_search(client, rated["alice"], "rating=5")) == {rated["ten"]}
        assert set(_search(client, rated["bob"], "rating=5")) == {rated["none_a"]}
        assert set(_search(client, rated["bob"], "rating=none")) == {
            rated["seven"], rated["eight"], rated["ten"], rated["nine"], rated["none_b"]}

    def test_the_page_renders_the_control_and_its_chip_options(self, client, rated):
        html = signed_in(client, rated["alice"]).get("/browse?rating=4").text
        select = re.search(r'<select id="rating-filter"[^>]*>(.*?)</select>', html, re.S).group(1)
        assert re.search(r'<option value="4" selected>', select)
        assert [v for v in re.findall(r'<option value="([^"]*)"', select)] == [
            "", "5", "4", "3", "2", "1", "none"]


class TestSort:
    def test_rated_descending_then_unrated_by_title(self, client, rated):
        got = _search(client, rated["alice"], "sort=rating")
        assert got == [rated["ten"], rated["nine"], rated["eight"], rated["seven"],
                       rated["none_a"], rated["none_b"]]

    def test_equal_ratings_break_by_title(self, client, db, rated):
        zed = _insert_item(db, "Zed", isbn="9780000700099", rating=10,
                           state_user=rated["alice"]["id"])
        db.commit()
        got = _search(client, rated["alice"], "sort=rating")
        assert got[:2] == [rated["ten"], zed]

    def test_the_sort_select_offers_it(self, client, rated):
        html = signed_in(client, rated["alice"]).get("/browse?sort=rating").text
        assert re.search(r'<option value="rating" selected>Your Rating</option>', html)


class TestColumn:
    def test_list_view_shows_stars_or_a_dash(self, client, rated):
        html = signed_in(client, rated["alice"]).get("/browse?view=list&per_page=200").text
        def cell(item_id):
            row = re.search(rf'<tr[^>]*data-item-id="{item_id}".*?</tr>', html, re.S).group(0)
            return re.search(r'<td[^>]*data-col="rating"[^>]*>(.*?)</td>', row, re.S).group(1).strip()
        assert cell(rated["seven"]) == "★ 3½"
        assert cell(rated["ten"]) == "★ 5"
        assert cell(rated["none_a"]) == "—"
        # Bob's own rating, not Alice's.
        html = signed_in(client, rated["bob"]).get("/browse?view=list&per_page=200").text
        assert cell(rated["none_a"]) == "★ 5"
        assert cell(rated["seven"]) == "—"
