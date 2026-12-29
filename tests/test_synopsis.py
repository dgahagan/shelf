"""Tests for synopsis lookup and backfill (services/synopsis.py + endpoints)."""
import itertools
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx

from app import i18n
from app.database import get_db
from app.services import provider_result, synopsis, title_match
from tests.conftest import _insert_item
from tests.test_title_match import book_pairs

GB_URL = "https://www.googleapis.com/books/v1/volumes"
OL_SEARCH_URL = "https://openlibrary.org/search.json"


def _gb_volume(title="Dune", authors=("Frank Herbert",), description="A desert planet epic."):
    return {"items": [{"volumeInfo": {
        "title": title, "authors": list(authors), "description": description,
    }}]}


class TestFetchDescription:
    @pytest.mark.asyncio
    async def test_google_key_reaches_isbn_and_title_searches(self):
        isbn_lookup = AsyncMock(return_value=provider_result.no_match("google"))
        title_search = AsyncMock(return_value=[])
        with patch("app.services.googlebooks.lookup", new=isbn_lookup), \
             patch("app.services.openlibrary.search_by_title_author", new=AsyncMock(return_value=[])), \
             patch("app.services.googlebooks.search_by_title_author", new=title_search):
            await synopsis.fetch_description(
                "9780441013593", "Dune", "Frank Herbert", object(),
                google_api_key="google-key",
            )

        assert isbn_lookup.await_args.kwargs["api_key"] == "google-key"
        assert title_search.await_args.kwargs["api_key"] == "google-key"

    @respx.mock
    @pytest.mark.asyncio
    async def test_google_books_isbn_first(self):
        respx.get(GB_URL).mock(return_value=httpx.Response(200, json=_gb_volume()))
        async with httpx.AsyncClient() as client:
            desc = await synopsis.fetch_description("9780441013593", "Dune", "Frank Herbert", client)
        assert desc == "A desert planet epic."

    @respx.mock
    @pytest.mark.asyncio
    async def test_openlibrary_work_fallback(self):
        # Google Books has the volume but no description
        respx.get(GB_URL).mock(return_value=httpx.Response(200, json=_gb_volume(description=None)))
        respx.get(OL_SEARCH_URL).mock(return_value=httpx.Response(200, json={"docs": [{
            "key": "/works/OL893415W", "title": "Dune", "author_name": ["Frank Herbert"],
        }]}))
        respx.get("https://openlibrary.org/works/OL893415W.json").mock(
            return_value=httpx.Response(200, json={"description": {"value": "From Open Library."}}))
        async with httpx.AsyncClient() as client:
            desc = await synopsis.fetch_description("9780441013593", "Dune", "Frank Herbert", client)
        assert desc == "From Open Library."

    @respx.mock
    @pytest.mark.asyncio
    async def test_author_guard_rejects_study_guide(self):
        # OL returns a study guide by a different author, then GB title search
        # returns the same wrong author — no description should be accepted.
        respx.get(GB_URL).mock(return_value=httpx.Response(200, json=_gb_volume(
            title="Dune (SparkNotes)", authors=("SparkNotes Editors",), description="Study guide.")))
        respx.get(OL_SEARCH_URL).mock(return_value=httpx.Response(200, json={"docs": [{
            "key": "/works/OL1W", "title": "Dune Study Guide", "author_name": ["SparkNotes Editors"],
        }]}))
        async with httpx.AsyncClient() as client:
            desc = await synopsis.fetch_description(None, "Dune", "Frank Herbert", client)
        assert desc is None

    @respx.mock
    @pytest.mark.asyncio
    async def test_hardcover_fallback_when_gb_quota_dead(self):
        # Google Books 429 (per-IP quota), OL not needed — Hardcover has it
        respx.get(GB_URL).mock(return_value=httpx.Response(429, json={"error": {"code": 429}}))
        respx.post("https://api.hardcover.app/v1/graphql").mock(
            return_value=httpx.Response(200, json={"data": {"search": {"results": {
                "hits": [{"document": {
                    "id": "1", "title": "The Singularity Trap",
                    "author_names": ["Dennis E. Taylor"],
                    "description": "From Hardcover.",
                }}],
            }}}}))
        async with httpx.AsyncClient() as client:
            desc = await synopsis.fetch_description(
                "9781978665101", "The Singularity Trap", "Dennis E. Taylor",
                client, hc_token="hc-test-token")
        assert desc == "From Hardcover."

    @respx.mock
    @pytest.mark.asyncio
    async def test_hardcover_skipped_without_token(self):
        respx.get(GB_URL).mock(return_value=httpx.Response(429))
        respx.get(OL_SEARCH_URL).mock(return_value=httpx.Response(200, json={"docs": []}))
        async with httpx.AsyncClient() as client:
            desc = await synopsis.fetch_description(None, "Dune", "Frank Herbert", client)
        assert desc is None  # no Hardcover call attempted (respx would 404 it)

    @respx.mock
    @pytest.mark.asyncio
    async def test_no_isbn_no_title(self):
        async with httpx.AsyncClient() as client:
            assert await synopsis.fetch_description(None, None, None, client) is None

    @respx.mock
    @pytest.mark.asyncio
    async def test_network_errors_swallowed(self):
        respx.get(GB_URL).mock(side_effect=httpx.ConnectError("down"))
        respx.get(OL_SEARCH_URL).mock(side_effect=httpx.ConnectError("down"))
        async with httpx.AsyncClient() as client:
            assert await synopsis.fetch_description("9780441013593", "Dune", "Frank Herbert", client) is None


class TestSlugTitles:
    def test_searchable_title_deslugs(self):
        assert synopsis._searchable_title("mark-hatmaker-no-holds-barred-fighting") == \
            "mark hatmaker no holds barred fighting"
        assert synopsis._searchable_title("Winter_Time_Camping") == "Winter Time Camping"
        # Normal titles (with spaces) keep their hyphens
        assert synopsis._searchable_title("The Three-Body Problem") == "The Three-Body Problem"

    def test_title_close_enough(self):
        assert synopsis._title_close_enough(
            "mark hatmaker no holds barred fighting", "No Holds Barred Fighting") is True
        assert synopsis._title_close_enough(
            "winter time camping", "The Art of French Cooking") is False
        assert synopsis._title_close_enough("anything", None) is False

    @respx.mock
    @pytest.mark.asyncio
    async def test_authorless_slug_needs_title_match(self):
        # De-slugged search finds two results: an unrelated book first, the
        # real one second. Only the title-matching one may supply the work.
        respx.get(GB_URL).mock(return_value=httpx.Response(429))
        respx.get(OL_SEARCH_URL).mock(return_value=httpx.Response(200, json={"docs": [
            {"key": "/works/OL1W", "title": "Completely Different Book",
             "author_name": ["Someone Else"]},
            {"key": "/works/OL2W", "title": "No Holds Barred Fighting",
             "author_name": ["Mark Hatmaker"]},
        ]}))
        respx.get("https://openlibrary.org/works/OL2W.json").mock(
            return_value=httpx.Response(200, json={"description": "A grappling manual."}))
        async with httpx.AsyncClient() as client:
            desc = await synopsis.fetch_description(
                None, "mark-hatmaker-no-holds-barred-fighting", None, client)
        assert desc == "A grappling manual."


def _both_ways(*pairs):
    return [pair for a, b in pairs for pair in ((a, b), (b, a))]


HARDCASTLE = "The {} Deaths of Evelyn Hardcastle"


