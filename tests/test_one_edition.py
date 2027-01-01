"""ISBN, publisher, year, language and cover of a title search hit are of one edition.

The three fixtures are answers of Open Library from 2027-01-01, with the lists of
each work cut to three entries: `en` and `de` ask in that language, the first with
`isbn=*`. `without_isbn` was asked without it, and its editions have no ISBN.
"""

import json
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from app.routers import items_common
from app.database import set_setting
from app.services import covers, openlibrary
from tests.conftest import _insert_item

URL = "https://openlibrary.org/search.json"
FIXTURES = Path(__file__).parent / "fixtures"
EDITION_KEYS = ("isbn", "publisher", "publish_year", "page_count", "languages", "cover_url")
COVER = "https://covers.openlibrary.org/b/id/{}-M.jpg"


def _recorded(name):
    return json.loads((FIXTURES / f"openlibrary_search_{name}.json").read_text(encoding="utf-8"))


def _answering(*bodies):
    """Open Library gives `bodies` in turn, the last one again after that."""
    queue = list(bodies)
    return respx.get(URL).mock(side_effect=lambda request: httpx.Response(
        200, json=queue.pop(0) if len(queue) > 1 else queue[0]))


def _asked(route):
    return [call.request.url.params.get("isbn") for call in route.calls]


async def _search(*docs, lang="en"):
    with respx.mock:
        _answering({"docs": list(docs)})
        async with httpx.AsyncClient() as client:
            return (await openlibrary.search_books("dune", client, lang=lang)).payload


def _details(hit):
    return tuple(hit[key] for key in EDITION_KEYS)


async def test_a_recorded_answer_gives_each_hit_the_details_of_its_edition():
    hits = {h["title"]: h for h in await _search(*_recorded("en")["docs"])}
    assert _details(hits["Dune"]) == (
        "9780425038918", "Berkley", 1978, None, ["eng"], COVER.format(15777756))
    assert hits["Dune"]["first_published"] == 1965
    assert _details(hits["Dune Messiah"])[:3] == ("9780441172696", "Ace", 1987)
    # This edition has no publisher, and the field stays empty.
    assert _details(hits["Mentats of Dune"])[:3] == ("9780765322746", None, 2014)
    alice = hits["Go Ask Alice"]
    assert (alice["edition_title"], alice["languages"]) == ("L'herbe Bleue", ["fre"])


async def test_the_search_language_decides_the_edition():
    dune, bare = await _search(*_recorded("de")["docs"], lang="de")
    assert _details(dune) == ("9783453186835", "Wilhelm Heyne Verlag", 2001, None, ["ger"],
                              COVER.format(6390607))
    assert (dune["title"], dune["edition_title"]) == ("Dune", "Der Wüstenplanet")
    assert _details(bare)[:4] == ("9783453020924", None, None, None)


async def test_an_edition_without_an_isbn():
    pooled, never_had_one = await _search(*_recorded("without_isbn")["docs"])
    # The work has ISBNs of other editions: one is kept, and nothing beside it.
    assert pooled["isbn"] and _details(pooled)[1:] == (None, None, None, [], None)
    assert pooled["first_published"] == 1924
    # No ISBN anywhere, so nothing can be mixed.
    assert _details(never_had_one)[:3] == (None, "Schocken Verlag", 1935)


WORK = {"title": "Dune", "author_name": ["Frank Herbert"], "first_publish_year": 1965,
        "publisher": ["Ithaki"], "isbn": ["9780306406157"], "language": ["tur"], "cover_i": 1,
        "number_of_pages_median": 604, "key": "/works/OL1W"}
EDITION = {"title": "Dune", "isbn": ["9780441172719"], "publisher": ["Ace"],
           "publish_year": [1990], "language": ["eng"], "cover_i": 2}
OF_THE_EDITION = ("9780441172719", "Ace", 1990, None, ["eng"], COVER.format(2))


