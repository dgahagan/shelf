"""Music: a search that found nothing says so, and the slow forms carry data-busy-submit."""

import pytest

from app.services import musicbrainz, provider_result


def _answer(monkeypatch, result):
    async def _search(*args, **kwargs):
        return result

    monkeypatch.setattr(musicbrainz, "search_releases", _search)


def test_an_empty_search_says_nothing_was_found(editor_client, monkeypatch):
    _answer(monkeypatch, provider_result.found("musicbrainz", []))
    resp = editor_client.get("/music?q=&catalog_number=8364841")
    assert resp.status_code == 200
    assert 'data-testid="music-no-results"' in resp.text
    assert "No matching releases were found." in resp.text


def test_an_error_is_not_also_reported_as_no_results(editor_client, monkeypatch):
    _answer(monkeypatch, provider_result.rate_limited("musicbrainz"))
    resp = editor_client.get("/music?q=Copper")
    assert 'data-testid="music-error"' in resp.text
    assert 'data-testid="music-no-results"' not in resp.text


def test_the_page_before_a_search_says_nothing(editor_client):
    resp = editor_client.get("/music")
    assert 'data-testid="music-no-results"' not in resp.text


@pytest.mark.parametrize("path", ["/music"])
def test_the_search_form_shows_it_is_busy(editor_client, path):
    resp = editor_client.get(path)
    assert 'action="/music" data-busy-submit' in resp.text


@pytest.mark.parametrize("others", ["", "&q=Copper"])
def test_a_barcode_without_a_digit_is_kept_and_not_searched(editor_client, monkeypatch, others):
    async def _search(*args, **kwargs):
        raise AssertionError("nothing to search for")

    monkeypatch.setattr(musicbrainz, "search_releases", _search)
    page = editor_client.get(f"/music?barcode=+abc<{others}").text
    assert "A barcode is made of digits." in page and 'data-testid="music-error"' in page
    assert 'name="barcode" value="abc&lt;"' in page
    assert 'data-testid="music-no-results"' not in page
    assert ('name="q" value="Copper"' in page) is bool(others)


@pytest.mark.parametrize("query, sent", [("barcode=5+050505-050531", "5050505050531"), ("q=Copper&barcode=+", None)])
def test_a_barcode_with_separators_or_only_blanks_still_searches(editor_client, monkeypatch, query, sent):
    asked = []

    async def _search(*args, **kwargs):
        asked.append(kwargs["barcode"])
        return provider_result.found("musicbrainz", [])

    monkeypatch.setattr(musicbrainz, "search_releases", _search)
    assert 'data-testid="music-error"' not in editor_client.get(f"/music?{query}").text
    assert asked == [sent]
