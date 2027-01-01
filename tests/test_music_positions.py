"""A malformed MusicBrainz release saves with renumbered positions (#254).

`music_media` is UNIQUE(item_id, position) and `music_tracks` is
UNIQUE(medium_id, position); a repeated position used to raise IntegrityError
and the route answered 500.
"""

import copy

import pytest

from app.services import music_catalog, musicbrainz, provider_result
from app.services.music_catalog import _assign_positions
from tests.conftest import _insert_item
from tests.test_music_foundation import _SAMPLE_RELEASE
from tests.test_scan_music import _scan, _row, mb, upc  # noqa: F401  (fixtures)

RID = "33333333-3333-3333-3333-333333333333"


def _tracks(prefix, n=2, positions=None):
    positions = positions or list(range(1, n + 1))
    return [{"position": p, "number": str(i), "title": f"{prefix}{i}"}
            for i, p in enumerate(positions, start=1)]


def _two_media(rid=RID, title="Dup"):
    return {
        "title": title, "musicbrainz_release_id": rid, "source": "musicbrainz",
        "artist_credit": "Alice in Chains", "format_summary": "CD", "media_count": 2,
        "media": [
            {"position": 1, "format": "CD", "tracks": _tracks("a")},
            {"position": 1, "format": "CD", "tracks": _tracks("b")},
        ],
    }


def _stored(db, item_id):
    return db.execute(
        "SELECT m.position AS mp, t.position AS tp, t.title FROM music_media m "
        "JOIN music_tracks t ON t.medium_id = m.id WHERE m.item_id = ? "
        "ORDER BY m.position, t.position", (item_id,)).fetchall()


def _media_positions(db, item_id):
    return [r[0] for r in db.execute(
        "SELECT position FROM music_media WHERE item_id = ? ORDER BY position", (item_id,))]


def test_assign_positions_pure():
    assert _assign_positions([1, 2]) == [1, 2]
    assert _assign_positions([2, 1]) == [2, 1]
    assert _assign_positions([1, 1]) == [1, 2]
    assert _assign_positions([None, 1]) == [1, 2]
    assert _assign_positions([1, 1, 2]) == [1, 2, 3]
    assert _assign_positions([0, None, "3", "x", True]) == [1, 2, 3, 4, 5]
    assert _assign_positions([]) == []


@pytest.mark.parametrize("given, expected", [
    (["\u00b2"], [1]),                 # superscript two: isdigit() but int() raises
    (["\u0663"], [3]),                 # Arabic-Indic three: isdecimal, int() gives 3
    ([2**63 - 1, 2**63 - 1], [1, 2]),   # past SQLite's range and the cap: renumbered
    ([2**31 + 1], [1]),
    ([2**31], [2**31]),                 # the cap itself is still a valid position
    (["9" * 5000], [1]),                # past the int() digit limit
])
def test_assign_positions_rejects_unsafe_values(given, expected):
    assert _assign_positions(given) == expected


def test_two_media_at_one_position_both_save(db):
    item_id = _insert_item(db, title="Dup", isbn=None, media_type="cd", source="musicbrainz")
    music_catalog.save_release(db, item_id, _two_media())
    db.commit()

    assert _media_positions(db, item_id) == [1, 2]
    assert db.execute("SELECT COUNT(*) FROM music_tracks").fetchone()[0] == 4
    media = music_catalog.get_release(db, item_id)["media"]
    assert [[t["title"] for t in m["tracks"]] for m in media] == [["a1", "a2"], ["b1", "b2"]]


def test_duplicate_track_positions_within_a_medium_are_renumbered(db):
    item_id = _insert_item(db, title="Dup", isbn=None, media_type="cd", source="musicbrainz")
    release = {"musicbrainz_release_id": RID, "title": "Dup", "media": [
        {"position": 1, "tracks": _tracks("t", positions=[1, 1, 2])}]}
    music_catalog.save_release(db, item_id, release)
    db.commit()

    rows = _stored(db, item_id)
    assert [r["tp"] for r in rows] == [1, 2, 3]
    assert [r["title"] for r in rows] == ["t1", "t2", "t3"]


def test_a_well_formed_release_keeps_its_positions(db):
    item_id = _insert_item(db, title="DSOTM", isbn=None, media_type="vinyl", source="musicbrainz")
    release = copy.deepcopy(_SAMPLE_RELEASE)
    music_catalog.save_release(db, item_id, release)
    db.commit()

    rows = _stored(db, item_id)
    assert [(r["mp"], r["tp"]) for r in rows] == [(1, 1), (1, 2)]
    assert [r["title"] for r in rows] == ["Speak to Me", "Money"]


def test_given_non_sequential_positions_are_stored_as_given(db):
    item_id = _insert_item(db, title="Gaps", isbn=None, media_type="cd", source="musicbrainz")
    release = {"musicbrainz_release_id": RID, "title": "Gaps", "media": [
        {"position": 3, "tracks": _tracks("x", positions=[5, 2])}]}
    music_catalog.save_release(db, item_id, release)
    db.commit()

    rows = _stored(db, item_id)
    assert [(r["mp"], r["tp"], r["title"]) for r in rows] == [(3, 2, "x2"), (3, 5, "x1")]


@pytest.mark.usefixtures("no_cover_art")
def test_music_add_with_a_malformed_release_stores_both_media(admin_client, db, monkeypatch):
    async def _lookup(rid, client):
        return provider_result.found("musicbrainz", _two_media(rid))
    monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)

    resp = admin_client.post("/api/music/add", data={"release_id": RID, "media_type": "cd"},
                             follow_redirects=False)

    assert resp.status_code in (200, 303)
    item_id = db.execute("SELECT item_id FROM music_releases WHERE musicbrainz_release_id = ?",
                         (RID,)).fetchone()[0]
    assert _media_positions(db, item_id) == [1, 2]
    assert [(r["mp"], r["tp"], r["title"]) for r in _stored(db, item_id)] == [
        (1, 1, "a1"), (1, 2, "a2"), (2, 1, "b1"), (2, 2, "b2")]


def test_a_scan_of_a_malformed_release_is_added_with_all_tracks(editor_client, db, mb, upc):  # noqa: F811
    from tests.test_scan_music import MBID, _summary
    mb["search"] = provider_result.found("musicbrainz", [_summary()])
    mb["lookup"] = provider_result.found("musicbrainz", _two_media(MBID, "Sap"))

    resp = _scan(editor_client, "cd")

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    item_id = _row(db)["id"]
    assert _media_positions(db, item_id) == [1, 2]
    assert len(_stored(db, item_id)) == 4


@pytest.mark.usefixtures("no_cover_art")
def test_music_refresh_with_a_malformed_release_stores_both_media(editor_client, db, monkeypatch):
    item_id = _insert_item(db, title="Old", isbn=None, media_type="cd", authors=None,
                           source="musicbrainz")
    music_catalog.save_release(db, item_id, {"musicbrainz_release_id": RID, "title": "Old"})
    db.commit()

    async def _lookup(rid, client):
        return provider_result.found("musicbrainz", _two_media(rid, "Refreshed"))
    monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)

    resp = editor_client.post(f"/api/music/items/{item_id}/refresh", follow_redirects=False)

    assert resp.status_code in (200, 303)
    assert _media_positions(db, item_id) == [1, 2]
