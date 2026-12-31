"""A scanned film is filed only when its whole title agrees; else the scan asks (#252).

`items_film_scan.scan_film` walks `title_lookup.film_ladder`. Exactly one
TMDb film whose title is the disc's whole cleaned title is filed, with its
director and runtime from `tmdb.movie_details`. Anything doubtful answers the
`film_choice` card (`fragments/dvd_search_results.html` with `from_scan`) and
files nothing. Every failure keeps today's title-only arms.

UPC Item DB is stubbed as `test_scan_upc_enrichment.py`'s `stub_upc` does.
TMDb search goes through that file's `_stub_tmdb_search`; details over the
autouse `tmdb_details_calls` stub (`tests/conftest.py`). All patched on the
defining module (G37).
"""

import re

import pytest

from app.routers import items_music_scan
from app.services import item_write, lists, provider_result, tmdb, upcitemdb
from app.services import upc as upc_svc
from tests.conftest import _assert_ownership_partition, _insert_item
from tests.test_scan_upc_enrichment import DVD_UPC, _product, _set_tmdb_key, _stub_tmdb_search


KEY = upc_svc.normalize_upc(DVD_UPC)
APPLESEED_RAW = "Appleseed [import Allemand] Sealed"


def _film(tmdb_id, title, year, description="A film."):
    return {"tmdb_id": tmdb_id, "title": title, "description": description,
            "publish_year": year, "cover_url": None}


APPLESEED_1988 = _film(5001, "Appleseed", 1988, "The 1988 OVA.")
APPLESEED_2004 = _film(5002, "Appleseed", 2004, "The 2004 feature.")


@pytest.fixture
def stub_upc(monkeypatch):
    def _install(title):
        async def _lookup(code, client):
            return provider_result.found("upcitemdb", _product(title))
        monkeypatch.setattr(upcitemdb, "lookup", _lookup)
    return _install


@pytest.fixture
def search(monkeypatch):
    """Install a TMDb search answering `result` on every rung; returns the queries."""
    def _install(result):
        async def _answer(query, key, client):
            return result
        _set_tmdb_key(monkeypatch)
        return _stub_tmdb_search(monkeypatch, _answer)
    return _install


def _details(monkeypatch, result):
    calls = []

    async def _stub(tmdb_id, api_key, client, **kwargs):
        calls.append(tmdb_id)
        return result

    monkeypatch.setattr(tmdb, "movie_details", _stub)
    return calls


def _scan(client, mode="add", url="/api/scan", **extra):
    return client.post(url, data={"isbn": DVD_UPC, "media_type": "dvd", "mode": mode, **extra})


def _row(db):
    return db.execute("SELECT * FROM items WHERE upc = ?", (KEY,)).fetchone()


def _item_count(db):
    return db.execute("SELECT COUNT(*) FROM items").fetchone()[0]


def _scan_log_count(db):
    return db.execute("SELECT COUNT(*) FROM scan_log").fetchone()[0]


# 1
def test_one_agreeing_film_is_filed_with_its_director_and_runtime(
    editor_client, db, monkeypatch, stub_upc, search
):
    stub_upc("Goodfellas [DVD]")
    search(provider_result.found("tmdb", [_film(769, "Goodfellas", 1990, "Henry Hill.")]))
    calls = _details(monkeypatch, provider_result.found("tmdb", {
        "tmdb_id": 769, "title": "Goodfellas", "description": "Henry Hill.",
        "publish_year": 1990, "cover_url": None,
        "duration_mins": 103, "directors": "Director A",
    }))

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    row = _row(db)
    assert row["source"] == "tmdb"
    assert row["title"] == "Goodfellas"
    assert row["authors"] == "Director A"
    assert row["duration_mins"] == 103
    assert row["upc"] == upc_svc.normalize_upc(DVD_UPC)
    assert calls == [769]
    assert "HX-Trigger" not in resp.headers


def test_a_title_with_inner_asterisks_is_filed(editor_client, db, monkeypatch, stub_upc, search):
    stub_upc("M*A*S*H [DVD]")
    search(provider_result.found("tmdb", [_film(1668, "M*A*S*H", 1970)]))
    _details(monkeypatch, provider_result.transport_failed("tmdb", status=503))

    resp = _scan(editor_client)

    assert 'data-scan-status="added"' in resp.text
    assert "film_choice" not in resp.text
    assert _row(db)["title"] == "M*A*S*H"



def test_real_listing_shapes_file_at_once(editor_client, db, monkeypatch, stub_upc, search):
    """Test drive Observation 1: genre noise and a spaced-out apostrophe agree."""
    stub_upc("Big Momma s House (DVD) (Box Art Edition) [2000]")
    search(provider_result.found("tmdb", [
        _film(9600, "Big Momma's House", 2000), _film(9601, "Big Momma's House 2", 2006)]))
    _details(monkeypatch, provider_result.transport_failed("tmdb", status=503))

    resp = _scan(editor_client)

    assert 'data-scan-status="added"' in resp.text
    assert _row(db)["title"] == "Big Momma's House"

# 2
def test_a_details_failure_still_files_the_search_hits_fields(
    editor_client, db, monkeypatch, stub_upc, search
):
    stub_upc("Goodfellas [DVD]")
    search(provider_result.found("tmdb", [_film(769, "Goodfellas", 1990, "Henry Hill.")]))
    calls = _details(monkeypatch, provider_result.transport_failed("tmdb", status=503))

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    row = _row(db)
    assert (row["title"], row["publish_year"], row["description"]) == ("Goodfellas", 1990, "Henry Hill.")
    assert row["source"] == "tmdb"
    assert row["authors"] is None
    assert row["duration_mins"] is None
    assert calls == [769]
    # The film was found; a details failure adds no notice (design § 3).
    assert "Added with title only" not in resp.text
    assert "returned an error" not in resp.text


