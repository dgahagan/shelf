"""Tests for synopsis lookup and backfill (services/synopsis.py + endpoints)."""
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx

from app.database import get_db
from app.services import provider_result, synopsis
from tests.conftest import _insert_item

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
        # With an author, only the author is checked.
        ("Идиот 1", "Лев Толстой", "Война и мир", "About it."),
        ("Мёртвые души. Том первый", None, "Мёртвые души. Том второй", None),
    ], ids=["another-title", "own-title", "author-only", "another-word-volume"])
    @respx.mock
    @pytest.mark.asyncio
    async def test_the_description_that_is_stored(self, title, authors, found, stored):
        assert await self._fetch(title, authors, found) == stored


# ── Another book of the same series ─────────────────────────────────────────

RINGS = "The Lord of the Rings"
TOLKIEN = "J. R. R. Tolkien"
FELLOWSHIP, TOWERS = "The Fellowship of the Ring", "The Two Towers"
with_and_without_author = pytest.mark.parametrize("authors", [TOLKIEN, None], ids=["author", "no-author"])


class TestAnotherBookOfTheSeries:
    """`books` are what one provider answers, in order: (title, subtitle, description)."""

    @staticmethod
    def _answer(provider, books):
        gb = ol = {}
        if provider == "google":
            gb = {"items": [{"volumeInfo": {
                "title": f"{title}: {sub}" if sub else title, "authors": [TOLKIEN],
                **({"description": text} if text else {})}} for title, sub, text in books]}
        elif provider == "openlibrary":
            ol = {"docs": [{"key": f"/works/OL{n}W", "title": title, "author_name": [TOLKIEN],
                            **({"subtitle": sub} if sub else {})}
                           for n, (title, sub, _text) in enumerate(books)]}
        respx.get(GB_URL).mock(return_value=httpx.Response(200, json=gb))
        respx.get(OL_SEARCH_URL).mock(return_value=httpx.Response(200, json=ol))
        works = [respx.get(f"https://openlibrary.org/works/OL{n}W.json").mock(
            return_value=httpx.Response(200, json={"description": text} if text else {}))
            for n, (*_names, text) in enumerate(books)]
        hits = [{"document": {"id": str(n), "title": f"{title}: {sub}" if sub else title,
                              "author_names": [TOLKIEN], "description": text}}
                for n, (title, sub, text) in enumerate(books)] if provider == "hardcover" else []
        respx.post("https://api.hardcover.app/v1/graphql").mock(return_value=httpx.Response(
            200, json={"data": {"search": {"results": {"hits": hits}}}}))
        return works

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
    async def test_the_search_goes_on_to_a_bare_answer(self, provider, authors):
        books = [(RINGS, TOWERS, "About Towers."), (RINGS, None, "About Fellowship.")]
        assert await self._fetch(
            provider, books, RINGS, authors, FELLOWSHIP) == "About Fellowship."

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
        """A pin: without an author the whole name must be equal, not most words of it."""
        books = [("A Novel", None, "Wrong."), ("Dune: A Novel Companion", None, "Wrong.")]
        assert await self._fetch(provider, books, "Dune", None, "A Novel") is None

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


def _stub_fetch(monkeypatch, during=lambda title: None):
    """Every lookup finds "Fetched"; `during(title)` runs while it is out."""
    asked = []

    async def fetch(isbn, title, authors, client, **keys):
        asked.append(title)
        during(title)
        return "Fetched"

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

    assert asked == ["Dune"] and answer["ok"] is has_one
    assert _row(db, item_id) == _after(sql)


@changes
def test_the_backfill_writes_nothing_to_an_item_that_changed(sql, has_one, admin_client, db, monkeypatch):
    item_id = _waiting(db)
    asked = _stub_fetch(monkeypatch, lambda title: _write(sql, item_id))

    done = _backfill(admin_client)[-1]

    assert asked == ["Dune"]
    assert (done["success"], done["failed"]) == ((1, 0) if has_one else (0, 1))
    assert _row(db, item_id) == _after(sql)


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


@pytest.mark.parametrize("sql,status", [
    (MEANWHILE["typed"][0], "found"),
    (MEANWHILE["trashed"][0], "not found"),
    (MEANWHILE["deleted"][0], "not found"),
    ("UPDATE items SET media_type = 'dvd' WHERE id = ?", "not found"),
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

    done = _backfill(admin_client)[-1]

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