@pytest.mark.parametrize("field,key", [
    ("publisher", "publisher"), ("publish_year", "publish_year"),
    ("language", "languages"), ("cover_i", "cover_url")])
@pytest.mark.parametrize("odd", [None, 5.5, "x", {}, []])
async def test_what_the_edition_does_not_say_stays_empty(field, key, odd):
    edition = {**EDITION, field: odd}
    (hit,) = await _search({**WORK, "edition_count": 92, "editions": {"docs": [edition]}})
    want = dict(zip(EDITION_KEYS, OF_THE_EDITION, strict=True))
    assert {k: hit[k] for k in EDITION_KEYS} == {**want, key: [] if key == "languages" else None}
    assert hit["work_cover_url"] == COVER.format(1)


async def test_a_work_with_one_edition_is_that_edition():
    (hit,) = await _search({**WORK, "edition_count": 1, "editions": {"docs": [{"title": "Dune"}]}})
    assert _details(hit) == ("9780306406157", "Ithaki", 1965, 604, ["tur"], COVER.format(1))
    (hit,) = await _search({**WORK, "edition_count": 1, "editions": {"docs": [EDITION]}})
    assert _details(hit) == (*OF_THE_EDITION[:3], 604, *OF_THE_EDITION[4:])


@pytest.mark.parametrize("first,year,shown", [
    (1965, 1990, 1965), (1990, 1990, None), (2001, 1990, None), (1965, None, 1965), (None, 1990, None)])
async def test_the_first_year_is_given_only_when_it_says_something(first, year, shown):
    (hit,) = await _search({**WORK, "first_publish_year": first, "editions": {
        "docs": [{**EDITION, "publish_year": [year]}]}})
    assert hit["first_published"] == shown


