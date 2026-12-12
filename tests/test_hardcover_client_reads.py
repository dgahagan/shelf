"""The Hardcover client's rating and read calls, mocked at `_graphql_outcome`.

Every test captures the `query` and `variables` the client would send; none
reaches the network.
"""

import re

import pytest

from app import config
from app.services import hardcover as hc
from app.services import provider_result, rating


class _Sent:
    """Stands in for `_graphql_outcome`: records the call, answers `data`."""

    def __init__(self, monkeypatch, data, outcome=None):
        self.calls = []
        self._data = data
        self._outcome = outcome

        async def fake(query, variables=None, token=None, client=None):
            self.calls.append({"query": query, "variables": variables, "token": token})
            if self._outcome is not None:
                return self._outcome
            return provider_result.found("hardcover", self._data)

        monkeypatch.setattr(hc, "_graphql_outcome", fake)

    @property
    def last(self):
        return self.calls[-1]


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


class TestRatingOnUserBook:
    async def test_update_sends_a_number_as_a_variable(self, monkeypatch):
        sent = _Sent(monkeypatch, {"update_user_book": {"id": 5}})
        out = await hc.update_user_book("t", 5, 3, rating=rating.to_stars(7))
        assert out == {"ok": True}
        assert sent.last["variables"] == {"rating": 3.5}
        assert "rating: $rating" in sent.last["query"]
        assert "3.5" not in sent.last["query"]

    async def test_update_none_sends_null(self, monkeypatch):
        sent = _Sent(monkeypatch, {"update_user_book": {"id": 5}})
        await hc.update_user_book("t", 5, rating=None)
        assert sent.last["variables"] == {"rating": None}

    async def test_update_unsent_sends_no_rating(self, monkeypatch):
        sent = _Sent(monkeypatch, {"update_user_book": {"id": 5}})
        await hc.update_user_book("t", 5, 3)
        assert not sent.last["variables"]
        assert "rating" not in sent.last["query"]

    async def test_update_with_only_a_rating_is_not_nothing_to_send(self, monkeypatch):
        sent = _Sent(monkeypatch, {"update_user_book": {"id": 5}})
        assert await hc.update_user_book("t", 5, rating=None) == {"ok": True}
        assert len(sent.calls) == 1

    async def test_update_with_nothing_makes_no_call(self, monkeypatch):
        sent = _Sent(monkeypatch, {})
        assert await hc.update_user_book("t", 5) == {"ok": True}
        assert sent.calls == []

    async def test_create_sends_a_number_as_a_variable(self, monkeypatch):
        sent = _Sent(monkeypatch, {"insert_user_book": {"id": 9}})
        out = await hc.create_user_book("t", 42, 2, rating=4.5)
        assert out == {"ok": True, "user_book_id": 9}
        assert sent.last["variables"] == {"rating": 4.5}
        assert "book_id: 42" in sent.last["query"]

    async def test_create_none_sends_null(self, monkeypatch):
        sent = _Sent(monkeypatch, {"insert_user_book": {"id": 9}})
        await hc.create_user_book("t", 42, rating=None)
        assert sent.last["variables"] == {"rating": None}

    async def test_create_unsent_sends_no_rating(self, monkeypatch):
        sent = _Sent(monkeypatch, {"insert_user_book": {"id": 9}})
        await hc.create_user_book("t", 42, 2)
        assert not sent.last["variables"]
        assert "rating" not in sent.last["query"]

    @pytest.mark.parametrize("reply", [
        {"insert_user_book": {"status": "ok"}}, {"insert_user_book": {"id": None}},
        {"insert_user_book": {"id": True}}, {"insert_user_book": ["x"]},
    ])
    async def test_create_without_an_integer_id_is_a_failure(self, monkeypatch, reply):
        """M3: a malformed create reply is the structured refusal, never a KeyError."""
        _Sent(monkeypatch, reply)
        out = await hc.create_user_book("t", 42, 2)
        assert out == {"ok": False, "message": "Failed to add book to Hardcover"}


def _book(reads_key=None, **extra):
    ub = {
        "id": 11, "book_id": 3, "status_id": 3, "rating": 4.0, "edition_id": None,
        "book": {"id": 3, "title": "T", "editions": []},
    }
    if reads_key is not None:
        ub["user_book_reads"] = reads_key
    ub.update(extra)
    return {"user_books": [ub]}


class TestGetUserBooksReads:
    async def test_reads_come_in_order_with_precision(self, monkeypatch):
        sent = _Sent(monkeypatch, _book([
            {"id": 1, "started_at": "2024-01-01", "finished_at": "2024-02-01",
             "finished_at_precision": 1},
            {"id": 2, "started_at": None, "finished_at": "2024-05",
             "finished_at_precision": 2},
        ]))
        books = await hc.get_user_books("t", 1)
        assert books[0]["reads"] == [
            {"id": 1, "started_at": "2024-01-01", "finished_at": "2024-02-01", "precision": 1},
            {"id": 2, "started_at": None, "finished_at": "2024-05", "precision": 2},
        ]
        assert "user_book_reads(order_by: { id: asc })" in sent.last["query"]
        assert "finished_at_precision" in sent.last["query"]

    async def test_a_row_without_the_key_has_reads_none(self, monkeypatch):
        _Sent(monkeypatch, _book())
        assert (await hc.get_user_books("t", 1))[0]["reads"] is None

    async def test_a_non_list_is_none_not_empty(self, monkeypatch):
        _Sent(monkeypatch, _book({"id": 1}))
        assert (await hc.get_user_books("t", 1))[0]["reads"] is None

    async def test_an_empty_list_is_empty(self, monkeypatch):
        _Sent(monkeypatch, _book([]))
        assert (await hc.get_user_books("t", 1))[0]["reads"] == []