# 3
def test_two_same_titled_films_ask_and_file_nothing(
    editor_client, db, stub_upc, search, tmdb_details_calls
):
    stub_upc(APPLESEED_RAW)
    search(provider_result.found("tmdb", [APPLESEED_1988, APPLESEED_2004]))

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="film_choice"' in resp.text
    assert resp.text.count('name="tmdb_id"') == 2
    assert 'name="tmdb_id" value="5001"' in resp.text
    assert 'name="tmdb_id" value="5002"' in resp.text
    # The barcode as scanned, as the music card carries it; the pick route
    # normalises it to the stored key.
    assert f'name="upc" value="{upc_svc.normalize_barcode(DVD_UPC)}"' in resp.text
    assert 'File as "Appleseed" without details' in resp.text
    assert "data-scan-error>Choose the matching title below</span>" in resp.text
    # R2: the camera overlays read the badge, not "shelved".
    assert "data-scan-badge>choose title</span>" in resp.text
    assert 'hx-post="/api/dvds/add"' in resp.text
    assert "HX-Trigger" not in resp.headers
    assert _item_count(db) == 0
    assert _scan_log_count(db) == 0
    assert tmdb_details_calls == []


# 4
def test_a_bracketed_year_picks_that_film(
    editor_client, db, stub_upc, search, tmdb_details_calls
):
    stub_upc("Appleseed (2004) Sealed")
    search(provider_result.found("tmdb", [APPLESEED_1988, APPLESEED_2004]))

    resp = _scan(editor_client)

    assert 'data-scan-status="added"' in resp.text
    row = _row(db)
    assert (row["title"], row["publish_year"], row["source"]) == ("Appleseed", 2004, "tmdb")
    assert tmdb_details_calls == [5002]


# 5
def test_only_non_agreeing_films_ask_and_never_store_one(
    editor_client, db, stub_upc, search, tmdb_details_calls
):
    stub_upc("Alien [DVD]")
    search(provider_result.found("tmdb", [_film(679, "Aliens", 1986)]))

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="film_choice"' in resp.text
    assert 'File as "Alien" without details' in resp.text
    assert _item_count(db) == 0
    assert db.execute("SELECT COUNT(*) FROM items WHERE title = 'Aliens'").fetchone()[0] == 0
    assert tmdb_details_calls == []


# 6 — each arm mirrors a test in test_scan_upc_enrichment.py / test_provider_unavailable.py
@pytest.mark.parametrize("result, copy", [
    # TestEnrichmentNotice::test_a_rejected_credential_renders_a_different_notice
    pytest.param(provider_result.rejected("tmdb", status=401), "TMDb rejected the configured key", id="rejected"),
    # TestEnrichmentNotice::test_a_tmdb_lookup_429_renders_the_quota_copy
    pytest.param(provider_result.rate_limited("tmdb"), "rate-limiting us right now", id="rate_limited"),
    # test_provider_unavailable.py::test_a_tmdb_503_renders_the_result_cards_unavailable_arm
    pytest.param(provider_result.transport_failed("tmdb", status=503),
                 "Added with title only &mdash; TMDb returned an error", id="transport_503"),
    # TestEnrichmentNotice::test_an_empty_result_set_renders_a_third_notice
    pytest.param(provider_result.no_match("tmdb"), "no TMDb match for this barcode", id="no_match"),
])
def test_every_failure_files_title_only_with_todays_arm(
    editor_client, db, stub_upc, search, tmdb_details_calls, result, copy
):
    stub_upc("Goodfellas [DVD]")
    search(result)

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert copy in resp.text
    row = _row(db)
    assert (row["title"], row["source"]) == ("Goodfellas", "upc")
    assert row["authors"] is None and row["duration_mins"] is None
    assert tmdb_details_calls == []


def test_no_key_files_title_only_and_searches_nothing(
    editor_client, db, monkeypatch, stub_upc, tmdb_details_calls
):
    """Mirrors `TestEnrichmentNotice::test_no_credential_configured_still_files_the_item_and_shows_the_notice`."""
    stub_upc("Goodfellas [DVD]")

    async def _never(query, key, client):
        raise AssertionError("no search without a key")

    asked = _stub_tmdb_search(monkeypatch, _never)
    monkeypatch.delenv("TMDB_API_KEY", raising=False)

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert "Add a TMDb API key" in resp.text
    assert (_row(db)["title"], _row(db)["source"]) == ("Goodfellas", "upc")
    assert asked == [] and tmdb_details_calls == []


# 7
def test_wishlist_mode_files_one_agreeing_film_unowned(editor_client, db, stub_upc, search):
    stub_upc("Goodfellas [DVD]")
    search(provider_result.found("tmdb", [_film(769, "Goodfellas", 1990)]))

    resp = _scan(editor_client, mode="wishlist")

    assert resp.status_code == 200
    row = _row(db)
    assert row["owned"] == 0
    assert lists.is_member(db, lists.WISHLIST, row["id"])
    _assert_ownership_partition(db)


def test_a_wishlisted_barcode_is_promoted_before_any_search(
    editor_client, db, monkeypatch, stub_upc, search
):
    item_id = _insert_item(db, title="Wished Disc", isbn=None, media_type="dvd",
                           upc=KEY, owned=0, wishlisted=True)
    db.commit()
    stub_upc("Goodfellas [DVD]")
    asked = search(provider_result.found("tmdb", [_film(769, "Goodfellas", 1990)]))

    resp = _scan(editor_client)

    assert 'data-scan-status="promoted"' in resp.text
    assert asked == []  # G100: promoted at the barcode-only guard
    assert db.execute("SELECT owned FROM items WHERE id = ?", (item_id,)).fetchone()["owned"] == 1
    assert _item_count(db) == 1


