"""A row for one volume never gets a book that holds several (`volume_check`).

The titles, pages and ISBNs are records of Open Library from 2027-01-01.
"""

from unittest.mock import AsyncMock, patch

import pytest

from app.services import openlibrary, synopsis, title_forms, volume_check
from app.services.authors import in_two_scripts, matches


def _doc(work, edition=None, isbn="9781421519753", *, subtitle=None, author="Tite Kubo", pages=None, language="eng"):
    found = {"title": edition or work, "isbn": [isbn], "language": [language], "publish_year": [2008]}
    if subtitle:
        found["subtitle"] = subtitle
    return {"key": f"/works/{isbn}", "title": work, "author_name": [author], "edition_count": 1, "isbn": [isbn],
            "language": [language], "number_of_pages_median": pages, "editions": {"docs": [found]}}


async def _find(title, author, *docs, **more):
    """The ISBNs `find_book` takes when every question gets `docs`, and the number of questions."""
    search = AsyncMock(return_value=[openlibrary._search_result(doc) for doc in docs])
    with patch("app.services.openlibrary.search_by_title_author", new=search):
        found, _ = await openlibrary.find_book(title, author, None, **more)
    return [a["isbn"] for a in found], search.await_count


BLEACH_1 = _doc("Bleach, Vol. 1")
BLEACH_1_TO_3 = _doc("Bleach #1-3", "Bleach #1", "9781421539928", subtitle="Vol. 1-3")
KENSHIN = {"author": "Nobuhiro Watsuki"}
KENSHIN_3 = _doc("Rurouni Kenshin 3", "Rurouni Kenshin, Volume 3", "9781591162506", **KENSHIN)
KENSHIN_7_TO_9 = _doc("Rurouni Kenshin, Vol. 3", "Rurouni Kenshin, Vol. 3 (VIZBIG Edition)", "9781421520759", **KENSHIN)


@pytest.mark.parametrize("title,author,right,thick", [
    ("Bleach 1", "Tite Kubo", BLEACH_1, BLEACH_1_TO_3),
    ("Rurouni Kenshin, Vol. 3", "Nobuhiro Watsuki", KENSHIN_3, KENSHIN_7_TO_9),
])
async def test_the_single_volume_is_taken_with_one_question(title, author, right, thick):
    for docs in ((right, thick), (thick, right)):
        assert await _find(title, author, *docs) == (right["isbn"], 1)
    isbns, asked = await _find(title, author, thick)
    assert isbns == [] and asked <= 3


async def test_without_an_author_the_thick_one_is_refused_too():
    assert (await _find("Rurouni Kenshin, Vol. 3", None, KENSHIN_7_TO_9))[0] == []


@pytest.mark.parametrize("title,edition", [
    ("Rurouni Kenshin, Vol. 1", "Rurouni Kenshin, Vol. 1: Includes Vols. 1, 2 And 3"),
    ("Rurouni Kenshin, Vol. 1", "Rurouni Kenshin, Vol. 1 (VIZBIG Edition) (Rurouni Kenshin)"),
    ("Naruto, Vol. 1", "Naruto, Vol. 1 (3-in-1 Edition)"),
    ("Naruto, Vol. 1", "Naruto 3In1, Volume 1"),
    ("Naruto 1", "Naruto 1: Two-in-One"),
    ("Saga, Vol. 1", "Saga, Vol. 1: Deluxe Edition"),
    ("Saga 1", "Saga 1 (Deluxe Edition)"),
    ("Fruits Basket, Vol. 1", "Fruits Basket, Vol. 1 (Collector's Edition)"),
    ("Death Note, Vol. 1", "Death Note, Vol. 1 (Black Edition)"),
    ("Attack on Titan 1", "Attack on Titan 1 (Omnibus)"),
    ("Attack on Titan 1", "Attack on Titan 1 (Colossal Edition)"),
    ("Vagabond, Vol. 1", "Vagabond, Vol. 1 (Definitive Edition)"),
    ("Monster, Vol. 1", "Monster, Vol. 1: The Perfect Edition"),
    ("Naruto, Vol. 1", "Naruto, Vol. 1 (Kanzenban)"),
    ("Naruto, Vol. 1", "Naruto, Vol. 1 (Massiv)"),
    ("Naruto, Vol. 1", "Naruto, Vol. 1 (Treasury Edition)"),
    ("Naruto, Vol. 1", "Naruto, Vol. 1 (Volumes I-III)"),
    ("Naruto, Vol. 1", "Naruto, Vol. 1 (1‐3)"),
    ("Saga: Book 1", "Saga: Volume 1"),
    ("Saga, Vol. 1", "Saga, Book 1"),
])
def test_a_thick_edition_is_refused(title, edition):
    answer = openlibrary._search_result(_doc(edition))
    assert volume_check.refuses(title, answer, [answer]) is True


