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

import pytest

from app.services import lists, provider_result, tmdb, upcitemdb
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
    assert "data-scan-error>Choose the matching film below</span>" in resp.text
    # R2: the camera overlays read the badge, not "shelved".
    assert "data-scan-badge>choose film</span>" in resp.text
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
# `main`'s rendering of one title-search result (before #252), as a literal:
# the from_scan additions must not move a byte of it.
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
    '                1979\n'
    '                 &middot; In space.\n'
    '            </p>\n'
    '        </div>\n'
    '        <form hx-post="/api/dvds/add" hx-target="#scan-results" hx-swap="afterbegin"\n'
    '              data-after-request="clear-title-search">\n'
    '            <input type="hidden" name="tmdb_id" value="348">\n'
    '            <input type="hidden" name="title" value="Alien &amp; Co">\n'
    '            <input type="hidden" name="description" value="In space.">\n'
    '            <input type="hidden" name="publish_year" value="1979">\n'
    '            <input type="hidden" name="cover_url" value="https://image.tmdb.org/t/p/w500/x.jpg">\n'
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