class TestTitlesInEveryScript:
    """The guard for an item with no author. It is not symmetric: a found title
    that is a part of ours is accepted, and the reverse is not."""

    @pytest.mark.parametrize("ours,found", _both_ways(
        # Another title with the same number
        ("Идиот 1", "Война 1"),
        ("Ιλιάδα 1", "Οδύσσεια 1"),
        ("三体 1", "流浪地球 1"),
        ("الأيام 1", "الحرافيش 1"),
        # Another volume
        ("The Walking Dead Volume 1", "The Walking Dead Volume 2"),
        ("The Walking Dead Volume 1 Part 2", "The Walking Dead Volume 2 Part 1"),
        ("Мёртвые души. Том 1", "Мёртвые души. Том 2"),
        ("ワンピース 1", "ワンピース 2"),
        ("ロード・オブ・ザ・リング 1", "ロード・オブ・ザ・リング 2"),
        ("カラマーゾフの兄弟 上", "カラマーゾフの兄弟 下"),
        ("ハリー・ポッターと賢者の石", "ハリー・ポッターと秘密の部屋"),
        # A hyphen before the volume number, and a part number they share
        ("Мёртвые души. Том I Часть 1", "Мёртвые души. Том-II Часть 1"),
        # One volume mark apart, in a title long enough to outvote it
        ("ダ・ヴィンチ・コード 上", "ダ・ヴィンチ・コード 下"),
        ("ロード・オブ・ザ・リング 上巻", "ロード・オブ・ザ・リング 下巻"),
        # The enclosed marks for the first, middle and last volume
        ("罪と罰\u32a4", "罪と罰\u32a5"),
        ("罪と罰\u32a4", "罪と罰\u32a6"),
        ("罪と罰\u32a5", "罪と罰\u32a6"),
        # One mark apart
        ("\u0930\u093e\u092e", "\u0930\u094b\u092e"),
        ("\u30cf\u30cf", "\u30d1\u30d1"),
        ("\u30cf\u30cf", "\u30cf\u309c\u30cf\u309c"),
        # An accent does not cut a word into single letters that match
        ("\u0141o\u0301dz\u0301", "A\u00f1o"),
        ("P\u00e2t\u00e9", "\u00c9t\u00e9"),
        ("T\u00edtulo", "T"),
        ("M\u00e1s", "S\u00e9"),
        # Another volume, its number a word
        ("The Bad Beginning: Book the First", "The Bad Beginning: Book the Second"),
        ("Mistborn: The Graphic Edition, Volume One", "Mistborn: The Graphic Edition, Volume Two"),
        ("Capital: Volume One Part Two", "Capital: Volume Two Part One"),
        ("The Walking Dead Compendium Volume One", "The Walking Dead Compendium Volume Two"),
        ("Collected Stories Volume One", "Collected Stories Volume Two"),
        ("My First Book of Animals", "My Second Book of Animals"),
        ("Der Zauberberg: Erster Band", "Der Zauberberg: Zweiter Band"),
        ("Krieg und Frieden: Band eins", "Krieg und Frieden: Band zwei"),
        ("Eragon: Das erste Buch", "Eragon: Das zweite Buch"),
        ("Les Misérables: Tome premier", "Les Misérables: Tome deuxième"),
        ("Les Misérables: Tome un", "Les Misérables: Tome deux"),
        ("Les Misérables: Première partie", "Les Misérables: Seconde partie"),
        ("I promessi sposi: Volume primo", "I promessi sposi: Volume secondo"),
        ("I promessi sposi: Parte prima", "I promessi sposi: Parte seconda"),
        ("De ontdekking van de hemel: Deel een", "De ontdekking van de hemel: Deel twee"),
        ("De ontdekking van de hemel: Eerste deel", "De ontdekking van de hemel: Tweede deel"),
        ("Мёртвые души: Том первый", "Мёртвые души: Том второй"),
        ("Мёртвые души. Том первый", "Мёртвые души. Том второй"),
        ("Война и мир. Книга первая", "Война и мир. Книга вторая"),
        ("Тихий Дон: Книга третья", "Тихий Дон: Книга четвёртая"),
        ("ロード・オブ・ザ・リング 前編", "ロード・オブ・ザ・リング 後編"),
        ("デスノート ザ・ラスト・ネーム 前編", "デスノート ザ・ラスト・ネーム 後編"),
    ))
    def test_another_title_is_refused(self, ours, found):
        assert synopsis._title_close_enough(ours, found) is False

    @pytest.mark.parametrize("ours,found", _both_ways(
        ("Война и мир", "Война и мир"),
        ("Война и мир", "ВОЙНА И МИР"),
        ("三体", "三体"),
        ("채식주의자", "채식주의자"),
        ("गोदान", "गोदान!"),
        ("كِتَاب الأيام", "كتاب الأيام"),
        ("Чёрный обелиск", "Черный обелиск"),
        ("Οδύσσεια", "ΟΔΥΣΣΕΙΑ"),
        ("الأيام \u0662", "الأيام 2"),
        ("\u30cf\u30cf", "\uff8a\uff8a"),
        ("\u30d1\u30d1", "\u30cf\u309c\u30cf\u309c"),
        ("\u30ac\u30ac", "\u30ab\u309b\u30ab\u309b"),
        ("三体 \uff12", "三体 2"),
        ("\u00c9t\u00e9", "Ete"),
        ("Hawai\u02bbi", "Hawaii"),
        ("Rocky \u2161", "Rocky II"),
        ("\u00bd", "1/2"),
        ("ダ・ヴィンチ・コード 上", "ダ・ヴィンチ・コード 上"),
        ("罪と罰\u32a4", "罪と罰上"),
        (HARDCASTLE.format("7\u00bd"), HARDCASTLE.format("7 1/2")),
    ))
    def test_the_same_title_is_accepted(self, ours, found):
        assert synopsis._title_close_enough(ours, found) is True

    @pytest.mark.parametrize("ours,found", [
        ("mark hatmaker no holds barred fighting", "No-Holds-Barred Fighting"),
        ("1984 george orwell 2004", "1984"),
        ("20 000 leagues under the sea", "20,000 Leagues Under the Sea"),
        ("20,000 Leagues Under the Sea", "20000 Leagues Under the Sea"),
        ("20000 Leagues Under the Sea Illustrated Classic Edition",
         "20,000 Leagues Under the Sea Illustrated Classic Edition"),
        # A number word with no volume word beside it is an ordinary word.
        ("ready player one ernest cline 2011", "Ready Player One"),
    ])
    def test_a_found_title_that_is_part_of_ours_is_accepted(self, ours, found):
        assert synopsis._title_close_enough(ours, found) is True

    @pytest.mark.parametrize("ours,found,accepted", [
        # A number the found title repeats must be repeated in ours
        ("Red Moon Volume 1", "Red Moon Volume 1 Part 1", False),
        # Seven words of ten are enough, six are not
        ("red moon rises over silent winter harbour",
         "red moon rises over silent winter harbour before dawn breaks", True),
        ("red moon rises over silent winter",
         "red moon rises over silent winter before every dawn breaks", False),
        # The stop words of the found title do not count
        ("Hobbit", "The Hobbit", True),
    ], ids=["repeated-number", "seven-of-ten", "six-of-ten", "stop-word"])
    def test_where_the_line_is(self, ours, found, accepted):
        assert synopsis._title_close_enough(ours, found) is accepted

    @pytest.mark.parametrize("ours", ["Dune", "三体", "???", ""])
    @pytest.mark.parametrize("found", [None, "", "???"])
    def test_a_found_title_with_no_word_is_refused(self, ours, found):
        assert synopsis._title_close_enough(ours, found) is False

    @staticmethod
    async def _fetch(title, authors, found_title):
        """What `fetch_description` stores when Open Library answers with one book."""
        respx.get(GB_URL).mock(return_value=httpx.Response(200, json={}))
        respx.get(OL_SEARCH_URL).mock(return_value=httpx.Response(200, json={"docs": [{
            "key": "/works/OL1W", "title": found_title, "author_name": ["Лев Толстой"]}]}))
        respx.get("https://openlibrary.org/works/OL1W.json").mock(
            return_value=httpx.Response(200, json={"description": "About it."}))
        async with httpx.AsyncClient() as client:
            return await synopsis.fetch_description(None, title, authors, client)

    @pytest.mark.parametrize("title,authors,found,stored", [
        ("Идиот 1", None, "Война 1", None),
        ("Война и мир", None, "Война и мир", "About it."),
        # The right author is not enough.
        ("Идиот 1", "Лев Толстой", "Война и мир", None),
        ("Война и мир", "Лев Толстой", "ВОЙНА И МИР", "About it."),
        ("Мёртвые души. Том первый", None, "Мёртвые души. Том второй", None),
    ], ids=["another-title", "own-title", "author-only", "author-and-title", "another-word-volume"])
    @respx.mock
    @pytest.mark.asyncio
    async def test_the_description_that_is_stored(self, title, authors, found, stored):
        assert await self._fetch(title, authors, found) == stored


# ── Another book of the same series ─────────────────────────────────────────

RINGS = "The Lord of the Rings"
TOLKIEN = "J. R. R. Tolkien"
FELLOWSHIP, TOWERS = "The Fellowship of the Ring", "The Two Towers"
with_and_without_author = pytest.mark.parametrize("authors", [TOLKIEN, None], ids=["author", "no-author"])


PROVIDERS = ["hardcover", "openlibrary", "google"]
each_provider = pytest.mark.parametrize("provider", PROVIDERS)


@dataclass
class Book:
    """One answer of a provider's search. `edition` is the title and the subtitle of
    the edition Open Library ranks first, `names` are Hardcover's alternative titles."""

    title: str
    subtitle: str | None = None
    text: str | None = "The text."
    author: str = TOLKIEN
    isbns: tuple = ()
    edition: tuple | None = None
    names: tuple = ()


def _serve(provider, books, router=respx):
    """`provider` answers a title search with `books`, in its own shape, and the other
    two with nothing. Nobody knows the item's ISBN. Returns the routes of the Open
    Library works, one for each book."""
    volumes = [{"volumeInfo": {
        "title": b.title, "subtitle": b.subtitle, "authors": [b.author], "description": b.text,
        "industryIdentifiers": [
            {"type": "ISBN_13" if len(isbn.replace("-", "")) == 13 else "ISBN_10", "identifier": isbn}
            for isbn in b.isbns]}} for b in books] if provider == "google" else []
    docs = [{"key": f"/works/OL{n}W", "title": b.title, "subtitle": b.subtitle,
             "author_name": [b.author], "isbn": list(b.isbns),
             **({"editions": {"docs": [dict(zip(("title", "subtitle"), b.edition))]}} if b.edition else {})}
            for n, b in enumerate(books)] if provider == "openlibrary" else []
    hits = [{"document": {"id": str(n), "title": b.title, "subtitle": b.subtitle,
                          "author_names": [b.author], "description": b.text, "isbns": list(b.isbns),
                          "alternative_titles": list(b.names)}}
            for n, b in enumerate(books)] if provider == "hardcover" else []

    def google(request):
        # The lookup by ISBN asks the same address first.
        by_isbn = request.url.params["q"].startswith("isbn:")
        return httpx.Response(200, json={"items": [] if by_isbn else volumes})

    router.get(GB_URL).mock(side_effect=google)
    router.get(OL_SEARCH_URL).mock(return_value=httpx.Response(200, json={"docs": docs}))
    router.post("https://api.hardcover.app/v1/graphql").mock(return_value=httpx.Response(
        200, json={"data": {"search": {"results": {"hits": hits}}}}))
    return [router.get(f"https://openlibrary.org/works/OL{n}W.json").mock(
        return_value=httpx.Response(200, json={"description": b.text} if b.text else {}))
        for n, b in enumerate(books)]