class TestTheRequests:
    FOUND = {"docs": [{**WORK, "editions": {"docs": [EDITION]}}]}
    OLD = {"docs": [{"title": "Dune", "author_name": ["Frank Herbert"],
                     "editions": {"docs": [{"title": "Dune", "publisher": ["Chilton"],
                                            "publish_year": [1965]}]}}]}
    OTHER = {"docs": [{"title": "Dune Messiah", "author_name": ["Frank Herbert"],
                       "isbn": ["9780441172696"]}]}

    async def _books(self, *bodies):
        with respx.mock:
            route = _answering(*bodies)
            async with httpx.AsyncClient() as client:
                result = await openlibrary.search_books("dune", client)
        return result, _asked(route)

    async def _find(self, *bodies, **more):
        with respx.mock:
            route = _answering(*bodies)
            async with httpx.AsyncClient() as client:
                answers, matches = await openlibrary.find_book("Dune", "Frank Herbert", client, **more)
        return answers, matches, _asked(route)

    async def test_one_search_is_enough_and_asks_for_the_editions_own_fields(self):
        with respx.mock:
            route = _answering(self.FOUND)
            async with httpx.AsyncClient() as client:
                await openlibrary.search_books("dune", client)
            (call,) = route.calls
        params = call.request.url.params
        assert (params["isbn"], params["q"]) == ("*", "dune")
        assert {"edition_count", "editions.isbn", "editions.publisher", "editions.publish_year",
                "editions.language", "editions.cover_i"} <= set(params["fields"].split(","))

    async def test_a_book_from_before_isbns_is_still_found(self):
        result, asked = await self._books({"docs": []}, self.OLD)
        assert asked == ["*", None]
        assert _details(result.payload[0])[:3] == (None, "Chilton", 1965)

    async def test_a_search_that_was_not_answered_is_not_repeated(self):
        with respx.mock:
            route = respx.get(URL).mock(return_value=httpx.Response(503))
            async with httpx.AsyncClient() as client:
                assert (await openlibrary.search_books("dune", client)).outcome == "transport_failed"
                assert await openlibrary.find_book("Dune", None, client) == ([], [])
        assert len(route.calls) == 2  # one for each call above

    async def test_find_book_asks_once_when_it_has_an_answer(self):
        answers, _, asked = await self._find(self.FOUND)
        assert (_details(answers[0]), asked) == (OF_THE_EDITION, ["*"])

    async def test_find_book_goes_on_after_another_book(self):
        answers, matches, asked = await self._find(self.OTHER, self.OLD)
        assert asked == ["*", None]
        assert [a["publisher"] for a in answers] == ["Chilton"]
        assert [m["title"] for m in matches] == ["Dune Messiah", "Dune"]

    async def test_a_refused_isbn_is_dropped_in_both_searches(self):
        answers, matches, asked = await self._find(
            self.FOUND, self.FOUND, refused_isbn13="9780441172719")
        assert (answers, len(matches), asked) == ([], 2, ["*", None])

    async def test_the_synopsis_search_does_not_ask_for_an_isbn(self):
        with respx.mock:
            route = _answering(self.FOUND)
            async with httpx.AsyncClient() as client:
                await openlibrary.search_by_title_author("Dune", None, client)
        assert _asked(route) == [None]

    @pytest.mark.parametrize("has_isbn,lang,title,work,edition,cover", [
        # Without an ISBN nobody chose the edition: the work's picture, then the edition's.
        (False, "en", "Dune", 1, 2, 1),
        (False, "en", "Dune: The Desert Planet", 1, 2, 1),
        (False, "en", "Dune", None, 2, 2),
        # With one it is the other way round.
        (True, "en", "Dune", 1, 2, 2),
        (True, "en", "Dune", 1, None, 1),
        # The work's picture may be in another language than the edition.
        (False, "de", "Dune", 1, 2, 2),
        (False, "de", "Dune", 1, None, 1),
        (False, "en", "Der Wüstenplanet", 1, 2, 2),
    ])
    async def test_which_cover_the_cover_job_takes_first(
            self, db, has_isbn, lang, title, work, edition, cover):
        set_setting(db, "metadata_search_lang", lang)
        db.commit()
        with respx.mock:
            _answering({"docs": [{**WORK, "cover_i": work, "editions": {
                "docs": [{**EDITION, "title": title, "cover_i": edition}]}}]})
            async with httpx.AsyncClient() as client:
                found = await items_common._search_isbn_for_item(
                    title, "Frank Herbert", client, has_isbn=has_isbn)
        assert found == ("9780441172719", COVER.format(cover))

    @pytest.mark.parametrize("isbn", [None, "9780441013593"])
    async def test_the_cover_job_says_whether_the_item_has_an_isbn(self, db, monkeypatch, isbn):
        item_id = _insert_item(db, title="Dune", authors="Frank Herbert", isbn=isbn)
        db.commit()
        search = AsyncMock(return_value=(None, None))
        monkeypatch.setattr(items_common, "_search_isbn_for_item", search)
        monkeypatch.setattr(covers, "download_cover", AsyncMock(return_value=None))
        await items_common.resolve_missing_cover(item_id, None)
        assert search.await_args.kwargs == {"has_isbn": bool(isbn)}


def _hit(title, subtitle, edition, edition_subtitle, isbn, *, by="Brian Herbert", lang="eng", pool=None):
    return {"title": title, "subtitle": subtitle, "author_name": [by], "edition_count": 9,
            "language": pool or [lang], "cover_i": 1, "editions": {"docs": [{
                "title": edition, "subtitle": edition_subtitle, "isbn": [isbn], "language": [lang]}]}}


CORRINO = _hit("Dune House Corrino", None, "Dune", "House Atreides", "9780553110616")  # recorded
HARKONNEN = _hit("Dune", "House Harkonnen",  # recorded
                 "House Harkonnen (Dune: House Trilogy, Book 2)", None, "9780553580303")
