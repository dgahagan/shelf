"""`tmdb.search_tv`, `tv_details`, `season_details` (plan tmdb-tv-and-identity, T2)."""

import logging
from unittest.mock import AsyncMock, patch

import httpx
import pytest

# Bound at collection, before the autouse `tmdb_tv_calls` stub patches the module.
from app.services.tmdb import search_tv as real_search_tv
from app.services.tmdb import season_details as real_season_details
from app.services.tmdb import tv_details as real_tv_details
from app.services import tmdb

V3_KEY = "0123456789abcdef0123456789abcdef"
V4_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiJhYmMifQ.signature-part"

SEARCH = {
    "total_pages": 3,
    "results": [
        {"id": 930001, "name": "Lantern Tide Station", "overview": "A lighthouse.",
         "first_air_date": "2011-04-17", "poster_path": "/lt.jpg"},
        {"id": 930002, "overview": "no name"},
        {"id": 930003, "name": "Second Show", "first_air_date": "", "poster_path": None},
    ],
}

SERIES = {
    "id": 930001,
    "name": "Lantern Tide Station",
    "overview": "A lighthouse.",
    "first_air_date": "2011-04-17",
    "poster_path": "/lt.jpg",
    "created_by": [{"name": "Ada"}, {"name": "Bo"}, {"id": 3}],
    "seasons": [
        {"season_number": 0, "name": "Specials", "air_date": None, "poster_path": None, "episode_count": 2},
        {"season_number": 1, "name": "Season 1", "air_date": "2011-04-17", "poster_path": "/s1.jpg", "episode_count": 8},
        {"name": "no number"},
        {"season_number": "2", "name": "string number"},
    ],
}