async def _look_up(title, authors, **fields):
    async with httpx.AsyncClient() as client:
        return await synopsis.fetch_description(
            fields.pop("isbn", None), title, authors, client, hc_token="hc-test-token", **fields)


class TestAnotherBookOfTheSeries:
    """`books` are what one provider answers, in order: (title, subtitle, description)."""

    @staticmethod
    def _answer(provider, books):
        if provider == "openlibrary":
            return _serve(provider, [Book(title, sub, text) for title, sub, text in books])
        return _serve(provider, [Book(f"{title}: {sub}" if sub else title, None, text)
                                 for title, sub, text in books])

    async def _fetch(self, provider, books, title, authors, subtitle=None):
        self.works = self._answer(provider, books)
        async with httpx.AsyncClient() as client:
            return await synopsis.fetch_description(
                None, title, authors, client, hc_token="hc-test-token", subtitle=subtitle)

    @pytest.mark.parametrize("provider", ["hardcover", "openlibrary", "google"])
    @pytest.mark.parametrize("title,subtitle", [(f"{RINGS}: {FELLOWSHIP}", None), (RINGS, FELLOWSHIP)],
                             ids=["in-the-title", "stored"])
    @with_and_without_author
    @respx.mock
    async def test_its_text_is_not_used(self, provider, title, subtitle, authors):
        books = [(RINGS, FELLOWSHIP, None), (RINGS, TOWERS, "About Towers.")]
        assert await self._fetch(provider, books, title, authors, subtitle) is None

    @pytest.mark.parametrize("provider", ["hardcover", "openlibrary", "google"])
    @pytest.mark.parametrize("title,subtitle", [(f"{RINGS}: {FELLOWSHIP}", None), (RINGS, FELLOWSHIP)],
                             ids=["in-the-title", "stored"])
    @with_and_without_author
    @respx.mock
    async def test_the_search_goes_on_to_the_right_book(self, provider, title, subtitle, authors):
        books = [(RINGS, TOWERS, "About Towers."), (RINGS, FELLOWSHIP, "About Fellowship.")]
        assert await self._fetch(provider, books, title, authors, subtitle) == "About Fellowship."
        if provider == "openlibrary":
            assert [work.called for work in self.works] == [False, True]

    @pytest.mark.parametrize("provider", ["hardcover", "openlibrary", "google"])
    @with_and_without_author
    @respx.mock
    async def test_a_bare_answer_counts_only_without_a_second_book(self, provider, authors):
        """Beside *The Two Towers*, a bare *The Lord of the Rings* may be either book."""
        bare = (RINGS, None, "About one of them.")
        assert await self._fetch(
            provider, [bare], RINGS, authors, FELLOWSHIP) == "About one of them."
        assert await self._fetch(
            provider, [(RINGS, TOWERS, "About Towers."), bare], RINGS, authors, FELLOWSHIP) is None

    @pytest.mark.parametrize("provider", ["hardcover", "openlibrary", "google"])
    @pytest.mark.parametrize("title,own,other", [
        ("Saga", "Fire", "Firestorm"), ("Saga", "Firestorm", "Fire"),
        ("三体", "黒暗森林", "黒暗森林外伝")], ids=["longer", "shorter", "japanese"])
    @pytest.mark.parametrize("stored", [False, True], ids=["in-the-title", "stored"])
    @with_and_without_author
    @respx.mock
    async def test_a_subtitle_that_starts_with_the_other_is_another_book(
            self, provider, title, own, other, stored, authors):
        books = [(title, other, "The other."), (title, own, "Its own.")]
        name, subtitle = (title, own) if stored else (f"{title}: {own}", None)
        assert await self._fetch(provider, books, name, authors, subtitle) == "Its own."

    @pytest.mark.parametrize("provider,both_fields", [
        ("hardcover", False), ("openlibrary", False), ("google", False), ("openlibrary", True)])
    @pytest.mark.parametrize("title,subtitle", [
        ("Game Engine Black Book: Wolfenstein 3D", "Wolfenstein 3D"),
        ("Saga: Volume 1", "Volume One"), ("Saga: Volume 1", "VOLUME 1!"),
        ("三体：第1巻", "第一巻"), ("Animal Farm", "Animal Farm")])
    @with_and_without_author
    @respx.mock
    async def test_a_subtitle_that_stands_in_the_title_too(
            self, provider, both_fields, title, subtitle, authors):
        """The item's own title is the answer. Open Library may hold the subtitle twice too."""
        books = [(title, subtitle if both_fields else None, "Its own.")]
        assert await self._fetch(provider, books, title, authors, subtitle) == "Its own."
        assert await self._fetch(provider, books, title, authors) == "Its own."

    @pytest.mark.parametrize("provider", ["hardcover", "openlibrary", "google"])
    @with_and_without_author
    @respx.mock
    async def test_a_doubled_subtitle_still_refuses_the_next_volume(self, provider, authors):
        books = [("Saga", "Volume 2", "The other."), ("Saga", "Volume 1", "Its own.")]
        assert await self._fetch(
            provider, books, "Saga: Volume 1", authors, "Volume 1") == "Its own."

    @pytest.mark.parametrize("provider", ["hardcover", "google"])
    @respx.mock
    async def test_a_book_called_like_the_stored_subtitle_is_not_the_item(self, provider):
        assert await self._fetch(
            provider, [("A Novel", None, "Wrong.")], "Dune", None, "A Novel") is None

    @pytest.mark.parametrize("provider", ["hardcover", "google"])
    @respx.mock
    async def test_a_longer_title_is_used_only_when_the_item_is_not_found(self, provider):
        """A pin: without an author, nothing tells a book about *Dune* from *Dune*."""
        companion, dune = ("Dune: A Novel Companion", None, "About it."), ("Dune", "A Novel", "Its own.")
        assert await self._fetch(provider, [companion, dune], "Dune", None, "A Novel") == "Its own."
        assert await self._fetch(provider, [companion], "Dune", None, "A Novel") == "About it."

    @pytest.mark.parametrize("provider", ["hardcover", "openlibrary", "google"])
    @pytest.mark.parametrize("title,subtitle,found,found_subtitle", [
        (f"{RINGS}: {FELLOWSHIP}", None, RINGS, None),
        (RINGS, FELLOWSHIP, RINGS, None),
        ("Dune", "A Novel", "Dune", None),
        (f"{RINGS}: {FELLOWSHIP}", None, f"{RINGS}: The Fellowship of the Rlng", None),
    ], ids=["bare-answer", "bare-answer-stored", "a-novel", "mistyped"])
    @respx.mock
    async def test_a_bare_or_a_mistyped_title_still_gives_the_text(
            self, provider, title, subtitle, found, found_subtitle):
        """A pin."""
        books = [(found, found_subtitle, "The text.")]
        assert await self._fetch(provider, books, title, TOLKIEN, subtitle) == "The text."

    @respx.mock
    async def test_an_editions_subtitle_refuses_no_work(self):
        """A pin: the edition Open Library ranks first may be another book's."""
        self._answer("openlibrary", [(RINGS, None, "The text.")])
        respx.get(OL_SEARCH_URL).mock(return_value=httpx.Response(200, json={"docs": [{
            "key": "/works/OL0W", "title": RINGS, "author_name": [TOLKIEN],
            "editions": {"docs": [{"title": RINGS, "subtitle": TOWERS}]}}]}))
        async with httpx.AsyncClient() as client:
            assert await synopsis.fetch_description(
                None, f"{RINGS}: {FELLOWSHIP}", TOLKIEN, client) == "The text."

    @pytest.mark.parametrize("how", ["button", "backfill"])
    @respx.mock
    def test_the_stored_subtitle_reaches_the_check(self, how, admin_client, db):
        item_id = _insert_item(db, title=RINGS, subtitle=FELLOWSHIP, isbn=None, authors=TOLKIEN)
        db.commit()
        self._answer("openlibrary", [(RINGS, TOWERS, "About Towers."),
                                     (RINGS, FELLOWSHIP, "About Fellowship.")])
        if how == "button":
            assert admin_client.post(f"/api/items/{item_id}/fetch-synopsis").json() == {"ok": True}
        else:
            assert _backfill(admin_client)[-1]["success"] == 1
        assert _row(db, item_id)[0] == "About Fellowship."

    @respx.mock
    def test_the_button_stores_no_text_of_a_longer_subtitle(self, admin_client, db):
        item_id = _insert_item(db, title="Saga: Fire", isbn=None, authors=TOLKIEN)
        db.commit()
        self._answer("openlibrary", [("Saga", "Firestorm", "Wrong."), ("Saga", "Fire", "Its own.")])
        assert admin_client.post(f"/api/items/{item_id}/fetch-synopsis").json() == {"ok": True}
        assert _row(db, item_id)[0] == "Its own."


# ── Which answer is the item's book ─────────────────────────────────────────

