"""Rows and items of one title, paired on what they say (`title_pairs.pair`).

The rule alone, without a database.
"""

import pytest

from app.services import title_pairs
from app.services.title_pairs import Item, Row, pair, says, title_key

P = {"publish_year": 2001, "publisher": "P1", "narrator": "N1"}
Q = {"publish_year": 2019, "publisher": "P2", "narrator": "N2"}
OTHER = {"publish_year": 2010, "publisher": "P3"}
BAD, OTHER_BAD = "9780441013590", "9780441013591"


def row(values=None, *, isbn=None, deleted=False, stamps=False, **more):
    return Row(says({**(values or {}), **more}), refused=isbn, deleted=deleted, stamps=stamps)


def library(*items):
    """Each item is its details, with `isbn`, `trashed` and `valid` beside them."""
    out = []
    for n, values in enumerate(items, 1):
        out.append(Item(n, says(values), refused=values.get("isbn"),
                        trashed=values.get("trashed", False), isbn=values.get("valid")))
    return out


def answers(rows, items, *, each=True, **kw):
    """The item id each row got, or its verdict."""
    return [a.item.id if a.item else a.verdict
            for a in pair(rows, items, each=each, **kw)]


def both_orders(rows, items, **kw):
    """The answers in the rows' order, which must not depend on the file's."""
    there = answers(rows, items, **kw)
    back = answers(rows[::-1], items, **kw)[::-1]
    assert there == back
    return there


@pytest.mark.parametrize("rows, items, expected", [
    ([row(P), row(Q)], [P, Q], [1, 2]),
    ([row(P), row(Q)], [Q, P], [2, 1]),
    ([row(Q)], [P, Q], [2]),
    ([row(P), row(Q)], [Q], ["new", 1]),
    ([row(P), row(Q)], [], ["new", "new"]),
    ([row(), row()], [], ["new", "new"]),
    ([row(OTHER)], [P, Q], ["unsure"]),
    ([row(OTHER)], [P], [1]),
    ([row(P), row(Q, deleted=True)], [P, {**Q, "trashed": True}], [1, 2]),
    ([row(P), row(Q)], [P, {**Q, "trashed": True}], [1, 2]),
    ([row(Q)], [P, {**Q, "trashed": True}], [2]),
], ids=["pair", "pair-other-ids", "second-only", "library-has-second", "empty", "alike-empty",
        "fits-neither", "another-year", "own-file-with-trash", "old-file", "trashed-one-live"])
def test_the_trial_table(rows, items, expected):
    assert both_orders(rows, library(*items)) == expected


def test_two_alike_rows_take_two_alike_items_in_order():
    assert answers([row(), row()], library({}, {})) == [1, 2]


def test_two_deleted_rows_and_one_refused_isbn_are_two_items():
    assert both_orders([row(isbn=BAD, deleted=True), row(deleted=True)], []) == ["new", "new"]


def test_the_refused_twin_first_does_not_take_the_plain_item():
    rows = [row(isbn=BAD, publisher="P1"), row(publisher="P2")]
    assert both_orders(rows, library({"publisher": "P2"})) == ["new", 1]