@pytest.mark.parametrize("title,edition", [
    ("Berserk Deluxe 1", "Berserk Deluxe Volume 1"),
    ("Bleach, Vol. 1-3", "Bleach: Vol. 1-3"),
    ("Naruto (3-in-1 Edition), Vol. 1", "Naruto (3-in-1 Edition), Vol. 1: Includes Vols. 1, 2 & 3"),
    ("Ranma 1/2, Vol. 1", "Ranma 1/2, Vol. 1"),
    ("Ranma ½, Vol. 3", "Ranma 1/2, Vol. 3"),
    ("Saga, Vol. 1", "Saga, Vol. 1 (Turtleback School & Library Binding Edition)"),
    ("Saga, Vol. 1", "Saga, Vol. 1: Issues 1-6"),
    ("Saga, Vol. 1", "Saga, Vol. 1, 2nd Edition"),
    ("The Complete Peanuts, Vol. 1", "The Complete Peanuts, Vol. 1: 1950-1952"),
    ("Fahrenheit 451", "Fahrenheit 451 (Deluxe Edition)"),
    ("Naruto, Vol. 1", "Naruto, Vol. 1 (Premium Edition)"),
    ("The Treasury, Vol. 1", "The Treasury, Vol. 1"),
    ("Dune", "Dune (Deluxe Edition)"),
    ("Harry Potter, Book 1", "Harry Potter Book 1"),
    ("Saga 1", "Saga, Book 1"),
])
def test_what_is_not_refused(title, edition):
    answer = openlibrary._search_result(_doc(edition))
    assert volume_check.refuses(title, answer, [answer]) is False


@pytest.mark.parametrize("author", ["高橋留美子", "Rumiko Takahashi"])
@pytest.mark.parametrize("title", ["Ranma ½, Vol. 3", "Ranma 1/2, Vol. 3"])
async def test_only_the_work_is_filed_as_another_binding(title, author):
    ranma = _doc("Ranma 1/2, Vol. 3 [Deluxe Edition]", "Ranma ½, Vol. 3", "9781591160625", author="高橋留美子", pages=208)
    assert set((await _find(title, author, ranma))[0]) == {"9781591160625"}
    for other in ("Ranma ½, Vol. 2", "Ranma ½, Vol. 1", "Ranma ½, Vol. 12", "Ranma, Vol. 3"):
        assert (await _find(other, author, ranma))[0] == []


DRAGON_BALL = {"author": "鳥山 明 [Akira Toriyama]"}