ISBN = "9780306406157"
AUTHOR = "A. Kumar"
EYE, PLACE = "The Eye of the World", "Book 1 of The Wheel of Time"
WHEEL = "The Wheel of Time"
HUMANKIND = "A Brief History of Humankind"
# (one title, the other title, the series, one book?). Each holds both ways round.
BRACKETS = [
    *(("Sapiens" + bracket, f"Sapiens: {HUMANKIND}", None, True) for bracket in (
        " (Unabridged)", " (Deluxe Edition)", " (2nd Edition)", " [Audiobook]", " (Illustrated) (Unabridged)",
        "（新装版）", " (3. Auflage)")),
    ("Sapiens (Unabridged)", "Sapiens (Illustrated)", None, True),
    (f"{EYE} ({WHEEL}, #1)", f"{EYE}: A Tale of Two Rivers", WHEEL, True),
    (f"{EYE} ({WHEEL}: Book 1)", f"{EYE}: A Tale of Two Rivers", WHEEL, True),
    (f"{EYE} ({WHEEL}, #1) (Unabridged)", f"{EYE}: A Tale of Two Rivers", WHEEL, True),
    (f"{EYE}: A Tale of Two Rivers ({WHEEL}, #1)", f"{EYE}: Book One", WHEEL, True),
    # The volume in the bracket counts.
    ("Saga (Volume 2)", "Saga: Volume One", None, False),
    ("Saga (Volume 2) (Unabridged)", "Saga: Volume One", None, False),
    ("Saga (Saga, #2)", "Saga: Volume One", "Saga", False),
    (f"{EYE} ({WHEEL}, #1)", f"{EYE}: Book 2 of {WHEEL}", WHEEL, False),
    (f"{EYE}: A Tale of Two Rivers ({WHEEL}, #1)", f"{EYE}: Book 2 of {WHEEL}", WHEEL, False),
    (f"{EYE} ({WHEEL}, #1)", f"{EYE} ({WHEEL}, #2)", WHEEL, False),
    # Other words stay part of the title.
    ("Sapiens (A Graphic History)", f"Sapiens: {HUMANKIND}", None, False),
    ("Sapiens (The Unabridged Guide)", f"Sapiens: {HUMANKIND}", None, False),
    (f"{EYE} (The Long Road, #1)", f"{EYE}: A Tale of Two Rivers", WHEEL, False),
    (f"{EYE} ({WHEEL}, #1)", f"{EYE}: A Tale of Two Rivers", None, False),
    # The bracket hides no other book.
    ("Dune (Unabridged)", "Dune Messiah (Unabridged)", None, False),
    (f"{RINGS}: {TOWERS} (Unabridged)", f"{RINGS}: {FELLOWSHIP}", None, False),
    ("(Unabridged)", "Dune", None, False),
]


def _about(title, subtitle=None, **more):
    return Book(title, subtitle, **{"text": f"About {title}: {subtitle}.", "author": AUTHOR, **more})


LISTS = {
    # (the item's title, author and ISBN; the answers; which one is used)
    "right one second": (("Dune", AUTHOR), [_about("Dune Messiah"), _about("Dune")], 1),
    "right one has no text": (("Dune", AUTHOR), [_about("Dune", text=None), _about("Dune Messiah")], None),
    "right one has no text, bare series": (
        ("Dune: House Atreides", AUTHOR), [_about("Dune: House Atreides", text=None), _about("Dune")], None),
    "bare name, two books": (
        (RINGS, AUTHOR), [_about(RINGS, TOWERS), _about(RINGS, "The Return of the King")], None),
    "bare name in front of the right book": (
        (f"{RINGS}: {TOWERS}", AUTHOR), [_about(RINGS), _about(TOWERS)], 1),
    "briefer first": (("A Brief History of Time", AUTHOR),
                      [_about("A Briefer History of Time"), _about("A Brief History of Time")], 1),
    "aliens first": (("Alien", AUTHOR), [_about("Aliens"), _about("Alien")], 1),
    "bare, siblings known": (
        ("Dune: House Atreides", AUTHOR), [_about("Dune"), _about("Dune", "House Harkonnen")], None),
    "no author, exact second": (("Dune Messiah", None), [_about("Dune"), _about("Dune Messiah")], 1),
    "no author, file name": (
        ("mark-hatmaker-no-holds-barred-fighting", None),
        [_about("Completely Different Book"), _about("No Holds Barred Fighting")], 1),
    "no author, file name and year": (
        ("1984_george_orwell_2004", None), [_about("Animal Farm"), _about("1984")], 1),
    "ISBN proves the second": (
        ("L'Étranger", AUTHOR, ISBN), [_about("La Peste"), _about("The Stranger", isbns=(ISBN,))], 1),
    # Known costs and limits. Do not "correct" these.
    # Lost: a second record of the right book, without a text, and a graphic history.
    "duplicate record without text": (
        ("Sapiens", AUTHOR),
        [_about("Sapiens", text=None), _about("Sapiens", "A Brief History of Humankind")], None),
    "full title, bare name and a sibling": (
        ("Sapiens: A Brief History of Humankind", AUTHOR),
        [_about("Sapiens"), _about("Sapiens", "A Graphic History")], None),
    # Wrong: only an author tells these books from the item's.
    "no author, long title": (
        ("Война и мир", None),
        [_about("Война и мир / Voĭna i mir"), _about("Война и мир", "лекции о романе")], 1),
    "no author, part of ours only": (("Dune Messiah", None), [_about("Dune")], 0),
}


