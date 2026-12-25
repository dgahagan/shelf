"""MusicBrainz answers a merged release id with the release that replaced it.

The item that already holds the survivor may be this library's, live or in
Trash, or another library's: release ids are unique across all of them (G176).
An add answers our own holder like any other held item. A refresh changes
nothing and says so. Neither says anything about another library's item.
"""

import re
from html import unescape
from typing import NamedTuple

import pytest

from app import household
from app.database import get_db
from app.routers import music
from app.services import item_write, lists, music_catalog, musicbrainz, provider_result
from app.services import upc as upc_svc
from tests.conftest import _insert_item, _insert_location
from tests.test_intake import _install_lock_probe
from tests.test_scan_music import _release

ASKED = "aaaaaaaa-0000-4000-8000-000000000001"
SURVIVOR = "bbbbbbbb-0000-4000-8000-000000000002"
HELD_TITLE = "Held Pressing"
TAKEN = "This release is already in a library or in Trash."

# The held item's (owned, on the wishlist).
STATES = {"wished": (0, True), "owned": (1, False), "neither": (0, False)}
every_state = pytest.mark.parametrize("state", STATES.values(), ids=STATES.keys())


class Provider(NamedTuple):
    during: list    # called while the lookup is in flight
    artwork: list   # the release id of each artwork request


@pytest.fixture(autouse=True)
def provider(monkeypatch):
    """MusicBrainz, which has merged every release into SURVIVOR."""
    stub = Provider([], [])

    async def _lookup(release_id, client, **kwargs):
        for act in stub.during:
            act()
        track = {"position": 1, "number": "1", "title": "Fresh Track"}
        return provider_result.found("musicbrainz", _release(SURVIVOR, "Fresh Title", media=[
            {"position": 1, "format": "CD", "title": None, "track_count": 1, "tracks": [track]}]))

    async def _artwork(release_id, client):
        stub.artwork.append(release_id)
        return provider_result.found("coverartarchive", [])

    monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)
    monkeypatch.setattr(musicbrainz, "cover_art", _artwork)
    return stub


def _file(release_id, state=(1, False), *, title=HELD_TITLE, library=1, trashed=False, **fields):
    """An item holding `release_id`. Opens its own connection (G223)."""
    with household.household_scope(library), get_db() as db:
        item_id = int(item_write.insert_item(
            db, title=title, media_type="cd", source="test",
            owned=state[0], wishlisted=state[1], **fields))
        music_catalog.save_release(db, item_id, {
            "musicbrainz_release_id": release_id, "label": "Stored Label",
            "media": [{"position": 1, "tracks": [{"position": 1, "title": "Stored Track"}]}]})
        if trashed:
            item_write.trash_item(db, item_id)
    return item_id


