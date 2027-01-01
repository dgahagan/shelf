"""Usual ways to write a title that Open Library writes in another way (`title_forms`).

The fixture holds answers of Open Library from 2027-01-01, by the title that was asked
with `isbn=*`, with the lists of each work cut to three entries.
"""

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx

from app.routers import items_common
from app.services import openlibrary, synopsis, title_forms
from app.services.authors import in_another_script

URL = "https://openlibrary.org/search.json"
RECORDED = json.loads((Path(__file__).parent / "fixtures" / "openlibrary_search_forms.json").read_text("utf-8"))


async def _find(title, author, answers=RECORDED, **more):
    """`find_book` against `answers` by question: the ISBNs, and the questions asked."""
    asked = []

    def reply(request):
        asked.append(request.url.params["title"])
        return httpx.Response(200, json={"docs": answers.get(asked[-1], [])})

    with respx.mock:
        respx.get(URL).mock(side_effect=reply)
        async with httpx.AsyncClient() as client:
            found, _ = await openlibrary.find_book(title, author, client, **more)
    return [a["isbn"] for a in found], asked


@pytest.mark.parametrize("title,author,isbn,last", [
    # The answer was there and was refused.
    ("Naruto, Vol. 1", "Masashi Kishimoto", "9781569319000", None),
    ("Naruto, Vol. 2: The Worst Client", "Masashi Kishimoto", "1591161789", None),
    ("The Lord of the Rings: The Fellowship of the Ring", "J. R. R. Tolkien", "9780618002221", None),
    ("Berserk Deluxe Volume 1", "Kentaro Miura", "9781506711980", None),
    # The question found nothing, a shorter one does.
    ("Harry Potter and the Chamber of Secrets (Harry Potter, #2)", "J. K. Rowling", "0747538484",
     "Harry Potter and the Chamber of Secrets"),
    ("The Hunger Games (The Hunger Games, #1)", "Suzanne Collins", "9781407135397", "The Hunger Games"),
    ("Mistborn: The Final Empire (Mistborn, #1)", "Brandon Sanderson", "9780765377135",
     "Mistborn: The Final Empire"),
    ("One Piece, Volume 1: Romance Dawn (One Piece, #1)", "Eiichiro Oda", "9780613962988", "One Piece, Volume 1"),
    ("Fullmetal Alchemist, Vol. 3", "Hiromu Arakawa", "9780316285582", "Fullmetal Alchemist 3"),
    ("Attack on Titan, Vol. 1", "Hajime Isayama", "9781612620244", "Attack on Titan 1"),
])
async def test_a_title_in_another_form_is_found(title, author, isbn, last):
    isbns, asked = await _find(title, author)
    assert openlibrary.isbn_svc.canonical_isbn_pair(isbns[0]) == openlibrary.isbn_svc.canonical_isbn_pair(isbn)
    assert asked == [title, title, *filter(None, [last])]


async def test_a_title_that_is_found_asks_nothing_more():
    title = "Harry Potter and the Chamber of Secrets"
    isbns, asked = await _find(title, "J. K. Rowling")
    assert isbns and asked == [title]


@pytest.mark.parametrize("title,author,answers", [
    ("Naruto, Vol. 3", "Masashi Kishimoto", "Naruto, Vol. 1"),
    ("Naruto, Vol. 16", "Masashi Kishimoto", "Naruto, Vol. 1"),  # only the 3-in-1 edition
    ("Naruto", "Masashi Kishimoto", "Naruto, Vol. 1"),
    ("Naruto (Naruto, #1)", "Masashi Kishimoto", "Naruto, Vol. 1"),
    ("Fullmetal Alchemist, Vol. 1", "Hiromu Arakawa", "Fullmetal Alchemist 3"),  # only 3-in-1
    ("Attack on Titan, Vol. 2", "Hajime Isayama", "Attack on Titan 1"),
    ("One Piece, Vol. 1", "Eiichiro Oda", "One Piece 1"),  # only a Swedish edition
    ("The Hunger Games (The Hunger Games, #2)", "Suzanne Collins", "The Hunger Games"),
    ("The Lord of the Rings: The Return of the Shadow", "J. R. R. Tolkien",
     "The Lord of the Rings: The Fellowship of the Ring"),
    ("Berserk Deluxe Volume 14", "Kentaro Miura", "Berserk Deluxe Volume 1"),  # a box of 1 to 14
    ("Naruto, Vol. 1", None, "Naruto, Vol. 1: none"),
    ("Naruto, Vol. 1", "Akira Toriyama", "nobody"),
])
async def test_another_book_is_still_refused(title, author, answers):
    docs = RECORDED.get(answers, [])
    everything = {question: docs for question in (title, title_forms.shorter(title))}
    isbns, asked = await _find(title, author, everything)
    assert not any(isbns) and len(asked) <= 3