# 8
def test_a_shelf_fill_scan_that_asks_files_nothing(
    editor_client, db, stub_upc, search
):
    from app.services import locations as location_svc

    room = location_svc.create_location(db, "Room")
    shelf = location_svc.create_location(db, "Shelf 1", parent_id=room)
    db.commit()
    stub_upc(APPLESEED_RAW)
    search(provider_result.found("tmdb", [APPLESEED_1988, APPLESEED_2004]))

    resp = _scan(editor_client, url="/api/shelf-fill/scan", location_id=shelf)

    assert resp.status_code == 200
    assert 'data-scan-status="film_choice"' in resp.text
    assert _item_count(db) == 0
    assert _scan_log_count(db) == 0


# 9
# One title-search result as a literal: the from_scan additions must not move
# a byte of it. Its hx-include sends the Scan page's mode; it has no mode field.
_MAIN_ONE_RESULT = (
    '\n'
    '<div class="space-y-2">\n'
    '    \n'
    '    <div class="bg-shelf-bg rounded-lg border border-shelf-border p-3 flex items-center gap-4">\n'
    '        \n'
    '        <img src="https://image.tmdb.org/t/p/w500/x.jpg" class="w-12 h-16 object-cover rounded-sm shrink-0" alt="">\n'
    '        \n'
    '        <div class="flex-1 min-w-0">\n'
    '            <p class="font-medium truncate">Alien &amp; Co</p>\n'
    '            <p class="text-xs text-shelf-muted truncate">\n'
    '                Film\n'
    '                &middot; 1979\n'
    '                 &middot; In space.\n'
    '            </p>\n'
    '        </div>\n'
    '        <form hx-post="/api/dvds/add" hx-target="#scan-results" hx-swap="afterbegin"\n'
    '              hx-include="#scan-mode" data-after-request="clear-title-search">\n'
    '            <input type="hidden" name="tmdb_id" value="348">\n'
    '            <input type="hidden" name="title" value="Alien &amp; Co">\n'
    '            <input type="hidden" name="description" value="In space.">\n'
    '            <input type="hidden" name="publish_year" value="1979">\n'
    '            <input type="hidden" name="cover_url" value="https://image.tmdb.org/t/p/w500/x.jpg">\n'
    '            <input type="hidden" name="kind" value="movie">\n'
    '            <input type="hidden" name="location_id" class="dvd-loc-sync" value="">\n'
    '            <input type="hidden" name="tags" class="tags-sync" value="">\n'
    '            <input type="hidden" name="reading_status" class="reading-status-sync" value="">\n'
    '            <button type="submit"\n'
    '                    class="px-3 py-1.5 bg-shelf-accent text-white rounded-lg text-xs font-medium hover:bg-shelf-accent2 transition-colors whitespace-nowrap">\n'
    '                Add\n'
    '            </button>\n'
    '        </form>\n'
    '    </div>\n'
    '    \n'
    '</div>\n'
)


def test_the_title_search_rendering_is_unchanged():
    from tests.e2e.conftest import template_env

    html = template_env().get_template("fragments/dvd_search_results.html").render(
        base_path="",
        results=[{"tmdb_id": 348, "title": "Alien & Co", "description": "In space.",
                  "publish_year": 1979, "cover_url": "https://image.tmdb.org/t/p/w500/x.jpg"}],
    )

    assert html == _MAIN_ONE_RESULT


# --- #259 / #256 (plan film-scan-followups T3) ------------------------------

@pytest.fixture
def paged_search(monkeypatch):
    """Install a TMDb search answering `{query: {page: (result, total_pages)}}`.

    Unlike `_stub_tmdb_search`, it reports each answer's page count through
    `on_total_pages`, so the ladder's page-2 check runs. A query or page not
    named answers `no_match`. Returns the `(query, page)` pairs asked.
    """
    def _install(by_query):
        asked = []

        async def _search_movies(query, api_key, client, limit=10, **kwargs):
            page = kwargs.get("page", 1)
            asked.append((query, page))
            result, pages = by_query.get(query, {}).get(
                page, (provider_result.no_match("tmdb"), 1))
            if result.found and kwargs.get("on_total_pages") is not None:
                kwargs["on_total_pages"](pages)
            return result

        _set_tmdb_key(monkeypatch)
        monkeypatch.setattr(tmdb, "search_movies", _search_movies)
        return asked
    return _install


# 11
def test_a_publisher_prefix_asks_with_the_tail_film_on_the_card(
    editor_client, db, stub_upc, paged_search, tmdb_details_calls
):
    stub_upc("Mill Creek - Fight Club [BLU-RAY]")
    asked = paged_search({
        "Mill Creek": {1: (provider_result.found("tmdb", [
            _film(601, "Mill Creek Massacre", 2010),
            _film(602, "Mill Creek Murders", 2015)]), 1)},
        "Fight Club": {1: (provider_result.found("tmdb", [_film(550, "Fight Club", 1999)]), 1)},
    })

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="film_choice"' in resp.text
    assert "Fight Club" in resp.text
    assert 'name="tmdb_id" value="550"' in resp.text
    assert resp.text.count('name="tmdb_id"') == 3
    assert [q for q, _ in asked] == ["Mill Creek - Fight Club", "Mill Creek", "Fight Club"]
    assert _item_count(db) == 0
    assert _scan_log_count(db) == 0
    assert tmdb_details_calls == []


# 12
def test_a_same_titled_film_on_page_2_asks_and_files_nothing(
    editor_client, db, stub_upc, paged_search, tmdb_details_calls
):
    stub_upc("Alien [DVD]")
    asked = paged_search({"Alien": {
        1: (provider_result.found("tmdb", [_film(348, "Alien", 1979),
                                           _film(679, "Aliens", 1986)]), 2),
        2: (provider_result.found("tmdb", [_film(9001, "Alien", 2023)]), 2),
    }})

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="film_choice"' in resp.text
    assert 'name="tmdb_id" value="348"' in resp.text
    assert 'name="tmdb_id" value="9001"' in resp.text
    assert asked == [("Alien", 1), ("Alien", 2)]
    assert _item_count(db) == 0
    assert _scan_log_count(db) == 0
    assert tmdb_details_calls == []


