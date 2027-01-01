"""Fractions in titles: written in two ways, and never the number of a volume."""

import pytest

from app.routers import hardcover as hardcover_router
from app.services import (
    audiobookshelf, duplicates, release_radar, series_completeness, synopsis, title_forms, title_fractions,
    title_match as tm, volume_check,
)
from tests.conftest import _insert_item


@pytest.mark.parametrize("sign,written", [
    ("Ranma ½", "Ranma 1/2"), ("Ranma½", "Ranma 1/2"), ("Ranma ½, Vol. 3", "Ranma 1/2, Vol. 3"),
    ("Ranma ½", "Ranma 1\u20442"), ("らんま½", "らんま１／２"), ("8½", "8 1/2"), ("2½ Men", "2 1/2 Men"),
    ("Platform 9¾", "Platform 9 3/4"), ("¼ of a Life", "1/4 of a Life"), ("⅔", "2/3"), ("Size ⅞", "Size 7\u20448"),
    ("The Father of ½-Inch Tape", "The Father of 1/2-Inch Tape"), ("(½)", "(1\u20442)"),
])
def test_both_ways_to_write_a_fraction_are_one_title(sign, written):
    assert tm.title_key(sign) == tm.title_key(written)
    assert tm.fold_title(sign) == tm.fold_title(written)
    assert tm.titles_agree(sign, written)
    for key in (audiobookshelf._normalize_title, hardcover_router._normalize_title, synopsis._title_words,
                series_completeness.title_key, release_radar._title_key):
        assert key(sign) == key(written), key


@pytest.mark.parametrize("a,b", [
    ("9½", "9¾"), ("8½", "8"), ("8½", "812"), ("Ranma ½", "Ranma 12"), ("Ranma ½", "Ranma 1"),
    ("Ranma ½", "Ranma 2"), ("Ranma ½, Vol. 3", "Ranma ½, Vol. 2"), ("2½ Men", "212 Men"),
    ("Volume 7½", "Volume 7"),
])
def test_another_number_is_another_title(a, b):
    assert not tm.titles_agree(a, b)
    assert tm.key_numbers(tm.title_key(a)) != tm.key_numbers(tm.title_key(b))
    assert synopsis._title_words(a) != synopsis._title_words(b)


@pytest.mark.parametrize("title,key", [
    ("11/22/63", "11 22 63"), ("1/2/2026", "1 2 2026"), ("24/7", "24 7"), ("9/11", "9 11"), ("20/20", "20 20"),
    ("Band 1/2", "band 1 2"), ("Vol. 2/3", "vol 2 3"), ("No. 1/2", "no 1 2"), ("War and Peace (1/2)", "war and peace 1 2"),
    ("Naruto 7/8", "naruto 7 8"), ("2026-1/2", "2026 1 2"), ("AC/DC", "acdc"), ("x² + y", "x2 y"),
])
def test_what_is_no_fraction_keeps_its_key(title, key):
    assert tm.title_key(title) == key


@pytest.mark.parametrize("title,numbers", [
    ("Ranma ½", ()), ("Ranma 1/2", ()), ("½", ()), ("Ranma ½, Vol. 3", ("3",)), ("Ranma 1/2, Vol. 3", ("3",)),
    ("Vol. ½", ("1/2",)), ("Vol. 7½", ("7", "1/2")), ("Vol. 7", ("7",)),
])
def test_a_fraction_is_no_volume(title, numbers):
    assert tm._volume_numbers(tm.title_key(title)) == numbers


@pytest.mark.parametrize("title", ["Ranma ½", "Ranma 1/2", "Vol. ½", "½", "Saga, Vol. ½"])
def test_a_fraction_alone_names_no_volume(title):
    assert title_forms.volume(title, named=True) is None


def test_the_volume_behind_a_fraction():
    ours, theirs = title_forms.volume("Ranma ½, Vol. 3"), title_forms.volume("Ranma 1/2, Vol. 3 (Ranma 1/2, #3)")
    assert ours == theirs and ours.number == "3"
    assert volume_check.contradicts_itself("Ranma ½, Vol. 3 (Ranma 1/2, #4)")
    assert not volume_check.contradicts_itself("Ranma ½, Vol. 3 (Ranma 1/2, #3)")
    assert title_forms.volume("Saga, Vol. 7 (Saga, #7½)") is None


@pytest.mark.parametrize("title,several", [
    ("Ranma 1/2, 3", False), ("Ranma ½, 3", False), ("Ranma 1/2, Vol. 3", False), ("Ranma 1/2, Vol. 3-4", True)])
def test_a_fraction_starts_no_range(title, several):
    assert volume_check._holds_several(title) is several


def test_the_character_stands_apart():
    assert title_fractions.one_way("8 1/2, and8½x") == "8 ½, and8 ½ x"


def test_an_owned_volume_is_not_missing():
    books = [{"hardcover_book_id": 7, "title": "Ranma 1/2, Vol. 3", "series_position": None}]
    local = [{"id": 1, "title": "Ranma ½, Vol. 3", "owned": 1, "wishlisted": 0, "hardcover_book_id": None,
              "series_position": None, "series_label": None}]
    assert series_completeness.classify(books, local) == ["owned"]


def test_duplicates_are_found_in_both_spellings(db):
    for title in ("Ranma ½, Vol. 3", "Ranma 1/2, Vol. 3", "Ranma ½, Vol. 2"):
        _insert_item(db, title=title, authors="Rumiko Takahashi", isbn=None)
    (group,) = duplicates.groups(db)[1]
    assert len(group.members) == 2
