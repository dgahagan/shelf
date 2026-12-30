"""Hardcover names everybody who worked on a book, and marks some single books as collections (#355)."""

from datetime import date
from unittest.mock import AsyncMock, patch

import pytest

from app.services import hardcover as hc
from app.services import provider_result


def _by(*people):
    return [{"contribution": role, "author": {"name": name}} for role, name in people]


@pytest.mark.parametrize("people, stored", [
    ([("Translator", "Mara Quell"), ("Author", "Ivo Tarn")], "Ivo Tarn"),
    ([("Author", "Ivo Tarn"), ("Narrator", "Lena Voss")], "Ivo Tarn"),
    ([(None, "Ivo Tarn"), ("narrator ", "Lena Voss")], "Ivo Tarn"),
    ([("Author", "Ivo Tarn"), ("Illustrator", "Odd Berg")], "Ivo Tarn, Odd Berg"),
    ([("Author", "Ivo Tarn"), ("Something new", "Odd Berg")], "Ivo Tarn, Odd Berg"),
    ([("Editor", "Pia Holm")], "Pia Holm"),
    ([("Author", None), ("Editor", "Pia Holm")], "Pia Holm"),
    ([(7, "Ivo Tarn"), (["Translator"], "Odd Berg")], "Ivo Tarn, Odd Berg"),
    ([], None),
])
def test_only_the_people_who_wrote_the_book_are_authors(people, stored):
    assert hc._author_names({"contributions": _by(*people)}) == stored


def _row(book_id, title, position, users, *, details=None, compilation=False, people=(("Author", "Seanan McGuire"),)):
    return {"position": position, "details": details, "book": {
        "id": book_id, "title": title, "release_year": 2016, "release_date": "2016-04-05", "cached_image": None,
        "canonical_id": None, "compilation": compilation, "users_count": users, "contributions": _by(*people)}}


# Wayward Children as Hardcover sent it on 2026-12-29, shortened.
WAYWARD = {"book_series": [
    _row(428383, "Every Heart a Doorway", 1, 1694, details="1", compilation=True),
    _row(1168140, "Każde serce to wrota. Patyki i kości", 1, 5, details="1-2", compilation=True),
    _row(1241445, "Cada corazón, un umbral", 1, 14, details="1",
         people=(("Translator", "María Pilar San Román"), ("Author", "Seanan McGuire"))),
    _row(430942, "Down Among the Sticks and Bones", 2, 728, details="2"),
    _row(439287, "Juice Like Wounds", 4.5, 116, details="4.5"),
]}
VOLUMES = [(1, "Every Heart a Doorway"), (2, "Down Among the Sticks and Bones"), (4.5, "Juice Like Wounds")]


async def _checked(payload):
    with patch.object(hc, "_graphql", new=AsyncMock(return_value=payload)) as sent:
        books = await hc.get_series_books("Wayward Children", "tok")
    return books, sent


async def _upcoming(payload):
    found = provider_result.found("hardcover", payload)
    with patch.object(hc, "_graphql_outcome", new=AsyncMock(return_value=found)) as sent:
        result = await hc.get_series_upcoming("Wayward Children", "tok", today=date(2026, 12, 29))
    return result.payload, sent


@pytest.mark.asyncio
@pytest.mark.parametrize("ask", [_checked, _upcoming])
async def test_a_book_marked_as_a_collection_by_mistake_keeps_its_place(ask):
    books, sent = await ask(WAYWARD)
    assert [(b["series_position"], b["title"]) for b in books] == VOLUMES
    assert {b["authors"] for b in books} == {"Seanan McGuire"}
    query = sent.call_args.args[0]
    assert "details" in query and "contributions { contribution author { name } }" in query


@pytest.mark.asyncio
@pytest.mark.parametrize("ask", [_checked, _upcoming])
@pytest.mark.parametrize("details, compilation, stays", [
    ("3", True, True), ("3.5", True, True), (" 3 ", True, True),
    ("3-4", False, False), ("3 – 4", False, False), ("3, 8, 11", False, False), ("3 & 4", False, False),
    ("3 and 4", False, False),
    (None, True, False), ("", True, False), ("Omnibus", True, False), (3, True, False),
    (None, False, True), ("Novella", False, True), (["1-2"], False, True),
])
async def test_what_counts_as_a_collection(ask, details, compilation, stays):
    payload = {"book_series": [_row(1, "First", 1, 500, details="1"),
                               _row(2, "Asked", 3, 400, details=details, compilation=compilation)]}
    books, _ = await ask(payload)
    assert ("Asked" in [b["title"] for b in books]) is stays


@pytest.mark.asyncio
async def test_an_isbn_lookup_and_the_library_ask_for_the_role():
    edition = {"id": 1, "isbn_13": "9780765385505", "book": {
        "id": 428383, "title": "Every Heart a Doorway",
        "contributions": _by(("Narrator", "Cynthia Hopkins"), ("Author", "Seanan McGuire"))}}
    found = provider_result.found("hardcover", {"editions": [edition]})
    with patch.object(hc, "_graphql_outcome", new=AsyncMock(return_value=found)) as sent:
        result = await hc.lookup_by_isbn("9780765385505", "tok")
    assert result.payload["authors"] == "Seanan McGuire"
    assert "contributions { contribution author { name } }" in sent.call_args.args[0]