async def test_a_refused_isbn_stays_refused():
    isbns, _ = await _find("Naruto, Vol. 1", "Masashi Kishimoto", refused_isbn13="9781569319000")
    assert "9781569319000" not in isbns


async def test_a_search_that_was_not_answered_is_the_last():
    with respx.mock:
        route = respx.get(URL).mock(return_value=httpx.Response(503))
        async with httpx.AsyncClient() as client:
            assert await openlibrary.find_book("Naruto, Vol. 1", "M. K.", client) == ([], [])
    assert len(route.calls) == 1


def _answer(name, isbn="9781000000009", **more):
    """A search answer. `name` is what the edition is called, and the work too unless
    `work` says otherwise."""
    work = more.pop("work", name)
    return {"title": work, "work_title_with_subtitle": work, "isbn_titles": [name], "titles": [work, name],
            "authors": "A. Writer", "isbn": isbn, "work_key": f"{work}/{name}", "languages": ["eng"], **more}


def _taken(title, *answers, lang="en"):
    return [a["isbn_titles"][-1] for a in openlibrary._in_another_form(
        title, "A. Writer", list(answers), lang=lang, refused_isbn13=None)]


@pytest.mark.parametrize("title,work,edition", [
    ("Saga, Book 1", "Saga Volume 1", "Saga Volume 1"),
    ("The Walking Dead, Vol. 1: Days Gone Bye", "The Walking Dead, Book 1", "The Walking Dead, Book 1"),
    ("The Walking Dead, Book 1", "The Walking Dead, Vol. 1", "The Walking Dead, Vol. 1: Days Gone Bye"),
    ("The Stand, Part 1", "The Stand", "The Stand, Vol. 1"),
    ("Naruto, Vol. 1", "Naruto 1", "Naruto, Vol. 1: Includes Vols. 1, 2 & 3"),
    ("Naruto, Vol. 1", "Naruto 1", "Naruto, Vol. 1: The Official Coloring Book"),
    ("Naruto, Vol. 1", "Naruto 1", "Naruto, Vol. 1: Chapter Book"),
    ("Naruto, Vol. 1", "Naruto 1", "Naruto, Vol. 1: The Novel"),
    ("Naruto, Vol. 1", "Naruto 1", "Naruto, Vol. 1 (Collector's Edition)"),
    ("One Piece, Volume 1", "One Piece 1", "One Piece, Vol. 1: East Blue 1-2-3"),
    ("Invincible, Vol. 1", "Invincible", "Invincible, Vol. 1: Compendium"),
    ("Calculus, Vol. 1", "Calculus", "Calculus, Vol. 1: Solutions Manual"),
    ("Saga, Vol. 1", "Saga", "Saga, Vol. 1 Deluxe Edition"),
    ("Slime, Vol. 1: The Ways of the Monster Nation", "Slime 1 (light novel)", "Slime 1"),
    ("Overlord, Vol. 1", "Overlord 1 (light novel)", "Overlord 1"),
    ("Overlord, Vol. 1 (manga)", "Overlord, Vol. 1", "Overlord, Vol. 1 (light novel)"),
    ("The Hunger Games (The Hunger Games, #1)", "The Hunger Games", "The Hunger Games: Catching Fire, Mockingjay"),
    ("Twilight (Twilight, #1)", "Twilight", "Twilight: Director's Notebook"),
    ("Star Wars: Aftermath", "Aftermath", "Aftermath: Life Debt (Star Wars)"),
])
def test_an_addition_that_is_not_known_to_be_harmless_is_another_book(title, work, edition):
    assert _taken(title, _answer(edition, work=work)) == []


