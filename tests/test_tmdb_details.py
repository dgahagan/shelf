"""`tmdb.movie_details` and the `SHELF_TMDB_URL` override (plan issue-252, T2)."""

import logging
from unittest.mock import AsyncMock, patch

import httpx
import pytest

# Bound at collection, before the autouse `tmdb_details_calls` stub patches the module.
from app.services.tmdb import movie_details as real_movie_details
from app.services import tmdb

V3_KEY = "0123456789abcdef0123456789abcdef"
V4_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiJhYmMifQ.signature-part"

DETAILS = {
    "id": 603,
    "title": "The Matrix",
    "overview": "A hacker learns.",
    "release_date": "1999-03-30",
    "poster_path": "/m.jpg",
    "runtime": 103,
    "credits": {"crew": [
        {"job": "Director", "name": "A"},
        {"job": "Producer", "name": "P"},
        {"job": "Director", "name": "B"},
    ]},
}


class StubResponse:
    def __init__(self, status_code=200, json_data=None):
        self.status_code = status_code
        self._json = {} if json_data is None else json_data
        self.headers = {}

    def json(self):
        return self._json


@pytest.fixture
def fake_fetch():
    with patch("app.services.outbound.fetch", new=AsyncMock()) as m:
        yield m


async def _details(fake_fetch, resp=None, key=V3_KEY, tmdb_id=603):
    fake_fetch.return_value = resp or StubResponse(200, DETAILS)
    return await real_movie_details(tmdb_id, key, object())


async def test_found_carries_director_and_runtime(fake_fetch):
    r = await _details(fake_fetch)
    assert r.outcome == "found"
    p = r.payload
    assert p["duration_mins"] == 103
    assert p["directors"] == "A, B"
    assert p["tmdb_id"] == 603
    assert p["title"] == "The Matrix"
    assert p["publish_year"] == 1999
    assert p["cover_url"].startswith(tmdb.TMDB_IMAGE_ROOT)


@pytest.mark.parametrize("runtime", [0, None, "x", -5, 2**63, 10_000])
async def test_bad_runtime_is_none(fake_fetch, runtime):
    r = await _details(fake_fetch, StubResponse(200, {**DETAILS, "runtime": runtime}))
    assert r.payload["duration_mins"] is None


async def test_missing_runtime_key(fake_fetch):
    data = {k: v for k, v in DETAILS.items() if k != "runtime"}
    r = await _details(fake_fetch, StubResponse(200, data))
    assert r.payload["duration_mins"] is None


async def test_no_director_is_none(fake_fetch):
    data = {**DETAILS, "credits": {"crew": [{"job": "Producer", "name": "P"}]}}
    assert (await _details(fake_fetch, StubResponse(200, data))).payload["directors"] is None
    data = {k: v for k, v in DETAILS.items() if k != "credits"}
    assert (await _details(fake_fetch, StubResponse(200, data))).payload["directors"] is None


@pytest.mark.parametrize("status,outcome", [
    (401, "rejected"), (403, "rejected"), (429, "rate_limited"),
    (503, "transport_failed"), (404, "no_match"),
    (400, "transport_failed"), (422, "transport_failed"),
])
async def test_statuses(fake_fetch, status, outcome):
    r = await _details(fake_fetch, StubResponse(status))
    assert r.outcome == outcome
    if status in (503, 400, 422):
        assert r.status == status


async def test_exception_is_transport_failed(fake_fetch):
    fake_fetch.side_effect = httpx.ConnectError("boom")
    r = await real_movie_details(603, V3_KEY, object())
    assert r.outcome == "transport_failed"


async def test_unparseable_body_is_transport_failed(fake_fetch):
    class Bad(StubResponse):
        def json(self):
            raise ValueError("nope")
    r = await _details(fake_fetch, Bad(200))
    assert r.outcome == "transport_failed"
    assert r.status == 200


@pytest.mark.parametrize("body", [
    {},
    {k: v for k, v in DETAILS.items() if k != "id"},
    {**DETAILS, "id": 604},
    {**DETAILS, "id": "603"},
    [DETAILS],
], ids=["empty", "no-id", "other-id", "string-id", "list"])
async def test_body_not_naming_the_requested_record_is_transport_failed(fake_fetch, body):
    r = await _details(fake_fetch, StubResponse(200, body))
    assert r.outcome == "transport_failed"
    assert r.status == 200