async def test_a_thick_book_that_hides_it_is_known_by_its_pages():
    thick = _doc("Dragon Ball Z, Vol. 1", isbn="9781421520643", pages=528, **DRAGON_BALL)
    thin = _doc("Dragon Ball Z, Vol. 1", isbn="9781569319307", pages=192, **DRAGON_BALL)
    bound = _doc("Dragon Ball Z, Vol. 1", isbn="9798855136739", pages=146, **DRAGON_BALL)
    isbns, _ = await _find("Dragon Ball Z, Vol. 1", "Akira Toriyama", thick, thin, bound)
    assert isbns == ["9781569319307", "9798855136739"]
    assert (await _find("Dragon Ball Z, Vol. 1", "Akira Toriyama", thick))[0] == []
    # Two books that disagree say nothing, and two records of one book are one.
    assert (await _find("Dragon Ball Z, Vol. 1", "Akira Toriyama", thick, thin))[0] == []
    unknown = _doc("Dragon Ball Z, Vol. 1", isbn="9781569314975", **DRAGON_BALL)
    assert (await _find("Dragon Ball Z, Vol. 1", "Akira Toriyama", thick, unknown))[0] == ["9781569314975"]


@pytest.mark.parametrize("title,author,pages", [
    ("1Q84, Book 1", "村上春樹", [544]),
    ("Message to Adolf, Part 1", "手塚治虫", [648]),
    ("The Twelve Kingdoms, Vol. 1", "小野不由美", [464]),
    ("Buddha, Vol. 1", "手塚治虫", [400]),
    ("War and Peace, Vol. 1", "Leo Tolstoy", [700]),
    ("Fahrenheit 451", "Ray Bradbury", [256, 96]),
    ("Mistborn 1", "Brandon Sanderson", [541, 24]),
    ("War and Peace, Vol. 1", "Leo Tolstoy", [700, 330]),
    ("Naruto, Vol. 1", "Masashi Kishimoto", [192, 4]),
    ("Naruto, Vol. 1", "岸本斉史", [192, 4]),
])
async def test_the_pages_never_choose_the_thin_one_of_two_books(title, author, pages):
    docs = [_doc(title, isbn=isbn, author=author, pages=n)
            for isbn, n in zip(("9781569319307", "9781421519753"), pages)]
    assert (await _find(title, author, *docs))[0][0] == "9781569319307"


@pytest.mark.parametrize("title,edition,author,pages,found", [
    ("Mistborn, Book 1", "Mistborn, Book 1 (Deluxe Edition)", "Brandon Sanderson", 672, True),
    ("Divergent, Book 1", "Divergent, Book 1 (Collector's Edition)", "Veronica Roth", None, True),
    ("Saga, Vol. 1", "Saga, Vol. 1 (Library Edition)", "Brian K. Vaughan", 160, True),
    ("Saga, Vol. 1", "Saga, Vol. 1 (Library Edition)", "Brian K. Vaughan", None, False),
    ("Saga, Vol. 1", "Saga, Vol. 1: Deluxe Edition", "Brian K. Vaughan", 504, False),
    ("Saga 1", "Saga 1 (Deluxe Edition)", "Brian K. Vaughan", 504, False),
    ("Naruto, Book 1", "Naruto, Book 1 (Deluxe Edition)", "岸本斉史", 600, False),
    ("Mistborn, Book 1", "Mistborn, Book 1 (Omnibus)", "Brandon Sanderson", 1500, False),
])
async def test_another_binding_of_a_single_volume(title, edition, author, pages, found):
    bound = _doc(title, edition, "9781250868282", author=author, pages=pages)
    assert bool((await _find(title, author, bound))[0]) is found
    plain = _doc(title, isbn="9780765311788", author=author)
    for docs in ((plain, bound), (bound, plain)):
        assert set((await _find(title, author, *docs))[0]) == {"9780765311788"}


@pytest.mark.parametrize("title,contradicts", [
    ("Naruto, Vol. 1 (Naruto, #2)", True),
    ("Naruto 1 (Naruto, #2)", True),
    ("Naruto, Vol. 1: Uzumaki Naruto (Naruto, #2)", True),
    ("Naruto, Vol. 1 (Naruto, #1)", False),
    ("The Lightning Thief, Book 1 (Camp Half-Blood Chronicles, #2)", False),
    ("Dune, Part 2 (Dune, #1)", False),
    ("The Walking Dead, Book 1 (The Walking Dead, #1-12)", False),
    ("Fahrenheit 451 (Fahrenheit, #1)", False),
    ("Dune (Dune, #1)", False),
])
async def test_two_places_in_one_series(title, contradicts):
    assert volume_check.contradicts_itself(title) is contradicts
    if contradicts:
        assert await _find(title, "Tite Kubo", _doc("Naruto, Vol. 1")) == ([], 0)