class TestTheItemsOwnBook:
    @each_provider
    @pytest.mark.parametrize("item,answers,used", LISTS.values(), ids=LISTS.keys())
    async def test_a_list_of_answers(self, provider, item, answers, used):
        title, author, isbn = (*item, None)[:3]
        with respx.mock(assert_all_called=False) as router:
            works = _serve(provider, answers, router)
            found = await _look_up(title, author, isbn=isbn)
        assert found == (None if used is None else answers[used].text)
        if provider == "openlibrary" and used is not None:
            # No request for the text of an answer that is not used.
            assert [work.called for work in works] == [n == used for n in range(len(works))]

    @respx.mock
    async def test_a_yes_without_a_text_sends_the_search_on(self):
        """Not to the unsure answer behind it, but to the next provider."""
        _serve("openlibrary", [_about("Sapiens", text="From Open Library.")])
        hits = [{"document": {"title": "Sapiens", "author_names": [AUTHOR]}},
                {"document": {"title": "Sapiens: A Graphic History", "author_names": [AUTHOR],
                              "description": "Unsure."}}]
        respx.post("https://api.hardcover.app/v1/graphql").mock(return_value=httpx.Response(
            200, json={"data": {"search": {"results": {"hits": hits}}}}))
        assert await _look_up("Sapiens", AUTHOR) == "From Open Library."

    @each_provider
    @pytest.mark.parametrize("ours,theirs", itertools.product(
        ["9780306406157", "0306406152", "0-306-40615-2", "978-0-306-40615-7"], repeat=2))
    @respx.mock
    async def test_the_isbn_is_proof_in_every_form(self, provider, ours, theirs):
        _serve(provider, [_about("La Peste"), _about("The Stranger", isbns=("0804429588", theirs))])
        assert await _look_up("L'Étranger", AUTHOR, isbn=ours) == "About The Stranger: None."

    @each_provider
    @pytest.mark.parametrize("ours,theirs", [
        ("080442957X", "9780804429573"), ("9780804429573", "0-8044-2957-x"), ("080442957X", "080442957X")])
    @respx.mock
    async def test_an_isbn_that_ends_in_x_is_proof(self, provider, ours, theirs):
        _serve(provider, [_about("The Stranger", isbns=(theirs,))])
        assert await _look_up("L'Étranger", AUTHOR, isbn=ours) == "About The Stranger: None."

    @each_provider
    @pytest.mark.parametrize("isbn", ["9780306406158", "0306406153", "9780306406"])
    @respx.mock
    async def test_an_invalid_isbn_on_both_sides_proves_nothing(self, provider, isbn):
        _serve(provider, [_about("The Stranger", isbns=(isbn,))])
        assert await _look_up("L'Étranger", AUTHOR, isbn=isbn) is None

    @each_provider
    @pytest.mark.parametrize("title", ["Dune", "The Dosadi Experiment"])
    @respx.mock
    async def test_another_author_is_refused_with_the_right_isbn(self, provider, title):
        """With the right title it is a pin."""
        _serve(provider, [_about(title, author="SparkNotes Editors", isbns=(ISBN,))])
        assert await _look_up("Dune", "Frank Herbert", isbn=ISBN) is None

    @pytest.mark.parametrize("title,subtitle,book,used", [
        ("Der Prozeß", None, {"names": ("Der Prozess", "Le Procès")}, True),
        ("Der Prozeß", "Roman", {"names": ("Le Procès", "Der Prozeß: Roman")}, True),
        ("Der Prozeß", None, {"names": ("Le Procès",)}, False),
        ("Der Prozeß", None, {}, False),
    ])
    @pytest.mark.parametrize("author", [AUTHOR, None], ids=["author", "no-author"])
    @respx.mock
    async def test_an_alternative_title_of_hardcover(self, title, subtitle, book, used, author):
        _serve("hardcover", [_about("The Castle"), _about("The Trial", **book)])
        found = await _look_up(title, author, subtitle=subtitle)
        assert found == ("About The Trial: None." if used else None)

    @pytest.mark.parametrize("title,work,edition,used", [
        ("Der Prozeß", "The Trial", ("Der Prozeß",), True),
        ("Der Prozeß", "The Trial", ("Der Prozeß", "Roman"), True),
        ("Der Prozeß: Roman", "The Trial", ("Der Prozeß", "Roman"), True),
        ("L'Étranger", "The Stranger", ("L'etranger",), True),
        ("ワンピース 1", "ワンピース", ("ワンピース 1",), True),
        ("Catch-22: 50th Anniversary Edition", "Catch-22", ("Catch-22", "50th Anniversary Edition"), True),
        ("Der Prozeß", "Das Schloss", ("Das Schloß",), False),
        # The text is the work's, and the work is another volume.
        ("ワンピース 1", "ワンピース 2", ("ワンピース 1",), False),
        ("One Piece, Vol. 1", "One Piece, Vol. 2", ("One Piece, Vol. 1",), False),
        ("Saga Volume 1", "Saga Volume 2 Part 1", ("Saga Volume 1",), False),
        ("One Piece, Vol. 1", "One Piece, Vol. 2: Buggy the Clown", ("One Piece, Vol. 1",), False),
        ("My Hero Academia 1", "My Hero Academia 2: Rampage", ("My Hero Academia 1",), False),
        # A known limit: a bare number behind a long title is not read as a volume.
        ("My Hero Academia 1", "My Hero Academia 2 Part 1", ("My Hero Academia 1",), True),
    ])
    async def test_an_edition_of_open_library(self, title, work, edition, used):
        with respx.mock(assert_all_called=False) as router:
            route, = _serve("openlibrary", [_about(work, edition=edition)], router)
            found = await _look_up(title, AUTHOR)
        assert found == (f"About {work}: None." if used else None)
        assert route.called is used

    @pytest.mark.parametrize("title,wrong,right", [
        ("ワンピース 1", _about("ワンピース 2", edition=("ワンピース 1",)), _about("ワンピース 1")),
        ("One Piece, Vol. 1", _about("One Piece, Vol. 2", edition=("One Piece, Vol. 1",)),
         _about("One Piece, Volume 1")),
        ("Saga Volume 1", _about("Saga Volume 2 Part 1", edition=("Saga Volume 1",)), _about("Saga Volume 1")),
        ("One Piece, Vol. 1", _about("One Piece, Vol. 2: Buggy the Clown", edition=("One Piece, Vol. 1",)),
         _about("One Piece, Vol. 1")),
        ("My Hero Academia 1", _about("My Hero Academia 2: Rampage", edition=("My Hero Academia 1",)),
         _about("My Hero Academia 1")),
        # The bare title of an edition is no proof.
        ("Dune", _about("Dune", "House Atreides", edition=("Dune", "House Atreides")), _about("Dune")),
    ])
    async def test_an_edition_does_not_beat_the_right_work(self, title, wrong, right):
        with respx.mock(assert_all_called=False) as router:
            works = _serve("openlibrary", [wrong, right], router)
            assert await _look_up(title, AUTHOR) == right.text
        assert [work.called for work in works] == [False, True]

    @pytest.mark.parametrize("text", ["The text.", None], ids=["text", "no-text"])
    @pytest.mark.parametrize("author", [AUTHOR, None], ids=["author", "no-author"])
    async def test_an_edition_is_a_yes(self, author, text):
        """It wins over the unsure answer in front of it, also when it has no text."""
        with respx.mock(assert_all_called=False) as router:
            works = _serve("openlibrary", [
                _about("Der Prozeß", "A Guide"), _about("The Trial", edition=("Der Prozeß",), text=text)], router)
            assert await _look_up("Der Prozeß", author) == text
        assert [work.called for work in works] == [False, True]

    @each_provider
    @pytest.mark.parametrize("title,subtitle,wrong,right", [
        ("Fire and Blood", None, "Blood and Fire", "Fire and Blood"),
        (EYE, PLACE, PLACE, f"{EYE}: {PLACE}"),
        ("frank-herbert-dune", "Messiah", "Dune", "Dune: Messiah"),
    ], ids=["word-order", "place-in-a-series", "file-name"])
    @pytest.mark.parametrize("wrong_first", [True, False])
    async def test_the_whole_name_wins_in_both_orders(
            self, provider, title, subtitle, wrong, right, wrong_first):
        books = [_about(wrong, author="Frank Herbert"), _about(right, author="Frank Herbert")]
        with respx.mock(assert_all_called=False) as router:
            _serve(provider, books if wrong_first else books[::-1], router)
            found = await _look_up(title, "Frank Herbert", subtitle=subtitle)
        assert found == books[1].text

    @each_provider
    @pytest.mark.parametrize("one,other,series,used", BRACKETS)
    @pytest.mark.parametrize("apart", [False, True], ids=["in-the-title", "apart"])
    async def test_a_bracket_at_the_end(self, provider, one, other, series, used, apart):
        """`apart`: the subtitle is in the field of its own, on the item and in the answer."""
        def fields(name):
            main, tail = title_match.split_subtitle(name)
            return (main, tail) if apart and tail and "(" not in main else (name, None)

        for ours, theirs in ((one, other), (other, one)):
            with respx.mock(assert_all_called=False) as router:
                _serve(provider, [_about(*fields(theirs), text="The text.")], router)
                title, subtitle = fields(ours)
                found = await _look_up(title, AUTHOR, subtitle=subtitle, series_name=series)
            assert found == ("The text." if used else None), (ours, theirs)

    @respx.mock
    async def test_a_bracket_in_front_of_the_stored_subtitle(self):
        _serve("google", [_about("Sapiens", HUMANKIND, text="Its own.")])
        assert await _look_up("Sapiens (Unabridged)", AUTHOR, subtitle=HUMANKIND) == "Its own."

    @pytest.mark.parametrize("edition", [{"names": ("Der Prozeß (Ungekürzt)",)}, {"names": ("Der Prozeß",)}])
    @pytest.mark.parametrize("title", ["Der Prozeß", "Der Prozeß (Ungekürzte Ausgabe)"])
    @respx.mock
    async def test_a_bracket_in_an_alternative_title(self, title, edition):
        _serve("hardcover", [_about("The Trial", text="Its own.", **edition)])
        assert await _look_up(title, AUTHOR) == "Its own."

    @each_provider
    async def test_a_bracket_does_not_hide_a_second_book(self, provider):
        answers = [_about("Sapiens", HUMANKIND), _about("Sapiens", "A Graphic History")]
        with respx.mock(assert_all_called=False) as router:
            _serve(provider, answers, router)
            assert await _look_up("Sapiens (Unabridged)", AUTHOR) is None

    @each_provider
    @pytest.mark.parametrize("subtitle", ["Animal Farm", "ANIMAL FARM!", "The Animal Farm"])
    @pytest.mark.parametrize("title", ["Animal Farm", "animal-farm"])
    @pytest.mark.parametrize("author", [AUTHOR, None], ids=["author", "no-author"])
    @pytest.mark.parametrize("found", [("Animal Farm", None), ("Animal Farm", "A Fairy Story"),
                                       ("Animal Farm: A Fairy Story", None), ("Animal Farm", "Animal Farm")])
    @respx.mock
    async def test_a_stored_subtitle_that_repeats_the_title_says_nothing(
            self, provider, title, subtitle, author, found):
        _serve(provider, [_about("Animal Tales"), _about(*found, text="Its own.")])
        assert await _look_up(title, author, subtitle=subtitle) == "Its own."

    @each_provider
    @pytest.mark.parametrize("author", [AUTHOR, None], ids=["author", "no-author"])
    @pytest.mark.parametrize("title,subtitle", [
        ("Game Engine Black Book: Wolfenstein 3D", "Wolfenstein 3D"), ("Saga: Volume 1", "Volume 1")])
    @respx.mock
    async def test_a_subtitle_in_both_fields_of_the_answer(self, provider, title, subtitle, author):
        """On either side or on both, it is there once."""
        for stored, sent in ((subtitle, None), (None, subtitle), (subtitle, subtitle)):
            _serve(provider, [_about("Saga: Volume 2"), _about(title, sent, text="Its own.")])
            assert await _look_up(title, author, subtitle=stored) == "Its own.", (stored, sent)

    @each_provider
    @pytest.mark.parametrize("title,subtitle,found,used", [
        ("Fire and Blood", None, "Blood and Fire", True),
        ("frank-herbert-dune", "Messiah", "Dune", True),
        ("frank-herbert-dune", "Messiah", "Dune Messiah", True),
        ("frank-herbert-dune", "Messiah", "Dune: House Atreides", False),
        (EYE, PLACE, PLACE, False),
    ])
    @respx.mock
    async def test_the_same_answers_alone(self, provider, title, subtitle, found, used):
        _serve(provider, [_about(found, author="Frank Herbert", text="The text.")])
        assert await _look_up(title, "Frank Herbert", subtitle=subtitle) == ("The text." if used else None)

    @each_provider
    @pytest.mark.parametrize("title,author,found,used", [
        ("frank-herbert-dune", "Frank Herbert", "Dune", True),
        ("frank-herbert-dune", "Frank Herbert", "Dune Messiah", False),
        ("dune-messiah", "Frank Herbert", "Dune", False),
        ("mark-hatmaker-no-holds-barred-fighting", "Mark Hatmaker", "No-Holds-Barred Fighting", True),
        ("mark-hatmaker-no-holds-barred-fighting", None, "No-Holds-Barred Fighting", True),
        ("frank-herbert", "Frank Herbert", "???", False),
        # Not a file name: the author's words count.
        ("Frank Herbert Dune", "Frank Herbert", "Dune", False),
    ])
    @respx.mock
    async def test_a_title_made_from_a_file_name(self, provider, title, author, found, used):
        _serve(provider, [Book(found, author=author or "Somebody Else")])
        assert await _look_up(title, author) == ("The text." if used else None)

    @respx.mock
    async def test_a_file_name_is_a_yes(self):
        """It wins over an unsure answer in front of it."""
        _serve("hardcover", [_about("Frank Herbert Dune: A Graphic Novel", author="Frank Herbert"),
                             _about("Dune", author="Frank Herbert")])
        assert await _look_up("frank-herbert-dune", "Frank Herbert") == "About Dune: None."

    @pytest.mark.parametrize("answers", [3, 4])
    def test_a_yes_wins_wherever_it_stands(self, answers):
        """G320: with three and four answers, not only two."""
        others = ["Dune: House Atreides", "Dune Messiah", "Dune (Dune Chronicles, #1)", "Dune: Part One"]
        for chosen in itertools.combinations(others, answers - 1):
            for order in itertools.permutations([*chosen, "Dune"]):
                got = synopsis.usable_answers([{"title": t} for t in order], "Dune", None)
                assert [answer["title"] for answer in got] == ["Dune"], order

    def test_the_providers_order_stays_among_equals(self):
        titles = ["Sapiens: A Brief History", "Dune", "Sapiens: A Brief History of Humankind"]
        got = synopsis.usable_answers([{"title": t} for t in titles], "Sapiens", None)
        assert [answer["title"] for answer in got] == [titles[0], titles[2]]

    # Typed out from the design's measurement: the only pairs where the answer differs
    # from `BOOK_PAIRS`, which is the table of the import and the links.
    OTHER_ANSWER = [
        ({"Moby-Dick", "Moby-Dick - The Whale"}, False),
        ({"Saga: Volume 1", "Saga: Volume 1: Book 1 of the Saga"}, False),
        ({"Bad Science: The Colour of Truth", "Bad Science: The Color of Truth"}, True),
    ]

    def test_every_pair_of_the_import(self):
        differ = []
        for ours, found, one_book, _linked in book_pairs():
            answer = {"title": found[0], "authors": AUTHOR}
            if found[1]:
                answer["work_title_with_subtitle"] = ": ".join(found)
            used = bool(synopsis.usable_answers([answer], ours[0], AUTHOR, subtitle=ours[1]))
            if used is not one_book:
                differ.append(({": ".join(filter(None, book)) for book in (ours, found)}, used))
        assert len(differ) == 6
        assert all(pair in self.OTHER_ANSWER for pair in differ)

    def test_an_answer_without_the_new_fields_is_judged_by_its_title(self):
        """G87."""
        for title, used in (("Dune", True), ("Dune Messiah", False), (None, False)):
            answer = {"title": title, "authors": AUTHOR}
            assert bool(synopsis.usable_answers([answer], "Dune", AUTHOR, isbn=ISBN)) is used


