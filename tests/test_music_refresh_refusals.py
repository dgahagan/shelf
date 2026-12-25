"""A refused music Refresh answers on the item's page and changes nothing.

`tests/test_music_merged_release.py` holds the refusal for a release another
item holds, over every kind of holder.
"""

import re

import pytest

from app.database import get_db
from app.services import musicbrainz, provider_result
from tests.conftest import _insert_item
from tests.test_music_merged_release import (  # noqa: F401  (provider is a fixture)
    ASKED, SURVIVOR, TAKEN, _everything, _file, _file_as_a_book, _match_again, _refresh, _trash, provider)

NO_RELEASE = "This item has no MusicBrainz release to refresh."
CHANGED = "The release could not be saved. No changes were made."


def _alert(resp):
    """The sentence in the one alert box, which stands above the item's card."""
    (box,) = re.finditer(r'<div data-testid="music-refusal" data-page-address="[^"]*" role="alert"[^>]*>(.*?)</div>',
                         resp.text, re.S)
    assert box.start() < resp.text.index("<h1")
    return box[1].strip()


@pytest.mark.parametrize("answer,sentence", [
    (provider_result.no_match("musicbrainz"), "MusicBrainz has no release with this id."),
    (provider_result.rate_limited("musicbrainz"),
     "MusicBrainz is rate-limiting requests. Try again shortly."),
    (provider_result.transport_failed("musicbrainz"), "MusicBrainz could not be reached."),
    (provider_result.rejected("musicbrainz", status=400), "MusicBrainz rejected the request."),
    (provider_result.no_credential("musicbrainz"), "MusicBrainz search failed."),
], ids=lambda v: getattr(v, "outcome", ""))
def test_a_failed_lookup_says_why(answer, sentence, editor_client, monkeypatch, provider):  # noqa: F811
    item_id = _file(ASKED, title="Held <b>Pressing</b>")
    before = _everything()

    async def _lookup(release_id, client):
        return answer

    monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)

    resp = _refresh(editor_client, item_id)

    assert (resp.status_code, _alert(resp)) == (502, sentence)
    assert "Held &lt;b&gt;Pressing&lt;/b&gt;</h1>" in resp.text
    assert "<b>Pressing" not in resp.text
    assert "Stored Track" in resp.text
    assert resp.headers["cache-control"] == "no-store"
    assert _everything() == before and provider.artwork == []


@pytest.mark.parametrize("with_row", [False, True], ids=["no-release-row", "no-release-id"])
def test_an_item_with_no_release_id(with_row, editor_client, db):
    if with_row:
        item_id = _file(None, title="Loose CD")
    else:
        item_id = _insert_item(db, title="Loose CD", isbn=None, media_type="cd")
        db.commit()
    before = _everything()

    resp = _refresh(editor_client, item_id)

    assert (resp.status_code, _alert(resp)) == (400, NO_RELEASE)
    assert "Loose CD</h1>" in resp.text
    assert _everything() == before


@pytest.mark.parametrize("change", [_trash, _file_as_a_book, None], ids=["trashed", "retyped", "never-there"])
def test_an_item_that_is_gone_goes_to_its_page(change, editor_client, provider):  # noqa: F811
    item_id = 999
    if change is not None:
        item_id = _file(ASKED)
        change(item_id)
    before = _everything()

    resp = _refresh(editor_client, item_id)

    assert (resp.status_code, resp.headers["location"]) == (303, f"/music/item/{item_id}")
    assert _everything() == before and provider.artwork == []


def _drop_release(item_id):
    with get_db() as db:
        db.execute("DELETE FROM music_releases WHERE item_id = ?", (item_id,))


@pytest.mark.parametrize("change", [_match_again, _drop_release], ids=["another-id", "no-release-row"])
@pytest.mark.parametrize("held", [False, True], ids=["free", "replacement-held"])
def test_a_release_changed_meanwhile_is_named_first(
        held, change, editor_client, provider):  # noqa: F811
    """Two refusals can apply at once. The changed release is the one that is
    said, and the holder of its replacement is not (G81)."""
    item_id = _file(ASKED, title="Mine")
    seen = []

    def _rival():
        change(item_id)
        if held:
            _file(SURVIVOR)
        seen.append(_everything())

    provider.during.append(_rival)

    resp = _refresh(editor_client, item_id)

    assert (resp.status_code, _alert(resp)) == (409, CHANGED)
    assert TAKEN not in resp.text and "Mine</h1>" in resp.text
    assert [_everything()] == seen and provider.artwork == []


def test_a_page_that_is_not_a_refusal_has_no_alert(editor_client):
    assert "music-refusal" not in editor_client.get(f"/music/item/{_file(ASKED)}").text