class TestAudibleRows:
    ONE = {"publish_year": 2001, "narrator": "N1", "asin": "B0AAAAAAA1"}
    TWO = {"publish_year": 2019, "narrator": "N2", "asin": "B0AAAAAAA2"}

    @pytest.mark.parametrize("items, expected", [
        ([{"publish_year": 2001}, {"publish_year": 2019}], [1, 2]),
        ([{"publish_year": 1965, "narrator": "N2"}, {"publish_year": 1965, "narrator": "N1"}],
         [2, 1]),
        ([{"publish_year": 1965}, {"publish_year": 1970}], ["unsure", "unsure"]),
        ([{"publish_year": 2019}], ["new", 1]),
        ([{"publish_year": 2001}, {"publish_year": 2019, "trashed": True}], [1, 2]),
        ([], ["new", "new"]),
    ], ids=["years", "narrators", "no-year-agrees", "one-item", "one-in-trash", "empty"])
    def test_both_editions(self, items, expected):
        rows = [row(self.ONE, stamps=True), row(self.TWO, stamps=True)]
        assert both_orders(rows, library(*items)) == expected

    def test_two_items_with_no_details_gain_one_each_in_file_order(self):
        rows = [row(self.ONE, stamps=True), row(self.TWO, stamps=True)]
        assert answers(rows, library({}, {})) == answers(rows[::-1], library({}, {})) == [1, 2]

    def test_it_matches_an_item_with_a_valid_isbn_and_none_with_an_asin(self):
        one = [row(self.ONE, stamps=True)]
        assert answers(one, library({"valid": "9780441013593"})) == [1]
        assert answers(one, library({"asin": "B0ZZZZZZZZ"})) == ["new"]

    def test_an_item_with_an_asin_means_the_title_has_another_edition(self):
        held = {"publish_year": 1990, "asin": "B0ZZZZZZZZ"}
        assert answers([row(self.TWO, stamps=True)],
                       library(held, {"publish_year": 1965})) == ["unsure"]
        assert answers([row(self.TWO, stamps=True)], library(held, {})) == [2]

    def test_a_row_without_an_asin_follows_the_ordinary_condition(self):
        assert answers([row(publish_year=2001)], library({"valid": "9780441013593"})) == ["new"]


