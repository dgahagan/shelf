"""#252: `title_lookup.film_ladder` files a TMDb film only on a whole-title match."""

import httpx
import pytest

from app.services import provider_result, title_lookup, tmdb


def film(title, year=None, tmdb_id=None):
    return {"tmdb_id": tmdb_id or hash(title) % 10000, "title": title,
            "description": None, "publish_year": year, "cover_url": None}


def stub_search(monkeypatch, by_query):
    """Answer `search_movies` per query; record each (query, limit)."""
    calls = []

    async def fake(query, api_key, client, limit=10):
        calls.append((query, limit))
        answer = by_query.get(query, provider_result.no_match("tmdb"))
        if isinstance(answer, list):
            return provider_result.found("tmdb", answer)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(tmdb, "search_movies", fake)
    return calls


async def ladder(queries, raw="", **_):
    async with httpx.AsyncClient() as client:
        return await title_lookup.film_ladder(queries, raw, client, api_key="k")


async def test_one_agreeing_film_is_the_pick(monkeypatch):
    a, b, c = film("Heat"), film("Heat 2"), film("Heated Rivalry")
    stub_search(monkeypatch, {"Heat": [b, a, c]})
    m = await ladder(["Heat"])
    assert m.pick is a
    assert m.choices == [a, b, c]
    assert m.query == "Heat"


async def test_two_same_title_films_without_a_year_give_no_pick(monkeypatch):
    old, new = film("Appleseed", 1988), film("Appleseed", 2004)
    stub_search(monkeypatch, {"Appleseed": [old, new]})
    m = await ladder(["Appleseed"], "Appleseed [DVD]")
    assert m.pick is None
    assert m.choices == [old, new]


async def test_bracketed_year_picks_between_same_title_films(monkeypatch):
    old, new = film("Appleseed", 1988), film("Appleseed", 2004)
    stub_search(monkeypatch, {"Appleseed": [old, new]})
    m = await ladder(["Appleseed"], "Appleseed (2004) [DVD]")
    assert m.pick is new
    assert m.choices[0] is new
    m = await ladder(["Appleseed"], "Appleseed (1999) [DVD]")
    assert m.pick is None


async def test_non_agreeing_first_found_rung_stops_the_ladder(monkeypatch):
    others = [film("Heated"), film("Heat 2")]
    calls = stub_search(monkeypatch, {"Heat": others, "Hea": [film("Heat")]})
    m = await ladder(["Heat", "Hea"])
    assert m.pick is None
    assert m.choices == others
    assert [q for q, _ in calls] == ["Heat"]


async def test_a_later_rung_that_agrees_with_the_whole_title_picks(monkeypatch):
    movie = film("Tom & Jerry: The Movie", 1992)
    stub_search(monkeypatch, {"Tom & Jerry": [movie]})
    m = await ladder(["Tom & Jerry: The Movie", "Tom & Jerry"])
    # whole title is rung 1; rung 2 answered a film that is the whole title
    assert m.pick is movie
    assert m.query == "Tom & Jerry"


async def test_a_short_rung_equal_to_another_films_whole_title_is_not_a_pick(monkeypatch):
    tj = film("Tom & Jerry", 2021)
    stub_search(monkeypatch, {"Tom & Jerry": [tj]})
    m = await ladder(["Tom & Jerry: The Movie", "Tom & Jerry"])
    assert m.pick is None
    assert m.choices == [tj]

    matrix = film("The Matrix", 1999)
    stub_search(monkeypatch, {"The Matrix": [matrix]})
    m = await ladder(["The Matrix Reloaded Special Edition", "The Matrix Reloaded", "The Matrix"])
    assert m.pick is None
    assert m.choices == [matrix]


async def test_an_agreeing_film_deep_in_the_page_is_seen(monkeypatch):
    page = [film(f"Other {i}") for i in range(12)]
    page.insert(0, film("Dune", 1984))
    page.insert(12, film("Dune", 2021))
    calls = stub_search(monkeypatch, {"Dune": page})
    m = await ladder(["Dune"], "Dune [DVD]")
    assert m.pick is None
    assert [r["publish_year"] for r in m.choices[:2]] == [1984, 2021]
    assert calls == [("Dune", None)]


@pytest.mark.parametrize("make", [
    lambda: provider_result.rejected("tmdb", status=401),
    lambda: provider_result.rate_limited("tmdb"),
    lambda: provider_result.transport_failed("tmdb"),
])
async def test_failures_stop_the_ladder(monkeypatch, make):
    bad = make()
    calls = stub_search(monkeypatch, {"Heat": bad, "Hea": [film("Heat")]})
    m = await ladder(["Heat", "Hea"])
    assert m.result.outcome == bad.outcome
    assert m.pick is None and m.choices == []
    assert [q for q, _ in calls] == ["Heat"]


async def test_every_rung_no_match(monkeypatch):
    stub_search(monkeypatch, {})
    m = await ladder(["Heat", "Hea"])
    assert m.result.outcome == "no_match"
    assert m.pick is None and m.choices == []


async def test_a_raising_search_is_transport_failed(monkeypatch):
    stub_search(monkeypatch, {"Heat": RuntimeError("boom")})
    m = await ladder(["Heat"])
    assert m.result.outcome == "transport_failed"
    assert m.pick is None


async def test_a_year_inside_a_starred_seller_span_is_not_read(monkeypatch):
    old, new = film("Copper Meridian", 1987), film("Copper Meridian", 2004)
    stub_search(monkeypatch, {"Copper Meridian": [old, new]})
    m = await ladder(["Copper Meridian"], "Copper Meridian **(1987) NEW**")
    assert m.pick is None
    m = await ladder(["Copper Meridian"], "Copper Meridian (1987) **NEW**")
    assert m.pick is old


async def test_found_with_an_empty_payload_is_a_miss_and_the_ladder_continues(monkeypatch):
    a = film("Heat")
    calls = stub_search(monkeypatch, {
        "Heat Wave": provider_result.found("tmdb", []), "Heat": [a]})
    m = await ladder(["Heat Wave", "Heat"])
    assert [q for q, _ in calls] == ["Heat Wave", "Heat"]
    assert m.query == "Heat"
    m = await ladder(["Heat Wave"])
    assert m.pick is None and m.result.outcome == "no_match"



def test_an_exact_title_outranks_a_subtitle_match():
    """Test drive #252: a bare "Goodfellas" must not tie with a documentary."""
    from app.services import title_lookup
    films = [{"tmdb_id": 1, "title": "GoodFellas", "publish_year": 1990},
             {"tmdb_id": 2, "title": "GoodFellas: Behind Closed Doors", "publish_year": 2020},
             {"tmdb_id": 3, "title": "Scorsese's GoodFellas", "publish_year": 2015}]
    pick, choices = title_lookup.select_film(films, "Goodfellas", "Goodfellas [DVD]")
    assert pick["tmdb_id"] == 1
    # with no exact title, the subtitle match still picks
    pick, _ = title_lookup.select_film(films[1:], "Goodfellas", "Goodfellas [DVD]")
    assert pick["tmdb_id"] == 2
