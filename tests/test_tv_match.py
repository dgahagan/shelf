"""#276: `title_lookup.tv_match` and the TV filing fields.

The three TMDb TV calls are stubbed on the `tmdb` module (G37) over the autouse
`tmdb_tv_calls` recorder, so every request a helper makes is counted there.
Search fixtures report `total_pages: 1` unless the case is about pages.
"""

import httpx
import pytest

from app.services import provider_result, title_lookup, tmdb, upcitemdb

GITS = "Ghost in the Shell: Stand Alone Complex"


def show(title, tmdb_id, year=None):
    return {"kind": "tv", "tmdb_id": tmdb_id, "title": title, "description": f"{title} overview",
            "publish_year": year, "cover_url": f"https://img/{tmdb_id}.jpg"}


def series(title, tmdb_id, seasons=(1, 2), **extra):
    payload = {
        "tmdb_id": tmdb_id, "title": title, "description": "Series overview",
        "publish_year": 2002, "cover_url": "https://img/series.jpg",
        "creators": "Kenji Kamiyama",
        "seasons": [{"season_number": n, "name": "Specials" if n == 0 else f"Season {n}",
                     "publish_year": 2002 + n, "cover_url": f"https://img/s{n}.jpg",
                     "episode_count": 26} for n in seasons],
    }
    payload.update(extra)
    return payload


def season(n, **extra):
    payload = {"season_number": n, "name": f"Season {n}", "description": "Season overview",
               "publish_year": 2002 + n, "cover_url": f"https://img/s{n}.jpg",
               "episode_count": 26, "duration_mins": 26 * 24}
    payload.update(extra)
    return payload


def stub_tv(monkeypatch, calls, *, search=None, pages=1, details=None, season_answer=None):
    """Patch the three calls on the `tmdb` module, recording into `calls`.

    Each answer is a payload (wrapped `found`), a `ProviderResult` passed
    through, or an Exception raised. `pages` is what the search reports
    through `on_total_pages` on a non-empty `found` (None: never reports).
    """
    def answer(value):
        if isinstance(value, Exception):
            raise value
        if isinstance(value, provider_result.ProviderResult):
            return value
        if value is None:
            return provider_result.no_match("tmdb")
        return provider_result.found("tmdb", value)

    async def search_tv(query, api_key, client, limit=10, **kwargs):
        calls.append(("search_tv", (query,), {"limit": limit}))
        result = answer(search)
        if result.found and result.payload and pages is not None and kwargs.get("on_total_pages"):
            kwargs["on_total_pages"](pages)
        return result

    async def tv_details(tv_id, api_key, client):
        calls.append(("tv_details", (tv_id,), {}))
        return answer(details)

    async def season_details(tv_id, season_number, api_key, client):
        calls.append(("season_details", (tv_id, season_number), {}))
        return answer(season_answer)

    monkeypatch.setattr(tmdb, "search_tv", search_tv)
    monkeypatch.setattr(tmdb, "tv_details", tv_details)
    monkeypatch.setattr(tmdb, "season_details", season_details)


async def match(series_title, season_number=None, complete=False):
    async with httpx.AsyncClient() as client:
        return await title_lookup.tv_match(
            series_title, season_number, complete, client, api_key="k", raw_title="")


@pytest.fixture
def calls():
    return []


# --- tv_match ---------------------------------------------------------------


async def test_the_reporters_disc_files_season_one_in_three_requests(monkeypatch, calls):
    raw = f"{GITS} - Season 1 [DVD]"
    series_title, number, complete = upcitemdb.season_marker(upcitemdb.film_queries(raw)[0])
    stub_tv(monkeypatch, calls,
            search=[show(GITS, 1247, 2002), show("Ghost in the Shell", 9, 2015)],
            details=series(GITS, 1247), season_answer=season(1))
    m = await match(series_title, number, complete)

    assert m.pick == {
        "kind": "season", "tmdb_id": 1247, "season_number": 1,
        "title": f"{GITS} — Season 1", "description": "Season overview",
        "publish_year": 2003, "cover_url": "https://img/s1.jpg",
        "duration_mins": 624, "authors": "Kenji Kamiyama",
    }
    assert m.result.found
    assert [c[0] for c in calls] == ["search_tv", "tv_details", "season_details"]
    assert calls[0][2] == {"limit": None}
    assert calls[2][1] == (1247, 1)


