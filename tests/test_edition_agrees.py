"""`title_match.edition_agrees`: the name of a search answer that says more, or less,
than the row's title. Used by `openlibrary.answer_for`, in two ways:

- `ALONE`: for any name of a work or an edition;
- `OF_THE_WORK`: only for an edition of a work that has the row's title and author.
"""

import json
from pathlib import Path

import pytest

from app.services import openlibrary
from app.services.title_match import edition_agrees, subtitles_contradict

ALONE = [
    ("Children of Dune", "Children of Dune (Dune Chronicles, Book 3)"),  # recorded
    ("The Butlerian Jihad", "The Butlerian Jihad (Legends of Dune, Book 1)"),  # recorded
    ("Tales of Dune: Expanded Edition", "Tales of Dune"),  # recorded
    ("Dune", "Dune (Dune Chronicles, Book 1)"),
    ("Eragon", "Eragon (Inheritance, #1)"),
    ("The Eye of the World", "The Eye of the World: Book One of The Wheel of Time"),
    ("Children of Dune (Dune Chronicles, Book 3)", "Children of Dune (Dune, #3)"),
    ("Sapiens", "Sapiens (Unabridged)"),
    ("Sapiens", "Sapiens (French Edition)"),
    ("Dune", "Dune (Mass Market Paperback)"),
    ("Dune", "Dune (2nd Edition)"),
    ("1984", "Nineteen Eighty-Four (50th Anniversary Edition)"),
    ("Der Prozess", "Der Prozess: Roman"),
    ("Идиот", "Идиот (роман)"),
    ("三体", "三体（新装版）"),
]
OF_THE_WORK = [
    ("Curtain", "Curtain : Poirot's Last Case: A Hercule Poirot Mystery"),  # recorded
    ("Sapiens", "Sapiens: A Brief History of Humankind"),
    ("Mort", "Mort (Discworld)"),
]
NEVER = [
    ("Dune", "Dune Messiah"),
    ("Foundation", "Foundation and Empire"),
    ("Foundation", "The Foundation Trilogy"),
    ("Saga: Volume 1", "Saga: Volume 2"),
    ("Saga: Volume 1", "Saga (Volume 2)"),
    ("Saga: Volume 1", "Saga (Saga, Book 2)"),
    ("Dune (Dune Chronicles, Book 1)", "Dune (Dune Chronicles, Book 2)"),
    ("三体: 第1巻", "三体: 第2巻"),
    # The row names no volume, and the number may be that of another book.
    ("Saga", "Saga: Volume 2"),
    ("Saga", "Saga (Saga, Book 2)"),
    ("Dune", "Dune (Dune Chronicles, Book 2)"),
    ("One Piece", "One Piece, Vol. 12"),
    ("One Piece", "One Piece (Volume Two)"),
    ("ワンピース", "ワンピース（2）"),
    ("Dune: House Atreides", "Dune: House Harkonnen"),
    ("Dune", "House Harkonnen (Dune: House Trilogy, Book 2)"),  # recorded
    ("Dune", "Dune (Omnibus)"),
    ("Dune", "Dune (Omnibus, Book 1)"),
    ("Dune", "Dune (Boxed Set, Books 1-3)"),
    ("Dune", "Dune: Books 1-3"),
    ("Foundation", "Foundation (Foundation Trilogy)"),
    ("Dune", "A Study Guide to Dune"),
    ("Dune", "Study Guide to Dune: Frank Herbert"),
    ("Dune", "Dune: A Study Guide"),
    ("Dune", "Dune (Study Guide)"),
    ("DUNE", "DUNE : The Graphic Novel, Book 1 : Dune"),  # recorded
]


@pytest.mark.parametrize("a,b", ALONE)
def test_a_place_in_a_series_or_an_edition_is_the_same_book(a, b):
    assert edition_agrees(a, b) and edition_agrees(b, a)