class TestASubtitleThatOnlyNamesTheSeries:
    """Hardcover stores one for many items. It proves the volume, never another book."""

    @each_provider
    @pytest.mark.parametrize("series_name", [None, "The Wheel of Time"], ids=["no-series", "series"])
    @pytest.mark.parametrize("ours,theirs", [
        (PLACE, "A Novel"), ("A Novel", PLACE), (PLACE, None), (PLACE, PLACE),
        ("The Wheel of Time, Book 1", "A Novel"), ("A Novel", "The Wheel of Time, Book 1")])
    @respx.mock
    async def test_the_book_keeps_its_text(self, provider, series_name, ours, theirs):
        _serve(provider, [_about("The Great Hunt"), _about(EYE, theirs, text="About the Eye.")])
        found = await _look_up(EYE, AUTHOR, subtitle=ours, series_name=series_name)
        assert found == "About the Eye."

    @each_provider
    @pytest.mark.parametrize("answers", [
        [_about(EYE, "Book 2 of The Wheel of Time")],
        [_about(EYE, "A Novel"), _about(EYE, "Book 2 of The Wheel of Time")],
        [_about("The Great Hunt", "Book 2 of The Wheel of Time")],
    ], ids=["another-volume", "a-second-book", "another-title"])
    async def test_another_volume_is_refused(self, provider, answers):
        with respx.mock(assert_all_called=False) as router:
            _serve(provider, answers, router)
            assert await _look_up(EYE, AUTHOR, subtitle=PLACE) is None

    @pytest.mark.parametrize("how", ["button", "backfill"])
    @pytest.mark.parametrize("place,series_name", [
        (PLACE, None), (PLACE, "The Wheel of Time"), ("Book 1, The Wheel of Time", "The Wheel of Time")])
    @respx.mock
    def test_the_stored_fields_reach_the_check(self, how, place, series_name, admin_client, db):
        item_id = _insert_item(db, title=EYE, subtitle=place, series_name=series_name, isbn=None,
                               authors=AUTHOR)
        db.commit()
        _serve("openlibrary", [_about(EYE, "A Novel", text="About the Eye.")])
        if how == "button":
            assert admin_client.post(f"/api/items/{item_id}/fetch-synopsis").json() == {"ok": True}
        else:
            assert _backfill(admin_client)[-1]["success"] == 1
        assert _row(db, item_id)[0] == "About the Eye."


def _closest(title):
    return f"The closest answer was “{title}”. Its title is different, so its synopsis was not used."


class TestTheClosestAnswer:
    """What the button says when nothing was stored. The bulk fill says nothing."""

    def _press(self, client, db, title="L'Étranger", authors=AUTHOR, **fields):
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('hardcover_token', 't')")
        item_id = _insert_item(db, title=title, isbn=None, authors=authors, **fields)
        db.commit()
        return client.post(f"/api/items/{item_id}/fetch-synopsis").json()

    @pytest.mark.parametrize("provider", ["hardcover", "google"])
    @respx.mock
    def test_the_first_refused_one_is_named_once(self, provider, admin_client, db):
        _serve(provider, [_about("The Fall", text=None), _about("The Stranger", author="Another Writer"),
                          _about("The Stranger", "A Novel"), _about("La Peste")])
        assert self._press(admin_client, db) == {
            "ok": False, "message": "No synopsis found", "closest": _closest("The Stranger: A Novel")}

    @respx.mock
    def test_hardcover_comes_before_google_books(self, admin_client, db):
        _serve("google", [_about("La Peste")])
        respx.post("https://api.hardcover.app/v1/graphql").mock(return_value=httpx.Response(200, json={
            "data": {"search": {"results": {"hits": [{"document": {
                "title": "The Stranger", "author_names": [AUTHOR], "description": "x"}}]}}}}))
        assert self._press(admin_client, db)["closest"] == _closest("The Stranger")

    @respx.mock
    def test_a_later_provider_that_knows_the_book_ends_it(self, admin_client, db):
        _serve("google", [_about("L'Étranger")])
        respx.post("https://api.hardcover.app/v1/graphql").mock(return_value=httpx.Response(200, json={
            "data": {"search": {"results": {"hits": [{"document": {
                "title": "The Stranger", "author_names": [AUTHOR], "description": "x"}}]}}}}))
        assert self._press(admin_client, db) == {"ok": True}

    @pytest.mark.parametrize("provider,answers,item", [
        ("hardcover", [_about("The Stranger", author="Another Writer")], {}),
        ("google", [_about("The Stranger", text=None)], {}),
        ("openlibrary", [_about("The Stranger")], {}),
        ("hardcover", [], {}),
        # Without an author any answer of the search would be named.
        ("hardcover", [_about("The Stranger")], {"authors": None}),
        # "Its title is different" would not be true.
        ("hardcover", [_about(RINGS), _about(RINGS, "The Return of the King", text=None)],
         {"title": RINGS, "subtitle": TOWERS}),
        ("hardcover", [_about(f"{RINGS} (Unabridged)"), _about(RINGS, "The Return of the King", text=None)],
         {"title": RINGS, "subtitle": TOWERS}),
    ], ids=["another-author", "no-text", "open-library", "no-answer", "no-author", "own-title",
            "own-title-and-edition"])
    @respx.mock
    def test_when_nothing_is_named(self, provider, answers, item, admin_client, db):
        _serve(provider, answers)
        answer = self._press(admin_client, db, **item)
        assert answer == {"ok": False, "message": "No synopsis found"}

    @pytest.mark.parametrize("title", [
        '<b>Bold</b> & "quoted"', "100 %s", "%(title)s %d 50%", "Ein „Titel“ “x”", "{x} $& \\1"])
    @respx.mock
    def test_an_odd_title_is_kept_as_it_is(self, title, admin_client, db):
        _serve("hardcover", [_about(title)])
        assert self._press(admin_client, db)["closest"] == _closest(title)

    def test_an_item_changed_meanwhile_names_nothing(self, admin_client, db, monkeypatch):
        """A text was found, so no answer was refused for its title."""
        item_id = _waiting(db)

        async def fetch(isbn, title, authors, client, refused, **keys):
            refused.append("Dune Messiah")
            _write("UPDATE items SET title = 'Emma' WHERE id = ?", item_id)
            return "Fetched"

        monkeypatch.setattr(synopsis, "fetch_description", fetch)
        answer = admin_client.post(f"/api/items/{item_id}/fetch-synopsis").json()
        assert answer == {"ok": False, "message": CHANGED}

    @respx.mock
    def test_the_bulk_fill_names_nothing(self, admin_client, db):
        _serve("google", [_about("The Stranger")])
        _insert_item(db, title="L'Étranger", isbn=None, authors=AUTHOR)
        db.commit()
        progress, done = _backfill(admin_client)
        assert progress == {"type": "progress", "current": 1, "total": 1, "title": "L'Étranger",
                            "status": "not found"}
        assert done == {"type": "done", "success": 0, "failed": 1, "total": 1}