@pytest.mark.parametrize("title,work,edition", [
    ("Saga 1", "Saga Volume 1", "Saga Volume 1"),
    ("Saga, Vol. 2", "Saga Volume 2", "Saga Volume 2: New Edition"),
    ("Overlord, Vol. 1 (light novel)", "Overlord 1 (light novel)", "Overlord 1"),
    ("Batman, Vol. 1: The Court of Owls", "Batman 1", "Batman, Volume 1: The Court of Owls"),
    ("Star Wars: Aftermath", "Aftermath", "Aftermath (Star Wars)"),
    ("Dune (Dune, #1)", "Dune", "Dune"),
])
def test_a_harmless_addition_is_the_same_book(title, work, edition):
    assert _taken(title, _answer(edition, work=work)) == [edition]


def test_a_number_alone_takes_nothing_when_there_is_a_volume_and_a_book():
    volume, book = _answer("Saga, Vol. 1"), _answer("Saga, Book 1")
    assert _taken("Saga 1", volume, book) == []
    assert _taken("Saga, Vol. 1", volume, book) == ["Saga, Vol. 1"]


def test_a_named_volume_takes_one_without_a_name_only_when_it_is_the_only_one():
    bare = _answer("Guardians, Vol. 1", work="Guardians")
    assert _taken("Guardians, Vol. 1: Emperor Quill", bare) == ["Guardians, Vol. 1"]
    assert _taken("Guardians, Vol. 1: Emperor Quill", bare, _answer("Guardians, Vol. 1: Cosmic Avengers")) == []


@pytest.mark.parametrize("other", [
    "The Two Towers: Being the second part of The Lord of the Rings",
    "The Fellowship of the Ring (The Lord of the Rings, #1)",
])
def test_the_first_book_is_not_the_book_that_holds_the_series(other):
    title = "The Lord of the Rings (The Lord of the Rings, #1)"
    assert _taken(title, _answer("The Lord of the Rings"), _answer(other)) == []
    assert _taken(title, _answer("The Lord of the Rings")) == ["The Lord of the Rings"]


@pytest.mark.parametrize("edition,isbn,languages,lang,taken", [
    ("Saga, Tome 1", "9782365772013", [], "en", False),
    ("Saga, Tome 1", "9782365772013", [], "fr", True),
    ("Saga, Tome 1", "9781000000009", ["eng"], "en", False),
    ("Saga 1", "9782365772013", [], "en", False),
    ("Saga 1", "9781000000009", [], "en", True),
    ("Saga 1", "9781000000009", ["fre"], "en", False),
    ("Saga 1", None, [], "en", False),
    ("Saga, Band 1", "9783551744227", [], "de", True),
])
def test_an_edition_has_to_be_in_the_search_language(edition, isbn, languages, lang, taken):
    answer = _answer(edition, isbn, work="Saga 1", languages=languages)
    assert bool(_taken("Saga, Vol. 1", answer, lang=lang)) is taken


def test_the_best_answer_is_in_the_search_language():
    french, english = _answer("Dune", languages=["fre"]), _answer("Dune", languages=["eng"])
    assert openlibrary.best_answer([french, english], "en") is english
    assert openlibrary.best_answer([french], "en") is french
    assert openlibrary.best_answer([], "en") is None


async def test_the_cover_search_prefers_the_search_language(admin_client):
    answers = [_answer("Dune", "9782266320481", languages=["fre"]), _answer("Dune", languages=["eng"])]
    with patch("app.services.openlibrary.find_book", new=AsyncMock(return_value=(answers, answers))):
        isbn, _ = await items_common._search_isbn_for_item("Dune", "A. Writer", None)
    assert isbn == "9781000000009"