@pytest.mark.parametrize("a,b", OF_THE_WORK)
def test_a_subtitle_needs_the_work_and_the_author(a, b):
    for ours, theirs in ((a, b), (b, a)):
        assert not edition_agrees(ours, theirs)
        assert edition_agrees(ours, theirs, known_work=True)


@pytest.mark.parametrize("a,b", NEVER)
def test_another_book_is_refused_whatever_else_is_known(a, b):
    for ours, theirs in ((a, b), (b, a)):
        assert not edition_agrees(ours, theirs)
        assert not edition_agrees(ours, theirs, known_work=True)


def test_a_subtitle_that_is_another_answers_title_is_that_book():
    pair = ("The Lord of the Rings", "The Lord of the Rings: The Two Towers")
    assert edition_agrees(*pair, known_work=True, others=["Silmarillion"])
    assert not edition_agrees(*pair, known_work=True, others=["The Two Towers"])


@pytest.mark.parametrize("name", [None, 5, "", "???", ["Dune"]])
def test_an_odd_name_is_refused(name):
    assert edition_agrees("Dune", name, known_work=True) is False
    assert edition_agrees(name, "Dune", known_work=True) is False


def _answer(edition, **more):
    return {"title": "Curtain", "authors": "Agatha Christie", "isbn": "9780062074096",
            "publisher": "William Morrow", "titles": ["Curtain", edition], "isbn_titles": [edition], **more}


def test_answers_for_keeps_isbn_and_publisher_of_such_an_edition():
    subtitled = _answer("Curtain: Poirot's Last Case")
    assert openlibrary.answers_for("Curtain", [subtitled], has_author=True) == [subtitled]
    # Nobody checked an author: the work is used, and nothing of the edition.
    (without,) = openlibrary.answers_for("Curtain", [subtitled], has_author=False)
    assert (without["isbn"], without["publisher"]) == (None, None)
    # The subtitle is the title of another answer.
    other = {"title": "Poirot's Last Case", "isbn": "9780306406157"}
    (without,) = openlibrary.answers_for("Curtain", [subtitled, other], has_author=True)
    assert (without["isbn"], without["publisher"]) == (None, None)


def test_the_recorded_children_of_dune_keeps_its_details():
    docs = json.loads((Path(__file__).parent / "fixtures/openlibrary_search_series_note.json")
                      .read_text(encoding="utf-8"))["docs"]
    found = [openlibrary._search_result(doc) for doc in docs]
    (answer,) = openlibrary.answers_for("Children of Dune", found, has_author=True)
    assert (answer["isbn"], answer["publisher"], answer["publish_year"]) == (
        "9780441104024", "Ace", 1987)


@pytest.mark.parametrize("a,b,contradict,in_two_languages", [
    ("Dune: House Corrino", "Dune: House Atreides", True, True),
    ("Dune: House Corrino", "Dune (House Atreides)", True, True),
    ("Dune: House Corrino", "Dune: The Butlerian Jihad", True, False),
    ("Saga: Volume 1", "Saga: Volume 2", True, True),
    ("Sapiens: A Brief History of Humankind", "Sapiens: Eine kurze Geschichte der Menschheit", True, False),
    ("Sapiens: A Brief History of Humankind", "Sapiens: A Brief History of Mankind", False, False),
    ("Sapiens: A Brief History of Humankind", "Sapiens: A Graphic History", False, False),
    ("Dune: House Corrino", "Dune", False, False),
    ("Dune: House Corrino", "Dune: A Novel", False, False),
    ("Dune: House Corrino", "Dune: House Corrino (Unabridged)", False, False),
    ("Dune: House Corrino", "Mentats: House Atreides", False, False),
    ("", "Dune: House Corrino", False, False),
])
def test_two_subtitles_that_name_two_books(a, b, contradict, in_two_languages):
    for x, y in ((a, b), (b, a)):
        assert subtitles_contradict(x, y) is contradict
        assert subtitles_contradict(x, y, same_language=False) is in_two_languages