# --- #256 (plan film-scan-followups T4) -------------------------------------

def test_the_scan_choice_card_shows_the_full_title(editor_client, db, stub_upc, search):
    import html
    import re
    prefix = 'Tom & "Jerry": ' + "The Very Long Shared Prefix " * 3 + "Collection "
    titles = [prefix + "Part One", prefix + "Part Two"]
    assert len(titles[0]) >= 90
    stub_upc("Copper Meridian [DVD]")
    search(provider_result.found("tmdb", [_film(701, titles[0], 1999),
                                          _film(702, titles[1], 1999)]))

    resp = _scan(editor_client)

    assert 'data-scan-status="film_choice"' in resp.text
    paras = re.findall(r'<p class="font-medium ([^"]*)" title="([^"]*)">([^<]*)</p>', resp.text)
    assert len(paras) == 2
    for classes, _, _ in paras:
        assert "wrap-anywhere" in classes
        assert "truncate" not in classes
    assert [html.unescape(tooltip) for _, tooltip, _ in paras] == titles
    assert [html.unescape(text) for _, _, text in paras] == titles


# --- diff-review C3 / C2 ----------------------------------------------------

def test_a_whole_title_tail_film_after_a_publisher_prefix_asks(
    editor_client, db, stub_upc, paged_search, tmdb_details_calls
):
    """C3: the head→tail union offers a whole-title tail film, never files it."""
    stub_upc("Mill Creek - Fight Club [BLU-RAY]")
    asked = paged_search({
        "Mill Creek": {1: (provider_result.found("tmdb", [
            _film(601, "Mill Creek Murders", 2010)]), 1)},
        "Fight Club": {1: (provider_result.found("tmdb", [
            _film(604, "Mill Creek: Fight Club", 2010)]), 1)},
    })

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="film_choice"' in resp.text
    assert 'name="tmdb_id" value="604"' in resp.text
    assert 'name="tmdb_id" value="601"' in resp.text
    assert [q for q, _ in asked] == ["Mill Creek - Fight Club", "Mill Creek", "Fight Club"]
    assert _item_count(db) == 0
    assert _scan_log_count(db) == 0
    assert tmdb_details_calls == []


def test_a_page_2_exact_title_after_a_page_1_subtitle_pick_asks(
    editor_client, db, stub_upc, paged_search, tmdb_details_calls
):
    """C2: page 2 confirms the pick or asks; it never swaps in another film."""
    stub_upc("Alien [DVD]")
    asked = paged_search({"Alien": {
        1: (provider_result.found("tmdb", [_film(348, "Alien: The Special Edition", 1979)]), 2),
        2: (provider_result.found("tmdb", [_film(9001, "Alien", 2023)]), 2),
    }})

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="film_choice"' in resp.text
    assert 'name="tmdb_id" value="348"' in resp.text
    assert 'name="tmdb_id" value="9001"' in resp.text
    assert asked == [("Alien", 1), ("Alien", 2)]
    assert _item_count(db) == 0
    assert _scan_log_count(db) == 0
    assert tmdb_details_calls == []


# --- #276: a season box routes to TV (plan tmdb-tv-and-identity T6) ---------
#
# The TV calls are patched over the autouse `tmdb_tv_calls` recorder
# (`tests/conftest.py`) on the defining module (G37), and record into it.

GITS_RAW = "Ghost in the Shell: Stand Alone Complex - Season 1 [DVD]"
GITS_NAME = "Ghost in the Shell: Stand Alone Complex"
SERIES_POSTER = "https://image.tmdb.org/t/p/w500/series.jpg"
SEASON_POSTER = "https://image.tmdb.org/t/p/w500/season1.jpg"
GITS_SERIES = {
    "tmdb_id": 1095, "title": GITS_NAME, "description": "Section 9.",
    "publish_year": 2002, "cover_url": SERIES_POSTER, "creators": "Kenji Kamiyama",
    "seasons": [
        {"season_number": n, "name": name, "publish_year": year, "cover_url": None,
         "episode_count": 26}
        for n, name, year in ((0, "Specials", 2005), (1, "Season 1", 2002), (2, "2nd GIG", 2004))
    ],
}
GITS_SEASON_1 = {"season_number": 1, "name": "Season 1", "description": "The Laughing Man case.",
                 "publish_year": 2003, "cover_url": SEASON_POSTER, "episode_count": 26,
                 "duration_mins": 624}
# The compilation films the reporter's barcode drew from /search/movie. Neither
# title is the whole cleaned title, so the ladder never picks one.
LAUGHING_MAN = _film(4400, f"{GITS_NAME} - The Laughing Man", 2005)
INDIVIDUAL_ELEVEN = _film(4401, f"{GITS_NAME} - Individual Eleven", 2006)


def _show(tmdb_id, title, year=2000):
    return {"kind": "tv", "tmdb_id": tmdb_id, "title": title, "description": "A show.",
            "publish_year": year, "cover_url": None}


def _tv(monkeypatch, calls, *, search, pages=1, details=None, season=None):
    """Patch the three TV calls; each records into the autouse recorder.

    `search` answers every `search_tv`, and a `found` reports `pages` through
    `on_total_pages` (`tv_match` fails closed without it). `details` /
    `season` answer `tv_details` / `season_details` when given.
    """
    async def _search_tv(query, api_key, client, limit=10, *, on_total_pages=None):
        calls.append(("search_tv", (query,)))
        if search.found and on_total_pages is not None:
            on_total_pages(pages)
        return search

    monkeypatch.setattr(tmdb, "search_tv", _search_tv)
    if details is not None:
        async def _details_stub(tv_id, api_key, client):
            calls.append(("tv_details", (tv_id,)))
            return details
        monkeypatch.setattr(tmdb, "tv_details", _details_stub)
    if season is not None:
        async def _season(tv_id, number, api_key, client):
            calls.append(("season_details", (tv_id, number)))
            return season
        monkeypatch.setattr(tmdb, "season_details", _season)