JIHAD = _hit("Dune", None, "Dune", "The Butlerian Jihad", "9780553897821")  # recorded
PLAIN = _hit("Dune", None, "Dune", None, "9780593354957")
FRANK = _hit("Dune", None, "Dune", None, "9780425038918", by="Frank Herbert")
SAPIENS = _hit("Sapiens", "A Brief History of Humankind", "Sapiens", None, "9780771038518", by="Y. N. Harari")


class TestSeveralBooksWithOneTitle:
    async def _isbns(self, title, author, *docs):
        with respx.mock:
            route = _answering({"docs": list(docs)})
            async with httpx.AsyncClient() as client:
                answers, matches = await openlibrary.find_book(title, author, client)
        return [a["isbn"] for a in answers], len(matches), len(route.calls)

    @pytest.mark.parametrize("docs", [(HARKONNEN, CORRINO), (HARKONNEN, JIHAD), (PLAIN, HARKONNEN, JIHAD)])
    async def test_a_bare_title_is_none_of_them(self, docs):
        assert await self._isbns("Dune", "Brian Herbert", *docs) == ([], len(docs), 1)

    async def test_the_rows_subtitle_decides(self):
        assert await self._isbns("Dune: House Atreides", "Brian Herbert", HARKONNEN, CORRINO) == (
            ["9780553110616"], 2, 1)

    async def test_the_books_of_another_author_do_not_count(self):
        isbns, _, _ = await self._isbns("Dune", None, FRANK, HARKONNEN, JIHAD)
        assert isbns == ["9780425038918"]

    @pytest.mark.parametrize("other", [
        _hit("Sapiens", None, "Sapiens", None, "9780062316103", by="Y. N. Harari"),
        _hit("Sapiens", None, "Sapiens", "A Brief History of Mankind", "9780062316103", by="Y. N. Harari"),
        _hit("Sapiens", None, "Sapiens", "Od zwierząt do bogów", "9788377059968", by="Y. N. Harari", lang="pol"),
        _hit("Sapiens", "A Graphic History", "Sapiens", "A Graphic History", "9780062316103", by="Y. N. Harari"),
    ])
    async def test_a_second_record_of_the_book_costs_nothing(self, other):
        isbns, _, _ = await self._isbns("Sapiens", "Y. N. Harari", SAPIENS, other)
        assert isbns[0] == "9780771038518"

    async def test_two_subtitles_of_editions_alone_prove_nothing(self):
        girl = "The Girl Who Played with Fire"  # recorded
        isbns, _, _ = await self._isbns(
            girl, "Stieg Larsson",
            _hit(girl, None, girl, "The Girl with the Dragon Tattoo Book 2", "9780307949509", by="Stieg Larsson"),
            _hit(girl, None, girl, "A Dragon Tattoo Story", "9781529432404", by="Stieg Larsson"))
        assert "9781529432404" in isbns

    @pytest.mark.parametrize("doc,isbn", [
        (CORRINO, None),
        (_hit("Dune", "House Corrino", "Dune", "House Atreides", "9780553110616"), None),
        (_hit("Dune", "House Corrino", "Dune", "The Butlerian Jihad", "9780553110616"), None),
        # An edition in another language has a subtitle in that language,
        (_hit("Dune", "House Corrino", "Dune", "Der Thron", "9783453186835", lang="ger",
              pool=["eng", "ger"]), "9783453186835"),
        # but not when the work has no other.
        (_hit("Dune", "Das Haus", "Dune", "Der Thron", "9783453186835", lang="ger"), None),
        # No subtitle, the same one, and one that only says more.
        (_hit("Dune", "House Corrino", "Dune", None, "9780553110616"), "9780553110616"),
        (_hit("Dune", "House Corrino", "Dune", "House Corrino: A Novel", "9780553110616"), "9780553110616"),
        (_hit("Dune", "House Corrino", "Dune", "A Novel", "9780553110616"), "9780553110616"),
    ])
    async def test_an_edition_that_contradicts_its_work(self, doc, isbn):
        isbns, _, _ = await self._isbns("Dune", "Brian Herbert", doc)
        assert isbns == [isbn]