async def test_complete_series_picks_the_series_in_two_requests(monkeypatch, calls):
    stub_tv(monkeypatch, calls, search=[show("Firefly", 1437)],
            details=series("Firefly", 1437, seasons=(1,)))
    m = await match("Firefly", None, True)

    assert m.pick["kind"] == "tv"
    assert m.pick["tmdb_id"] == 1437
    assert m.pick["season_number"] is None
    assert m.pick["title"] == "Firefly (TV series)"
    assert m.pick["duration_mins"] is None
    assert [c[0] for c in calls] == ["search_tv", "tv_details"]


@pytest.mark.parametrize("number", [5, 0])
async def test_a_season_the_series_lacks_offers_its_rows(monkeypatch, calls, number):
    stub_tv(monkeypatch, calls, search=[show(GITS, 1247)],
            details=series(GITS, 1247, seasons=(0, 2, 1)))
    m = await match(GITS, number)

    assert m.pick is None
    assert [(r["kind"], r["season_number"]) for r in m.choices] == [
        ("season", 1), ("season", 2), ("season", 0), ("tv", None)]
    assert all(r["tmdb_id"] == 1247 for r in m.choices)
    assert [c[0] for c in calls] == ["search_tv", "tv_details"]


async def test_two_agreeing_series_offer_both_with_no_details_call(monkeypatch, calls):
    stub_tv(monkeypatch, calls, search=[show("Shogun", 1, 1980), show("Shogun", 2, 2024)])
    m = await match("Shogun", 1)

    assert m.pick is None
    assert [(r["kind"], r["tmdb_id"]) for r in m.choices] == [("tv", 1), ("tv", 2)]
    assert all(r["title"] == "Shogun (TV series)" for r in m.choices)
    assert len(calls) == 1


async def test_an_agreeing_series_on_one_page_of_several_is_not_picked(monkeypatch, calls):
    # codex-R3 / #256: page 2 may hold a second "Firefly"; no tv_details call.
    stub_tv(monkeypatch, calls, search=[show("Firefly", 1437), show("Firefly Lane", 7)], pages=2,
            details=series("Firefly", 1437))
    m = await match("Firefly", None, True)

    assert m.pick is None
    assert [(r["kind"], r["tmdb_id"]) for r in m.choices] == [("tv", 1437), ("tv", 7)]
    assert len(calls) == 1


async def test_a_search_that_reports_no_page_count_is_not_picked(monkeypatch, calls):
    stub_tv(monkeypatch, calls, search=[show("Firefly", 1437)], pages=None,
            details=series("Firefly", 1437))
    m = await match("Firefly", None, True)
    assert m.pick is None
    assert len(calls) == 1


async def test_no_agreeing_series_offers_the_search_rows(monkeypatch, calls):
    stub_tv(monkeypatch, calls, search=[show("Fireflies", 3), show("Serenity Now", 4)])
    m = await match("Firefly", 1)
    assert m.pick is None
    assert [r["tmdb_id"] for r in m.choices] == [3, 4]
    assert all(r["kind"] == "tv" for r in m.choices)
    assert len(calls) == 1


async def test_an_exact_series_outranks_a_subtitle_match(monkeypatch, calls):
    stub_tv(monkeypatch, calls,
            search=[show("Firefly: Behind the Scenes", 8), show("Firefly", 1437)],
            details=series("Firefly", 1437))
    m = await match("Firefly", None, True)
    assert m.pick["tmdb_id"] == 1437


@pytest.mark.parametrize("answer", [
    provider_result.transport_failed("tmdb"),
    provider_result.rejected("tmdb", status=401),
    provider_result.no_match("tmdb"),
    RuntimeError("boom"),
])
async def test_a_failed_search_gives_no_pick_and_no_choices(monkeypatch, calls, answer):
    stub_tv(monkeypatch, calls, search=answer)
    m = await match(GITS, 1)
    assert m.pick is None
    assert m.choices == []
    expected = "transport_failed" if isinstance(answer, Exception) else answer.outcome
    assert m.result.outcome == expected
    assert len(calls) == 1


async def test_an_empty_found_search_is_a_miss(monkeypatch, calls):
    stub_tv(monkeypatch, calls, search=provider_result.found("tmdb", []))
    m = await match(GITS, 1)
    assert m.result.outcome == "no_match"
    assert m.pick is None and m.choices == []


