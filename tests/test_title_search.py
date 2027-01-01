"""Tests for title search services — openlibrary.search_books and tmdb.search_movies."""

from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from app.config import MEDIA_TYPES

from app.services import covers, openlibrary, provider_result
from app.services.openlibrary import search_books
from app.services.tmdb import search_movies, lookup_by_title

from tests.conftest import has_bare_attribute


class TestOpenLibrarySearch:
    @respx.mock
    @pytest.mark.asyncio
    async def test_search_returns_results(self):
        respx.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json={
                "docs": [
                    {
                        "title": "Dune",
                        "author_name": ["Frank Herbert"],
                        "first_publish_year": 1965,
                        "publisher": ["Chilton Books"],
                        "cover_i": 12345,
                        "isbn": ["9780441172719"],
                        "number_of_pages_median": 412,
                        "edition_count": 1,
                    },
                    {
                        "title": "Dune Messiah",
                        "author_name": ["Frank Herbert"],
                        "first_publish_year": 1969,
                        "isbn": ["9780399128899", "0399128891"],
                    },
                ]
            })
        )
        async with httpx.AsyncClient() as client:
            result = await search_books("Dune", client, limit=5)

        assert result.found
        results = result.payload
        assert len(results) == 2
        assert results[0]["title"] == "Dune"
        assert results[0]["authors"] == "Frank Herbert"
        assert results[0]["publish_year"] == 1965
        assert results[0]["isbn"] == "9780441172719"
        assert "openlibrary.org" in results[0]["cover_url"]
        assert results[1]["title"] == "Dune Messiah"

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_empty_query_returns_no_match(self):
        respx.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json={"docs": []})
        )
        async with httpx.AsyncClient() as client:
            result = await search_books("nonexistentbook12345", client)
        assert result.outcome == "no_match"
        assert result.status == 200

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_handles_api_error(self):
        """A 5xx (Open Library takes no API key, so this can never be a rejected
        credential) is `transport_failed`, carrying the status that caused it."""
        respx.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(500)
        )
        async with httpx.AsyncClient() as client:
            result = await search_books("test", client)
        assert result.outcome == "transport_failed"
        assert result.status == 500

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_rate_limited(self):
        respx.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(429)
        )
        async with httpx.AsyncClient() as client:
            result = await search_books("test", client)
        assert result.outcome == "rate_limited"
        assert result.status == 429

    @respx.mock
    @pytest.mark.asyncio
    async def test_an_unreadable_body_is_a_miss_not_a_500(self):
        """The other half of the closed 500, and the one a transport handler
        alone does not cover: a 200 whose body is not the JSON this client
        expects used to raise out of `_search` into the route. `lookup` has
        wrapped its own parse for this reason since v0.24.0.
        """
        respx.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, content=b"<html>not json</html>")
        )
        async with httpx.AsyncClient() as client:
            result = await search_books("test", client)
        assert result.outcome == "no_match"
        assert result.status == 200

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_transport_failure(self):
        """A dead socket used to raise straight out of `search_books` into the
        route as an HTTP 500 — this is the case that closes it."""
        respx.get("https://openlibrary.org/search.json").mock(
            side_effect=httpx.ConnectError("boom")
        )
        async with httpx.AsyncClient() as client:
            result = await search_books("test", client)
        assert result.outcome == "transport_failed"

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_prefers_isbn13(self):
        respx.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json={
                "docs": [{
                    "title": "Book",
                    "isbn": ["0123456789", "9780123456786"],
                }]
            })
        )
        async with httpx.AsyncClient() as client:
            result = await search_books("book", client)
        assert result.payload[0]["isbn"] == "9780123456786"

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_defaults_lang_param_to_en(self):
        route = respx.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json={"docs": []})
        )
        async with httpx.AsyncClient() as client:
            await search_books("book", client)
        assert route.calls.last.request.url.params["lang"] == "en"

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_forwards_configured_lang_param(self):
        route = respx.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json={"docs": []})
        )
        async with httpx.AsyncClient() as client:
            await search_books("buch", client, lang="de")
        assert route.calls.last.request.url.params["lang"] == "de"


class TestOpenLibrarySearchByTitleAuthorKeepsListContract:
    """`search_by_title_author` is deliberately NOT re-typed — its three
    consumers (intake.py, items_common.py, synopsis.py) still expect a bare
    list and are out of scope for this task."""

    @respx.mock
    @pytest.mark.asyncio
    async def test_returns_empty_list_on_api_error(self):
        respx.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(500)
        )
        async with httpx.AsyncClient() as client:
            from app.services.openlibrary import search_by_title_author
            results = await search_by_title_author("Dune", "Frank Herbert", client)
        assert results == []

    @respx.mock
    @pytest.mark.asyncio
    async def test_returns_empty_list_on_an_unreadable_body(self):
        respx.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, content=b"<html>not json</html>")
        )
        async with httpx.AsyncClient() as client:
            from app.services.openlibrary import search_by_title_author
            results = await search_by_title_author("Dune", "Frank Herbert", client)
        assert results == []

    @respx.mock
    @pytest.mark.asyncio
    async def test_returns_empty_list_on_transport_failure(self):
        respx.get("https://openlibrary.org/search.json").mock(
            side_effect=httpx.ConnectError("boom")
        )
        async with httpx.AsyncClient() as client:
            from app.services.openlibrary import search_by_title_author
            results = await search_by_title_author("Dune", "Frank Herbert", client)
        assert results == []