@pytest.mark.parametrize("a,b,same", [
    ("Naruto, Vol. 1", "Naruto 01", True),
    ("Naruto: Volume 1", "NARUTO vol 1", True),
    ("One Piece, Vol. 1: Romance Dawn", "One Piece: Volume 1 Romance Dawn (One Piece)", True),
    ("Batman, Vol. 1: The Court of Owls", "Batman, Vol. 1: I Am Gotham", False),
    ("Naruto, Vol. 1", "Naruto, Vol. 2", False),
    ("Naruto, Vol. 1", "Naruto, Vol. 11", False),
    ("Naruto, Vol. 1", "Naruto, Vol. 1-3", False),
    ("Naruto, Vol. 3", "Naruto, Vol. 1-3", False),
    ("Naruto, Vol. 1", "Naruto (3-in-1 Edition), Vol. 1", False),
    ("Naruto, Vol. 1", "Naruto, Vol. 1 (Omnibus)", False),
    ("Naruto, Vol. 1", "Naruto, Vol. 1 Box Set", False),
    ("Naruto, Vol. 1", "Naruto, Vol. 1, Part 2", False),
    ("Naruto, Vol. 1: Compendium", "Naruto, Vol. 1", False),
    ("Attack on Titan, Vol. 1", "Attack on Titan: No Regrets, Vol. 1", False),
    ("Naruto, Vol. 1", "Naruto", False),
])
def test_one_volume(a, b, same):
    assert bool(_taken(a, _answer(b))) is bool(_taken(b, _answer(a))) is same


@pytest.mark.parametrize("title,question", [
    ("Dune", None),
    ("Dune: House Atreides", None),
    ("Naruto 1", None),
    ("(untitled)", None),
    ("Dune (Dune, #1)", "Dune"),
    ("Naruto, Vol. 01", "Naruto 1"),
    ("Saga: Volume 2", "Saga 2"),
    ("Naruto, Vol. 2: The Worst Client (Naruto, #2)", "Naruto, Vol. 2"),
    ("Sapiens (A Graphic History) (Unabridged)", "Sapiens"),
])
def test_the_shorter_question(title, question):
    assert title_forms.shorter(title) == question


@pytest.mark.parametrize("wanted,found,differ", [
    ("Masashi Kishimoto", "岸本斉史", True),
    ("岸本斉史", "Masashi Kishimoto", True),
    ("Leo Tolstoy", "Лев Толстой", True),
    ("Hiromu Arakawa", "Makoto Inoue, 荒川弘", False),
    ("Frank Herbert", "Brian Herbert", False),
    ("岸本斉史", "尾田栄一郎", False),
    ("Masashi Kishimoto", None, False),
    (None, "岸本斉史", False),
])
def test_two_scripts(wanted, found, differ):
    assert in_another_script(wanted, found) is differ


@pytest.mark.parametrize("title,asked", [
    ("Dune (Dune, #1)", ["Dune (Dune, #1)", "Dune"]), ("Dune", ["Dune"])])
async def test_the_synopsis_search_asks_the_shorter_question_too(title, asked):
    async def search(question, author, client, **_):
        return [{"title": "Dune", "titles": ["Dune"], "authors": "Frank Herbert", "work_key": "/works/OL1W"}
                ] if question == "Dune" else []

    with patch("app.services.openlibrary.search_by_title_author", new=AsyncMock(side_effect=search)) as searched, \
            patch("app.services.openlibrary.get_work_description", new=AsyncMock(return_value="A desert.")):
        text = await synopsis.fetch_description(None, title, "Frank Herbert", None, series_name="Dune")
    assert text == "A desert."
    assert [call.args[0] for call in searched.await_args_list] == asked


@pytest.mark.parametrize("title,found", [
    ("Naruto, Vol. 2: The Worst Client", True), ("Naruto, Vol. 2", True), ("Naruto, Vol. 3: Dreams", False)])
async def test_the_synopsis_takes_the_volume_that_the_shorter_question_finds(title, found):
    def reply(request):
        question = request.url.params["title"]
        docs = RECORDED["Naruto, Vol. 2: The Worst Client"] if question in ("Naruto, Vol. 2", "Naruto 2") else []
        return httpx.Response(200, json={"docs": docs})

    with respx.mock, patch("app.services.openlibrary.get_work_description",
                           new=AsyncMock(return_value="A bridge.")), \
            patch("app.services.googlebooks.search_by_title_author", new=AsyncMock(return_value=[])):
        respx.get(URL).mock(side_effect=reply)
        async with httpx.AsyncClient() as client:
            text = await synopsis.fetch_description(None, title, "Masashi Kishimoto", client)
    assert text == ("A bridge." if found else None)