class TestLatestRead:
    async def test_returns_the_newest_read(self, monkeypatch):
        sent = _Sent(monkeypatch, {"user_books_by_pk": {"user_book_reads": [
            {"id": 8, "started_at": "2024-02-01", "finished_at": "2024-03-04"}]}})
        out = await hc.get_latest_user_book_read("t", 11)
        assert out.found and out.payload == {
            "id": 8, "started_at": "2024-02-01", "finished_at": "2024-03-04"}
        assert "user_books_by_pk(id: 11)" in sent.last["query"]
        assert "limit: 1" in sent.last["query"]

    async def test_the_start_is_selected_and_may_be_absent(self, monkeypatch):
        """M1: a same-day match needs the remote start to compare with Shelf's."""
        sent = _Sent(monkeypatch, {"user_books_by_pk": {"user_book_reads": [
            {"id": 8, "finished_at": "2024-03-04"}]}})
        out = await hc.get_latest_user_book_read("t", 11)
        assert out.payload == {"id": 8, "started_at": None, "finished_at": "2024-03-04"}
        assert re.search(r"\bstarted_at\b", sent.last["query"])

    async def test_an_entry_without_reads_is_found_none(self, monkeypatch):
        _Sent(monkeypatch, {"user_books_by_pk": {"user_book_reads": []}})
        out = await hc.get_latest_user_book_read("t", 11)
        assert out.found and out.payload is None

    @pytest.mark.parametrize("data", [
        {"user_books_by_pk": None}, {}, {"user_books_by_pk": {}},
        {"user_books_by_pk": {"user_book_reads": [{"finished_at": "2024-01-01"}]}},
    ])
    async def test_anything_else_is_not_found(self, monkeypatch, data):
        _Sent(monkeypatch, data)
        assert not (await hc.get_latest_user_book_read("t", 11)).found

    async def test_a_failed_call_is_not_found(self, monkeypatch):
        _Sent(monkeypatch, None, outcome=provider_result.transport_failed("hardcover"))
        assert not (await hc.get_latest_user_book_read("t", 11)).found


class TestReadMutations:
    async def test_insert_ok_sends_dates_as_variables(self, monkeypatch):
        sent = _Sent(monkeypatch, {"insert_user_book_read": {"error": None, "id": 77}})
        rid = await hc.insert_user_book_read(
            "t", 11, started_at="2024-01-01", finished_at="2024-02-02")
        assert rid == 77
        assert sent.last["variables"] == {
            "read": {"started_at": "2024-01-01", "finished_at": "2024-02-02"}}
        assert "DatesReadInput" in sent.last["query"]
        assert "2024" not in sent.last["query"]

    @pytest.mark.parametrize("reply", [
        {"insert_user_book_read": {"error": "nope", "id": None}},
        {"insert_user_book_read": {"error": "nope", "id": 5}},
        {"insert_user_book_read": {"error": None}},
        {"insert_user_book_read": None},
        {},
    ])
    async def test_insert_failure_is_none(self, monkeypatch, reply):
        _Sent(monkeypatch, reply)
        assert await hc.insert_user_book_read(
            "t", 11, started_at=None, finished_at="2024-02-02") is None

    async def test_update_ok(self, monkeypatch):
        sent = _Sent(monkeypatch, {"update_user_book_read": {"error": None, "id": 77}})
        assert await hc.update_user_book_read("t", 77, finished_at="2024-03-03") is True
        assert sent.last["variables"] == {"read": {"finished_at": "2024-03-03"}}
        assert "update_user_book_read(id: 77" in sent.last["query"]

    async def test_update_sends_started_only_when_given(self, monkeypatch):
        sent = _Sent(monkeypatch, {"update_user_book_read": {"error": None, "id": 77}})
        await hc.update_user_book_read(
            "t", 77, started_at="2024-01-01", finished_at=None)
        assert sent.last["variables"] == {
            "read": {"finished_at": None, "started_at": "2024-01-01"}}

    @pytest.mark.parametrize("reply", [
        {"update_user_book_read": {"error": "nope", "id": None}},
        {"update_user_book_read": {"error": None}},
        {"update_user_book_read": None},
    ])
    async def test_update_failure_is_false(self, monkeypatch, reply):
        _Sent(monkeypatch, reply)
        assert await hc.update_user_book_read("t", 77, finished_at="2024-03-03") is False


class TestApiUrl:
    def test_default_is_the_real_endpoint(self, monkeypatch):
        monkeypatch.delenv("SHELF_HARDCOVER_URL", raising=False)
        assert config.hardcover_api_url() == "https://api.hardcover.app/v1/graphql"

    def test_env_set_after_import_is_honoured(self, monkeypatch):
        monkeypatch.setenv("SHELF_HARDCOVER_URL", "http://127.0.0.1:9/hardcover/graphql")
        assert config.hardcover_api_url() == "http://127.0.0.1:9/hardcover/graphql"

    async def test_pacing_uses_the_url_host(self, monkeypatch):
        hosts = []

        async def acquire(host):
            hosts.append(host)

        monkeypatch.setattr(hc.outbound, "acquire", acquire)
        await hc._rate_limit()
        monkeypatch.setenv("SHELF_HARDCOVER_URL", "http://127.0.0.1:9/hardcover/graphql")
        await hc._rate_limit()
        assert hosts == ["api.hardcover.app", "127.0.0.1"]


class TestToStars:
    @pytest.mark.parametrize("half", range(1, 11))
    def test_round_trip_over_the_half_star_scale(self, half):
        assert rating.from_stars(rating.to_stars(half)) == half

    def test_none_stays_none(self):
        assert rating.to_stars(None) is None