class TestOpenLibrarySearchNames:
    """Every name an answer has, and which record its ISBN came from."""

    WORK_ISBN, EDITION_ISBN = "9780441172719", "9780441013593"

    async def _search(self, *docs):
        with respx.mock:
            route = respx.get("https://openlibrary.org/search.json").mock(
                return_value=httpx.Response(200, json={"docs": list(docs)}))
            async with httpx.AsyncClient() as client:
                results = await openlibrary.search_by_title_author("Dune", None, client)
        return results, route.calls[0].request.url.params["fields"].split(",")

    def _doc(self, **more):
        return {"title": "Dune", "isbn": [self.WORK_ISBN], **more}

    async def test_the_request_asks_for_the_names(self):
        _, fields = await self._search()
        assert {"title", "subtitle", "editions", "editions.isbn", "editions.title",
                "editions.subtitle"} <= set(fields)

    async def test_names_of_the_work_and_the_edition(self):
        (found,), _ = await self._search(self._doc(
            subtitle="A Novel",
            editions={"docs": [{"title": "Der Wüstenplanet", "subtitle": "Roman",
                                "isbn": [self.EDITION_ISBN]}, {"title": "Second"}]}))
        edition = ["Der Wüstenplanet", "Der Wüstenplanet: Roman"]
        assert found["titles"] == ["Dune", "Dune: A Novel", *edition]
        assert found["isbn_titles"] == edition
        assert found["isbn"] == self.EDITION_ISBN
        assert found["title"] == "Dune"
        assert found["work_title_with_subtitle"] == "Dune: A Novel"
        assert found["other_titles"] == ["Der Wüstenplanet: Roman"]
        assert found["isbns"] == [self.EDITION_ISBN, self.WORK_ISBN]

    async def test_an_editions_subtitle_is_not_the_works(self):
        (found,), _ = await self._search(self._doc(
            editions={"docs": [{"title": "Dune", "subtitle": "House Atreides"}]}))
        assert "work_title_with_subtitle" not in found

    @pytest.mark.parametrize("edition,isbn,titles", [
        ({"title": "Der Wüstenplanet"}, WORK_ISBN, ["Dune", "Der Wüstenplanet"]),
        ({"isbn": [EDITION_ISBN]}, EDITION_ISBN, ["Dune"]),
    ], ids=["no-isbn", "no-title"])
    async def test_an_incomplete_edition_leaves_the_isbn_to_the_works_name(
            self, edition, isbn, titles):
        (found,), _ = await self._search(self._doc(editions={"docs": [edition]}))
        assert (found["isbn"], found["titles"], found["isbn_titles"]) == (
            isbn, titles, ["Dune"])

    @pytest.mark.parametrize("more", [
        {}, {"editions": None}, {"editions": 5}, {"editions": [1]}, {"editions": {}},
        {"editions": {"docs": 5}}, {"editions": {"docs": []}}, {"editions": {"docs": [5]}},
        {"editions": {"docs": {"a": 1}}},
        {"editions": {"docs": [{"title": 5, "subtitle": ["x"], "isbn": 7}]}},
        {"editions": {"docs": [{"title": ["x"], "isbn": [None, 5]}]}},
        {"subtitle": 5}, {"subtitle": ["x"]}, {"subtitle": {"x": 1}}, {"subtitle": " "},
    ])
    async def test_no_edition_or_an_odd_one_keeps_the_works_answer(self, more):
        (found,), _ = await self._search(self._doc(**more))
        assert (found["isbn"], found["titles"], found["isbn_titles"]) == (
            self.WORK_ISBN, ["Dune"], ["Dune"])

    @pytest.mark.parametrize("title", [5, ["x"], {"x": 1}])
    async def test_an_odd_title_does_not_lose_the_good_answer_beside_it(self, title):
        (good,), _ = await self._search({"title": title}, self._doc())
        assert openlibrary.answer_for("Dune", good) is good