@pytest.fixture
def cover_urls(monkeypatch):
    """Record each cover download's URL; download nothing."""
    from app.services import covers

    urls = []

    async def _download(item_id, url, client):
        urls.append(url)
        return None

    monkeypatch.setattr(covers, "_download_to_item", _download)
    return urls


# (a) the reporter's case — and the same box with every film rung missing,
# where R1 is visible: the ladder's `no_match` must not reach the card.
@pytest.mark.parametrize("films", [
    pytest.param(provider_result.found("tmdb", [LAUGHING_MAN, INDIVIDUAL_ELEVEN]), id="compilations"),
    pytest.param(provider_result.no_match("tmdb"), id="ladder_miss"),
])
def test_a_season_box_files_its_tmdb_season(
    editor_client, db, monkeypatch, stub_upc, search, tmdb_details_calls, tmdb_tv_calls, cover_urls,
    films
):
    stub_upc(GITS_RAW)
    search(films)
    _tv(monkeypatch, tmdb_tv_calls,
        search=provider_result.found("tmdb", [_show(1095, GITS_NAME, 2002)]),
        details=provider_result.found("tmdb", GITS_SERIES),
        season=provider_result.found("tmdb", GITS_SEASON_1))

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    assert "film_choice" not in resp.text
    assert _item_count(db) == 1
    row = _row(db)
    assert row["title"] == f"{GITS_NAME} — Season 1"
    assert row["publish_year"] == 2003
    assert row["duration_mins"] == 624
    assert row["authors"] == "Kenji Kamiyama"
    assert row["source"] == "tmdb"
    assert cover_urls == [SEASON_POSTER]
    assert tmdb_details_calls == []
    assert tmdb_tv_calls == [("search_tv", (GITS_NAME,)), ("tv_details", (1095,)),
                             ("season_details", (1095, 1))]
    # R1: the card projects from the TV record, so no "TMDb found nothing".
    assert "no TMDb match" not in resp.text
    assert "HX-Trigger" not in resp.headers


# (b)
def test_a_marked_title_never_files_its_agreeing_film(
    editor_client, db, stub_upc, search, tmdb_details_calls, tmdb_tv_calls
):
    """The reporter's rule: on a season box the film ladder's pick is demoted."""
    stub_upc("Fargo: Season 1 [DVD]")
    search(provider_result.found("tmdb", [_film(9011, "Fargo: Season 1", 2014)]))

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="film_choice"' in resp.text
    assert 'name="tmdb_id" value="9011"' in resp.text
    assert 'name="kind" value="movie"' in resp.text
    assert _item_count(db) == 0
    assert _scan_log_count(db) == 0
    assert tmdb_details_calls == []
    assert [c[0] for c in tmdb_tv_calls] == ["search_tv"]


# (c)
def test_an_unmarked_pick_asks_tmdb_tv_nothing(
    editor_client, db, stub_upc, search, tmdb_tv_calls
):
    stub_upc("Goodfellas [DVD]")
    search(provider_result.found("tmdb", [_film(769, "Goodfellas", 1990)]))

    resp = _scan(editor_client)

    assert 'data-scan-status="added"' in resp.text
    assert _row(db)["title"] == "Goodfellas"
    assert tmdb_tv_calls == []


# (d) — and its "Fargo" shape: a series whose name is the disc's whole title
# is still only offered (design § 3, G46).
@pytest.mark.parametrize("raw, films, show", [
    pytest.param(APPLESEED_RAW, [APPLESEED_1988, APPLESEED_2004], _show(7001, "Appleseed XIII", 2011),
                 id="appleseed"),
    pytest.param("Fargo [DVD]", [_film(275, "Fargo", 1996), _film(276, "Fargo", 2003)],
                 _show(60622, "Fargo", 2014), id="fargo"),
])
def test_an_unmarked_doubtful_scan_offers_the_series_too(
    editor_client, db, monkeypatch, stub_upc, search, tmdb_details_calls, tmdb_tv_calls,
    raw, films, show
):
    stub_upc(raw)
    search(provider_result.found("tmdb", films))
    _tv(monkeypatch, tmdb_tv_calls, search=provider_result.found("tmdb", [show]))

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="film_choice"' in resp.text
    ids = re.findall(r'name="tmdb_id" value="(\d+)"', resp.text)
    kinds = re.findall(r'name="kind" value="(\w+)"', resp.text)
    # Film rows first, then the series (R3).
    assert ids == [str(films[0]["tmdb_id"]), str(films[1]["tmdb_id"]), str(show["tmdb_id"])]
    assert kinds == ["movie", "movie", "tv"]
    assert f'{show["title"]} (TV series)' in resp.text
    assert _item_count(db) == 0
    assert _scan_log_count(db) == 0
    assert tmdb_details_calls == []
    assert tmdb_tv_calls == [("search_tv", (upcitemdb.film_queries(raw)[0],))]


# (e)
def test_an_unmarked_ladder_miss_with_a_series_asks(
    editor_client, db, monkeypatch, stub_upc, search, tmdb_tv_calls
):
    stub_upc("Copper Meridian [DVD]")
    search(provider_result.no_match("tmdb"))
    _tv(monkeypatch, tmdb_tv_calls,
        search=provider_result.found("tmdb", [_show(8800, "Copper Meridian", 2019)]))

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="film_choice"' in resp.text
    assert 'name="tmdb_id" value="8800"' in resp.text
    assert 'name="kind" value="tv"' in resp.text
    assert 'File as "Copper Meridian" without details' in resp.text
    assert _item_count(db) == 0
    assert _scan_log_count(db) == 0