class TestStripHtml:
    def test_cleans_api_rich_text(self):
        # Import inside the test: app.main import needs the isolated-DB fixture
        from app.main import strip_html
        assert strip_html("Great. [**PDF**](https://spam.example/x) End.") == "Great.  End."
        assert strip_html("<p>First</p><p>**bold** &amp; _ital_</p>") == "First\nbold & ital"
        assert strip_html("snake_case and a_b survive") == "snake_case and a_b survive"
        assert strip_html("Line<br>break") == "Line\nbreak"
        assert strip_html(None) == ""


class TestFetchSynopsisEndpoint:
    @respx.mock
    def test_updates_item(self, admin_client, db):
        item_id = _insert_item(db, title="Dune", isbn="9780441013593", authors="Frank Herbert")
        db.execute("COMMIT")
        respx.get(GB_URL).mock(return_value=httpx.Response(200, json=_gb_volume()))

        resp = admin_client.post(f"/api/items/{item_id}/fetch-synopsis")
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        row = db.execute("SELECT description FROM items WHERE id = ?", (item_id,)).fetchone()
        assert row["description"] == "A desert planet epic."

    @respx.mock
    def test_not_found_reports_failure(self, admin_client, db):
        item_id = _insert_item(db, title="Obscure", isbn="9780000000187", authors="Nobody")
        db.execute("COMMIT")
        respx.get(GB_URL).mock(return_value=httpx.Response(200, json={}))
        respx.get(OL_SEARCH_URL).mock(return_value=httpx.Response(200, json={"docs": []}))

        resp = admin_client.post(f"/api/items/{item_id}/fetch-synopsis")
        assert resp.json()["ok"] is False

    def test_missing_item(self, admin_client):
        resp = admin_client.post("/api/items/99999/fetch-synopsis")
        assert resp.json()["ok"] is False

    def test_viewer_forbidden(self, viewer_client, db):
        item_id = _insert_item(db)
        db.execute("COMMIT")
        resp = viewer_client.post(f"/api/items/{item_id}/fetch-synopsis")
        assert resp.status_code in (401, 403)


class TestBackfillStream:
    def _events(self, resp):
        return [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]

    @respx.mock
    def test_backfills_missing_only(self, admin_client, db):
        needs = _insert_item(db, title="Dune", isbn="9780441013593", authors="Frank Herbert")
        _insert_item(db, title="Has Desc", isbn="9780000000262", description="already set")
        _insert_item(db, title="A Game", isbn=None, media_type="game")
        db.execute("COMMIT")
        respx.get(GB_URL).mock(return_value=httpx.Response(200, json=_gb_volume()))

        resp = admin_client.get("/api/synopses/backfill/stream")
        events = self._events(resp)
        done = events[-1]
        assert done["type"] == "done"
        assert done["total"] == 1
        assert done["success"] == 1
        row = db.execute("SELECT description FROM items WHERE id = ?", (needs,)).fetchone()
        assert row["description"] == "A desert planet epic."

    def test_empty_when_nothing_missing(self, admin_client, db):
        _insert_item(db, description="already set")
        db.execute("COMMIT")
        resp = admin_client.get("/api/synopses/backfill/stream")
        events = self._events(resp)
        assert events == [{"type": "done", "success": 0, "failed": 0, "total": 0}]

    def test_admin_only(self, editor_client):
        resp = editor_client.get("/api/synopses/backfill/stream")
        assert resp.status_code in (401, 403)


# ── The item changes while the lookup runs ──────────────────────────────────

OLD = "2001-01-01 00:00:00"
CHANGED = "The item changed during the search, so the synopsis was not saved. Try again."
#: What happens to the item during the lookup -> whether it has a synopsis after.
MEANWHILE = {
    "typed": ("UPDATE items SET description = 'Mine' WHERE id = ?", True),
    "retitled": ("UPDATE items SET title = 'Emma' WHERE id = ?", False),
    "other-subtitle": ("UPDATE items SET subtitle = 'House Atreides' WHERE id = ?", False),
    "other-author": ("UPDATE items SET authors = 'J. Austen' WHERE id = ?", False),
    "other-isbn": ("UPDATE items SET isbn = '9780306406157' WHERE id = ?", False),
    "other-type": ("UPDATE items SET media_type = 'ebook' WHERE id = ?", False),
    "trashed": ("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", False),
    "deleted": ("DELETE FROM items WHERE id = ?", False),
}
changes = pytest.mark.parametrize("sql,has_one", MEANWHILE.values(), ids=MEANWHILE.keys())


def _waiting(db, title="Dune", **fields):
    item_id = _insert_item(db, title=title, isbn=fields.pop("isbn", None), authors="F. Herbert",
                           updated_at=OLD, **fields)
    db.commit()
    return item_id


def _stub_fetch(monkeypatch, during=lambda title: None, answer="Fetched", closest=()):
    """Every lookup finds `answer`; `during(title)` runs while it is out."""
    asked = []

    async def fetch(isbn, title, authors, client, **keys):
        asked.append(title)
        during(title)
        keys.get("refused", []).extend(closest)
        return answer

    monkeypatch.setattr(synopsis, "fetch_description", fetch)
    return asked


def _write(sql, *params):
    """A rival on its own connection: the stub runs on the portal thread (G223)."""
    with get_db() as rival:
        rival.execute(sql, params)


def _row(db, item_id):
    row = db.execute("SELECT description, updated_at FROM items WHERE id = ?", (item_id,)).fetchone()
    return row and tuple(row)


def _backfill(client):
    lines = client.get("/api/synopses/backfill/stream").text.splitlines()
    return [json.loads(line[6:]) for line in lines if line.startswith("data: ")]


def _after(name_sql):
    """What the item must look like: as the change left it."""
    if name_sql.startswith("DELETE"):
        return None
    return ("Mine" if "description" in name_sql else None, OLD)


@changes
def test_the_button_writes_nothing_to_an_item_that_changed(sql, has_one, editor_client, db, monkeypatch):
    item_id = _waiting(db)
    asked = _stub_fetch(monkeypatch, lambda title: _write(sql, item_id))

    answer = editor_client.post(f"/api/items/{item_id}/fetch-synopsis").json()

    assert asked == ["Dune"]
    assert answer == ({"ok": True} if has_one else {"ok": False, "message": CHANGED})
    assert _row(db, item_id) == _after(sql)


@changes
def test_the_backfill_writes_nothing_to_an_item_that_changed(sql, has_one, admin_client, db, monkeypatch):
    item_id = _waiting(db)
    asked = _stub_fetch(monkeypatch, lambda title: _write(sql, item_id))

    line, done = _backfill(admin_client)

    assert asked == ["Dune"]
    assert line["status"] == ("found" if has_one else "skipped")
    assert (done["success"], done["failed"]) == ((1, 0) if has_one else (0, 1))
    assert _row(db, item_id) == _after(sql)


def test_the_script_catalogs_have_a_word_for_skipped():
    for lang in ("fr", "it", "zh_Hans"):
        word = i18n._catalog("js", lang).gettext("skipped")
        assert word != "skipped" and word == i18n._catalog("messages", lang).gettext("skipped")


@pytest.mark.parametrize("empty", [None, ""])
@pytest.mark.parametrize("how", ["button", "backfill"])
def test_an_unchanged_item_gets_the_synopsis(how, empty, admin_client, db, monkeypatch):
    item_id = _waiting(db, description=empty)
    _stub_fetch(monkeypatch)

    if how == "button":
        assert admin_client.post(f"/api/items/{item_id}/fetch-synopsis").json() == {"ok": True}
    else:
        assert _backfill(admin_client)[-1]["success"] == 1

    description, updated_at = _row(db, item_id)
    assert description == "Fetched" and updated_at > OLD


misses = pytest.mark.parametrize("nothing", [None, ""])


@misses
@changes
def test_the_button_looks_again_after_a_miss(sql, has_one, nothing, editor_client, db, monkeypatch):
    item_id = _waiting(db)
    _stub_fetch(monkeypatch, lambda title: _write(sql, item_id), answer=nothing)

    answer = editor_client.post(f"/api/items/{item_id}/fetch-synopsis").json()

    assert answer == ({"ok": True} if has_one else {"ok": False, "message": "No synopsis found"})
    assert _row(db, item_id) == _after(sql)


@misses
@changes
def test_the_backfill_looks_again_after_a_miss(sql, has_one, nothing, admin_client, db, monkeypatch):
    item_id = _waiting(db)
    _stub_fetch(monkeypatch, lambda title: _write(sql, item_id), answer=nothing)

    line, done = _backfill(admin_client)

    assert line["status"] == ("found" if has_one else "not found")
    assert (done["success"], done["failed"]) == ((1, 0) if has_one else (0, 1))
    assert _row(db, item_id) == _after(sql)


@pytest.mark.parametrize("typed", [True, False])
def test_the_closest_answer_is_named_only_while_there_is_no_synopsis(typed, editor_client, db, monkeypatch):
    item_id = _waiting(db)
    _stub_fetch(monkeypatch, lambda title: typed and _write(MEANWHILE["typed"][0], item_id),
                answer=None, closest=["Emma"])

    answer = editor_client.post(f"/api/items/{item_id}/fetch-synopsis").json()

    assert answer == ({"ok": True} if typed else {
        "ok": False, "message": "No synopsis found", "closest": _closest("Emma")})