class TestAnswerFor:
    ANSWER = {"title": "Dune", "authors": "Frank Herbert", "isbn": "9780441172719",
              "publisher": "Ace", "publish_year": 1990, "page_count": 412, "languages": ["eng"],
              "cover_url": "https://covers.test/2", "work_cover_url": "https://covers.test/1"}
    NO_EDITION = {"isbn": None, "publisher": None, "publish_year": None, "page_count": None,
                  "languages": [], "cover_url": None}

    def test_a_result_without_the_lists_is_judged_by_its_title(self):
        assert openlibrary.answer_for("dune", self.ANSWER) is self.ANSWER
        assert openlibrary.answer_for("Dune Messiah", self.ANSWER) is None

    def test_an_empty_list_agrees_with_nothing(self):
        assert openlibrary.answer_for("Dune", {**self.ANSWER, "titles": []}) is None
        kept = openlibrary.answer_for("Dune", {**self.ANSWER, "isbn_titles": []})
        assert kept == {**self.ANSWER, "isbn_titles": [], **self.NO_EDITION}

    def test_the_right_work_in_another_edition_loses_all_that_is_of_the_edition(self):
        result = {**self.ANSWER, "titles": ["Dune", "Dune, Vol. 2"],
                  "isbn_titles": ["Dune, Vol. 2"]}
        before = dict(result)
        assert openlibrary.answer_for("Dune", result) == {**result, **self.NO_EDITION}
        assert result == before


class TestAnswersFor:
    DUNE, NEXT = {"title": "Dune", "isbn": "9780441172719"}, {"title": "Dune", "isbn": None}
    OTHER = {"title": "Dune Messiah", "isbn": "9780441172696"}

    @pytest.mark.parametrize("has_author,results,used", [
        (True, [OTHER, DUNE, OTHER, NEXT], [DUNE, NEXT]),
        (False, [OTHER, DUNE], []),
        (False, [DUNE, NEXT, OTHER, DUNE], [DUNE, NEXT]),
        (False, [], []),
    ])
    def test_without_an_author_a_refused_title_ends_the_list(self, has_author, results, used):
        assert openlibrary.answers_for("Dune", results, has_author=has_author) == used

    @pytest.mark.parametrize("has_author", [True, False])
    def test_a_refused_isbn_drops_its_answer_and_no_more(self, has_author):
        ten = {**self.DUNE, "isbn": "0441172717"}
        assert openlibrary.answers_for("Dune", [self.DUNE, ten, self.NEXT], has_author=has_author,
                                       refused_isbn13="9780441172719") == [self.NEXT]