# (f)
def test_an_unmarked_ladder_miss_with_a_failed_tv_search_files_the_title(
    editor_client, db, monkeypatch, stub_upc, search, tmdb_tv_calls
):
    stub_upc("Goodfellas [DVD]")
    search(provider_result.no_match("tmdb"))
    _tv(monkeypatch, tmdb_tv_calls, search=provider_result.transport_failed("tmdb", status=503))

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    # Today's arm: the film ladder's record, not the TV search's (R1).
    assert "no TMDb match for this barcode" in resp.text
    assert "TMDb returned an error" not in resp.text
    row = _row(db)
    assert (row["title"], row["source"]) == ("Goodfellas", "upc")
    assert tmdb_tv_calls == [("search_tv", ("Goodfellas",))]


@pytest.mark.parametrize("result", [
    pytest.param(provider_result.rejected("tmdb", status=401), id="rejected"),
    pytest.param(provider_result.rate_limited("tmdb"), id="rate_limited"),
    pytest.param(provider_result.transport_failed("tmdb", status=503), id="transport_failed"),
])
def test_an_unmarked_failed_ladder_asks_tmdb_tv_nothing(
    editor_client, db, stub_upc, search, tmdb_tv_calls, result
):
    stub_upc("Goodfellas [DVD]")
    search(result)

    resp = _scan(editor_client)

    assert 'data-scan-status="added"' in resp.text
    assert (_row(db)["title"], _row(db)["source"]) == ("Goodfellas", "upc")
    assert tmdb_tv_calls == []


@pytest.mark.parametrize("result", [
    pytest.param(provider_result.rejected("tmdb", status=401), id="rejected"),
    pytest.param(provider_result.rate_limited("tmdb"), id="rate_limited"),
    pytest.param(provider_result.transport_failed("tmdb", status=503), id="transport_failed"),
])
def test_a_marked_failed_ladder_asks_tmdb_tv_nothing(
    editor_client, db, stub_upc, search, tmdb_tv_calls, result
):
    stub_upc("Fargo: Season 1 [DVD]")
    search(result)

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert _item_count(db) == 1
    assert tmdb_tv_calls == []


