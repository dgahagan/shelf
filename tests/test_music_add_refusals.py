"""A refused add on the Music page shows the page again, and changes nothing.

`tests/test_music_merged_release.py` holds the refusals for a holder in another
library that only the lookup finds, and for a location that is gone.
"""

import sqlite3
from contextlib import closing

import pytest

from app import config
from app.routers import music
from app.services import musicbrainz, provider_result
from app.services.write_targets import ItemValueError
from tests.test_music_merged_release import (  # noqa: F401  (provider is a fixture)
    ASKED, HELD_TITLE, SURVIVOR, TAKEN, _add, _everything, _file, _refused_add, provider)

ELSEWHERE = "This release is already in another library on this server."


@pytest.fixture
def lookups(monkeypatch, provider):  # noqa: F811
    """Every request to MusicBrainz: a lookup, or a search, which an add never needs."""
    sent, real = [], musicbrainz.lookup_release

    async def _lookup(release_id, client, **kwargs):
        sent.append(release_id)
        return await real(release_id, client, **kwargs)

    async def _search(*args, **kwargs):
        sent.append("search")
        raise AssertionError("a refused add searched MusicBrainz")

    monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)
    monkeypatch.setattr(musicbrainz, "search_releases", _search)
    return sent


@pytest.fixture
def drawn(monkeypatch, client):
    """What another writer finds when a page is drawn: the lock free or held."""
    templates, seen = client.app.state.templates, []
    real = templates.TemplateResponse

    def probe(*args, **kwargs):
        with closing(sqlite3.connect(config.DATABASE_PATH, timeout=0)) as rival:
            try:
                rival.execute("BEGIN IMMEDIATE")
                rival.rollback()
                seen.append("free")
            except sqlite3.OperationalError:
                seen.append("locked")
        return real(*args, **kwargs)

    monkeypatch.setattr(templates, "TemplateResponse", probe)
    return seen


def _answer(monkeypatch, result):
    async def _lookup(release_id, client, **kwargs):
        return result

    monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)


@pytest.mark.parametrize("release_id,sentence,asked", [
    (ASKED, ELSEWHERE, []), (SURVIVOR, TAKEN, [ASKED]),
], ids=["held-before-the-lookup", "held-under-the-new-id"])
def test_a_release_held_elsewhere_names_no_holder(release_id, sentence, asked, two_households, lookups, drawn):
    held = _file(release_id)
    _file(None, title="Our own CD", library=2)
    before = _everything()

    resp = _add(two_households["client"])

    assert (resp.status_code, _refused_add(resp)) == (400, sentence)
    assert "Our own CD" in resp.text
    assert HELD_TITLE not in resp.text and f"/music/item/{held}" not in resp.text
    assert _everything() == before and lookups == asked and drawn == ["free"]


@pytest.mark.parametrize("result,sentence", [
    (provider_result.rate_limited("musicbrainz"), "MusicBrainz is rate-limiting requests. Try again shortly."),
    (provider_result.transport_failed("musicbrainz"), "MusicBrainz could not be reached."),
    (provider_result.rejected("musicbrainz", status=400), "MusicBrainz rejected the request."),
    (provider_result.no_match("musicbrainz"), "No matching releases were found."),
    (provider_result.no_credential("musicbrainz"), "MusicBrainz search failed."),
], ids=lambda v: getattr(v, "outcome", ""))
def test_a_failed_lookup_says_why(result, sentence, editor_client, monkeypatch, provider):  # noqa: F811
    _file("cccccccc-0000-4000-8000-000000000003", title="Held <b>Pressing</b>")
    before = _everything()
    _answer(monkeypatch, result)

    resp = _add(editor_client)

    assert (resp.status_code, _refused_add(resp)) == (502, sentence)
    assert "Held &lt;b&gt;Pressing&lt;/b&gt;" in resp.text
    # Empty search fields and no results: Back runs the search again.
    assert "Matching releases" not in resp.text and 'name="q" value=""' in resp.text
    assert _everything() == before and provider.artwork == []


def test_a_release_with_no_known_format(editor_client, monkeypatch, lookups):
    monkeypatch.setattr(music, "_infer_media_type", lambda release: None)
    before = _everything()

    resp = _add(editor_client, media_type="")

    assert (resp.status_code, _refused_add(resp)) == (400, "Choose a music format before adding this release")
    assert _everything() == before and lookups == [ASKED]


def test_a_value_the_insert_refuses(editor_client, monkeypatch, lookups, drawn):
    def _refuse(*args, **kwargs):
        raise ItemValueError("A sentence with <b>marks</b>")

    monkeypatch.setattr(music, "insert_release_item", _refuse)
    before = _everything()

    resp = _add(editor_client)

    assert (resp.status_code, _refused_add(resp)) == (400, "A sentence with <b>marks</b>")
    assert "<b>marks" not in resp.text
    assert _everything() == before and lookups == [ASKED] and drawn == ["free"]


@pytest.mark.parametrize("data", [{}, {"release_id": ""}, {"release_id": "  "}], ids=["missing", "empty", "spaces"])
def test_a_blank_release_id_still_leads_to_the_music_page(editor_client, lookups, data):
    resp = editor_client.post("/api/music/add", data=data, follow_redirects=False)
    assert (resp.status_code, resp.headers["location"], lookups) == (303, "/music", [])


def test_a_search_error_keeps_its_address(editor_client, monkeypatch):
    async def _search(*args, **kwargs):
        return provider_result.rate_limited("musicbrainz")

    monkeypatch.setattr(musicbrainz, "search_releases", _search)
    resp = editor_client.get("/music?q=Copper")
    assert resp.status_code == 200
    assert 'data-testid="music-error"' in resp.text and "rate-limiting" in resp.text
    assert "data-page-address" not in resp.text and 'value="Copper"' in resp.text


def test_the_refused_add_names_its_address_under_the_prefix(editor_client, with_base_path, monkeypatch):
    _answer(monkeypatch, provider_result.no_match("musicbrainz"))
    assert f'data-page-address="{with_base_path}/music"' in _add(editor_client).text
