"""#276: every pick route files by the card row's `kind` (plan tmdb-tv-and-identity, T5).

`POST /api/dvds/add` (with and without a barcode) and Shelf Fill's
`/api/shelf-fill/film-pick` dispatch on the posted `kind`: `movie` is the
film path as before, `tv` and `season` re-fetch through `title_lookup.tv_metadata`.
A row with no `kind` (an old cached page) files a film.
"""

import pytest

from app.services import locations as location_svc
from app.services import provider_result, tmdb
from app.services import upc as upc_svc
from tests.test_scan_upc_enrichment import DVD_UPC, _set_tmdb_key

KEY = upc_svc.normalize_upc(DVD_UPC)

SERIES = {
    "tmdb_id": 1095, "title": "Ghost in the Shell: Stand Alone Complex",
    "description": "Series overview", "publish_year": 2002, "cover_url": None,
    "creators": "Kenji Kamiyama",
    "seasons": [{"season_number": 1, "name": "Season 1", "publish_year": 2003,
                 "cover_url": None, "episode_count": 26}],
}
SEASON = {"season_number": 1, "name": "Season 1", "description": "Season overview",
          "publish_year": 2003, "cover_url": None, "episode_count": 26, "duration_mins": 624}
SEASON_TITLE = "Ghost in the Shell: Stand Alone Complex — Season 1"


def _post(client, url="/api/dvds/add", **over):
    data = {"tmdb_id": "1095", "title": "Posted Title", "description": "d", "publish_year": "2001",
            "cover_url": "", "upc": DVD_UPC, "mode": "add", "tags": "", "reading_status": ""}
    data.update(over)
    return client.post(url, data=data)


@pytest.fixture
def tv(monkeypatch, tmdb_tv_calls):
    """A key plus TV details answering `found`; returns the recorder."""
    _set_tmdb_key(monkeypatch)

    async def _details(tv_id, api_key, client):
        tmdb_tv_calls.append(("tv_details", (tv_id,)))
        return provider_result.found("tmdb", SERIES)

    async def _season(tv_id, number, api_key, client):
        tmdb_tv_calls.append(("season_details", (tv_id, number)))
        return provider_result.found("tmdb", SEASON)

    monkeypatch.setattr(tmdb, "tv_details", _details)
    monkeypatch.setattr(tmdb, "season_details", _season)
    return tmdb_tv_calls


@pytest.fixture
def movie_calls(monkeypatch):
    calls = []

    async def _movie(tmdb_id, api_key, client, **kwargs):
        calls.append(tmdb_id)
        return provider_result.found("tmdb", {
            "tmdb_id": tmdb_id, "title": "Fargo", "description": "Film", "publish_year": 1996,
            "cover_url": None, "duration_mins": 98, "directors": "Joel Coen"})

    monkeypatch.setattr(tmdb, "movie_details", _movie)
    return calls


def _titles(db):
    return sorted(r["title"] for r in db.execute("SELECT title FROM items"))


# (a)
def test_a_season_pick_with_a_barcode_files_the_season(editor_client, db, tv):
    resp = _post(editor_client, kind="season", season_number="1")

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    assert ("tv_details", (1095,)) in tv
    assert ("season_details", (1095, 1)) in tv
    row = db.execute("SELECT * FROM items WHERE upc = ?", (KEY,)).fetchone()
    assert row["title"] == SEASON_TITLE
    assert row["duration_mins"] == 624
    assert row["publish_year"] == 2003
    assert row["source"] == "tmdb"


# (b)
def test_a_season_pick_on_shelf_fill_files_and_places_it(editor_client, db, tv):
    room = location_svc.create_location(db, "Room")
    shelf = location_svc.create_location(db, "Shelf", parent_id=room)
    db.commit()

    resp = _post(editor_client, url="/api/shelf-fill/film-pick", location_id=shelf,
                 kind="season", season_number="1")

    assert 'data-scan-status="moved"' in resp.text
    row = db.execute("SELECT * FROM items WHERE upc = ?", (KEY,)).fetchone()
    assert row["title"] == SEASON_TITLE
    placed = db.execute("SELECT location_id FROM item_copies WHERE item_id = ?", (row["id"],)).fetchall()
    assert [c["location_id"] for c in placed] == [shelf]
    assert ("season_details", (1095, 1)) in tv


# (c)
def test_a_series_pick_without_a_barcode_files_the_series(editor_client, db, tv):
    resp = _post(editor_client, upc="", kind="tv", title="Posted Title")

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    assert tv == [("tv_details", (1095,))]
    row = db.execute("SELECT * FROM items").fetchone()
    assert row["title"] == "Ghost in the Shell: Stand Alone Complex (TV series)"
    assert row["authors"] == "Kenji Kamiyama"
    assert row["source"] == "tmdb"