def _everything():
    """Every library's items, copies, wishes, releases and tracks."""
    with household.household_scope(None), get_db() as db:
        return {table: [tuple(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY 1, 2")]
                for table in ("items", "item_copies", "list_items",
                              "music_releases", "music_media", "music_tracks")}


def _state(item_id):
    """(owned, on the wishlist, shelf, the shelf of each copy) of a live item."""
    with get_db() as db:
        row = db.execute("SELECT owned, location_id FROM items_live WHERE id = ?", (item_id,)).fetchone()
        copies = [r[0] for r in db.execute(
            "SELECT location_id FROM item_copies WHERE item_id = ?", (item_id,))]
        return row["owned"], lists.is_member(db, lists.WISHLIST, item_id), row["location_id"], copies


def _add(client, shelf=None, **data):
    if shelf is not None:
        data["location_id"] = shelf
    return client.post("/api/music/add", data={"release_id": ASKED, "media_type": "cd", **data},
                       follow_redirects=False)


def _refused_add(resp):
    """The sentence in the Music page's one error box, which names that page."""
    (box,) = re.finditer(r'<div data-testid="music-error" data-page-address="([^"]*)" role="alert"[^>]*>'
                         r"(.*?)</div>", resp.text, re.S)
    assert box[1] == "/music" and "Your music" in resp.text
    return unescape(box[2])


def _refresh(client, item_id):
    return client.post(f"/api/music/items/{item_id}/refresh", follow_redirects=False)


@pytest.fixture
def shelf(db):
    location_id = _insert_location(db, "Chosen Shelf")
    db.commit()
    return location_id


# ── Add ─────────────────────────────────────────────────────────────────────

@every_state
def test_an_add_answers_our_live_holder(state, editor_client, shelf):
    held = _file(SURVIVOR, state)
    before = _everything()

    resp = _add(editor_client, shelf)

    assert (resp.status_code, resp.headers["location"]) == (303, f"/music/item/{held}")
    if state == STATES["wished"]:
        assert _state(held) == (1, False, shelf, [shelf])
        assert len(_everything()["items"]) == 1
    else:
        assert _everything() == before


@every_state
def test_an_add_restores_our_trashed_holder(state, editor_client, shelf):
    held = _file(SURVIVOR, state, trashed=True)

    resp = _add(editor_client, shelf)

    assert (resp.status_code, resp.headers["location"]) == (303, f"/music/item/{held}?restored=1")
    # An item that was owned already does not move.
    assert _state(held) == ((1, False, None, []) if state[0] else (1, False, shelf, [shelf]))
    assert len(_everything()["items"]) == 1


@pytest.mark.parametrize("trashed", [False, True], ids=["live", "trashed"])
@every_state
def test_an_add_names_nothing_of_another_librarys_holder(state, trashed, two_households):
    held = _file(SURVIVOR, state, trashed=trashed)
    before = _everything()

    resp = _add(two_households["client"])

    assert (resp.status_code, _refused_add(resp)) == (400, TAKEN)
    assert HELD_TITLE not in resp.text and f"/{held}" not in resp.text
    assert HELD_TITLE not in str(resp.headers) and f"/{held}" not in str(resp.headers)
    assert _everything() == before


def test_a_deleted_shelf_is_still_refused_after_the_lookup(editor_client, db, shelf):
    _file(SURVIVOR, STATES["wished"])
    db.execute("DELETE FROM locations WHERE id = ?", (shelf,))
    db.commit()
    before = _everything()

    resp = _add(editor_client, shelf)

    assert (resp.status_code, _refused_add(resp)) == (400, "Selected location no longer exists")
    assert _everything() == before


def test_a_wish_filed_during_the_lookup_is_bought_once(editor_client, monkeypatch, provider, shelf):
    bought = []
    real = item_write.promote_wishlisted

    def _counted(*args, **kwargs):
        bought.append(real(*args, **kwargs))
        return bought[-1]

    monkeypatch.setattr(item_write, "promote_wishlisted", _counted)
    provider.during.append(lambda: _file(SURVIVOR, STATES["wished"]))

    resp = _add(editor_client, shelf)

    ((held, *_),) = _everything()["items"]
    assert resp.headers["location"] == f"/music/item/{held}"
    assert bought == [True]
    assert _state(held) == (1, False, shelf, [shelf])


def test_a_survivor_nobody_holds_is_filed_under_its_own_id(editor_client, db, provider):
    resp = _add(editor_client)

    row = db.execute("SELECT item_id, musicbrainz_release_id FROM music_releases").fetchone()
    assert resp.headers["location"] == f"/music/item/{row['item_id']}"
    assert row["musicbrainz_release_id"] == SURVIVOR
    assert provider.artwork == [SURVIVOR]


def test_artwork_falls_back_to_the_id_that_came_back(editor_client, provider):
    """A restored item keeps its own release record, which may name no release."""
    _file(None, trashed=True, upc=upc_svc.normalize_upc("0098707418228"))

    assert _add(editor_client).status_code == 303
    assert provider.artwork == [SURVIVOR]


# ── An item that is no longer music ─────────────────────────────────────────

GROUP = "cccccccc-0000-4000-8000-000000000003"


def _retyped(release_id, media_type="book", *, trashed=False, library=1):
    """A wished CD whose type was changed after its release was saved, in the
    release group of the pressing the provider answers with."""
    item_id = _file(release_id, STATES["wished"], library=library)
    with household.household_scope(library), get_db() as db:
        db.execute("UPDATE music_releases SET musicbrainz_release_group_id = ? WHERE item_id = ?",
                   (GROUP, item_id))
        db.execute("UPDATE items SET media_type = ? WHERE id = ?", (media_type, item_id))
        if trashed:
            item_write.trash_item(db, item_id)
    return item_id


def _rows_of(item_id):
    """Everything stored for one item, and its release id apart from it."""
    with get_db() as db:
        release = dict(db.execute("SELECT * FROM music_releases WHERE item_id = ?", (item_id,)).fetchone())
        return release.pop("musicbrainz_release_id"), (
            release, music_catalog.get_media(db, item_id),
            tuple(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()),
            lists.is_member(db, lists.WISHLIST, item_id))


@pytest.fixture
def grouped(monkeypatch):
    """The provider's release carries GROUP."""
    real = musicbrainz.lookup_release

    async def _lookup(*args, **kwargs):
        result = await real(*args, **kwargs)
        result.payload["musicbrainz_release_group_id"] = GROUP
        return result

    monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)


@pytest.mark.parametrize("trashed", [False, True], ids=["live", "trashed"])
@pytest.mark.parametrize("held_id", [ASKED, SURVIVOR], ids=["asked-for", "survivor"])
def test_an_add_files_a_new_item_when_the_holder_is_now_a_book(
        held_id, trashed, editor_client, db, grouped):
    book = _retyped(held_id, trashed=trashed)
    _, before = _rows_of(book)

    resp = _add(editor_client)

    row = db.execute("SELECT i.id, i.media_type, i.owned FROM items_live i JOIN music_releases r "
                     "ON r.item_id = i.id WHERE r.musicbrainz_release_id = ?", (SURVIVOR,)).fetchone()
    assert (resp.status_code, resp.headers["location"]) == (303, f"/music/item/{row['id']}")
    assert row["id"] != book and tuple(row)[1:] == ("cd", 1)
    # The book loses the id that was saved again, and nothing else.
    assert _rows_of(book) == (None if held_id == SURVIVOR else ASKED, before)
    # It is no edition of the new CD.
    assert db.execute("SELECT COUNT(*) FROM item_links").fetchone()[0] == 0


def test_a_cd_changed_to_vinyl_is_still_the_holder(editor_client):
    vinyl = _retyped(SURVIVOR, "vinyl")

    assert _add(editor_client).headers["location"] == f"/music/item/{vinyl}"
    assert len(_everything()["items"]) == 1


def test_another_librarys_book_still_refuses_the_release(two_households):
    _retyped(SURVIVOR)
    before = _everything()

    resp = _add(two_households["client"])

    assert (resp.status_code, _refused_add(resp)) == (400, TAKEN)
    assert _everything() == before


@pytest.mark.parametrize("added_again", [False, True], ids=["nothing-between", "added-again"])
def test_an_item_changed_back_to_a_cd(added_again, editor_client, db):
    item_id = _retyped(SURVIVOR)
    if added_again:
        assert _add(editor_client).status_code == 303
    db.execute("UPDATE items SET media_type = 'cd' WHERE id = ?", (item_id,))
    db.commit()

    page = editor_client.get(f"/music/item/{item_id}").text

    assert _rows_of(item_id)[0] == (None if added_again else SURVIVOR)
    # Match is offered to an item with no release, Refresh to one that has it.
    assert (f"/api/music/items/{item_id}/match" in page) is added_again
    assert (f"/api/music/items/{item_id}/refresh" in page) is not added_again


def test_a_refresh_takes_the_id_from_a_book(editor_client, grouped):
    item_id, book = _file(ASKED), _retyped(SURVIVOR)
    _, before = _rows_of(book)

    assert _refresh(editor_client, item_id).status_code == 303

    assert _rows_of(item_id)[0] == SURVIVOR
    assert _rows_of(book) == (None, before)


# ── Refresh ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("trashed", [False, True], ids=["live", "trashed"])
@pytest.mark.parametrize("holder", ["ours", "another-library"])
@every_state
def test_a_refresh_onto_a_held_release_changes_nothing(
        state, holder, trashed, two_households, provider):
    mine = _file(ASKED, title="Mine", library=2)
    _file(SURVIVOR, state, library=2 if holder == "ours" else 1, trashed=trashed)
    before = _everything()

    resp = _refresh(two_households["client"], mine)

    assert resp.status_code == 409
    assert TAKEN in resp.text and "Mine" in resp.text and HELD_TITLE not in resp.text
    assert _everything() == before
    assert provider.artwork == []


def test_a_refresh_takes_a_survivor_nobody_holds(editor_client, db, provider):
    item_id = _file(ASKED)

    resp = _refresh(editor_client, item_id)

    assert (resp.status_code, resp.headers["location"]) == (303, f"/music/item/{item_id}")
    release = music_catalog.get_release(db, item_id)
    assert release["musicbrainz_release_id"] == SURVIVOR
    assert release["media"][0]["tracks"][0]["title"] == "Fresh Track"
    assert provider.artwork == [SURVIVOR]


def _trash(item_id):
    with get_db() as db:
        item_write.trash_item(db, item_id)


def _file_as_a_book(item_id):
    with get_db() as db:
        db.execute("UPDATE items SET media_type = 'book' WHERE id = ?", (item_id,))


def _match_again(item_id):
    with get_db() as db:
        db.execute("UPDATE music_releases SET musicbrainz_release_id = 'another' WHERE item_id = ?",
                   (item_id,))


@pytest.mark.parametrize("change,status", [(_trash, 303), (_file_as_a_book, 303), (_match_again, 409)])
def test_a_refresh_saves_nothing_onto_an_item_that_changed_meanwhile(
        change, status, editor_client, provider):
    item_id = _file(ASKED)
    seen = []

    def _rival():
        change(item_id)
        seen.append(_everything())

    provider.during.append(_rival)

    resp = _refresh(editor_client, item_id)

    assert resp.status_code == status
    assert resp.headers.get("location") == (f"/music/item/{item_id}" if status == 303 else None)
    assert [_everything()] == seen
    assert provider.artwork == []


def test_refresh_of_a_merged_release_is_not_a_500(editor_client, db):
    """The code review's test: two records written with no release details."""
    held = {}
    for title, mbid in (("Old", ASKED), ("New", SURVIVOR)):
        held[mbid] = _insert_item(db, title=title, isbn=None, media_type="cd")
        db.execute("INSERT INTO music_releases (item_id, musicbrainz_release_id) VALUES (?, ?)",
                   (held[mbid], mbid))
    db.commit()

    assert _refresh(editor_client, held[ASKED]).status_code == 409


# ── The lock ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("call,reads", [
    (lambda client: _add(client), 2),
    (lambda client: _refresh(client, _file(ASKED)), 1),
], ids=["add", "refresh"])
def test_the_holder_is_read_under_the_write_lock(call, reads, editor_client, monkeypatch):
    """G18: what the read finds decides the write that follows it."""
    probed = []
    _install_lock_probe(monkeypatch, music,
                        lambda sql: "WHERE r.musicbrainz_release_id = ?" in sql, probed)

    assert call(editor_client).status_code == 303
    assert len(probed) == reads and all(p.startswith("locked") for p in probed), probed