@pytest.mark.parametrize("wanted,found,same", [
    ("Akira Toriyama", "鳥山 明 [Akira Toriyama]", True),
    ("鳥山 明", "鳥山 明 [Akira Toriyama]", True),
    ("Akira Toriyama", "Akira Toriyama (鳥山 明)", True),
    ("Masashi Kishimoto", "鳥山 明 [Akira Toriyama]", False),
    ("Kenta Toriyama", "鳥山 明 [Akira Toriyama]", False),
    ("Stephen King", "Richard Bachman (Peter Straub)", False),
])
def test_an_author_in_two_scripts(wanted, found, same):
    """Only for a caller that looks at the language too, so `matches` does not know it."""
    assert in_two_scripts(wanted, found) is same
    assert matches("Akira Toriyama", "鳥山 明 [Akira Toriyama]") is False
    assert matches("鳥山 明 [Akira Toriyama]", "鳥山 明 [Akira Toriyama]") is True


YUKIMURA = {"author": "幸村誠 (Makoto Yukimura)"}
VINLAND_FRENCH = _doc("ヴィンランド・サガ 1", "Vinland Saga (1)", "9782351423554", language="fre", pages=224, **YUKIMURA)
VINLAND_BOOK = _doc("ヴィンランド・サガ 1‐2", "Vinland Saga, Book One", "9781612624204", pages=471, **YUKIMURA)


@pytest.mark.parametrize("title,lang,isbns", [
    ("Vinland Saga 1", "en", set()),
    ("Vinland Saga 1", "de", set()),
    ("Vinland Saga 1", "fr", {"9782351423554"}),
    ("Vinland Saga, Book One", "en", {"9781612624204"}),
    ("Vinland Saga, Vol. 1", "en", set()),
])
async def test_an_author_in_two_scripts_needs_the_search_language(title, lang, isbns):
    found, _ = await _find(title, "Makoto Yukimura", VINLAND_FRENCH, VINLAND_BOOK, lang=lang)
    assert set(found) == isbns


async def test_a_german_volume_whose_number_has_no_word():
    record = _doc("ONE PIECE 1", "ONE PIECE 1", "9783551745811", subtitle="Das Abenteuer beginnt",
                  author="尾田栄一郎", language="ger")
    title = "One Piece, Band 1: Das Abenteuer beginnt"
    assert title_forms.shorter(title) == "One Piece 1"
    assert set((await _find(title, "Eiichiro Oda", record, lang="de"))[0]) == {"9783551745811"}
    assert (await _find("One Piece, Band 1: Romance Dawn", "Eiichiro Oda", record, lang="de"))[0] == []
    assert (await _find("One Piece, Band 2: Das Abenteuer beginnt", "Eiichiro Oda", record, lang="de"))[0] == []


@pytest.mark.parametrize("title,docs,used", [
    ("Saga, Book 1", [_doc("Saga Volume 1"), _doc("SAGA - Tome 1", isbn="9782365772013")], False),
    ("Saga, Vol. 1", [_doc("Saga Volume 1")], True),
    ("Bleach 1", [BLEACH_1_TO_3], False),
    ("Bleach 1", [BLEACH_1_TO_3, BLEACH_1], True),
])
def test_the_synopsis_is_as_strict(title, docs, used):
    answers = [openlibrary._search_result(doc) for doc in docs]
    found = synopsis.usable_answers(answers, title, "Tite Kubo")
    assert bool(found) is used and answers[0] not in (found if len(docs) > 1 else [])