# (d)
@pytest.mark.parametrize("extra", [{}, {"kind": "bogus"}])
def test_a_row_without_a_kind_files_a_film(editor_client, db, tv, movie_calls, extra):
    resp = _post(editor_client, **extra)

    assert resp.status_code == 200
    assert movie_calls == [1095]
    assert tv == []
    assert db.execute("SELECT title FROM items").fetchone()["title"] == "Fargo"


# (e)
@pytest.mark.parametrize("url", ["/api/dvds/add", "/api/dvds/add-nobarcode", "/api/shelf-fill/film-pick"])
@pytest.mark.parametrize("number", ["", "x", "-1"])
def test_a_season_with_no_usable_number_asks_again(editor_client, db, tv, url, number):
    extra = {}
    if url == "/api/dvds/add-nobarcode":
        url, extra = "/api/dvds/add", {"upc": ""}
    if url == "/api/shelf-fill/film-pick":
        room = location_svc.create_location(db, "Room")
        extra = {"location_id": location_svc.create_location(db, "Shelf", parent_id=room)}
        db.commit()

    resp = _post(editor_client, url=url, kind="season", season_number=number, **extra)

    assert resp.status_code == 200
    assert "Choose the season again" in resp.text
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
    assert tv == []


# (f)
@pytest.mark.parametrize("upc", [DVD_UPC, ""])
def test_a_tv_details_failure_files_the_posted_row(editor_client, db, monkeypatch, tmdb_tv_calls, upc):
    _set_tmdb_key(monkeypatch)

    async def _fail(*args, **kwargs):
        return provider_result.transport_failed("tmdb")

    monkeypatch.setattr(tmdb, "tv_details", _fail)

    resp = _post(editor_client, upc=upc, kind="tv", title="Posted Series (TV series)")

    assert 'data-scan-status="added"' in resp.text
    row = db.execute("SELECT * FROM items").fetchone()
    assert row["title"] == "Posted Series (TV series)"
    assert row["source"] == "tmdb"


# (g)
def test_a_card_row_carries_its_kind_and_a_season_its_number():
    from tests.e2e.conftest import template_env

    html = template_env().get_template("fragments/dvd_search_results.html").render(
        base_path="",
        results=[
            {"kind": "season", "tmdb_id": 1095, "season_number": 2, "title": "S", "publish_year": 2003},
            {"kind": "movie", "tmdb_id": 5, "title": "M", "publish_year": 1999},
            {"kind": "tv", "tmdb_id": 1095, "title": "T (TV series)", "publish_year": 2002},
        ])

    rows = html.split('<div class="bg-shelf-bg')[1:]
    assert 'name="kind" value="season"' in rows[0]
    assert 'name="season_number" value="2"' in rows[0]
    assert 'name="kind" value="movie"' in rows[1]
    assert "season_number" not in rows[1]
    assert 'name="kind" value="tv"' in rows[2]
    assert "season_number" not in rows[2]


# (h) rev 2 (codex-R2)
@pytest.mark.parametrize("film_first", [True, False])
def test_a_same_named_film_and_series_file_two_items(editor_client, db, monkeypatch, tmdb_tv_calls, film_first):
    _set_tmdb_key(monkeypatch)

    async def _movie(tmdb_id, api_key, client, **kwargs):
        return provider_result.found("tmdb", {
            "tmdb_id": tmdb_id, "title": "Fargo", "description": "Film", "publish_year": 1996,
            "cover_url": None, "duration_mins": 98, "directors": "Joel Coen"})

    async def _details(tv_id, api_key, client):
        return provider_result.found("tmdb", {
            "tmdb_id": tv_id, "title": "Fargo", "description": "Show", "publish_year": 2014,
            "cover_url": None, "creators": "Noah Hawley", "seasons": []})

    monkeypatch.setattr(tmdb, "movie_details", _movie)
    monkeypatch.setattr(tmdb, "tv_details", _details)

    def film():
        return _post(editor_client, upc="", tmdb_id="275", title="Fargo")

    def series():
        return _post(editor_client, upc="", tmdb_id="60622", kind="tv", title="Fargo (TV series)")

    for post in ((film, series) if film_first else (series, film)):
        resp = post()
        assert 'data-scan-status="added"' in resp.text
        assert 'data-scan-status="duplicate"' not in resp.text

    assert _titles(db) == ["Fargo", "Fargo (TV series)"]


def test_a_season_pick_records_the_cards_disc_format(editor_client, db, tv):
    resp = _post(editor_client, kind="season", season_number="1", disc_format="bluray")

    row = db.execute("SELECT * FROM items WHERE upc = ?", (KEY,)).fetchone()
    assert (row["title"], row["disc_format"]) == (SEASON_TITLE, "bluray")
    assert "Format: Blu-ray<" in resp.text