class TestTmdbSearchMovies:
    @respx.mock
    @pytest.mark.asyncio
    async def test_search_returns_multiple(self):
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(200, json={
                "results": [
                    {
                        "id": 100,
                        "title": "Blade Runner",
                        "overview": "A blade runner must pursue and terminate replicants.",
                        "release_date": "1982-06-25",
                        "poster_path": "/poster1.jpg",
                    },
                    {
                        "id": 101,
                        "title": "Blade Runner 2049",
                        "overview": "Young blade runner discovers a secret.",
                        "release_date": "2017-10-06",
                        "poster_path": "/poster2.jpg",
                    },
                ]
            })
        )
        async with httpx.AsyncClient() as client:
            result = await search_movies("Blade Runner", "fake-key", client)

        assert result.found
        assert len(result.payload) == 2
        assert result.payload[0]["tmdb_id"] == 100
        assert result.payload[0]["title"] == "Blade Runner"
        assert result.payload[0]["publish_year"] == 1982
        assert "poster1.jpg" in result.payload[0]["cover_url"]
        assert result.payload[1]["title"] == "Blade Runner 2049"

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_handles_api_error(self):
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(401)
        )
        async with httpx.AsyncClient() as client:
            result = await search_movies("test", "bad-key", client)
        assert result.outcome == "rejected"

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_empty_results(self):
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(200, json={"results": []})
        )
        async with httpx.AsyncClient() as client:
            result = await search_movies("nonexistent", "key", client)
        assert result.outcome == "no_match"

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_unreadable_200_is_transport_failed(self):
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(200, content=b"<html>not json</html>")
        )
        async with httpx.AsyncClient() as client:
            result = await search_movies("test", "key", client)
        assert result.outcome == "transport_failed"
        assert result.status == 200

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_results_that_are_not_dicts_is_transport_failed(self):
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(200, json={"results": "x"})
        )
        async with httpx.AsyncClient() as client:
            result = await search_movies("test", "key", client)
        assert result.outcome == "transport_failed"
        assert result.status == 200

    @pytest.mark.parametrize("body", [{}, {"results": None}])
    @respx.mock
    @pytest.mark.asyncio
    async def test_search_200_without_a_results_list_is_transport_failed(self, body):
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(200, json=body)
        )
        async with httpx.AsyncClient() as client:
            result = await search_movies("test", "key", client)
        assert result.outcome == "transport_failed"
        assert result.status == 200

    @pytest.mark.parametrize("status", [400, 404, 422])
    @respx.mock
    @pytest.mark.asyncio
    async def test_search_refused_query_is_transport_failed_with_its_status(self, status):
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(status)
        )
        async with httpx.AsyncClient() as client:
            result = await search_movies("test", "key", client)
        assert result.outcome == "transport_failed"
        assert result.status == status

    @respx.mock
    @pytest.mark.asyncio
    async def test_a_raising_on_total_pages_is_transport_failed(self):
        movies = [{"id": 1, "title": "A", "release_date": "2020-01-01"}]
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(200, json={"results": movies, "total_pages": 2})
        )

        def boom(_total):
            raise RuntimeError("callback failed")

        async with httpx.AsyncClient() as client:
            result = await search_movies("x", "key", client, on_total_pages=boom)
        assert result.outcome == "transport_failed"
        assert result.status == 200

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_respects_limit(self):
        movies = [{"id": i, "title": f"Movie {i}", "release_date": "2020-01-01"} for i in range(20)]
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(200, json={"results": movies})
        )
        async with httpx.AsyncClient() as client:
            result = await search_movies("movie", "key", client, limit=5)
        assert len(result.payload) == 5

    @respx.mock
    @pytest.mark.asyncio
    async def test_on_total_pages_reports_count_beside_payload(self):
        movies = [{"id": 1, "title": "A", "release_date": "2020-01-01"},
                  {"id": 2, "title": "B", "release_date": "2021-01-01"}]
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(200, json={"results": movies, "total_pages": 3})
        )
        seen = []
        async with httpx.AsyncClient() as client:
            result = await search_movies("x", "key", client, on_total_pages=seen.append)
        assert seen == [3]
        assert isinstance(result.payload, list) and len(result.payload) == 2
        assert all("total_pages" not in m for m in result.payload)

    @pytest.mark.parametrize("extra", [{}, {"total_pages": 0}, {"total_pages": "2"}])
    @respx.mock
    @pytest.mark.asyncio
    async def test_on_total_pages_defaults_to_one(self, extra):
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(200, json={
                "results": [{"id": 1, "title": "A", "release_date": "2020-01-01"}], **extra,
            })
        )
        seen = []
        async with httpx.AsyncClient() as client:
            await search_movies("x", "key", client, on_total_pages=seen.append)
        assert seen == [1]

    @respx.mock
    @pytest.mark.asyncio
    async def test_page_param_sent_only_when_not_one(self):
        route = respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(200, json={
                "results": [{"id": 1, "title": "A", "release_date": "2020-01-01"}],
            })
        )
        async with httpx.AsyncClient() as client:
            await search_movies("x", "key", client)
            await search_movies("x", "key", client, page=2)
        assert "page" not in route.calls[0].request.url.params
        assert route.calls[1].request.url.params["page"] == "2"

    @pytest.mark.parametrize("response", [
        httpx.Response(200, json={"results": [], "total_pages": 4}),
        httpx.Response(401),
        httpx.Response(429),
    ])
    @respx.mock
    @pytest.mark.asyncio
    async def test_on_total_pages_not_called_without_found(self, response):
        respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=response)
        seen = []
        async with httpx.AsyncClient() as client:
            result = await search_movies("x", "key", client, on_total_pages=seen.append)
        assert result.outcome != "found"
        assert seen == []


class TestTmdbLookupByTitle:
    @respx.mock
    @pytest.mark.asyncio
    async def test_returns_first_result(self):
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(200, json={
                "results": [{
                    "title": "The Matrix",
                    "overview": "A computer hacker learns about the true nature of reality.",
                    "release_date": "1999-03-31",
                    "poster_path": "/matrix.jpg",
                }]
            })
        )
        async with httpx.AsyncClient() as client:
            result = await lookup_by_title("The Matrix", "key", client)

        assert result.found
        assert result.payload["title"] == "The Matrix"
        assert result.payload["publish_year"] == 1999

    @respx.mock
    @pytest.mark.asyncio
    async def test_returns_none_on_no_results(self):
        respx.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(200, json={"results": []})
        )
        async with httpx.AsyncClient() as client:
            result = await lookup_by_title("nonexistent", "key", client)
        assert result.outcome == "no_match"