class TestTheCases:
    def test_1_the_same_refused_text_pairs_first(self):
        items = library({**P, "isbn": BAD}, Q)
        assert both_orders([row(Q, isbn=BAD), row(P)], items) == [1, 2]

    def test_1_another_refused_text_is_no_match(self):
        assert answers([row(isbn=BAD)], library({"isbn": OTHER_BAD})) == ["new"]

    def test_1_an_exact_text_in_trash_waits_for_a_lone_live_item(self):
        items = library({"isbn": BAD, "trashed": True}, {})
        assert answers([row(isbn=BAD)], items) == [2]
        assert both_orders([row(isbn=BAD), row()], items) == [1, 2]

    def test_1_the_exact_text_is_restored_before_another_item_in_trash(self):
        items = library({"trashed": True}, {"isbn": BAD, "trashed": True})
        assert answers([row(isbn=BAD)], items) == [2]

    def test_2_a_known_edition_means_not_one_item(self):
        assert answers([row(P)], library(Q)) == [1]
        assert answers([row(P)], library(Q), known=1) == ["unsure"]
        assert answers([row(P)], library({}), known=1) == [1]

    def test_2_the_item_in_trash_that_fits_beats_a_live_one_that_does_not(self):
        assert answers([row(Q)], library(P, {**Q, "trashed": True})) == [2]
        # It contradicts nothing live, or fits nothing in Trash: the live one.
        assert answers([row(Q)], library({}, {**Q, "trashed": True})) == [1]
        assert answers([row(OTHER)], library(P, {**Q, "trashed": True})) == [1]

    def test_2_the_year_stays_only_beside_an_item_in_trash(self):
        [alone] = pair([row(OTHER)], library(P), each=True)
        [beside] = pair([row(OTHER)], library(P, {**Q, "trashed": True}), each=True)
        assert (alone.keep_year, beside.keep_year) == (False, True)
        assert not any(a.keep_year for a in pair([row(P), row(Q)], library(P, Q), each=True))

    def test_2_a_repeated_title_uses_the_row_that_agrees_best(self):
        rows = [row(P), row(Q)]
        assert both_orders(rows, library(Q), each=False) == ["repeat", 1]

    def test_3_the_best_agreement_goes_first(self):
        rows = [row(publish_year=2001), row(publish_year=2001, publisher="P1")]
        items = library({"publish_year": 2001, "publisher": "P1"}, {"publish_year": 2001})
        assert both_orders(rows, items) == [2, 1]

    @pytest.mark.parametrize("name, one, two", [
        ("platform", "ps4", "switch"), ("disc_format", "dvd", "bluray"),
        ("upc", "5012345678900", "5012345678917"), ("asin", "B0AAAAAAA1", "B0AAAAAAA2")])
    def test_3_two_hard_values_are_never_a_pair(self, name, one, two):
        """Though all their other details agree."""
        items = library({**P, name: one}, {**Q, name: one})
        assert answers([row({**P, name: two})], items) == ["unsure"]
        # One row and one item are still a match.
        assert answers([row({**P, name: two})], items[:1]) == [1]
        # Nor is an item in Trash the better one of the two.
        assert answers([row({**P, name: two})],
                       library(Q, {**P, name: one, "trashed": True})) == [1]

    @pytest.mark.parametrize("name, one, two", [
        ("owned", 1, 0), ("wishlisted", True, False), ("location", "A", "B"),
        ("source", "manual", "scan"), ("language", "en", "fr"), ("series_name", "S", "T"),
        ("series_position", 1, 2.5),
        ("manual_value", 5, 7.5), ("digitization", "done", "skipped"),
        ("digitization_note", "x", "y")])
    def test_3_a_tie_goes_by_the_state(self, name, one, two):
        items = library({name: one}, {name: two})
        assert both_orders([row({name: two}), row({name: one})], items) == [2, 1]
        assert answers([row({name: two})], items) == [2]

    def test_3_a_series_number_is_its_text_as_well(self):
        """`44` and `44a` have one position. The label is told apart even when
        only one side has one."""
        plain = {"series_position": 44, "series_label": None}
        lettered = {"series_position": 44, "series_label": "44a"}
        items = library(lettered, plain)
        assert both_orders([row(plain), row(lettered)], items) == [2, 1]
        assert answers([row(plain)], items) == [2]
        # A label that no longer fits the number is not shown, so not compared.
        assert says({"series_position": 3, "series_label": "44a"}) == says(
            {"series_position": 3, "series_label": None})
        # A file with no label column says nothing about it.
        assert "series_label" not in says({"series_position": 44})

    def test_3_ownership_decides_before_the_shelf(self):
        items = library({"owned": 0, "location": "A", "language": "en"}, {"owned": 1})
        assert answers([row(owned=1, location="A", language="en")], items) == [2]

    def test_3_live_goes_before_trash(self):
        items = library({**P, "trashed": True}, P, Q)
        assert answers([row(P)], items) == [2]

    def test_4_a_tie_with_no_contradiction_goes_by_order(self):
        assert answers([row(P)], library({}, {})) == [1]
        assert answers([row(P), row(Q)], library({})) == [1, "new"]

    def test_4_a_tie_that_contradicts_is_left_alone(self):
        items = library({"publish_year": 2001, "publisher": "X"},
                        {"publish_year": 2001, "publisher": "Y"})
        assert answers([row(publish_year=2001, publisher="Z")], items) == ["unsure"]
        assert both_orders([row(publish_year=2001, publisher="Z"),
                            row(publish_year=2001, publisher="W")],
                           items[:1]) == ["unsure", "unsure"]

    def test_4_alike_items_are_no_reason_to_stop(self):
        items = library({"publish_year": 2001, "publisher": "X"},
                        {"publish_year": 2001, "publisher": "X"})
        assert answers([row(publish_year=2001, publisher="Z")], items) == [1]

    def test_5_a_row_is_new_only_when_no_item_is_left(self):
        assert both_orders([row(P), row(OTHER)], library(P)) == [1, "new"]
        assert both_orders([row(P), row(OTHER)], library(P, Q)) == [1, "unsure"]

    def test_6_a_deleted_row_takes_only_an_item_in_trash(self):
        assert answers([row(Q, deleted=True)], library(P)) == [1]  # alone: as ever
        assert answers([row(Q, deleted=True)], library(P, Q)) == ["deleted"]
        assert answers([row(Q, deleted=True)], library(P, {**Q, "trashed": True})) == [2]
        assert both_orders([row(P), row(Q, deleted=True)], library(P)) == [1, "new"]