SEASON = {
    "id": 5551,
    "season_number": 2,
    "name": "Season 2",
    "overview": "Storms.",
    "air_date": "2012-05-01",
    "poster_path": "/s2.jpg",
    "episodes": [{"runtime": 42}, {"runtime": 45}, {"runtime": 50}],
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


async def _search(fake_fetch, resp=None, **kw):
    fake_fetch.return_value = resp or StubResponse(200, SEARCH)
    return await real_search_tv("lantern", V3_KEY, object(), **kw)


async def _series(fake_fetch, resp=None, key=V3_KEY, tv_id=930001):
    fake_fetch.return_value = resp or StubResponse(200, SERIES)
    return await real_tv_details(tv_id, key, object())


async def _season(fake_fetch, resp=None, key=V3_KEY, tv_id=930001, n=2):
    fake_fetch.return_value = resp or StubResponse(200, SEASON)
    return await real_season_details(tv_id, n, key, object())


# --- the autouse stub -------------------------------------------------------

async def test_autouse_tv_stub_is_in_force(tmdb_tv_calls):
    assert tmdb.search_tv is not real_search_tv
    r = await tmdb.search_tv("x", "k", object(), on_total_pages=None)
    assert r.outcome == "no_match"
    assert (await tmdb.tv_details(1, "k", object())).outcome == "no_match"
    assert (await tmdb.season_details(1, 1, "k", object())).outcome == "no_match"
    assert [c[0] for c in tmdb_tv_calls] == ["search_tv", "tv_details", "season_details"]
    assert tmdb_tv_calls[1] == ("tv_details", (1, "k", tmdb_tv_calls[1][1][2]))


# --- search_tv --------------------------------------------------------------

async def test_search_found_list(fake_fetch):
    r = await _search(fake_fetch)
    assert r.outcome == "found"
    assert r.payload == [
        {"kind": "tv", "tmdb_id": 930001, "title": "Lantern Tide Station",
         "description": "A lighthouse.", "publish_year": 2011,
         "cover_url": f"{tmdb.TMDB_IMAGE_ROOT}/w500/lt.jpg"},
        {"kind": "tv", "tmdb_id": 930003, "title": "Second Show",
         "description": None, "publish_year": None, "cover_url": None},
    ]
    assert fake_fetch.call_args.args[2] == "https://api.themoviedb.org/3/search/tv"


async def test_search_limit(fake_fetch):
    assert len((await _search(fake_fetch, limit=1)).payload) == 1
    many = {"results": [{"id": i, "name": f"S{i}"} for i in range(1, 16)]}
    assert len((await _search(fake_fetch, StubResponse(200, many))).payload) == 10
    assert len((await _search(fake_fetch, StubResponse(200, many), limit=None)).payload) == 15


@pytest.mark.parametrize("body", [{}, {"results": "x"}, {"results": None}, [1]],
                         ids=["missing", "string", "none", "list-body"])
async def test_search_bad_results_is_transport_failed(fake_fetch, body):
    r = await _search(fake_fetch, StubResponse(200, body))
    assert r.outcome == "transport_failed"
    assert r.status == 200


@pytest.mark.parametrize("body", [{"results": []}, {"results": [{"id": 1}]}])
async def test_search_empty_is_no_match(fake_fetch, body):
    assert (await _search(fake_fetch, StubResponse(200, body))).outcome == "no_match"


@pytest.mark.parametrize("status,outcome", [
    (401, "rejected"), (403, "rejected"), (429, "rate_limited"),
    (503, "transport_failed"), (404, "transport_failed"),
    (400, "transport_failed"), (422, "transport_failed"),
])
async def test_search_statuses(fake_fetch, status, outcome):
    r = await _search(fake_fetch, StubResponse(status))
    assert r.outcome == outcome
    if status in (404, 503, 400, 422):
        assert r.status == status


async def test_search_exception_is_transport_failed(fake_fetch):
    fake_fetch.side_effect = httpx.ConnectError("boom")
    assert (await real_search_tv("x", V3_KEY, object())).outcome == "transport_failed"


async def test_search_on_total_pages(fake_fetch):
    seen = []
    await _search(fake_fetch, on_total_pages=seen.append)
    assert seen == [3]
    seen.clear()
    await _search(fake_fetch, StubResponse(200, {"results": [{"id": 1, "name": "A"}], "total_pages": 0}),
                  on_total_pages=seen.append)
    assert seen == [1]


async def test_search_on_total_pages_not_called_on_no_match(fake_fetch):
    seen = []
    r = await _search(fake_fetch, StubResponse(200, {"results": [], "total_pages": 4}),
                      on_total_pages=seen.append)
    assert r.outcome == "no_match"
    assert seen == []


async def test_search_raising_callback_is_transport_failed(fake_fetch):
    def boom(_):
        raise RuntimeError("x")
    r = await _search(fake_fetch, on_total_pages=boom)
    assert r.outcome == "transport_failed"


# --- tv_details -------------------------------------------------------------

async def test_series_found_payload(fake_fetch):
    r = await _series(fake_fetch)
    assert r.outcome == "found"
    p = r.payload
    assert p["tmdb_id"] == 930001
    assert p["title"] == "Lantern Tide Station"
    assert p["description"] == "A lighthouse."
    assert p["publish_year"] == 2011
    assert p["cover_url"] == f"{tmdb.TMDB_IMAGE_ROOT}/w500/lt.jpg"
    assert p["creators"] == "Ada, Bo"
    assert p["seasons"] == [
        {"season_number": 0, "name": "Specials", "publish_year": None, "cover_url": None, "episode_count": 2},
        {"season_number": 1, "name": "Season 1", "publish_year": 2011,
         "cover_url": f"{tmdb.TMDB_IMAGE_ROOT}/w500/s1.jpg", "episode_count": 8},
    ]
    assert fake_fetch.call_args.args[2] == "https://api.themoviedb.org/3/tv/930001"


async def test_series_no_creators_and_bad_seasons(fake_fetch):
    for seasons in ("x", None, {"a": 1}):
        body = {**SERIES, "created_by": [], "seasons": seasons}
        p = (await _series(fake_fetch, StubResponse(200, body))).payload
        assert p["creators"] is None
        assert p["seasons"] == []


@pytest.mark.parametrize("body", [
    {},
    {k: v for k, v in SERIES.items() if k != "id"},
    {**SERIES, "id": 930002},
    {**SERIES, "id": "930001"},
    [SERIES],
], ids=["empty", "no-id", "other-id", "string-id", "list"])
async def test_series_body_not_naming_the_record_is_transport_failed(fake_fetch, body):
    r = await _series(fake_fetch, StubResponse(200, body))
    assert r.outcome == "transport_failed"
    assert r.status == 200


@pytest.mark.parametrize("status,outcome", [
    (401, "rejected"), (403, "rejected"), (429, "rate_limited"),
    (503, "transport_failed"), (404, "no_match"),
    (400, "transport_failed"), (422, "transport_failed"),
])
async def test_series_statuses(fake_fetch, status, outcome):
    r = await _series(fake_fetch, StubResponse(status))
    assert r.outcome == outcome
    if status in (503, 400, 422):
        assert r.status == status


@pytest.mark.parametrize("bad", [0, -1, "930001", None, True, 1.5])
async def test_series_bad_id_makes_no_request(fake_fetch, bad):
    assert (await real_tv_details(bad, V3_KEY, object())).outcome == "no_match"
    fake_fetch.assert_not_called()


async def test_series_exception_and_unparseable(fake_fetch):
    fake_fetch.side_effect = httpx.ConnectError("boom")
    assert (await real_tv_details(930001, V3_KEY, object())).outcome == "transport_failed"
    fake_fetch.side_effect = None

    class Bad(StubResponse):
        def json(self):
            raise ValueError("nope")
    r = await _series(fake_fetch, Bad(200))
    assert (r.outcome, r.status) == ("transport_failed", 200)


# --- season_details ---------------------------------------------------------

async def test_season_found_payload(fake_fetch):
    r = await _season(fake_fetch)
    assert r.outcome == "found"
    assert r.payload == {
        "season_number": 2, "name": "Season 2", "description": "Storms.",
        "publish_year": 2012, "cover_url": f"{tmdb.TMDB_IMAGE_ROOT}/w500/s2.jpg",
        "episode_count": 3, "duration_mins": 137,
    }
    assert fake_fetch.call_args.args[2] == "https://api.themoviedb.org/3/tv/930001/season/2"


@pytest.mark.parametrize("bad_runtime", [None, 0, "45", -3, 10_000, True],
                         ids=["none", "zero", "string", "negative", "huge", "bool"])
async def test_season_partial_runtime_is_none(fake_fetch, bad_runtime):
    body = {**SEASON, "episodes": [{"runtime": 42}, {"runtime": bad_runtime}]}
    p = (await _season(fake_fetch, StubResponse(200, body))).payload
    assert p["duration_mins"] is None
    assert p["episode_count"] == 2


async def test_season_missing_runtime_key_and_no_episodes(fake_fetch):
    body = {**SEASON, "episodes": [{"runtime": 42}, {}]}
    assert (await _season(fake_fetch, StubResponse(200, body))).payload["duration_mins"] is None
    for eps in ([], None, "x"):
        p = (await _season(fake_fetch, StubResponse(200, {**SEASON, "episodes": eps}))).payload
        assert p["duration_mins"] is None
    assert (await _season(fake_fetch, StubResponse(200, {**SEASON, "episodes": None}))).payload["episode_count"] is None
    assert (await _season(fake_fetch, StubResponse(200, {**SEASON, "episodes": []}))).payload["episode_count"] == 0


@pytest.mark.parametrize("body", [
    {},
    {k: v for k, v in SEASON.items() if k != "season_number"},
    {**SEASON, "season_number": 3},
    {**SEASON, "season_number": "2"},
    [SEASON],
], ids=["empty", "no-number", "other-number", "string-number", "list"])
async def test_season_body_not_naming_the_season_is_transport_failed(fake_fetch, body):
    r = await _season(fake_fetch, StubResponse(200, body))
    assert r.outcome == "transport_failed"
    assert r.status == 200


@pytest.mark.parametrize("status,outcome", [
    (401, "rejected"), (403, "rejected"), (429, "rate_limited"),
    (503, "transport_failed"), (404, "no_match"), (400, "transport_failed"),
])
async def test_season_statuses(fake_fetch, status, outcome):
    assert (await _season(fake_fetch, StubResponse(status))).outcome == outcome


async def test_season_zero_is_valid(fake_fetch):
    r = await _season(fake_fetch, StubResponse(200, {**SEASON, "season_number": 0}), n=0)
    assert r.outcome == "found"
    assert fake_fetch.call_args.args[2].endswith("/tv/930001/season/0")


@pytest.mark.parametrize("tv_id,n", [(930001, -1), (930001, "1"), (930001, None), (930001, True),
                                     (0, 1), ("930001", 1), (True, 1)])
async def test_season_bad_args_make_no_request(fake_fetch, tv_id, n):
    assert (await real_season_details(tv_id, n, V3_KEY, object())).outcome == "no_match"
    fake_fetch.assert_not_called()


# --- auth + logging ---------------------------------------------------------

async def test_v3_key_goes_in_params_v4_in_header(fake_fetch):
    await _series(fake_fetch, key=V3_KEY)
    kw = fake_fetch.call_args.kwargs
    assert kw["params"] == {"api_key": V3_KEY} and kw["headers"] == {}
    await _season(fake_fetch, key=V4_TOKEN)
    kw = fake_fetch.call_args.kwargs
    assert kw["params"] == {} and kw["headers"] == {"Authorization": f"Bearer {V4_TOKEN}"}
    await _search(fake_fetch)
    assert fake_fetch.call_args.kwargs["params"] == {"query": "lantern", "api_key": V3_KEY}


async def test_override_read_at_call_time(fake_fetch, monkeypatch):
    monkeypatch.setenv("SHELF_TMDB_URL", "http://stub.test/tmdb")
    await _search(fake_fetch)
    assert fake_fetch.call_args.args[2] == "http://stub.test/tmdb/search/tv"
    await _series(fake_fetch)
    assert fake_fetch.call_args.args[2] == "http://stub.test/tmdb/tv/930001"


async def test_no_log_record_carries_the_key(fake_fetch, caplog):
    caplog.set_level(logging.DEBUG)
    await _series(fake_fetch, StubResponse(503))
    await _season(fake_fetch, StubResponse(503))
    await _search(fake_fetch, StubResponse(503))
    fake_fetch.side_effect = RuntimeError("fail")
    await real_search_tv("x", V3_KEY, object())
    await real_tv_details(930001, V3_KEY, object())
    await real_season_details(930001, 1, V3_KEY, object())
    assert V3_KEY not in caplog.text


# --- diff-review fixes (gemini-F2, F5, F6) ----------------------------------

@pytest.mark.parametrize("name", [123, True, ["x"], {"a": 1}, "   "],
                         ids=["int", "bool", "list", "dict", "blank"])
async def test_search_skips_a_show_whose_name_is_not_text(fake_fetch, name):
    body = {"total_pages": 1, "results": [
        {"id": 1, "name": name}, {"id": 2, "name": "Real Show"}]}
    p = (await _search(fake_fetch, StubResponse(200, body))).payload
    assert [s["tmdb_id"] for s in p] == [2]


@pytest.mark.parametrize("bad_id", [None, "7", 0, -4, True, 1.5],
                         ids=["none", "string", "zero", "negative", "bool", "float"])
async def test_search_skips_a_show_without_a_valid_id(fake_fetch, bad_id):
    body = {"total_pages": 1, "results": [
        {"id": bad_id, "name": "Bad Id"}, {"name": "No Id"}, {"id": 2, "name": "Real Show"}]}
    p = (await _search(fake_fetch, StubResponse(200, body))).payload
    assert [s["tmdb_id"] for s in p] == [2]


async def test_series_non_text_names_become_empty_or_none(fake_fetch):
    body = {**SERIES, "name": 123,
            "seasons": [{"season_number": 1, "name": 5}, {"season_number": 2, "name": "Two"}]}
    p = (await _series(fake_fetch, StubResponse(200, body))).payload
    assert p["title"] == ""
    assert [s["name"] for s in p["seasons"]] == [None, "Two"]


async def test_season_non_text_name_is_none(fake_fetch):
    p = (await _season(fake_fetch, StubResponse(200, {**SEASON, "name": 9}))).payload
    assert p["name"] is None


async def test_series_skips_a_season_with_a_negative_number(fake_fetch):
    body = {**SERIES, "seasons": [
        {"season_number": -1, "name": "Neg"}, {"season_number": 0, "name": "Specials"}]}
    p = (await _series(fake_fetch, StubResponse(200, body))).payload
    assert [s["season_number"] for s in p["seasons"]] == [0]


@pytest.mark.parametrize("episodes", [{"a": 1}, "x", 123, True],
                         ids=["dict", "string", "int", "bool"])
async def test_season_non_list_episodes_is_found_without_runtime(fake_fetch, episodes):
    r = await _season(fake_fetch, StubResponse(200, {**SEASON, "episodes": episodes}))
    assert r.found
    assert r.payload["duration_mins"] is None
    assert r.payload["episode_count"] is None