class TestPhotoIntake:
    def _confirm(self, client, db, doc, **row):
        with respx.mock(assert_all_called=False) as router:
            router.get(url__startswith="https://openlibrary.org/isbn/").mock(
                return_value=httpx.Response(404))
            router.get(URL).mock(return_value=httpx.Response(200, json={"docs": [doc]}))
            router.route().mock(return_value=httpx.Response(404))
            reply = client.post("/api/intake/confirm", json={
                "books": [{"title": "Dune", "authors": "Frank Herbert", **row}]}).json()
        (added,) = reply["added"]
        stored = db.execute("SELECT * FROM items WHERE id = ?", (added["id"],)).fetchone()
        return tuple(stored[k] for k in ("isbn", "publisher", "publish_year", "page_count", "language"))

    DOC = {**WORK, "edition_count": 92, "editions": {"docs": [EDITION]}}

    def test_everything_stored_is_of_one_edition(self, admin_client, db):
        assert self._confirm(admin_client, db, self.DOC) == ("9780441172719", "Ace", 1990, None, "en")

    def test_an_edition_with_another_name_gives_nothing_of_its_own(self, admin_client, db):
        doc = {**self.DOC, "editions": {"docs": [{**EDITION, "title": "Der Wüstenplanet"}]}}
        assert self._confirm(admin_client, db, doc) == (None,) * 5

    @pytest.mark.parametrize("printed,rest", [
        ("9780441013593", (None, None, None, None)), ("9780441172719", ("Ace", 1990, None, "en"))])
    def test_a_printed_isbn_takes_no_details_of_another_edition(self, admin_client, db, printed, rest):
        assert self._confirm(admin_client, db, self.DOC, isbn=printed) == (printed, *rest)


class TestTheCard:
    def _cards(self, client, *docs):
        with respx.mock:
            _answering({"docs": list(docs)})
            return client.get("/api/title-search", params={"q": "dune"}).text

    def test_it_shows_the_edition_and_names_the_year_of_the_work(self, admin_client):
        html = self._cards(admin_client, {**WORK, "editions": {"docs": [EDITION]}})
        assert "1990" in html and "Ace" in html and "Ithaki" not in html
        assert "First published in 1965" in html
        assert 'name="isbn" value="9780441172719"' in html

    def test_an_edition_with_another_title_names_the_work_too(self, admin_client):
        edition = {**EDITION, "title": "Der <b>Wüstenplanet"}
        html = self._cards(admin_client, {**WORK, "editions": {"docs": [edition]}})
        assert "Der &lt;b&gt;Wüstenplanet" in html
        assert "Edition of Dune, first published in 1965" in html

    def test_nothing_is_said_when_there_is_nothing_to_say(self, admin_client):
        html = self._cards(admin_client, {
            **WORK, "first_publish_year": 1990, "editions": {"docs": [EDITION]}})
        assert 'data-testid="search-work"' not in html


@pytest.mark.parametrize("release_date,year", [("1984-01-01", 1984), (None, 1965)])
async def test_hardcovers_year_is_the_editions(monkeypatch, release_date, year):
    from app.services import hardcover, provider_result

    edition = {"id": 17, "isbn_13": "9780441172719", "release_date": release_date}
    book = {"id": 3, "title": "Dune", "release_year": 1965}

    async def graphql(query, *args, **kwargs):
        assert "release_date\n" in query
        return provider_result.found("hardcover", {
            "editions": [{**edition, "book": book}],
            "user_books": [{"id": 1, "book": {**book, "editions": [edition]}}]})

    monkeypatch.setattr(hardcover, "_graphql_outcome", graphql)
    looked_up = await hardcover.lookup_by_isbn("9780441172719", None, token="t")
    (imported,) = await hardcover.get_user_books("t", 1)
    assert looked_up.payload["publish_year"] == imported["publish_year"] == year