class TestWhichRowsAreItems:
    def test_every_row_of_an_archive_is_an_item(self):
        assert answers([row(), row()], library({})) == [1, "new"]

    @pytest.mark.parametrize("items", [[], [{}], [P]])
    def test_a_repeated_title_from_elsewhere_is_one_book(self, items):
        got = answers([row(publisher="First"), row(publisher="Second")],
                      library(*items), each=False)
        assert got == [1 if items else "new", "repeat"]

    def test_it_takes_a_second_item_only_on_agreement(self):
        assert both_orders([row(P), row(Q)], library(P, Q), each=False) == [1, 2]
        assert answers([row(P), row()], library(P, Q), each=False) == [1, "repeat"]

    @pytest.mark.parametrize("items", [
        [{"publish_year": 2001}, {"publish_year": 2001}], [P, {**P, "publisher": "P2"}],
        [{**P, "publisher": "P2"}, P], [{**P, "isbn": BAD}, {**P, "isbn": BAD}]],
        ids=["alike", "best-first", "best-second", "one-text-twice"])
    def test_a_row_listed_twice_takes_one_item(self, items):
        rows = [row(P, isbn=items[0].get("isbn"))] * 2
        got = answers(rows, library(*items), each=False)
        best = 2 if items[1] == P else 1
        assert got == [best, "repeat"]

    def test_a_second_item_has_to_agree_better_than_the_first(self):
        items = library({"publish_year": 2001, "publisher": "P1"},
                        {"publish_year": 2001, "publisher": "P2"})
        assert both_orders([row(publish_year=2001, publisher="P1"),
                            row(publish_year=2001, publisher="P2")], items, each=False) == [1, 2]
        assert both_orders([row(publish_year=2001, publisher="P1"),
                            row(publish_year=2001, publisher="P3")], items,
                           each=False) == [1, "repeat"]

    def test_a_row_like_a_written_one_never_takes_a_second_item(self):
        """Though the item that came free agrees better than the first."""
        rows, items = [row(P), row(P)], library({"publish_year": 2001}, P)
        done = pair(rows[:1], items[:1], each=False)
        assert [a.verdict for a in pair(rows, items, each=False, done={0: done[0]})] == [
            "match", "repeat"]
        # Nor does one whose book landed as a new item.
        done = pair(rows[:1], [], each=False)
        assert [a.verdict for a in pair([row(P), row(publish_year=2001)], items, each=False,
                                        done={0: done[0]})] == ["new", "repeat"]

    def test_different_refused_texts_stay_two_books(self):
        rows = [row(isbn=BAD), row(), row(isbn=OTHER_BAD), row(isbn=BAD)]
        assert answers(rows, [], each=False) == ["new", "new", "new", "repeat"]

    def test_its_deleted_row_is_named_beside_a_live_one(self):
        assert both_orders([row(P), row(Q, deleted=True)], [], each=False) == ["new", "deleted"]
        assert answers([row(Q, deleted=True)], [], each=False) == ["new"]


class TestTwins:
    @pytest.mark.parametrize("rows, items, known, expected", [
        ([row()], [{}], 0, [False]),
        ([row()], [{}, {"trashed": True}], 0, [True]),
        ([row()], [{}, {"isbn": BAD}], 0, [False]),  # an item this row cannot be
        ([row()], [{}], 1, [True]),
        ([row(), row()], [{}], 0, [True, False]),
    ], ids=["alone", "trash", "other-text", "known", "new-row"])
    def test_a_match_says_whether_another_item_has_the_title(self, rows, items, known, expected):
        assert [a.twins for a in pair(rows, library(*items), each=True, known=known)] == expected


class TestRowsAlreadyWritten:
    def test_their_answers_stand_and_their_items_are_taken(self):
        rows, items = [row(P), row(Q), row(P)], library(P, Q)
        first = pair(rows, items, each=True)
        assert [a.item and a.item.id for a in first] == [1, 2, None]
        # The first row failed, so it is left out: its item is free.
        again = pair(rows[1:], items, each=True, done={0: first[1]})
        assert again[0] is first[1] and again[1].item.id == 1

    def test_a_later_row_never_takes_a_written_rows_item(self):
        rows, items = [row(P), row(P)], library(P, P)
        first = pair(rows, items, each=True)
        assert pair(rows, items, each=True, done={0: first[0]})[1].item.id == 2

    def test_a_written_row_is_still_the_book_a_repeat_names(self):
        done = pair([row()], [], each=False)
        assert [a.verdict for a in pair([row(), row()], [], each=False, done={0: done[0]})] == [
            "new", "repeat"]


