"""Adding the pressing chosen on a scan's choice card (issue #251, plan T4).

`POST /api/music/scan-add` files the release the card's Add button named,
carrying the barcode, location, mode and tags the card held. Shelf Fill's pick
route wraps the same filing and then places the item (G103). Providers are
patched on the modules that define them (G37).
"""

import pytest

from app import household
from app.database import get_db, set_setting
from app.services import locations as location_svc
from app.services import lists, musicbrainz, provider_result
from app.services import upc as upc_svc
from tests.test_scan_music import CODE, KEY, MBID, MBID_2, _release, _summary

URL = "/api/music/scan-add"


@pytest.fixture
def mb(monkeypatch):
    """`lookup_release` answers `state["lookup"]` or a release built from the id."""
    state = {"lookup": None, "lookup_calls": [], "search": provider_result.no_match("musicbrainz")}

    async def _search(barcode, client, **kwargs):
        return state["search"]

    async def _lookup(release_id, client):
        state["lookup_calls"].append(release_id)
        if state["lookup"] is not None:
            return state["lookup"]
        return provider_result.found("musicbrainz", _release(release_id))

    async def _art(release_id, client):
        return provider_result.found("coverartarchive", [], status=404)

    monkeypatch.setattr(musicbrainz, "search_by_barcode", _search)
    monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)
    monkeypatch.setattr(musicbrainz, "cover_art", _art)
    return state


def _pick(client, mbid=MBID, url=URL, **over):
    data = {"release_id": mbid, "upc": CODE, "media_type": "cd", "mode": "add"}
    data.update(over)
    return client.post(url, data=data)


def _row(db):
    return db.execute("SELECT * FROM items WHERE upc = ?", (KEY,)).fetchone()


def test_a_pick_files_the_release_with_barcode_location_tags_and_a_release_row(editor_client, db, mb):
    shelf = location_svc.create_location(db, "Shelf")
    db.commit()

    resp = _pick(editor_client, location_id=shelf, tags="Jazz; Gift")

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    row = _row(db)
    assert row["upc"] == upc_svc.normalize_upc(CODE)
    assert row["title"] == "Sap"
    assert row["location_id"] == shelf
    assert row["source"] == "musicbrainz"
    tags = {r["name"] for r in db.execute(
        "SELECT t.name FROM item_tags it JOIN tags t ON t.id = it.tag_id WHERE it.item_id = ?",
        (row["id"],))}
    assert tags == {"Jazz", "Gift"}
    assert db.execute("SELECT COUNT(*) FROM music_releases WHERE item_id = ? AND musicbrainz_release_id = ?",
                      (row["id"], MBID)).fetchone()[0] == 1
    assert mb["lookup_calls"] == [MBID]


def test_wishlist_mode_files_a_wishlisted_unowned_release(editor_client, db, mb):
    resp = _pick(editor_client, mode="wishlist")

    assert 'data-scan-status="wishlisted"' in resp.text
    row = _row(db)
    assert row["owned"] == 0
    assert lists.is_member(db, lists.WISHLIST, row["id"])


def test_a_bad_reading_status_is_an_error_card_and_files_nothing(editor_client, db, mb):
    resp = _pick(editor_client, reading_status="not-a-status")

    assert resp.status_code == 200
    assert 'data-scan-status="error"' in resp.text
    assert _row(db) is None


def test_a_viewer_gets_403(viewer_client, db, mb):
    assert _pick(viewer_client).status_code == 403
    assert _row(db) is None


def test_an_editor_files_with_the_music_feature_off(editor_client, db, mb):
    set_setting(db, "feature.music", "0")
    db.commit()

    resp = _pick(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    assert _row(db) is not None


@pytest.mark.parametrize("holder_type", ["cd", "book"])
def test_a_release_another_household_holds_is_filed_unbound(shared_keys, mb, holder_type):
    k = shared_keys
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE items SET media_type = ? WHERE id = ?", (holder_type, k["holder"]))

    resp = _pick(k["client"], mbid=k["mbid"])

    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    assert k["secret"] not in resp.text
    with household.household_scope(None), get_db() as db:
        row = db.execute("SELECT * FROM items WHERE upc = ? AND household_id = 2", (KEY,)).fetchone()
        assert row is not None
        assert db.execute("SELECT COUNT(*) FROM music_releases WHERE item_id = ?",
                          (row["id"],)).fetchone()[0] == 0


def test_the_same_pick_twice_answers_the_duplicate_card_and_keeps_one_row(editor_client, db, mb):
    assert 'data-scan-status="added"' in _pick(editor_client).text

    second = _pick(editor_client)

    assert 'data-scan-status="duplicate"' in second.text
    assert db.execute("SELECT COUNT(*) FROM items WHERE upc = ?", (KEY,)).fetchone()[0] == 1


def test_a_failed_release_lookup_is_an_error_card_and_files_nothing(editor_client, db, mb):
    mb["lookup"] = provider_result.transport_failed("musicbrainz")

    resp = _pick(editor_client)

    assert resp.status_code == 200
    assert 'data-scan-status="error"' in resp.text
    assert "Could not fetch this release from MusicBrainz" in resp.text
    assert _row(db) is None


def test_shelf_fill_renders_the_choice_card_against_its_own_pick_route_and_places_the_pick(
        editor_client, db, mb):
    room = location_svc.create_location(db, "Room")
    shelf = location_svc.create_location(db, "Shelf 3", parent_id=room)
    db.commit()
    mb["search"] = provider_result.found("musicbrainz", [_summary(MBID), _summary(MBID_2, title="Sap (reissue)")])

    card = editor_client.post("/api/shelf-fill/scan",
                              data={"isbn": CODE, "location_id": shelf, "media_type": "cd"})

    assert 'data-scan-status="music_choice"' in card.text
    assert 'hx-post="/api/shelf-fill/music-pick"' in card.text
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0

    resp = _pick(editor_client, url="/api/shelf-fill/music-pick", location_id=shelf)

    assert resp.status_code == 200
    assert 'data-scan-status="moved"' in resp.text  # Shelf Fill's card, not the plain scan card
    assert "Added and shelved at" in resp.text
    item = _row(db)
    placed = db.execute("SELECT location_id, is_primary, position_order FROM item_copies WHERE item_id = ?",
                        (item["id"],)).fetchall()
    assert [(c["location_id"], c["is_primary"]) for c in placed] == [(shelf, 1)]
    assert placed[0]["position_order"] is not None
    # G103: the OOB summary rides on the pick's card, for this shelf, with the next position.
    assert 'id="shelf-fill-summary"' in resp.text
    assert 'hx-swap-oob="true"' in resp.text
    assert "1</strong> item on this shelf" in resp.text
    assert f"position <strong class=\"text-shelf-text\">{placed[0]['position_order'] + 1}</strong>" in resp.text
    assert f"/locations/{shelf}/arrange" in resp.text
