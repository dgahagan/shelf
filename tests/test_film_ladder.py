"""#252: `title_lookup.film_ladder` files a TMDb film only on a whole-title match."""

import httpx
import pytest

from app.services import provider_result, title_lookup, tmdb, upcitemdb


def film(title, year=None, tmdb_id=None):
    return {"tmdb_id": tmdb_id or hash(title) % 10000, "title": title,
            "description": None, "publish_year": year, "cover_url": None}


def stub_search(monkeypatch, by_query):
    """Answer `search_movies` per query; record each (query, limit, page).

    An answer is a list (found, never reports a page count), a
    `(films, total_pages)` tuple (found, reports `total_pages` through
    `on_total_pages`), a `{page: answer}` dict, an Exception to raise, or a
    `ProviderResult` passed through.
    """
    calls = []

    async def fake(query, api_key, client, limit=10, **kwargs):
        page = kwargs.get("page", 1)
        calls.append((query, limit, page))
        answer = by_query.get(query, provider_result.no_match("tmdb"))
        if isinstance(answer, dict):
            answer = answer.get(page, provider_result.no_match("tmdb"))
        if isinstance(answer, tuple):
            answer, pages = answer
            if kwargs.get("on_total_pages") is not None:
                kwargs["on_total_pages"](pages)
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
    assert [q for q, *_ in calls] == ["Heat"]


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
    assert calls == [("Dune", None, 1)]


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
    assert [q for q, *_ in calls] == ["Heat"]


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
    assert [q for q, *_ in calls] == ["Heat Wave", "Heat"]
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


# --- #259: the films after a publisher prefix (tail union) ------------------

MILL_CREEK = upcitemdb.film_queries("Mill Creek - Fight Club [BLU-RAY]")


async def test_a_publisher_prefix_offers_the_tail_films_without_filing_one(monkeypatch):
    """#259: rung 1 misses, the head answers its own films, the tail answers the film."""
    mc1 = film("Mill Creek Massacre", 2010, tmdb_id=601)
    mc2 = film("Mill Creek Murders", 2015, tmdb_id=602)
    fight_club = film("Fight Club", 1999, tmdb_id=550)
    calls = stub_search(monkeypatch, {"Mill Creek": [mc1, mc2], "Fight Club": [fight_club]})
    m = await ladder(MILL_CREEK, "Mill Creek - Fight Club [BLU-RAY]")
    assert m.pick is None
    assert m.choices == [mc1, mc2, fight_club]
    assert fight_club in m.choices
    assert [q for q, *_ in calls] == ["Mill Creek - Fight Club", "Mill Creek", "Fight Club"]
    assert m.query == "Mill Creek"
    assert m.result.payload == [mc1, mc2]


async def test_a_head_that_agrees_is_the_pick_and_the_tail_is_never_sent(monkeypatch):
    """The `pick is None` guard: a head rung that picks sends no tail."""
    queries = upcitemdb.film_queries("Copper Meridian - Night Train")
    assert queries[1:] == ["Copper Meridian", "Night Train"]
    movie = film("Copper Meridian: Night Train", 2003, tmdb_id=701)
    calls = stub_search(monkeypatch, {
        "Copper Meridian": [movie], "Night Train": [film("Night Train", 2009, tmdb_id=702)]})
    m = await ladder(queries, "Copper Meridian - Night Train")
    assert m.pick is movie
    assert "Night Train" not in [q for q, *_ in calls]
    assert [q for q, *_ in calls] == ["Copper Meridian - Night Train", "Copper Meridian"]


async def test_a_found_first_rung_on_a_dash_title_sends_no_tail(monkeypatch):
    """The `query == head` guard: only the head rung adds the tail's films."""
    other = film("Mill Creek Fight", 2001, tmdb_id=611)
    calls = stub_search(monkeypatch, {
        "Mill Creek - Fight Club": [other], "Fight Club": [film("Fight Club", 1999, tmdb_id=550)]})
    m = await ladder(MILL_CREEK, "Mill Creek - Fight Club [BLU-RAY]")
    assert m.pick is None
    assert m.choices == [other]
    assert [q for q, *_ in calls] == ["Mill Creek - Fight Club"]


async def test_a_failed_tail_leaves_the_heads_choices(monkeypatch):
    mc1 = film("Mill Creek Massacre", 2010, tmdb_id=601)
    mc2 = film("Mill Creek Murders", 2015, tmdb_id=602)
    calls = stub_search(monkeypatch, {
        "Mill Creek": [mc1, mc2], "Fight Club": provider_result.rate_limited("tmdb")})
    m = await ladder(MILL_CREEK, "Mill Creek - Fight Club [BLU-RAY]")
    assert ("Fight Club", None, 1) in calls
    assert m.pick is None
    assert m.choices == [mc1, mc2]
    assert m.result.outcome == "found"