@pytest.mark.parametrize("answer", [provider_result.transport_failed("tmdb"), RuntimeError("x")])
async def test_failed_series_details_give_no_pick_and_no_choices(monkeypatch, calls, answer):
    stub_tv(monkeypatch, calls, search=[show(GITS, 1247)], details=answer)
    m = await match(GITS, 1)
    assert m.pick is None
    assert m.choices == []
    assert m.result.outcome == "transport_failed"
    assert [c[0] for c in calls] == ["search_tv", "tv_details"]


@pytest.mark.parametrize("answer", [
    provider_result.transport_failed("tmdb"), provider_result.no_match("tmdb"), RuntimeError("x")])
async def test_failed_season_details_offer_the_series_rows(monkeypatch, calls, answer):
    stub_tv(monkeypatch, calls, search=[show(GITS, 1247)], details=series(GITS, 1247),
            season_answer=answer)
    m = await match(GITS, 1)
    assert m.pick is None
    assert [(r["kind"], r["season_number"]) for r in m.choices] == [
        ("season", 1), ("season", 2), ("tv", None)]
    assert m.result.found
    assert len(calls) == 3


# --- tv_unmarked_rows -------------------------------------------------------


async def test_an_unmarked_title_never_picks_even_one_exact_series(monkeypatch, calls):
    stub_tv(monkeypatch, calls, search=[show("Fargo", 60622, 2014)],
            details=series("Fargo", 60622))
    async with httpx.AsyncClient() as client:
        m = await title_lookup.tv_unmarked_rows("Fargo", client, api_key="k")
    assert m.pick is None
    assert m.choices == [{
        "kind": "tv", "tmdb_id": 60622, "season_number": None, "title": "Fargo (TV series)",
        "description": "Fargo overview", "publish_year": 2014,
        "cover_url": "https://img/60622.jpg"}]
    assert calls == [("search_tv", ("Fargo",), {"limit": 10})]


@pytest.mark.parametrize("answer", [
    provider_result.transport_failed("tmdb"), provider_result.found("tmdb", []), RuntimeError("x")])
async def test_an_unmarked_search_that_fails_offers_nothing(monkeypatch, calls, answer):
    stub_tv(monkeypatch, calls, search=answer)
    async with httpx.AsyncClient() as client:
        m = await title_lookup.tv_unmarked_rows("Fargo", client, api_key="k")
    assert m.pick is None and m.choices == []
    assert not m.result.found


# --- tv_fields / tv_rows ----------------------------------------------------


def test_a_whole_series_files_as_a_tv_series():
    s = series("Firefly", 1437)
    fields = title_lookup.tv_fields(s, None)
    assert fields["title"] == "Firefly (TV series)"
    assert fields["title"].endswith("(TV series)")
    assert fields == {
        "kind": "tv", "tmdb_id": 1437, "season_number": None, "title": "Firefly (TV series)",
        "description": "Series overview", "publish_year": 2002,
        "cover_url": "https://img/series.jpg", "duration_mins": None, "authors": "Kenji Kamiyama",
    }
    assert title_lookup.tv_rows(s)[-1]["title"] == fields["title"]
    assert title_lookup.tv_rows(s)[-1]["kind"] == "tv"


@pytest.mark.parametrize("season_extra, series_extra, field, expected", [
    ({}, {}, "publish_year", 2003),
    ({"publish_year": None}, {}, "publish_year", 2002),
    ({}, {}, "cover_url", "https://img/s1.jpg"),
    ({"cover_url": None}, {}, "cover_url", "https://img/series.jpg"),
    ({}, {}, "description", "Season overview"),
    ({"description": None}, {}, "description", "Series overview"),
    ({"description": "   "}, {}, "description", "Series overview"),
    ({"description": ""}, {"description": " "}, "description", None),
    ({}, {}, "duration_mins", 624),
    ({"duration_mins": None}, {}, "duration_mins", None),
    ({}, {"creators": None}, "authors", None),
    ({}, {}, "title", "Firefly — Season 1"),
    ({"name": "2nd GIG"}, {}, "title", "Firefly — 2nd GIG"),
    ({"name": "firefly: the lost season"}, {}, "title", "firefly: the lost season"),
    ({"name": None}, {}, "title", "Firefly — Season 1"),
])
def test_season_fields_prefer_the_season_and_fall_back_to_the_series(
        season_extra, series_extra, field, expected):
    fields = title_lookup.tv_fields(series("Firefly", 1437, **series_extra), season(1, **season_extra))
    assert fields[field] == expected
    assert fields["kind"] == "season"
    assert fields["tmdb_id"] == 1437
    assert fields["season_number"] == 1