# (g)
def test_a_marked_title_whose_tv_search_failed_still_asks_with_its_film(
    editor_client, db, monkeypatch, stub_upc, search, tmdb_details_calls, tmdb_tv_calls
):
    stub_upc("Fargo: Season 1 [DVD]")
    search(provider_result.found("tmdb", [_film(9011, "Fargo: Season 1", 2014)]))
    _tv(monkeypatch, tmdb_tv_calls, search=provider_result.transport_failed("tmdb", status=503))

    resp = _scan(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="film_choice"' in resp.text
    assert re.findall(r'name="tmdb_id" value="(\d+)"', resp.text) == ["9011"]
    assert _item_count(db) == 0
    assert _scan_log_count(db) == 0
    assert tmdb_details_calls == []


# (h) — rev 2 (codex-R7, G36): post what the series row rendered, not a subset.
def test_a_shelf_fill_series_row_posts_back_and_files_the_series(
    editor_client, db, monkeypatch, stub_upc, search, tmdb_details_calls, tmdb_tv_calls
):
    import html

    from app.services import locations as location_svc

    room = location_svc.create_location(db, "Room")
    shelf = location_svc.create_location(db, "Shelf 1", parent_id=room)
    db.commit()
    stub_upc(APPLESEED_RAW)
    search(provider_result.found("tmdb", [APPLESEED_1988, APPLESEED_2004]))
    series = {"tmdb_id": 7001, "title": "Appleseed XIII", "description": "Olympus.",
              "publish_year": 2011, "cover_url": None, "creators": "Shinji Aramaki",
              "seasons": [{"season_number": 1, "name": "Season 1", "publish_year": 2011,
                           "cover_url": None, "episode_count": 13}]}
    _tv(monkeypatch, tmdb_tv_calls,
        search=provider_result.found("tmdb", [_show(7001, "Appleseed XIII", 2011)]),
        details=provider_result.found("tmdb", series))

    card = _scan(editor_client, url="/api/shelf-fill/scan", location_id=shelf)

    assert 'data-scan-status="film_choice"' in card.text
    assert _item_count(db) == 0
    forms = re.findall(r'<form hx-post="([^"]+)"[^>]*>(.*?)</form>', card.text, re.DOTALL)
    rows = [(action, body) for action, body in forms if 'name="kind" value="tv"' in body]
    assert len(rows) == 1
    action, body = rows[0]
    assert action == "/api/shelf-fill/film-pick"
    fields = {name: html.unescape(value) for name, value in re.findall(
        r'<input type="hidden" name="([^"]+)"[^>]*?value="([^"]*)"', body)}
    assert fields["kind"] == "tv" and fields["tmdb_id"] == "7001"
    assert fields["location_id"] == str(shelf)

    resp = editor_client.post(action, data=fields)

    assert resp.status_code == 200
    assert 'data-scan-status="moved"' in resp.text
    row = _row(db)
    assert row["title"] == "Appleseed XIII (TV series)"
    assert row["authors"] == "Shinji Aramaki"
    assert row["source"] == "tmdb"
    placed = db.execute("SELECT location_id, position_order FROM item_copies WHERE item_id = ?",
                        (row["id"],)).fetchall()
    assert [c["location_id"] for c in placed] == [shelf]
    assert placed[0]["position_order"] is not None
    assert ("tv_details", (7001,)) in tmdb_tv_calls
    assert tmdb_details_calls == []


def test_a_marked_title_with_no_season_pick_lists_tv_rows_then_films(
    editor_client, db, monkeypatch, stub_upc, search, tmdb_tv_calls
):
    """R3: the series' seasons (0 last), the series, then the ladder's films."""
    stub_upc(GITS_RAW.replace("Season 1", "Season 5"))
    search(provider_result.found("tmdb", [LAUGHING_MAN, INDIVIDUAL_ELEVEN]))
    _tv(monkeypatch, tmdb_tv_calls,
        search=provider_result.found("tmdb", [_show(1095, GITS_NAME, 2002)]),
        details=provider_result.found("tmdb", GITS_SERIES))

    resp = _scan(editor_client)

    assert 'data-scan-status="film_choice"' in resp.text
    assert re.findall(r'name="kind" value="(\w+)"', resp.text) == [
        "season", "season", "season", "tv", "movie", "movie"]
    assert re.findall(r'name="season_number" value="(\d+)"', resp.text) == ["1", "2", "0"]
    assert re.findall(r'name="tmdb_id" value="(\d+)"', resp.text) == [
        "1095", "1095", "1095", "1095", "4400", "4401"]
    assert _item_count(db) == 0
    assert [c[0] for c in tmdb_tv_calls] == ["search_tv", "tv_details"]


def test_card_rows_appear_once_per_kind_id_and_season():
    from app.routers.items_film_scan import _merge_rows

    film = _film(10, "X", 2000)
    season = {"kind": "season", "tmdb_id": 10, "season_number": 1, "title": "X — Season 1"}
    series = {"kind": "tv", "tmdb_id": 10, "season_number": None, "title": "X (TV series)"}
    idless = {"title": "No id"}

    merged = _merge_rows([season, series, film, idless], [dict(film), dict(season), idless])

    assert merged == [season, series, film, idless, idless]


# --- The disc format the barcode's title states ----------------------------

GOODFELLAS = provider_result.found("tmdb", [_film(769, "Goodfellas", 1990)])
COMBO_RAW = "Appleseed (4K Ultra HD + Blu-ray + Digital)"


def _forms(text):
    """Every form on a card: (action, the hidden fields it would post)."""
    import html

    return [(action, {name: html.unescape(value) for name, value in re.findall(
                r'<input type="hidden" name="([^"]+)"[^>]*?value="([^"]*)"', body)})
            for action, body in re.findall(
                r'<form hx-post="([^"]+)"[^>]*>(.*?)</form>', text, re.DOTALL)]


def _shelf(db):
    from app.services import locations as location_svc

    room = location_svc.create_location(db, "Room")
    shelf = location_svc.create_location(db, "Shelf 1", parent_id=room)
    db.commit()
    return shelf


@pytest.mark.parametrize("mode, status", [("add", "added"), ("wishlist", "wishlisted")])
def test_a_filed_film_records_and_shows_its_titles_format(
    editor_client, db, stub_upc, search, mode, status
):
    stub_upc("Goodfellas [Blu-ray]")
    search(GOODFELLAS)

    resp = _scan(editor_client, mode=mode)

    assert f'data-scan-status="{status}"' in resp.text
    assert _row(db)["disc_format"] == "bluray"
    assert resp.text.count("data-scan-format") == 1
    assert "Format: Blu-ray<" in resp.text


def test_a_4k_and_blu_ray_pack_is_filed_and_shown_with_both(editor_client, db, stub_upc):
    stub_upc("Goodfellas [4K + Blu-ray]")

    resp = _scan(editor_client)

    assert _row(db)["disc_format"] == "bluray,uhd"
    assert "Format: 4K UHD + Blu-ray<" in resp.text


def test_a_film_filed_with_no_tmdb_key_records_its_format(editor_client, db, stub_upc):
    stub_upc("Goodfellas [Blu-ray]")

    resp = _scan(editor_client)

    assert _row(db)["source"] == "upc"
    assert _row(db)["disc_format"] == "bluray"
    assert "Format: Blu-ray<" in resp.text


def test_a_season_box_records_its_format(
    editor_client, db, monkeypatch, stub_upc, search, tmdb_tv_calls, cover_urls
):
    stub_upc(f"{GITS_NAME} - Season 1 [Blu-ray]")
    search(provider_result.no_match("tmdb"))
    _tv(monkeypatch, tmdb_tv_calls,
        search=provider_result.found("tmdb", [_show(1095, GITS_NAME, 2002)]),
        details=provider_result.found("tmdb", GITS_SERIES),
        season=provider_result.found("tmdb", GITS_SEASON_1))

    resp = _scan(editor_client)

    assert _row(db)["title"] == f"{GITS_NAME} — Season 1"
    assert _row(db)["disc_format"] == "bluray"
    assert "Format: Blu-ray<" in resp.text


def test_a_title_naming_no_format_records_none(editor_client, db, stub_upc, search):
    """The type pick says "DVD / Blu-ray" for every disc, so it is no evidence."""
    stub_upc("Goodfellas Sealed")
    search(GOODFELLAS)

    resp = _scan(editor_client)

    assert 'data-scan-status="added"' in resp.text
    assert _row(db)["disc_format"] is None
    assert "data-scan-format" not in resp.text


@pytest.mark.parametrize("which", [0, -1], ids=["row", "without_details"])
def test_the_choice_card_files_the_scanned_titles_format(
    editor_client, db, stub_upc, search, which
):
    stub_upc(COMBO_RAW)
    search(provider_result.found("tmdb", [APPLESEED_1988, APPLESEED_2004]))
    forms = _forms(_scan(editor_client).text)
    assert len(forms) == 3
    action, fields = forms[which]
    assert action == "/api/dvds/add"
    assert ("tmdb_id" in fields) is (which == 0)

    resp = editor_client.post(action, data=fields)

    assert 'data-scan-status="added"' in resp.text
    assert _row(db)["disc_format"] == "bluray,uhd"
    assert "Format: 4K UHD + Blu-ray<" in resp.text


@pytest.mark.parametrize("which", [0, -1], ids=["row", "without_details"])
def test_shelf_fills_choice_card_files_the_scanned_titles_format(
    editor_client, db, stub_upc, search, which
):
    """Shelf Fill renders the card again, against its own route (G103)."""
    shelf = _shelf(db)
    held = _insert_item(db, title="Already Here", isbn=None, location_id=shelf)
    db.execute("INSERT INTO item_copies (item_id, copy_number, location_id, is_primary, position_order) "
               "VALUES (?, 1, ?, 1, 4)", (held, shelf))
    db.commit()
    stub_upc(COMBO_RAW)
    search(provider_result.found("tmdb", [APPLESEED_1988, APPLESEED_2004]))
    card = _scan(editor_client, url="/api/shelf-fill/scan", location_id=shelf)
    action, fields = _forms(card.text)[which]
    assert action == "/api/shelf-fill/film-pick"

    resp = editor_client.post(action, data=fields)

    assert 'data-scan-status="moved"' in resp.text
    row = _row(db)
    assert row["disc_format"] == "bluray,uhd"
    assert "Format: 4K UHD + Blu-ray<" in resp.text
    copy = db.execute("SELECT location_id, position_order FROM item_copies WHERE item_id = ?",
                      (row["id"],)).fetchone()
    assert (copy["location_id"], copy["position_order"]) == (shelf, 5)


def test_a_film_shelf_fill_files_at_once_says_its_format(editor_client, db, stub_upc, search):
    shelf = _shelf(db)
    stub_upc("Goodfellas [Blu-ray]")
    search(GOODFELLAS)

    resp = _scan(editor_client, url="/api/shelf-fill/scan", location_id=shelf)

    assert 'data-scan-status="moved"' in resp.text
    assert _row(db)["disc_format"] == "bluray"
    assert "Format: Blu-ray<" in resp.text

    # The second scan finds it on the shelf and records nothing.
    again = _scan(editor_client, url="/api/shelf-fill/scan", location_id=shelf)

    assert 'data-scan-status="moved"' in again.text
    assert "data-scan-format" not in again.text


@pytest.mark.parametrize("trashed", [False, True])
def test_the_incomplete_placement_card_says_what_this_filing_recorded(
    editor_client, db, monkeypatch, trashed
):
    """A film back from Trash kept its own value, so its card names none."""
    from app.routers import shelf_fill

    def _fail(db, item_id, location_id):
        raise ValueError("no place")

    shelf = _shelf(db)
    if trashed:
        item_id = _insert_item(db, title="Goodfellas", isbn=None, media_type="dvd", upc=KEY)
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item_id,))
        db.commit()
    monkeypatch.setattr(shelf_fill, "_place_item", _fail)

    # The pick, because a scan reports a trashed film instead of restoring it.
    resp = editor_client.post("/api/shelf-fill/film-pick", data={
        "title": "Goodfellas", "upc": DVD_UPC, "location_id": shelf, "disc_format": "bluray"})

    assert "data-shelf-fill-unplaced" in resp.text
    assert ("Format: Blu-ray<" in resp.text) is not trashed
    assert _row(db)["disc_format"] == (None if trashed else "bluray")