WHOLE_TAIL = film("Mill Creek: Fight Club", 2010, tmdb_id=604)


@pytest.mark.parametrize("head_films", [
    pytest.param(lambda: [film("Mill Creek Murders", 2010, tmdb_id=601)], id="no_agreeing_head"),
    pytest.param(lambda: [film("Mill Creek - Fight Club: Cut One", 1999, tmdb_id=601),
                          film("Mill Creek - Fight Club: Cut Two", 2001, tmdb_id=602)],
                 id="two_subtitle_heads"),
])
async def test_a_tail_film_equal_to_the_whole_title_is_offered_not_filed(monkeypatch, head_films):
    """C3: the head→tail union is choice-only, even for a whole-title tail film."""
    heads = head_films()
    calls = stub_search(monkeypatch, {"Mill Creek": heads, "Fight Club": [WHOLE_TAIL]})
    m = await ladder(MILL_CREEK, "Mill Creek - Fight Club [BLU-RAY]")
    assert m.pick is None
    assert WHOLE_TAIL in m.choices
    assert all(h in m.choices for h in heads)
    assert ("Fight Club", None, 1) in calls
    assert m.query == "Mill Creek"


async def test_a_tail_reached_as_an_ordinary_rung_still_files(monkeypatch):
    """#252: every earlier rung missed, so the tail is a first-hit rung and picks."""
    calls = stub_search(monkeypatch, {"Mill Creek": [], "Fight Club": [WHOLE_TAIL]})
    m = await ladder(MILL_CREEK, "Mill Creek - Fight Club [BLU-RAY]")
    assert m.pick is WHOLE_TAIL
    assert m.query == "Fight Club"
    assert [q for q, *_ in calls] == ["Mill Creek - Fight Club", "Mill Creek", "Fight Club"]


async def test_a_film_in_both_head_and_tail_appears_once(monkeypatch):
    mc1 = film("Mill Creek Massacre", 2010, tmdb_id=601)
    fight_club = film("Fight Club", 1999, tmdb_id=550)
    tail_copy = dict(fight_club)
    other = film("Fight Club Zero", 2020, tmdb_id=551)
    stub_search(monkeypatch, {"Mill Creek": [mc1, fight_club], "Fight Club": [tail_copy, other]})
    m = await ladder(MILL_CREEK, "Mill Creek - Fight Club [BLU-RAY]")
    assert [f["tmdb_id"] for f in m.choices] == [601, 550, 551]
    assert m.choices[1] is fight_club


def test_union_dedupes_by_tmdb_id_and_never_merges_a_film_without_one():
    a, b = {"tmdb_id": 1, "title": "A"}, {"tmdb_id": 2, "title": "B"}
    x, y = {"tmdb_id": None, "title": "X"}, {"title": "X"}
    merged = title_lookup._union([a, x], [dict(a), b, dict(x), y])
    assert [f["title"] for f in merged] == ["A", "X", "B", "X", "X"]
    assert merged[0] is a


# --- #256: a pick is confirmed against page 2 -------------------------------

HEAT = film("Heat", 1995, tmdb_id=949)
HEAT_TV = film("Heat 2", 2020, tmdb_id=950)


async def test_a_same_titled_film_on_page_2_turns_the_pick_into_a_choice(monkeypatch):
    twin = film("Heat", 1986, tmdb_id=951)
    calls = stub_search(monkeypatch, {"Heat": {1: ([HEAT, HEAT_TV], 2), 2: [twin]}})
    m = await ladder(["Heat"], "Heat [DVD]")
    assert m.pick is None
    assert HEAT in m.choices and twin in m.choices
    assert calls == [("Heat", None, 1), ("Heat", None, 2)]


@pytest.mark.parametrize("page2", [
    pytest.param(lambda: [film("Heatwave", 2010, tmdb_id=952)], id="non_agreeing"),
    pytest.param(lambda: provider_result.no_match("tmdb"), id="no_match"),
    pytest.param(lambda: provider_result.found("tmdb", []), id="empty_found"),
])
async def test_a_page_2_without_a_second_agreeing_film_keeps_the_pick(monkeypatch, page2):
    calls = stub_search(monkeypatch, {"Heat": {1: ([HEAT, HEAT_TV], 2), 2: page2()}})
    m = await ladder(["Heat"], "Heat [DVD]")
    assert m.pick is HEAT
    assert ("Heat", None, 2) in calls