class TestAutoNeverReachesTheDatabase:
    """The four Auto-reachable boundaries, each asserted on the stored row.

    Scoped deliberately: `/api/scan` (detect resolves before dispatch),
    `/api/title-search`, `/api/books/add` and `/api/items/manual`. CSV import
    and archive import also hand `insert_item` an unvalidated media_type —
    real, pre-existing, and out of scope, because no `auto` value can arrive
    through either. A repo-wide claim here would be false.
    """

    def test_title_search_resolves_auto_before_rendering_the_fragment(
        self, editor_client, monkeypatch
    ):
        """`scan.html`'s hx-include carries #media-type, so `auto` arrives here."""
        from app.services import openlibrary

        async def _search(q, client, limit=10, lang="en"):
            return provider_result.found("openlibrary", [
                {"title": "A Book", "authors": "Someone", "isbn": "9780306406157"}
            ])

        monkeypatch.setattr(openlibrary, "search_books", _search)

        resp = editor_client.get("/api/title-search", params={"q": "dune", "media_type": "auto"})

        assert resp.status_code == 200
        assert 'name="media_type" value="auto"' not in resp.text
        assert 'name="media_type" value="book"' in resp.text

    def test_books_add_rejects_auto_and_stores_no_row(self, editor_client, db):
        resp = editor_client.post(
            "/api/books/add",
            data={"isbn": "9780306406157", "media_type": "auto"},
        )
        assert resp.status_code == 200
        assert "Unrecognised media type" in resp.text
        assert db.execute(
            "SELECT COUNT(*) c FROM items WHERE media_type = 'auto'"
        ).fetchone()["c"] == 0

    def test_manual_add_rejects_auto_and_stores_no_row(self, editor_client, db):
        """The not-found scan card re-emits media_type into a hidden field."""
        resp = editor_client.post(
            "/api/items/manual",
            data={"title": "Smuggled In", "isbn": "9780306406157", "media_type": "auto"},
        )
        assert resp.status_code == 200
        # The route's own guard is gone; this is the funnel refusing (#54).
        assert "Unknown media type" in resp.text
        assert db.execute(
            "SELECT COUNT(*) c FROM items WHERE title = 'Smuggled In'"
        ).fetchone()["c"] == 0

    @pytest.mark.parametrize("junk", ["auto", "bluray", "vinyl", "", "book; DROP TABLE items"])
    def test_no_guarded_boundary_stores_a_value_outside_media_types(
        self, editor_client, db, junk, monkeypatch
    ):
        """The guard is written against MEDIA_TYPES membership, not against
        the string "auto" — so a typo or a tampered form is caught too.

        The lookup is stubbed because one case genuinely reaches it: an
        *empty* form value is not an invalid one. FastAPI treats `media_type=`
        as "not supplied" and substitutes `Form("book")`'s default, so `""`
        arrives at the route already valid and the add proceeds normally. That
        is why it cannot store a bad value either, and why the assertion below
        still holds for it. Without the stub this case issued a live
        openlibrary.org request and the test passed or failed on whether that
        host was up — unit tests here stay offline.
        """
        from app.routers import items_common

        async def _no_metadata(*a, **kw):
            return None, "manual", {}, provider_result.no_match("stub")

        monkeypatch.setattr(items_common, "_lookup_metadata", _no_metadata)
        monkeypatch.setattr(
            items_common, "_fetch_preview_cover", AsyncMock(return_value=None)
        )

        editor_client.post(
            "/api/items/manual",
            data={"title": f"Junk {junk}", "isbn": "", "media_type": junk},
        )
        editor_client.post(
            "/api/books/add", data={"isbn": "9780306406157", "media_type": junk}
        )
        rows = db.execute("SELECT DISTINCT media_type FROM items").fetchall()
        for r in rows:
            assert r["media_type"] in MEDIA_TYPES, r["media_type"]

    def test_auto_is_not_a_media_type(self):
        assert "auto" not in MEDIA_TYPES