class TestComparing:
    def test_a_source_breaks_a_tie_and_never_contradicts_in_a_csv(self):
        items = library({"source": "scan"}, {"source": "manual"})
        soft = frozenset({"source"})
        assert both_orders([row(source="manual"), row(source="scan")], items, soft=soft) == [2, 1]
        assert answers([row(source="csv_import")], items, soft=soft) == [1]
        assert answers([row(source="csv_import")], items) == ["unsure"]

    def test_a_source_that_all_the_items_have_puts_no_row_first(self):
        """An import writes its own source, so its two new items are alike."""
        soft = frozenset({"source"})
        items = library({"source": "csv_import"}, {"source": "csv_import"})
        assert answers([row(source="manual"), row(source="csv_import")], items, soft=soft) == [1, 2]

    def test_only_ascii_letters_fold(self):
        assert title_key("Dune ", " F. Herbert", "book") == title_key("\tdune", "f. herbert", "book")
        assert title_key("\u00c9t\u00e9", None, "book") != title_key("\u00e9t\u00e9", None, "book")
        assert says({"publisher": "Tor  Books "}) == says({"publisher": "tor books"})
        assert says({"publisher": "\u00c9t\u00e9"}) != says({"publisher": "\u00e9t\u00e9"})

    @pytest.mark.parametrize("a, b, agrees", [
        (1000, 980, True), (980, 1000, True), (1000, 979, False), (500, 500, True), (-5, -5, True)])
    def test_a_length_agrees_within_two_percent(self, a, b, agrees):
        s = title_pairs.score(says({"duration_mins": a}), says({"duration_mins": b}))
        assert (s.agrees, s.contradicts) == ((1, 0) if agrees else (0, 1))

    @pytest.mark.parametrize("a, b", [
        ({"publish_year": "2016-12"}, {"publish_year": 2016}),
        ({"upc": "012345678905"}, {"upc": "0012345678905"}),
        ({"disc_format": "Blu-ray, 4K"}, {"disc_format": "bluray,uhd"}),
        ({"page_count": "215"}, {"page_count": 215}),
        ({"owned": "1"}, {"owned": True})])
    def test_two_spellings_of_one_value_are_equal(self, a, b):
        assert says(a) == says(b) != {}

    @pytest.mark.parametrize("name", [*title_pairs.HARD, *title_pairs.DETAIL, *title_pairs.STATE])
    @pytest.mark.parametrize("value", [
        None, "", " \u00a0", [], ["x"], {}, 5, 5.5, True, pytest.param(10 ** 400, id="huge"),
        float("nan"), float("inf"), "x", pytest.param("9" * 5000, id="long")])
    def test_no_value_raises_and_each_agrees_with_itself(self, name, value):
        both = says({name: value})
        s = title_pairs.score(both, both)
        assert not s.contradiction
        if name not in ("publish_year", *title_pairs._NUMBERS, *title_pairs._FLAGS) and value in (5, True):
            assert both == {}

    @pytest.mark.parametrize("authors, same", [(5, "5"), (True, "1"), (5.5, "5.5"), (None, " ")])
    def test_an_author_that_is_a_number_is_its_text(self, authors, same):
        assert title_key("T", authors, "book") == title_key("T", same, "book")

    @pytest.mark.parametrize("authors", [["A"], {"a": 1}])
    def test_an_author_nothing_can_store_is_refused(self, authors):
        with pytest.raises(TypeError, match="authors must be text"):
            title_key("T", authors, "book")


def test_two_hundred_rows_and_items_are_scored_once_each(monkeypatch):
    calls = []
    real = title_pairs.score
    monkeypatch.setattr(title_pairs, "score",
                        lambda *a: calls.append(1) or real(*a))
    details = [{"publish_year": 1800 + n % 7, "publisher": f"P{n % 11}"} for n in range(200)]
    got = answers([row(d) for d in reversed(details)], library(*details))
    assert len(calls) <= 40_000
    assert sorted(got) == list(range(1, 201))