@pytest.mark.parametrize("page2", [
    pytest.param(lambda: provider_result.rate_limited("tmdb"), id="rate_limited"),
    pytest.param(lambda: provider_result.transport_failed("tmdb"), id="transport_failed"),
    pytest.param(lambda: provider_result.rejected("tmdb", status=401), id="rejected"),
    pytest.param(lambda: RuntimeError("boom"), id="raises"),
])
async def test_a_failed_page_2_files_nothing_and_offers_page_1(monkeypatch, page2):
    stub_search(monkeypatch, {"Heat": {1: ([HEAT_TV, HEAT], 2), 2: page2()}})
    m = await ladder(["Heat"], "Heat [DVD]")
    _, page1_choices = title_lookup.select_film([HEAT_TV, HEAT], "Heat", "Heat [DVD]")
    assert m.pick is None
    assert m.choices == page1_choices == [HEAT, HEAT_TV]
    assert m.result.outcome == "found"
    assert m.result.payload == [HEAT_TV, HEAT]


@pytest.mark.parametrize("page1", [
    pytest.param(([HEAT], 1), id="one_page"),
    pytest.param([HEAT], id="never_reports"),
])
async def test_a_single_page_sends_no_page_2(monkeypatch, page1):
    calls = stub_search(monkeypatch, {"Heat": {1: page1, 2: [film("Heat", 1986, tmdb_id=951)]}})
    m = await ladder(["Heat"], "Heat [DVD]")
    assert calls == [("Heat", None, 1)]
    assert m.pick is HEAT


async def test_a_bracketed_year_still_picks_across_both_pages(monkeypatch):
    new = film("Appleseed", 2004, tmdb_id=5002)
    old = film("Appleseed", 1988, tmdb_id=5001)
    stub_search(monkeypatch, {"Appleseed": {1: ([new], 2), 2: [old]}})
    m = await ladder(["Appleseed"], "Appleseed (2004) [DVD]")
    assert m.pick is new
    assert len(m.choices) == 2
    assert m.choices[0] is new


async def test_a_page_2_exact_title_does_not_replace_a_page_1_subtitle_pick(monkeypatch):
    """C2: page 2 may confirm the pick, not swap it for another agreeing film."""
    special = film("Alien: The Special Edition", 1979, tmdb_id=348)
    exact = film("Alien", 2023, tmdb_id=9001)
    calls = stub_search(monkeypatch, {"Alien": {1: ([special], 2), 2: [exact]}})
    m = await ladder(["Alien"], "Alien [DVD]")
    assert m.pick is None
    assert special in m.choices and exact in m.choices
    assert ("Alien", None, 2) in calls


async def test_a_bracketed_year_may_pick_a_page_2_film(monkeypatch):
    """C2's exception: a unique bracketed year chose the page-2 film."""
    old = film("Appleseed", 1988, tmdb_id=5001)
    new = film("Appleseed", 2004, tmdb_id=5002)
    stub_search(monkeypatch, {"Appleseed": {1: ([old], 2), 2: [new]}})
    m = await ladder(["Appleseed"], "Appleseed (2004) [DVD]")
    assert m.pick is new
    assert m.choices[0] is new


class _Reply:
    """A TMDb reply as `outbound.fetch` returns it; `body=None` cannot be read as JSON."""

    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body
        self.headers = {}

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


def _page(films, total_pages=1):
    return _Reply(200, {"results": [
        {"id": f["tmdb_id"], "title": f["title"], "release_date": f"{f['publish_year']}-01-01"}
        for f in films
    ], "total_pages": total_pages})


async def test_an_unreadable_page_2_through_the_real_client_files_nothing(monkeypatch):
    """G31: drive the real `tmdb.search_movies`, so its parse exit is the one under test."""
    from unittest.mock import AsyncMock
    heat = film("Heat", 1995, tmdb_id=949)
    fetch = AsyncMock(side_effect=[_page([heat], total_pages=2), _Reply(200, None)])
    monkeypatch.setattr("app.services.outbound.fetch", fetch)
    m = await ladder(["Heat"], "Heat [DVD]")
    assert m.pick is None
    assert [c["tmdb_id"] for c in m.choices] == [949]
    assert m.result.outcome == "found"
    assert fetch.await_count == 2


async def test_an_unreadable_rung_1_through_the_real_client_stops_the_ladder(monkeypatch):
    from unittest.mock import AsyncMock
    fetch = AsyncMock(return_value=_Reply(200, None))
    monkeypatch.setattr("app.services.outbound.fetch", fetch)
    m = await ladder(["Heat", "Heat Heat"], "Heat [DVD]")
    assert m.pick is None
    assert m.result.outcome == "transport_failed"
    assert m.result.status == 200
    assert fetch.await_count == 1