async def test_matching_id_is_found_and_reported(fake_fetch):
    r = await _details(fake_fetch)
    assert r.outcome == "found"
    assert r.payload["tmdb_id"] == 603


@pytest.mark.parametrize("bad", [0, -1, "603", None, True, 1.5])
async def test_bad_id_makes_no_request(fake_fetch, bad):
    r = await real_movie_details(bad, V3_KEY, object())
    assert r.outcome == "no_match"
    fake_fetch.assert_not_called()


async def test_v3_key_goes_in_params(fake_fetch):
    await _details(fake_fetch, key=V3_KEY)
    kw = fake_fetch.call_args.kwargs
    assert kw["params"] == {"append_to_response": "credits", "api_key": V3_KEY}
    assert kw["headers"] == {}


async def test_v4_token_goes_in_header(fake_fetch):
    await _details(fake_fetch, key=V4_TOKEN)
    kw = fake_fetch.call_args.kwargs
    assert kw["params"] == {"append_to_response": "credits"}
    assert kw["headers"] == {"Authorization": f"Bearer {V4_TOKEN}"}


async def test_default_urls_unchanged(fake_fetch):
    await _details(fake_fetch)
    assert fake_fetch.call_args.args[2] == "https://api.themoviedb.org/3/movie/603"
    fake_fetch.return_value = StubResponse(200, {"results": []})
    await tmdb.search_movies("x", V3_KEY, object())
    assert fake_fetch.call_args.args[2] == "https://api.themoviedb.org/3/search/movie"
    assert tmdb.TMDB_SEARCH_URL == "https://api.themoviedb.org/3/search/movie"


async def test_override_read_at_call_time(fake_fetch, monkeypatch):
    monkeypatch.setenv("SHELF_TMDB_URL", "http://stub.test/tmdb")
    await _details(fake_fetch)
    assert fake_fetch.call_args.args[2] == "http://stub.test/tmdb/movie/603"
    fake_fetch.return_value = StubResponse(200, {"results": []})
    await tmdb.search_movies("x", V3_KEY, object())
    assert fake_fetch.call_args.args[2].startswith("http://stub.test/tmdb")


async def test_no_log_record_carries_the_key(fake_fetch, caplog):
    caplog.set_level(logging.DEBUG)
    await _details(fake_fetch, StubResponse(503))
    fake_fetch.side_effect = RuntimeError("fail")
    await real_movie_details(603, V3_KEY, object())
    assert V3_KEY not in caplog.text


async def test_autouse_stub_is_in_force(tmdb_details_calls):
    r = await tmdb.movie_details(42, V3_KEY, object())
    assert r.outcome == "no_match"
    assert tmdb_details_calls == [42]


async def test_search_movies_limit(fake_fetch):
    results = [{"id": i, "title": f"T{i}"} for i in range(15)]
    fake_fetch.return_value = StubResponse(200, {"results": results})
    assert len((await tmdb.search_movies("x", V3_KEY, object())).payload) == 10
    assert len((await tmdb.search_movies("x", V3_KEY, object(), limit=3)).payload) == 3
    assert len((await tmdb.search_movies("x", V3_KEY, object(), limit=None)).payload) == 15


async def test_a_null_release_date_row_does_not_sink_the_page(fake_fetch):
    results = [{"id": 1, "title": "A", "release_date": None},
               {"id": 2, "title": "B", "release_date": "1999-03-30"}]
    fake_fetch.return_value = StubResponse(200, {"results": results})
    r = await tmdb.search_movies("x", V3_KEY, object(), limit=None)
    assert r.outcome == "found"
    assert [m["publish_year"] for m in r.payload] == [None, 1999]
    fake_fetch.return_value = StubResponse(200, {"results": results[:1]})
    r = await tmdb.lookup_by_title("x", V3_KEY, object())
    assert r.outcome == "found" and r.payload["publish_year"] is None