class TestSearchOutcomeNoticesReplaceTheMissLine:
    """Issue #49's last surface: the three title-search fragments project a
    rejected key / spent quota / dead socket through `scan_outcome`, the same
    way the scan card and the cover picker already do (`a12831e`).

    The client contracts themselves (rejected/rate_limited/transport_failed
    outcomes) are pinned in T2-T4 above and in `test_igdb_auth.py` /
    `test_covers.py` — this class only pins that the *routes* project them
    and that the *fragments* render the shared notice instead of stacking it
    on top of the miss line.
    """

    @pytest.fixture(autouse=True)
    def _creds(self, db):
        # Games and DVDs need configured credentials to get past the
        # unconfigured-provider guard before a ProviderResult can even be
        # produced. Open Library takes no key, so books needs none of this.
        # G48: commit before the request — the route opens its own connection.
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            ("igdb_client_id", "test-client-id"),
        )
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            ("igdb_client_secret", "test-client-secret"),
        )
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            ("tmdb_api_key", "test-tmdb-key"),
        )
        db.commit()

    # -- games --------------------------------------------------------

    def test_game_search_rejected_names_the_provider_and_links_settings(
        self, editor_client, monkeypatch
    ):
        from app.services import igdb

        async def _search(*a, **kw):
            return provider_result.rejected("igdb", status=403)

        monkeypatch.setattr(igdb, "search_games", _search)
        resp = editor_client.get("/api/games/search", params={"q": "Halo", "platform": ""})

        assert resp.status_code == 200
        assert "IGDB" in resp.text
        assert 'data-search-status="rejected"' in resp.text
        assert 'href="/settings"' in resp.text
        assert "No games found" not in resp.text

    def test_game_search_rate_limited_renders_the_quota_copy(
        self, editor_client, monkeypatch
    ):
        from app.services import igdb

        async def _search(*a, **kw):
            return provider_result.rate_limited("igdb")

        monkeypatch.setattr(igdb, "search_games", _search)
        resp = editor_client.get("/api/games/search", params={"q": "Halo", "platform": ""})

        assert resp.status_code == 200
        assert 'data-search-status="quota"' in resp.text
        assert "rate-limiting" in resp.text
        assert "No games found" not in resp.text

    def test_game_search_transport_failed_renders_the_offline_copy(
        self, editor_client, monkeypatch
    ):
        from app.services import igdb

        async def _search(*a, **kw):
            return provider_result.transport_failed("igdb")

        monkeypatch.setattr(igdb, "search_games", _search)
        resp = editor_client.get("/api/games/search", params={"q": "Halo", "platform": ""})

        assert resp.status_code == 200
        assert 'data-search-status="offline"' in resp.text
        assert "Could not reach" in resp.text
        assert "No games found" not in resp.text

    def test_game_search_no_match_renders_only_the_existing_miss_line(
        self, editor_client, monkeypatch
    ):
        from app.services import igdb

        async def _search(*a, **kw):
            return provider_result.no_match("igdb")

        monkeypatch.setattr(igdb, "search_games", _search)
        resp = editor_client.get("/api/games/search", params={"q": "Halo", "platform": ""})

        assert resp.status_code == 200
        assert "No games found" in resp.text
        assert "data-search-status" not in resp.text

    # -- dvds ---------------------------------------------------------

    def test_dvd_search_rejected_names_the_provider_and_links_settings(
        self, editor_client, monkeypatch
    ):
        from app.services import tmdb

        async def _search(*a, **kw):
            return provider_result.rejected("tmdb", status=401)

        monkeypatch.setattr(tmdb, "search_movies", _search)
        resp = editor_client.get("/api/dvds/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert "TMDb" in resp.text
        assert 'data-search-status="rejected"' in resp.text
        assert 'href="/settings"' in resp.text
        assert "No movies found" not in resp.text

    def test_dvd_search_rate_limited_renders_the_quota_copy(
        self, editor_client, monkeypatch
    ):
        from app.services import tmdb

        async def _search(*a, **kw):
            return provider_result.rate_limited("tmdb")

        monkeypatch.setattr(tmdb, "search_movies", _search)
        resp = editor_client.get("/api/dvds/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert 'data-search-status="quota"' in resp.text
        assert "rate-limiting" in resp.text
        assert "No movies found" not in resp.text

    def test_dvd_search_transport_failed_renders_the_offline_copy(
        self, editor_client, monkeypatch
    ):
        from app.services import tmdb

        async def _search(*a, **kw):
            return provider_result.transport_failed("tmdb")

        monkeypatch.setattr(tmdb, "search_movies", _search)
        resp = editor_client.get("/api/dvds/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert 'data-search-status="offline"' in resp.text
        assert "Could not reach" in resp.text
        assert "No movies found" not in resp.text

    def test_dvd_search_no_match_renders_only_the_existing_miss_line(
        self, editor_client, monkeypatch
    ):
        from app.services import tmdb

        async def _search(*a, **kw):
            return provider_result.no_match("tmdb")

        monkeypatch.setattr(tmdb, "search_movies", _search)
        resp = editor_client.get("/api/dvds/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert "No movies found" in resp.text
        assert "data-search-status" not in resp.text

    # -- books ----------------------------------------------------------
    # Open Library takes no API key, so `search_books` can never produce
    # `rejected` (T2's client contract) — no rejected case for books.

    def test_book_search_rate_limited_renders_the_quota_copy(
        self, editor_client, monkeypatch
    ):
        from app.services import openlibrary

        async def _search(*a, **kw):
            return provider_result.rate_limited("openlibrary")

        monkeypatch.setattr(openlibrary, "search_books", _search)
        resp = editor_client.get("/api/books/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert 'data-search-status="quota"' in resp.text
        assert "rate-limiting" in resp.text
        assert "No books found" not in resp.text

    def test_book_search_transport_failed_renders_the_offline_copy(
        self, editor_client, monkeypatch
    ):
        from app.services import openlibrary

        async def _search(*a, **kw):
            return provider_result.transport_failed("openlibrary")

        monkeypatch.setattr(openlibrary, "search_books", _search)
        resp = editor_client.get("/api/books/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert 'data-search-status="offline"' in resp.text
        assert "Could not reach" in resp.text
        assert "No books found" not in resp.text

    def test_book_search_no_match_renders_only_the_existing_miss_line(
        self, editor_client, monkeypatch
    ):
        from app.services import openlibrary

        async def _search(*a, **kw):
            return provider_result.no_match("openlibrary")

        monkeypatch.setattr(openlibrary, "search_books", _search)
        resp = editor_client.get("/api/books/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert "No books found" in resp.text
        assert "data-search-status" not in resp.text


class TestManualAddFromEmptyTitleSearch:
    """Issue #120 T5: an empty book/game/DVD title search offers "Add it by
    hand", carrying the typed query and the right media type, so T4's
    delegated `[data-manual-add]` listener can open and prefill the panel.

    A rejected key, a spent quota and an unreachable provider are NOT misses
    (G47) — the button must not appear under any of those, and
    `search_status_notice.html` stays untouched. Real results must not show
    the button either.
    """

    @pytest.fixture(autouse=True)
    def _creds(self, db):
        # Games and DVDs need configured credentials to get past the
        # unconfigured-provider guard before a ProviderResult can even be
        # produced. Open Library takes no key, so books needs none of this.
        # G48: commit before the request — the route opens its own connection.
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            ("igdb_client_id", "test-client-id"),
        )
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            ("igdb_client_secret", "test-client-secret"),
        )
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            ("tmdb_api_key", "test-tmdb-key"),
        )
        db.commit()

    # -- books ----------------------------------------------------------

    def test_book_empty_search_offers_manual_add_with_typed_title(
        self, editor_client, monkeypatch
    ):
        from app.services import openlibrary

        async def _search(*a, **kw):
            return provider_result.no_match("openlibrary")

        monkeypatch.setattr(openlibrary, "search_books", _search)
        resp = editor_client.get(
            "/api/books/search", params={"q": "Nonexistent Book", "media_type": "book"}
        )

        assert resp.status_code == 200
        assert has_bare_attribute(resp.text, "data-manual-add")
        assert 'data-manual-add-title="Nonexistent Book"' in resp.text
        assert 'data-manual-add-type="book"' in resp.text

    def test_book_results_render_no_manual_add_button(self, editor_client, monkeypatch):
        from app.services import openlibrary

        async def _search(*a, **kw):
            return provider_result.found(
                "openlibrary", [{"title": "Dune", "isbn": "9780441172719"}]
            )

        monkeypatch.setattr(openlibrary, "search_books", _search)
        resp = editor_client.get("/api/books/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert "data-manual-add" not in resp.text

    def test_book_search_quota_renders_no_manual_add_button(self, editor_client, monkeypatch):
        from app.services import openlibrary

        async def _search(*a, **kw):
            return provider_result.rate_limited("openlibrary")

        monkeypatch.setattr(openlibrary, "search_books", _search)
        resp = editor_client.get("/api/books/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert 'data-search-status="quota"' in resp.text
        assert "data-manual-add" not in resp.text

    def test_book_search_offline_renders_no_manual_add_button(self, editor_client, monkeypatch):
        from app.services import openlibrary

        async def _search(*a, **kw):
            return provider_result.transport_failed("openlibrary")

        monkeypatch.setattr(openlibrary, "search_books", _search)
        resp = editor_client.get("/api/books/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert 'data-search-status="offline"' in resp.text
        assert "data-manual-add" not in resp.text

    # -- games ------------------------------------------------------------
    # Also pins that the route now passes `query` through to the fragment
    # (it did not before T5), so a no-results game search names what was
    # typed the same way books and DVDs already did.

    def test_game_empty_search_offers_manual_add_with_typed_title(
        self, editor_client, monkeypatch
    ):
        from app.services import igdb

        async def _search(*a, **kw):
            return provider_result.no_match("igdb")

        monkeypatch.setattr(igdb, "search_games", _search)
        resp = editor_client.get(
            "/api/games/search", params={"q": "Nonexistent Game", "platform": ""}
        )

        assert resp.status_code == 200
        assert has_bare_attribute(resp.text, "data-manual-add")
        assert 'data-manual-add-title="Nonexistent Game"' in resp.text
        assert 'data-manual-add-type="video_game"' in resp.text

    def test_game_results_render_no_manual_add_button(self, editor_client, monkeypatch):
        from app.services import igdb

        async def _search(*a, **kw):
            return provider_result.found("igdb", [{"title": "Halo", "igdb_id": 1}])

        monkeypatch.setattr(igdb, "search_games", _search)
        resp = editor_client.get("/api/games/search", params={"q": "Halo", "platform": ""})

        assert resp.status_code == 200
        assert "data-manual-add" not in resp.text

    def test_game_search_rejected_renders_no_manual_add_button(self, editor_client, monkeypatch):
        from app.services import igdb

        async def _search(*a, **kw):
            return provider_result.rejected("igdb", status=403)

        monkeypatch.setattr(igdb, "search_games", _search)
        resp = editor_client.get("/api/games/search", params={"q": "Halo", "platform": ""})

        assert resp.status_code == 200
        assert 'data-search-status="rejected"' in resp.text
        assert "data-manual-add" not in resp.text

    def test_game_search_quota_renders_no_manual_add_button(self, editor_client, monkeypatch):
        from app.services import igdb

        async def _search(*a, **kw):
            return provider_result.rate_limited("igdb")

        monkeypatch.setattr(igdb, "search_games", _search)
        resp = editor_client.get("/api/games/search", params={"q": "Halo", "platform": ""})

        assert resp.status_code == 200
        assert 'data-search-status="quota"' in resp.text
        assert "data-manual-add" not in resp.text

    def test_game_search_offline_renders_no_manual_add_button(self, editor_client, monkeypatch):
        from app.services import igdb

        async def _search(*a, **kw):
            return provider_result.transport_failed("igdb")

        monkeypatch.setattr(igdb, "search_games", _search)
        resp = editor_client.get("/api/games/search", params={"q": "Halo", "platform": ""})

        assert resp.status_code == 200
        assert 'data-search-status="offline"' in resp.text
        assert "data-manual-add" not in resp.text

    # -- dvds ---------------------------------------------------------

    def test_dvd_empty_search_offers_manual_add_with_typed_title(
        self, editor_client, monkeypatch
    ):
        from app.services import tmdb

        async def _search(*a, **kw):
            return provider_result.no_match("tmdb")

        monkeypatch.setattr(tmdb, "search_movies", _search)
        resp = editor_client.get("/api/dvds/search", params={"q": "Nonexistent Movie"})

        assert resp.status_code == 200
        assert has_bare_attribute(resp.text, "data-manual-add")
        assert 'data-manual-add-title="Nonexistent Movie"' in resp.text
        assert 'data-manual-add-type="dvd"' in resp.text

    def test_dvd_results_render_no_manual_add_button(self, editor_client, monkeypatch):
        from app.services import tmdb

        async def _search(*a, **kw):
            return provider_result.found("tmdb", [{"title": "Dune", "tmdb_id": 1}])

        monkeypatch.setattr(tmdb, "search_movies", _search)
        resp = editor_client.get("/api/dvds/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert "data-manual-add" not in resp.text

    def test_dvd_search_rejected_renders_no_manual_add_button(self, editor_client, monkeypatch):
        from app.services import tmdb

        async def _search(*a, **kw):
            return provider_result.rejected("tmdb", status=401)

        monkeypatch.setattr(tmdb, "search_movies", _search)
        resp = editor_client.get("/api/dvds/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert 'data-search-status="rejected"' in resp.text
        assert "data-manual-add" not in resp.text

    def test_dvd_search_quota_renders_no_manual_add_button(self, editor_client, monkeypatch):
        from app.services import tmdb

        async def _search(*a, **kw):
            return provider_result.rate_limited("tmdb")

        monkeypatch.setattr(tmdb, "search_movies", _search)
        resp = editor_client.get("/api/dvds/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert 'data-search-status="quota"' in resp.text
        assert "data-manual-add" not in resp.text

    def test_dvd_search_offline_renders_no_manual_add_button(self, editor_client, monkeypatch):
        from app.services import tmdb

        async def _search(*a, **kw):
            return provider_result.transport_failed("tmdb")

        monkeypatch.setattr(tmdb, "search_movies", _search)
        resp = editor_client.get("/api/dvds/search", params={"q": "Dune"})

        assert resp.status_code == 200
        assert 'data-search-status="offline"' in resp.text
        assert "data-manual-add" not in resp.text


class TestTheRejectedCopyNeverCreepsBackIntoTheRouter:
    """G53: the grep pin lives in exactly this one place. Do not add a
    comment to `items_catalog.py` quoting the literal below — it would trip
    this test's own pin."""

    def test_router_source_has_no_router_built_rejected_copy(self):
        from pathlib import Path

        router = Path(__file__).resolve().parents[1] / "app/routers/items_catalog.py"
        assert "IGDB rejected" not in router.read_text()


class TestTheRetiredKidsBookAlias:
    """`kids_book` left MEDIA_TYPES, so without the alias these routes'
    `is_valid_media_type` guard refuses a stale client outright — the user
    gets "Unrecognised media type" for a value the app itself served them
    yesterday."""

    def test_books_add_accepts_it_and_stores_a_book(self, admin_client, db, monkeypatch):
        from app.routers import items_common

        async def _lookup(isbn13, hc_token, client, *, google_api_key=None):
            from app.services import provider_result

            meta = {"title": "Goodnight Moon", "authors": "M. W. Brown"}
            return (meta, "openlibrary", {}, provider_result.found("openlibrary", meta))

        monkeypatch.setattr(items_common, "_lookup_metadata", _lookup)
        monkeypatch.setattr(covers, "download_cover", AsyncMock(return_value=None))

        resp = admin_client.post(
            "/api/books/add",
            data={"isbn": "9780306406157", "media_type": "kids_book"},
        )

        assert resp.status_code == 200
        assert "Unrecognised media type" not in resp.text
        row = db.execute(
            "SELECT media_type FROM items WHERE isbn = ?", ("9780306406157",)
        ).fetchone()
        assert row is not None, "the item must still be created"
        assert row["media_type"] == "book"

    def test_title_search_does_not_refuse_it(self, admin_client, monkeypatch):
        search = AsyncMock(return_value=provider_result.no_match("openlibrary"))
        monkeypatch.setattr(openlibrary, "search_books", search)
        resp = admin_client.get("/api/title-search", params={
            "q": "moon", "media_type": "kids_book",
        })
        assert resp.status_code == 200
        search.assert_awaited_once()
