"""Catalog DVD search lists TV series and expands one into seasons (#276)."""

import pytest

from app.services import provider_result, tmdb

_SERIES = {"kind": "tv", "tmdb_id": 1095, "title": "Ghost in the Shell: SAC",
           "description": "Cyberpunk.", "publish_year": "2002", "cover_url": None}
_FILM = {"kind": "movie", "tmdb_id": 9, "title": "Ghost in the Shell",
         "description": "Film.", "publish_year": "1995", "cover_url": None}
_DETAILS = {
    "tmdb_id": 1095, "title": "Ghost in the Shell: SAC", "description": "Cyberpunk.",
    "publish_year": "2002", "cover_url": None, "creators": None,
    "seasons": [
        {"season_number": 0, "name": "Specials", "publish_year": None, "cover_url": None, "episode_count": 1},
        {"season_number": 1, "name": "Season 1", "publish_year": "2002", "cover_url": None, "episode_count": 26},
        {"season_number": 2, "name": "Season 2", "publish_year": "2004", "cover_url": None, "episode_count": 26},
    ],
}


@pytest.fixture(autouse=True)
def _key(db):
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('tmdb_api_key', 'k')")
    db.commit()


def _patch(monkeypatch, name, result):
    async def _stub(*a, **kw):
        return result
    monkeypatch.setattr(tmdb, name, _stub)


def _search(client, monkeypatch, films, tv):
    _patch(monkeypatch, "search_movies", films)
    _patch(monkeypatch, "search_tv", tv)
    return client.get("/api/dvds/search", params={"q": "Ghost"})


def test_search_lists_films_and_series_with_a_seasons_button(editor_client, monkeypatch):
    resp = _search(editor_client, monkeypatch,
                   provider_result.found("tmdb", [_FILM]), provider_result.found("tmdb", [_SERIES]))
    assert resp.status_code == 200
    assert 'data-dvd-group="films"' in resp.text and 'data-dvd-group="tv"' in resp.text
    assert 'hx-get="/api/dvds/tv/1095/seasons"' in resp.text
    assert 'hx-target="#tv-seasons-1095"' in resp.text and 'id="tv-seasons-1095"' in resp.text
    assert 'hx-swap="innerHTML"' in resp.text
    assert "Ghost in the Shell: SAC" in resp.text and "No TV series found" not in resp.text


def test_the_seasons_button_carries_the_base_path(editor_client, monkeypatch, with_base_path):
    resp = _search(editor_client, monkeypatch,
                   provider_result.found("tmdb", [_FILM]), provider_result.found("tmdb", [_SERIES]))
    assert 'hx-get="/ingress/test/api/dvds/tv/1095/seasons"' in resp.text


def test_a_tv_failure_shows_a_notice_and_hides_no_film(editor_client, monkeypatch):
    resp = _search(editor_client, monkeypatch,
                   provider_result.found("tmdb", [_FILM]), provider_result.transport_failed("tmdb"))
    assert "Ghost in the Shell</p>" in resp.text
    assert 'data-search-status="offline"' in resp.text
    assert "No TV series found" not in resp.text


def test_a_film_failure_shows_a_notice_and_hides_no_series(editor_client, monkeypatch):
    resp = _search(editor_client, monkeypatch,
                   provider_result.transport_failed("tmdb"), provider_result.found("tmdb", [_SERIES]))
    assert 'data-search-status="offline"' in resp.text
    assert "Ghost in the Shell: SAC" in resp.text and "/api/dvds/tv/1095/seasons" in resp.text
    assert "No movies found" not in resp.text


def test_no_tv_match_says_so(editor_client, monkeypatch):
    resp = _search(editor_client, monkeypatch,
                   provider_result.found("tmdb", [_FILM]), provider_result.no_match("tmdb"))
    assert 'No TV series found for "Ghost"' in resp.text


def test_seasons_route_lists_each_season_and_the_whole_series(editor_client, monkeypatch):
    _patch(monkeypatch, "tv_details", provider_result.found("tmdb", _DETAILS))
    resp = editor_client.get("/api/dvds/tv/1095/seasons")
    assert resp.status_code == 200
    assert resp.text.count("<form") == 4  # three seasons + the whole series
    assert resp.text.count('name="kind" value="season"') == 3
    assert resp.text.count('name="kind" value="tv"') == 1
    assert resp.text.count('name="season_number"') == 3
    assert 'name="season_number" value="1"' in resp.text
    assert resp.text.count("dvd-loc-sync") == 4
    assert "(TV series)" in resp.text
    assert "data-dvd-group" not in resp.text


def test_season_row_titles_wrap_rather_than_truncate(editor_client, monkeypatch):
    """Test drive Obs 1: at 390 px every truncated season title read the same."""
    _patch(monkeypatch, "tv_details", provider_result.found("tmdb", _DETAILS))
    resp = editor_client.get("/api/dvds/tv/1095/seasons")
    assert resp.text.count('class="font-medium wrap-anywhere"') == 4
    assert 'class="font-medium truncate"' not in resp.text


def test_seasons_no_match_renders_an_explicit_line(editor_client, monkeypatch):
    _patch(monkeypatch, "tv_details", provider_result.no_match("tmdb"))
    resp = editor_client.get("/api/dvds/tv/1095/seasons")
    assert resp.status_code == 200
    assert "TMDb has no seasons for this series." in resp.text


def test_seasons_transport_failure_renders_the_notice(editor_client, monkeypatch):
    _patch(monkeypatch, "tv_details", provider_result.transport_failed("tmdb"))
    resp = editor_client.get("/api/dvds/tv/1095/seasons")
    assert resp.status_code == 200
    assert 'data-search-status="offline"' in resp.text
    assert "no seasons" not in resp.text


def test_seasons_is_refused_to_a_viewer_as_search_is(viewer_client):
    assert viewer_client.get("/api/dvds/tv/1095/seasons").status_code == \
        viewer_client.get("/api/dvds/search", params={"q": "x"}).status_code == 403


def test_a_twenty_digit_tv_id_is_a_404(editor_client):
    assert editor_client.get("/api/dvds/tv/" + "9" * 20 + "/seasons").status_code == 404