def test_season_rows_carry_their_filed_title_and_put_specials_last():
    rows = title_lookup.tv_rows(series("Firefly", 1437, seasons=(0, 1)))
    assert rows == [
        {"kind": "season", "tmdb_id": 1437, "season_number": 1, "title": "Firefly — Season 1",
         "description": None, "publish_year": 2003, "cover_url": "https://img/s1.jpg"},
        {"kind": "season", "tmdb_id": 1437, "season_number": 0, "title": "Firefly — Specials",
         "description": None, "publish_year": 2002, "cover_url": "https://img/s0.jpg"},
        {"kind": "tv", "tmdb_id": 1437, "season_number": None, "title": "Firefly (TV series)",
         "description": "Series overview", "publish_year": 2002,
         "cover_url": "https://img/series.jpg"},
    ]


# --- tv_metadata ------------------------------------------------------------


async def metadata(kind, tmdb_id, season_number, base):
    async with httpx.AsyncClient() as client:
        return await title_lookup.tv_metadata(kind, tmdb_id, season_number, base, client, api_key="k")


BASE = {"title": "posted row", "description": None, "publish_year": None, "cover_url": None}


async def test_metadata_for_a_series_row(monkeypatch, calls):
    stub_tv(monkeypatch, calls, details=series("Firefly", 1437))
    fields = await metadata("tv", 1437, None, BASE)
    assert fields == title_lookup.tv_fields(series("Firefly", 1437), None)
    assert [c[0] for c in calls] == ["tv_details"]


async def test_metadata_for_a_season_row(monkeypatch, calls):
    stub_tv(monkeypatch, calls, details=series("Firefly", 1437), season_answer=season(1))
    fields = await metadata("season", 1437, 1, BASE)
    assert fields["title"] == "Firefly — Season 1"
    assert fields["duration_mins"] == 624
    assert calls[1] == ("season_details", (1437, 1), {})


@pytest.mark.parametrize("kind, details, season_answer", [
    ("tv", provider_result.transport_failed("tmdb"), None),
    ("tv", RuntimeError("x"), None),
    ("season", provider_result.no_match("tmdb"), season(1)),
    ("season", series("Firefly", 1437), provider_result.transport_failed("tmdb")),
    ("movie", series("Firefly", 1437), season(1)),
])
async def test_metadata_keeps_the_posted_fields_when_a_call_fails(
        monkeypatch, calls, kind, details, season_answer):
    stub_tv(monkeypatch, calls, details=details, season_answer=season_answer)
    assert await metadata(kind, 1437, 1, BASE) is BASE


# --- diff-review fixes (gemini-F2, F3) --------------------------------------

@pytest.mark.parametrize("title", [123, None, "", "  ", ["x"]])
def test_an_unnamed_or_non_text_series_never_raises_and_files_no_bare_suffix(title):
    s = series(title, 1437)
    assert title_lookup.tv_fields(s, None)["title"] == ""
    assert title_lookup.tv_fields(s, season(1))["title"] == "Season 1"
    assert title_lookup.tv_rows(s)[-1]["title"] == ""


@pytest.mark.parametrize("title", [123, None])
def test_series_row_of_a_non_text_title_never_raises(title):
    assert title_lookup._series_row({"title": title, "tmdb_id": 1})["tmdb_id"] == 1


async def test_metadata_overlays_only_non_empty_fields_onto_the_posted_row(monkeypatch, calls):
    stub_tv(monkeypatch, calls, details=series(
        "", 1437, description=None, publish_year=None, cover_url=None))
    base = {"title": "Firefly (TV series)", "description": "Posted overview",
            "publish_year": 2002, "cover_url": "https://img/posted.jpg"}
    fields = await metadata("tv", 1437, None, base)
    assert fields["title"] == "Firefly (TV series)"
    assert fields["description"] == "Posted overview"
    assert fields["publish_year"] == 2002
    assert fields["cover_url"] == "https://img/posted.jpg"
    assert fields["kind"] == "tv"
    assert fields["tmdb_id"] == 1437