def test_a_miss_does_not_wait_for_a_writer(editor_client, db, monkeypatch):
    """One thread owns the rival's connection from its lock to its close (G223)."""
    item_id = _waiting(db)
    seen = synopsis.read(item_id)
    locked, release = threading.Event(), threading.Event()

    def hold():
        with get_db() as rival:
            rival.execute("BEGIN IMMEDIATE")
            locked.set()
            release.wait(30)

    with ThreadPoolExecutor(1) as pool:
        def during(title):
            pool.submit(hold)
            assert locked.wait(5)

        _stub_fetch(monkeypatch, during, answer=None)
        try:
            answer = editor_client.post(f"/api/items/{item_id}/fetch-synopsis")
            assert locked.is_set() and synopsis.store_if_empty(item_id, seen, None) is False
        finally:
            release.set()

    assert answer.json() == {"ok": False, "message": "No synopsis found"}


def test_a_series_name_given_during_the_lookup_does_not_count(admin_client, db, monkeypatch):
    """It names no other book, and a lookup of missing series may run beside this one."""
    item_id = _waiting(db)
    _stub_fetch(monkeypatch, lambda title: _write(
        "UPDATE items SET series_name = 'Dune Saga' WHERE id = ?", item_id))

    assert admin_client.post(f"/api/items/{item_id}/fetch-synopsis").json() == {"ok": True}
    assert _row(db, item_id)[0] == "Fetched"


@pytest.mark.parametrize("sql,status", [
    (MEANWHILE["typed"][0], "found"),
    (MEANWHILE["trashed"][0], "skipped"),
    (MEANWHILE["deleted"][0], "skipped"),
    ("UPDATE items SET media_type = 'dvd' WHERE id = ?", "skipped"),
])
def test_the_backfill_asks_nothing_for_an_item_changed_before_its_turn(
        sql, status, admin_client, db, monkeypatch):
    _waiting(db, title="First")
    second = _waiting(db, title="Second")
    _waiting(db, title="Third")
    asked = _stub_fetch(monkeypatch, lambda title: title == "First" and _write(sql, second))

    events = _backfill(admin_client)

    assert asked == ["First", "Third"]
    assert [(e["title"], e["status"]) for e in events[:-1]] == [
        ("First", "found"), ("Second", status), ("Third", "found")]
    assert _row(db, second) == _after(sql)


def test_the_backfill_looks_up_the_details_of_the_moment(admin_client, db, monkeypatch):
    _waiting(db, title="First")
    second = _waiting(db, title="Second")
    asked = _stub_fetch(monkeypatch, lambda title: title == "First" and _write(
        "UPDATE items SET title = 'Corrected' WHERE id = ?", second))

    assert _backfill(admin_client)[-1]["success"] == 2
    assert asked == ["First", "Corrected"]


def test_a_store_that_fails_does_not_end_the_backfill(admin_client, db, monkeypatch):
    first, second = _waiting(db, title="First"), _waiting(db, title="Second")
    _stub_fetch(monkeypatch)
    real = synopsis.store_if_empty

    def store(item_id, seen, text):
        if item_id == first:
            raise RuntimeError("disk full")
        return real(item_id, seen, text)

    monkeypatch.setattr(synopsis, "store_if_empty", store)

    events = _backfill(admin_client)
    done = events[-1]

    assert [e["status"] for e in events[:-1]] == ["not found", "found"]
    assert (done["type"], done["success"], done["failed"]) == ("done", 1, 1)
    assert _row(db, second)[0] == "Fetched"


def test_no_rival_writes_between_the_second_reading_and_the_store(db, monkeypatch):
    from tests.test_intake import _install_lock_probe

    item_id = _waiting(db)
    seen = synopsis.read(item_id)
    probes = []
    _install_lock_probe(monkeypatch, synopsis, lambda sql: "FROM items_live WHERE id = ?" in sql, probes)

    assert synopsis.store_if_empty(item_id, seen, "Fetched") is True
    assert probes and all(probe.startswith("locked") for probe in probes), probes


# --- A source that did not answer is not a miss ---------------------------

UNANSWERED = "Not every source answered, so there may still be a synopsis. Try again later."
NOT_FOUND = "No synopsis found"
SOURCES = ("google-isbn", "hardcover", "openlibrary-search", "openlibrary-work", "google-search")


def _wire(monkeypatch, **answers):
    """The real clients over a stubbed transport. By default every source of
    `SOURCES` answers without a book; a keyword (with `_` for `-`) gives one of
    them a status, an exception to raise, or a JSON body. The Open Library search
    finds one work of the item's name, so that its work record is asked too.
    Returns the sources asked."""
    book = {"title": "Dune", "author_name": ["Frank Herbert"], "key": "/works/OL1W"}
    empty = {"google-isbn": {"items": []}, "google-search": {"items": []},
             "hardcover": {"data": {"search": {"results": {"hits": []}}}},
             "openlibrary-search": {"docs": [book]}, "openlibrary-work": {}}
    asked = []

    async def send(client, request, **kwargs):
        url = str(request.url)
        if url.startswith(GB_URL):
            by_isbn = request.url.params["q"].startswith("isbn:")
            source = "google-isbn" if by_isbn else "google-search"
        elif url.startswith(OL_SEARCH_URL):
            source = "openlibrary-search"
        elif url == "https://openlibrary.org/works/OL1W.json":
            source = "openlibrary-work"
        elif url == "https://api.hardcover.app/v1/graphql":
            source = "hardcover"
        else:
            raise AssertionError(f"unexpected address {url}")
        asked.append(source)
        answer = answers.get(source.replace("-", "_"), empty[source])
        if isinstance(answer, Exception):
            raise answer
        status, body = (answer, {}) if isinstance(answer, int) else (200, answer)
        return httpx.Response(status, json=body, request=request)

    async def no_wait(seconds):
        pass

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    monkeypatch.setattr("app.services.outbound._sleep", no_wait)
    return asked


def _press_fetch(client, db, *, token=True, isbn="9780441013593"):
    if token:
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('hardcover_token', 't')")
    item_id = _insert_item(db, title="Dune", isbn=isbn, authors="Frank Herbert")
    db.commit()
    return client.post(f"/api/items/{item_id}/fetch-synopsis").json()


def _every(answer):
    return {source.replace("-", "_"): answer for source in SOURCES}


@pytest.mark.parametrize("answer", [httpx.ConnectError("down"), 429, 500], ids=["no-network", "429", "500"])
def test_no_source_answers(answer, admin_client, db, monkeypatch):
    asked = _wire(monkeypatch, **_every(answer))
    assert _press_fetch(admin_client, db) == {"ok": False, "message": UNANSWERED}
    assert {"google-isbn", "hardcover", "openlibrary-search", "google-search"} <= set(asked)


def test_every_source_answers_without_a_book(admin_client, db, monkeypatch):
    asked = _wire(monkeypatch)
    assert _press_fetch(admin_client, db) == {"ok": False, "message": NOT_FOUND}
    assert set(asked) == set(SOURCES)


@pytest.mark.parametrize("answer", [httpx.ConnectError("down"), 503], ids=["raises", "503"])
@pytest.mark.parametrize("source", SOURCES)
def test_one_source_does_not_answer(source, answer, admin_client, db, monkeypatch):
    asked = _wire(monkeypatch, **{source.replace("-", "_"): answer})
    assert _press_fetch(admin_client, db) == {"ok": False, "message": UNANSWERED}
    assert source in asked


def test_a_source_that_was_not_asked_has_not_failed(admin_client, db, monkeypatch):
    """No Hardcover token and no Google key."""
    asked = _wire(monkeypatch, hardcover=500)
    assert _press_fetch(admin_client, db, token=False) == {"ok": False, "message": NOT_FOUND}
    assert "hardcover" not in asked


@pytest.mark.parametrize("status, message", [
    (404, NOT_FOUND), (403, UNANSWERED), (429, UNANSWERED), (500, UNANSWERED)])
def test_an_open_library_work(status, message, admin_client, db, monkeypatch):
    asked = _wire(monkeypatch, openlibrary_work=status)
    assert _press_fetch(admin_client, db) == {"ok": False, "message": message}
    assert "openlibrary-work" in asked


@pytest.mark.parametrize("later, answer", [
    ({}, {"ok": False, "message": UNANSWERED}),
    ({"google_search": _gb_volume()}, {"ok": True}),
], ids=["nothing elsewhere", "a text elsewhere"])
def test_hardcover_answers_200_with_graphql_errors(later, answer, admin_client, db, monkeypatch):
    asked = _wire(monkeypatch, hardcover={"errors": [{"message": "query timed out"}]}, **later)
    assert _press_fetch(admin_client, db) == answer
    assert "hardcover" in asked


def test_a_text_found_elsewhere_wins(admin_client, db, monkeypatch):
    _wire(monkeypatch, google_isbn=429,
          google_search=_gb_volume(description="A desert planet epic."))
    assert _press_fetch(admin_client, db) == {"ok": True}
    assert db.execute("SELECT description FROM items").fetchone()[0] == "A desert planet epic."


def test_the_closest_answer_stands_beside_the_sentence(admin_client, db, monkeypatch):
    _wire(monkeypatch, google_isbn=429, google_search=_gb_volume(title="Dune Messiah"))
    assert _press_fetch(admin_client, db) == {
        "ok": False, "message": UNANSWERED, "closest": _closest("Dune Messiah")}


def test_a_hardcover_search_that_raises(admin_client, db, monkeypatch):
    """The real client catches everything itself; the arm is there for one that raises."""
    async def search(*args, **kwargs):
        raise httpx.ConnectError("down")

    _wire(monkeypatch)
    monkeypatch.setattr("app.services.hardcover.search_books", search)
    assert _press_fetch(admin_client, db) == {"ok": False, "message": UNANSWERED}