@pytest.mark.parametrize("state, status", [
    ("owned", "duplicate"), ("wishlisted", "promoted"), ("trashed", "restored"),
])
@pytest.mark.parametrize("via", ["scan", "pick"])
@pytest.mark.parametrize("stored", ["dvd", None])
def test_a_film_already_in_the_library_keeps_its_format(
    editor_client, db, stub_upc, search, state, status, via, stored
):
    item_id = _insert_item(db, title="Goodfellas", isbn=None, media_type="dvd", upc=KEY,
                           owned=0 if state == "wishlisted" else 1,
                           wishlisted=state == "wishlisted", disc_format=stored)
    if state == "trashed":
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item_id,))
    db.commit()
    stub_upc("Goodfellas [Blu-ray]")
    search(GOODFELLAS)

    if via == "scan":
        resp = _scan(editor_client)
    else:
        resp = editor_client.post("/api/dvds/add", data={
            "title": "Goodfellas", "upc": DVD_UPC, "disc_format": "bluray"})

    assert f'data-scan-status="{status}"' in resp.text
    assert _item_count(db) == 1
    assert _row(db)["disc_format"] == stored
    assert "data-scan-format" not in resp.text


@pytest.mark.parametrize("media_type", ["auto", "dvd", "video_game"])
@pytest.mark.parametrize("mode", ["add", "wishlist"])
@pytest.mark.parametrize("stored, owned", [("dvd", 1), ("dvd", 0), ("puzzle", 1), ("video_game", 1)])
def test_a_barcode_no_source_knows_finds_its_item_in_trash(
    editor_client, db, monkeypatch, media_type, mode, stored, owned
):
    async def nothing(*args, **kwargs):
        return provider_result.no_match("upcitemdb")
    monkeypatch.setattr(upcitemdb, "lookup", nothing)
    monkeypatch.setattr(items_music_scan, "_search", nothing)
    item_id = _insert_item(db, title="Old Harbour", isbn=None, media_type=stored, upc=KEY, owned=owned)
    db.commit()
    item_write.trash_item(db, item_id)
    db.commit()

    page = _scan(editor_client, mode=mode, media_type=media_type).text

    assert 'data-scan-status="in_trash"' in page and "Old Harbour" in page
    assert f"/api/trash/items/{item_id}/restore" in page
    # Restore leaves ownership alone, so the card says how to mark it owned.
    assert ("in-trash-wish" in page) is (mode == "add" and not owned)
    assert _item_count(db) == 1
