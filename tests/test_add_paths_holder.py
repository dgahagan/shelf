"""Every way of adding an item, against an item the library already holds.

One row per add path. The shared tests at the end of the file run every row
through the same rules: an owned add buys a wished item and puts it on the
chosen shelf, and leaves an item that is owned, or neither owned nor wished,
exactly as it was.

To add a path, add a row to **your own task's section** and nowhere else. A
section holds its own imports, helpers and one-off tests, so two tasks never
edit the same lines.
"""

import re
from typing import Any, Callable, NamedTuple

import pytest

from app.services import item_write, lists
from tests.conftest import _insert_item, _insert_location


class AddPath(NamedTuple):
    """One add path, and how to drive it into the guard that finds the holder.

    `fields`  the held item's columns: whatever this path matches on.
    `post`    `(client, shelf_id or None, mode) -> response`. `mode` is "add" or
              "wishlist".
    `prepare` stubs providers, or blinds an earlier guard: `(monkeypatch) -> None`.
    `attach`  adds the path's own record beside the item: `(db, item_id) -> None`.
    """

    fields: dict[str, Any]
    post: Callable
    prepare: Callable = lambda monkeypatch: None
    attach: Callable = lambda db, item_id: None


@pytest.fixture(autouse=True)
def every_blinded_guard_was_reached(monkeypatch):
    """A path that blinds a guard tests nothing if no statement matched (G106)."""
    states, real = [], globals()["_install_blind_once"]

    def _install(*args):
        states.append(real(*args))

    monkeypatch.setitem(globals(), "_install_blind_once", _install)
    yield
    assert all(state["blinded"] for state in states), "a guard query never ran"


def _on_shelf(data: dict, shelf) -> dict:
    """A form's data, with the shelf picker's value when one was chosen."""
    return data if shelf is None else {**data, "location_id": shelf}


# ════════════════════════════════════════════════════════════════════════════
# T1 — barcode scans, adding by hand, and the picks that carry a barcode
# ════════════════════════════════════════════════════════════════════════════

from app.routers import items, items_board_games, items_common  # noqa: E402
from app.services import bgg, musicbrainz, provider_result, upcitemdb  # noqa: E402
from app.services import upc as upc_svc  # noqa: E402
from tests.test_intake import ISBN_GUARD, _install_blind_once  # noqa: E402

ISBN = "9780441013593"
DVD_UPC = "085391163121"
GAME_UPC = "045496590741"
BOARD_GAME_EAN = "4002051682590"
CD_UPC = "0098707418228"
MBID = "11111111-1111-1111-1111-111111111111"


def _by_upc(code, media_type):
    """The columns of an item stored under `code`, as a scan stores it (G130)."""
    return {"isbn": None, "upc": upc_svc.normalize_upc(code), "media_type": media_type}


def _scan(code, media_type):
    return lambda client, shelf, mode: client.post("/api/scan", data=_on_shelf(
        {"isbn": code, "media_type": media_type, "mode": mode}, shelf))


def _post_manual(client, shelf, mode):
    return client.post("/api/items/manual", data=_on_shelf(
        {"title": "Held", "isbn": ISBN, "media_type": "book", "mode": mode}, shelf))


def _post_film_pick(client, shelf, mode):
    return client.post("/api/dvds/add", data=_on_shelf(
        {"title": "Held", "upc": DVD_UPC, "mode": mode}, shelf))


def _post_board_game_pick(client, shelf, mode):
    return client.post("/api/board-games/add", data=_on_shelf(
        {"bgg_id": 13, "upc": BOARD_GAME_EAN, "mode": mode}, shelf))


@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_a_board_game_restored_by_its_barcode_names_the_stored_title(
        mode, editor_client, db, monkeypatch):
    """A pick that carries a barcode is a scan's second step: the card is its
    toast's only input, so no toast is sent (G62)."""
    _bgg_knows_the_game(monkeypatch)
    held = _insert_item(db, title="Stored Game", **_by_upc(BOARD_GAME_EAN, "board_game"))
    item_write.trash_item(db, held)
    db.commit()

    resp = _post_board_game_pick(editor_client, None, mode)

    assert 'data-scan-status="restored"' in resp.text
    assert "Stored Game" in resp.text and "Provider Spelling" not in resp.text
    assert "HX-Trigger" not in resp.headers


def _post_music_pick(client, shelf, mode):
    return client.post("/api/music/scan-add", data=_on_shelf(
        {"release_id": MBID, "upc": CD_UPC, "media_type": "cd", "mode": mode}, shelf))


def _the_book_is_known(monkeypatch):
    async def _lookup(isbn13, hc_token, client, *, google_api_key=None):
        meta = {"title": "Provider Spelling", "authors": "P. Rovider"}
        return meta, "openlibrary", {}, provider_result.found("openlibrary", meta)

    monkeypatch.setattr(items_common, "_lookup_metadata", _lookup)


def _lost_isbn_race(monkeypatch):
    """The first guard misses the item, so the insert is what finds it."""
    _the_book_is_known(monkeypatch)
    _install_blind_once(monkeypatch, items,
                        lambda sql: ISBN_GUARD in sql)


def _past_the_barcode_guard(monkeypatch):
    """Blind the barcode-only read, so the game's own guard finds the item."""
    async def _lookup(code, client):
        return provider_result.found("upcitemdb", {
            "title": "Provider Spelling - Nintendo Switch", "category": None,
            "brand": None, "images": []})

    monkeypatch.setattr(upcitemdb, "lookup", _lookup)
    _install_blind_once(monkeypatch, items_common,
                        lambda sql: "SELECT id, title, media_type, visibility FROM items_live WHERE upc = ?" in sql)


def _bgg_knows_the_game(monkeypatch):
    async def _lookup(bgg_id, token, client, **kwargs):
        return provider_result.found("bgg", {"bgg_id": bgg_id, "title": "Provider Spelling"})

    monkeypatch.setattr(items_board_games, "_credentials", lambda: ("secret", None))
    monkeypatch.setattr(bgg, "lookup_game", _lookup)


def _musicbrainz_knows_the_release(monkeypatch):
    from tests.test_scan_music import _release

    async def _lookup(release_id, client):
        return provider_result.found("musicbrainz", _release(release_id))

    monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)


def _lost_music_race(monkeypatch):
    """The guard misses once, so the retry after the failed insert finds the item."""
    _musicbrainz_knows_the_release(monkeypatch)
    real, calls = items_common._find_upc_row, []

    def _blind_first(db, upc_key, media_type):
        calls.append(upc_key)
        return None if len(calls) == 1 else real(db, upc_key, media_type)

    monkeypatch.setattr(items_common, "_find_upc_row", _blind_first)


# `/api/scan` answers any barcode the library holds at one guard, before the
# film, board game, music and game guards. Those are reached through the pick
# routes, or with that first guard blinded.
T1_PATHS = {
    "isbn-scan": AddPath({"isbn": ISBN}, _scan(ISBN, "book")),
    "isbn-scan-lost-race": AddPath({"isbn": ISBN}, _scan(ISBN, "book"), _lost_isbn_race),
    "manual": AddPath({"isbn": ISBN}, _post_manual),
    "upc-scan": AddPath(_by_upc(DVD_UPC, "dvd"), _scan(DVD_UPC, "dvd")),
    "film-pick": AddPath(_by_upc(DVD_UPC, "dvd"), _post_film_pick),
    "game-scan": AddPath(_by_upc(GAME_UPC, "video_game"), _scan(GAME_UPC, "video_game"),
                         _past_the_barcode_guard),
    "board-game-pick": AddPath(_by_upc(BOARD_GAME_EAN, "board_game"), _post_board_game_pick,
                               _bgg_knows_the_game),
    "music-pick": AddPath(_by_upc(CD_UPC, "cd"), _post_music_pick, _musicbrainz_knows_the_release),
    "music-pick-lost-race": AddPath(_by_upc(CD_UPC, "cd"), _post_music_pick, _lost_music_race),
}


@pytest.mark.parametrize("path", ["isbn-scan", "upc-scan"])
def test_a_shelf_deleted_in_another_tab_still_buys_the_wish(path, editor_client, db, shelves):
    """These guards run before the shelf is checked: the noted shelf stands."""
    row = T1_PATHS[path]
    item_id = _seed(db, row, owned=0, wishlisted=True, location_id=shelves.a)
    db.execute("DELETE FROM locations WHERE id = ?", (shelves.b,))
    db.commit()

    resp = row.post(editor_client, shelves.b, "add")

    assert 'data-scan-status="promoted"' in resp.text
    assert _state(db, item_id) == (1, False, shelves.a, [shelves.a])


# ════════════════════════════════════════════════════════════════════════════
# T2 — title search: book, game, DVD
# ════════════════════════════════════════════════════════════════════════════

from app.routers import items_catalog  # noqa: E402
from app.services import igdb  # noqa: E402


def _post_book_result(client, shelf, mode):
    return client.post("/api/books/add", data=_on_shelf({"isbn": ISBN, "media_type": "book", "mode": mode}, shelf))


def _post_game_result(client, shelf, mode):
    return client.post("/api/games/add", data=_on_shelf({"igdb_id": 5, "platform": "switch", "mode": mode}, shelf))


def _post_dvd_result(client, shelf, mode, year="2021"):
    return client.post("/api/dvds/add", data=_on_shelf(
        {"title": "Held", "publish_year": year, "mode": mode}, shelf))


def _post_board_game_result(client, shelf, mode):
    return client.post("/api/board-games/add", data=_on_shelf({"bgg_id": 13, "mode": mode}, shelf))


def _igdb_knows_the_game(monkeypatch, year=2021):
    async def _lookup(igdb_id, client_id, client_secret, client):
        return {"title": "Held", "publish_year": year}

    monkeypatch.setattr(items_catalog, "get_setting", lambda db, key: "configured")
    monkeypatch.setattr(igdb, "lookup_game", _lookup)


def _lost_book_race(monkeypatch):
    """The first guard misses the item, so the failed insert is what finds it."""
    async def _lookup(isbn13, hc_token, client, *, google_api_key=None):
        meta = {"title": "Provider Spelling"}
        return meta, "openlibrary", {}, provider_result.found("openlibrary", meta)

    monkeypatch.setattr(items_common, "_lookup_metadata", _lookup)
    _install_blind_once(monkeypatch, items_catalog,
                        lambda sql: ISBN_GUARD in sql)


GAME = {"isbn": None, "media_type": "video_game", "platform": "switch"}
DVD = {"isbn": None, "media_type": "dvd"}
BOARD_GAME = {"isbn": None, "media_type": "board_game", "bgg_id": 13, "upc": None}

T2_PATHS: dict[str, AddPath] = {
    "book-title-search": AddPath({"isbn": ISBN}, _post_book_result),
    "book-title-search-lost-race": AddPath({"isbn": ISBN}, _post_book_result, _lost_book_race),
    "game-title-search": AddPath(GAME, _post_game_result, _igdb_knows_the_game),
    "dvd-title-search": AddPath(DVD, _post_dvd_result),
    "board-game-title-search": AddPath(BOARD_GAME, _post_board_game_result, _bgg_knows_the_game),
}

# route -> (the held item's columns, post(client, monkeypatch, year, shelf, mode))
BY_TITLE = {
    "game": (GAME, lambda client, monkeypatch, year, shelf, mode="add": (
        _igdb_knows_the_game(monkeypatch, year), _post_game_result(client, shelf, mode))[1]),
    "dvd": (DVD, lambda client, monkeypatch, year, shelf, mode="add": _post_dvd_result(
        client, shelf, mode, year=str(year or ""))),
}
by_title = pytest.mark.parametrize("fields,post", BY_TITLE.values(), ids=BY_TITLE.keys())


def _last_log(db):
    return tuple(db.execute("SELECT result, mode FROM scan_log ORDER BY id DESC LIMIT 1").fetchone())


@pytest.mark.parametrize("path", T2_PATHS.values(), ids=T2_PATHS.keys())
@pytest.mark.parametrize("held", [
    {"owned": 0, "wishlisted": True}, {"owned": 1}, {"owned": 0}], ids=["wished", "owned", "neither"])
def test_a_title_result_picked_in_wishlist_mode_leaves_what_is_held(
        path, held, editor_client, db, monkeypatch, shelves):
    item_id = _seed(db, path, location_id=shelves.a, **held)
    before = _everything(db, item_id)

    resp = _add(editor_client, db, monkeypatch, path, shelves.b, mode="wishlist")

    assert 'data-scan-status="duplicate"' in resp.text
    assert _everything(db, item_id) == before
    assert _last_log(db) == ("duplicate", "wishlist")


@by_title
@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_a_title_match_from_another_year_writes_nothing(
        fields, post, mode, editor_client, db, monkeypatch, shelves):
    """Marking the wrong film owned is worse than a duplicate card."""
    item_id = _insert_item(db, title="Held", publish_year=2021, owned=0, wishlisted=True,
                           location_id=shelves.a, **fields)
    db.commit()
    before = _everything(db, item_id)

    resp = post(editor_client, monkeypatch, 1984, shelves.b, mode)

    assert 'data-scan-status="duplicate"' in resp.text
    assert _last_log(db) == ("duplicate", mode)
    assert _everything(db, item_id) == before
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1


@by_title
@pytest.mark.parametrize("held,added", [(None, 2021), (2021, None)], ids=["held-blank", "added-blank"])
def test_a_missing_year_contradicts_nothing(
        fields, post, held, added, editor_client, db, monkeypatch, shelves):
    item_id = _insert_item(db, title="Held", publish_year=held, owned=0, wishlisted=True, **fields)
    db.commit()

    resp = post(editor_client, monkeypatch, added, shelves.b)

    assert 'data-scan-status="promoted"' in resp.text
    assert _state(db, item_id) == (1, False, shelves.b, [shelves.b])


@by_title
@pytest.mark.parametrize("others,bought", [
    ([(1984, True)], True),                 # another year is owned: not this one
    ([(None, True)], True),                 # an undated one is owned: the exact year wins
    ([(1984, True), (2021, True)], False),  # this year is owned as well
], ids=["other-year-owned", "undated-owned", "same-year-owned"])
def test_of_several_title_matches_the_same_year_answers(
        fields, post, others, bought, editor_client, db, monkeypatch, shelves):
    # The wish goes in the middle, so neither the first nor the last id is the answer.
    first, *rest = others
    _insert_item(db, title="Held", publish_year=first[0], owned=first[1], **fields)
    wish = _insert_item(db, title="Held", publish_year=2021, owned=0, wishlisted=True, **fields)
    for year, owned in rest:
        _insert_item(db, title="Held", publish_year=year, owned=owned, **fields)
    db.commit()
    before = _everything(db, wish)

    post(editor_client, monkeypatch, 2021, shelves.b)

    if bought:
        assert _state(db, wish) == (1, False, shelves.b, [shelves.b])
    else:
        assert _everything(db, wish) == before
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 2 + len(rest)


def test_a_wish_filed_during_a_book_lookup_is_bought_once(editor_client, db, monkeypatch, shelves):
    """The losing add finds the rival's wish, buys it, and files nothing of its own."""
    from app.database import get_db

    promoted = []
    real = item_write.promote_wishlisted

    def _counted(*args, **kwargs):
        promoted.append(real(*args, **kwargs))
        return promoted[-1]

    async def _lookup(isbn13, hc_token, client, *, google_api_key=None):
        with get_db() as rival:  # its own connection: this is another thread (G223)
            item_write.insert_item(rival, title="Rival", isbn=isbn13, media_type="book",
                                   source="test", owned=0, wishlisted=True)
        meta = {"title": "Provider Spelling"}
        return meta, "openlibrary", {}, provider_result.found("openlibrary", meta)

    monkeypatch.setattr(items_common, "_lookup_metadata", _lookup)
    monkeypatch.setattr(item_write, "promote_wishlisted", _counted)

    resp = _post_book_result(editor_client, shelves.b, "add")

    assert 'data-scan-status="promoted"' in resp.text
    ((item_id, title),) = [tuple(r) for r in db.execute("SELECT id, title FROM items")]
    assert title == "Rival" and promoted == [True]
    assert _state(db, item_id) == (1, False, shelves.b, [shelves.b])


def test_a_book_result_with_a_deleted_shelf_buys_nothing(editor_client, db, shelves):
    """This route checks the shelf before it answers, and still refuses."""
    item_id = _insert_item(db, title="Held", isbn=ISBN, owned=0, wishlisted=True)
    db.execute("DELETE FROM locations WHERE id = ?", (shelves.b,))
    db.commit()
    before = _everything(db, item_id)

    resp = _post_book_result(editor_client, shelves.b, "add")

    assert f"Location {shelves.b} not found" in resp.text
    assert _everything(db, item_id) == before


ACCEPTANCE = {
    "isbn scan": T1_PATHS["isbn-scan"],
    "book": T2_PATHS["book-title-search"],
    "game": T2_PATHS["game-title-search"],
    "dvd": T2_PATHS["dvd-title-search"],
}


@pytest.mark.parametrize("path", ACCEPTANCE.values(), ids=ACCEPTANCE.keys())
def test_adding_a_wishlisted_item_marks_it_owned(path, editor_client, db, monkeypatch):
    """The code review's acceptance test. The item keeps its place, and the card says so."""
    item_id = _seed(db, path, owned=0, wishlisted=True)

    resp = _add(editor_client, db, monkeypatch, path, None)

    assert 'data-scan-status="promoted"' in resp.text
    assert _state(db, item_id) == (1, False, None, [])


# ════════════════════════════════════════════════════════════════════════════
# T3 — magazines, and the music scan's release guard
# ════════════════════════════════════════════════════════════════════════════

from app.routers import music, periodicals  # noqa: E402
from app.services import periodical_records, periodical_scan  # noqa: E402
from tests.test_intake import _install_lock_probe  # noqa: E402

ISSUE_EAN, ISSUE_SUPPLEMENT = "9770161737008", "07"


def _post_issue_confirm(client, shelf, mode, supplement=ISSUE_SUPPLEMENT):
    return client.post("/api/periodicals/confirm", data=_on_shelf(
        {"raw_barcode": ISSUE_EAN + supplement, "publication_title": "Popular Science",
         "mode": mode}, shelf))


def _link_issue(db, item_id):
    publication_id = periodical_records.upsert_publication(db, title="Popular Science")
    periodical_records.link_issue(db, item_id=item_id, publication_id=publication_id,
                                  barcode_ean=ISSUE_EAN, barcode_supplement=ISSUE_SUPPLEMENT)


def _bind_release(db, item_id):
    db.execute("INSERT INTO music_releases (item_id, musicbrainz_release_id) VALUES (?, ?)",
               (item_id, MBID))


def _lost_release_race(monkeypatch):
    """The guard misses the release once, so the failed insert is what finds it."""
    _musicbrainz_knows_the_release(monkeypatch)
    real, calls = music._release_holder, []

    def _blind_first(db, release_id):
        calls.append(release_id)
        return None if len(calls) == 1 else real(db, release_id)

    monkeypatch.setattr(music, "_release_holder", _blind_first)


ISSUE = {"isbn": None, "media_type": "magazine"}
RECORD = {"isbn": None, "media_type": "cd"}  # no barcode, so only its release finds it

T3_PATHS: dict[str, AddPath] = {
    "magazine-scan": AddPath(ISSUE, _scan(ISSUE_EAN + ISSUE_SUPPLEMENT, "magazine"),
                             attach=_link_issue),
    "magazine-confirm": AddPath(ISSUE, _post_issue_confirm, attach=_link_issue),
    "music-scan-release": AddPath(RECORD, _post_music_pick, _musicbrainz_knows_the_release,
                                  _bind_release),
    "music-scan-release-lost-race": AddPath(RECORD, _post_music_pick, _lost_release_race,
                                            _bind_release),
}

# The scan of a trashed issue goes on to the confirm form instead.
T3_RESTORING = {name: path for name, path in T3_PATHS.items() if name != "magazine-scan"}
restoring = pytest.mark.parametrize("path", T3_RESTORING.values(), ids=T3_RESTORING.keys())


@restoring
@pytest.mark.parametrize("wished", [True, False], ids=["wished", "neither"])
def test_adding_a_trashed_unowned_item_makes_it_owned(
        path, wished, editor_client, db, monkeypatch, shelves):
    item_id = _seed(db, path, owned=0, wishlisted=wished, location_id=shelves.a)
    item_write.trash_item(db, item_id)
    db.commit()

    resp = _add(editor_client, db, monkeypatch, path, shelves.b)

    assert _state(db, item_id) == (1, False, shelves.b, [shelves.b])
    if path.post is _post_music_pick:
        # "Was on your wishlist" is only true of a wish.
        assert f'data-scan-status="{"promoted" if wished else "duplicate"}"' in resp.text
    else:
        assert f'data-scan-status="{"promoted" if wished else "restored"}"' in resp.text


@restoring
def test_adding_a_trashed_owned_item_only_restores_it(path, editor_client, db, monkeypatch, shelves):
    item_id = item_write.insert_item(
        db, title="Held", source="test", location_id=shelves.a, **path.fields)
    path.attach(db, item_id)
    copies = _everything(db, item_id)[1]
    item_write.trash_item(db, item_id)
    db.commit()

    _add(editor_client, db, monkeypatch, path, shelves.b)

    assert _state(db, item_id) == (1, False, shelves.a, [shelves.a])
    assert _everything(db, item_id)[1] == copies


@pytest.mark.parametrize("wished", [True, False], ids=["wished", "neither"])
def test_a_magazine_scan_says_already_held_only_when_nothing_was_bought(
        wished, editor_client, db, shelves):
    path = T3_PATHS["magazine-scan"]
    _seed(db, path, owned=0, wishlisted=wished)

    resp = path.post(editor_client, shelves.b, "add")

    assert f'data-scan-status="{"promoted" if wished else "duplicate"}"' in resp.text
    # Neither card prints the message today, so read what the route handed over.
    assert ("message" in resp.context) is not wished


def test_scanning_a_trashed_issue_still_asks_for_confirmation(
        editor_client, db, monkeypatch, shelves):
    async def _resolve(raw, client):
        return provider_result.no_match("issn")

    monkeypatch.setattr(periodical_scan, "resolve_barcode", _resolve)
    path = T3_PATHS["magazine-scan"]
    item_id = _seed(db, path, owned=0, wishlisted=True)
    item_write.trash_item(db, item_id)
    db.commit()
    before = _everything(db, item_id)

    resp = path.post(editor_client, shelves.b, "add")

    assert "/api/periodicals/confirm" in resp.text
    assert _everything(db, item_id) == before


@pytest.mark.parametrize("name", ["magazine-scan", "magazine-confirm"])
def test_a_magazine_guard_reads_under_the_write_lock(name, editor_client, db, monkeypatch, shelves):
    """G18: a rival must not be able to write between the read and the answer."""
    probes = []
    _install_lock_probe(monkeypatch, periodicals,
                        lambda sql: "FROM periodical_issues pi" in sql, probes)
    path = T3_PATHS[name]
    _seed(db, path, owned=0, wishlisted=True)

    path.post(editor_client, shelves.b, "add")

    # Only the guard's own read: a confirm reads the issue's publication too.
    assert probes and probes[0].startswith("locked"), probes


def test_confirming_one_issue_twice_makes_one_item(editor_client, db, shelves):
    for supplement, status in (("07", "added"), ("07", "duplicate"),
                               ("08", "added")):  # the last is another issue (G133)
        resp = _post_issue_confirm(editor_client, shelves.b, "add", supplement)
        assert f'data-scan-status="{status}"' in resp.text

    rows = db.execute("SELECT barcode_supplement FROM periodical_issues ORDER BY item_id").fetchall()
    assert [r[0] for r in rows] == ["07", "08"]
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 2
    assert db.execute("SELECT COUNT(*) FROM item_copies").fetchone()[0] == 2


NO_7 = {"issue_number": "7", "issue_date": "2025-07-01"}


def _wished_no_7(db, **barcode):
    item_id = _insert_item(db, title="Held", media_type="magazine", isbn=None, owned=0,
                           wishlisted=True)
    publication_id = periodical_records.upsert_publication(db, title="Popular Science")
    periodical_records.link_issue(
        db, item_id=item_id, publication_id=publication_id, **NO_7, **barcode)
    return item_id


def _confirm_08(client, shelf, status, **issue):
    """The id of the item that the card links to."""
    resp = client.post("/api/periodicals/confirm", data=_on_shelf(
        {"raw_barcode": ISSUE_EAN + "08", "publication_title": "Popular Science",
         "mode": "add", **issue}, shelf))
    assert f'data-scan-status="{status}"' in resp.text
    [item_id] = re.findall(r'href="/item/(\d+)"', resp.text)
    return int(item_id)


@pytest.mark.parametrize("trashed", [False, True], ids=["live", "trashed"])
@pytest.mark.parametrize("issue", [
    {"issue_number": "7", "issue_date": "2026-07-01"},
    {"issue_number": "8", "issue_date": "2025-07-01"},
], ids=["same-number", "same-date"])
def test_confirming_an_issue_does_not_buy_one_with_another_barcode(
        issue, trashed, editor_client, db, shelves):
    wish = _wished_no_7(db, barcode_ean=ISSUE_EAN, barcode_supplement="07")
    if trashed:
        item_write.trash_item(db, wish)
    db.commit()
    before = _everything(db, wish)

    added = _confirm_08(editor_client, shelves.b, "added", **issue)

    assert _everything(db, wish) == before
    filed = db.execute(
        "SELECT item_id FROM periodical_issues WHERE barcode_supplement = '08'").fetchone()
    assert filed["item_id"] == added
    assert _state(db, filed["item_id"]) == (1, False, shelves.b, [shelves.b])


@pytest.mark.parametrize("barcode", [
    {}, {"barcode_ean": ISSUE_EAN}, {"barcode_supplement": "07"},
], ids=["no-barcode", "no-add-on", "no-ean"])
@pytest.mark.parametrize("issue", [
    {"issue_number": "7"}, {"issue_date": "2025-07-01"}], ids=["number", "date"])
def test_an_issue_stored_without_a_full_barcode_is_still_bought(
        issue, barcode, editor_client, db, shelves):
    wish = _wished_no_7(db, **barcode)
    db.commit()

    if "issue_date" not in issue:
        # A number alone starts again each year, so the card asks first and writes nothing.
        before = _everything(db, wish)
        asked = editor_client.post("/api/periodicals/confirm", data=_on_shelf(
            {"raw_barcode": ISSUE_EAN + "08", "publication_title": "Popular Science",
             "mode": "add", **issue}, shelves.b))
        assert 'data-scan-status="periodical_confirm' in asked.text
        assert f'name="join" value="{wish}"' in asked.text
        assert _everything(db, wish) == before
        issue = {**issue, "join": str(wish)}
    assert _confirm_08(editor_client, shelves.b, "promoted", **issue) == wish

    assert _state(db, wish) == (1, False, shelves.b, [shelves.b])
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1


# ════════════════════════════════════════════════════════════════════════════
# T4 — photo intake
# ════════════════════════════════════════════════════════════════════════════

from app.services import isbn as isbn_svc  # noqa: E402
from app.services import openlibrary  # noqa: E402


def _photo(**book):
    """Confirm one photographed book, titled "Held" unless `book` says otherwise."""
    return lambda client, shelf, mode: client.post("/api/intake/confirm", json={
        "books": [{"title": "Held", **book}], "location_id": shelf, "owned": mode != "wishlist"})


def _photo_lookup_finds(isbn=None):
    """Both lookups answer; the title search returns a book with `isbn`."""
    def prepare(monkeypatch):
        async def _cascade(isbn13, hc_token, client, *, google_api_key=None):
            meta = {"title": "Held"}
            return meta, "openlibrary", {}, provider_result.found("openlibrary", meta)

        async def _search(title, author, client, *, lang="en"):
            return [{"title": title, "authors": "A. Author", "isbn": isbn}] if isbn else []

        monkeypatch.setattr(items_common, "_lookup_metadata", _cascade)
        monkeypatch.setattr(openlibrary, "search_by_title_author", _search)
    return prepare


def _blind_photo(sql_part, isbn=None):
    """The guard that should find the item misses it, so a later one does."""
    def prepare(monkeypatch):
        from app.routers import intake

        _photo_lookup_finds(isbn)(monkeypatch)
        _install_blind_once(monkeypatch, intake, lambda sql: sql_part in sql)
    return prepare


# Other authors, so only the ISBN can match.
BY_ISBN = {"isbn": ISBN, "authors": "S. Tored"}
BY_AUTHOR = {"isbn": None, "authors": "A. Author"}

T4_PATHS: dict[str, AddPath] = {
    "photo-isbn": AddPath(BY_ISBN, _photo(isbn=ISBN), _photo_lookup_finds()),
    "photo-title-and-authors": AddPath(BY_AUTHOR, _photo(authors="A. Author"),
                                       _photo_lookup_finds()),
    # The later guards, each reached with the one before it blinded.
    "photo-isbn-lost-race": AddPath(BY_ISBN, _photo(isbn=ISBN), _blind_photo(ISBN_GUARD)),
    "photo-title-re-check": AddPath(BY_AUTHOR, _photo(authors="A. Author"),
                                    _blind_photo("IFNULL(authors")),
    "photo-looked-up-isbn": AddPath(BY_ISBN, _photo(authors="A. Author"),
                                    _photo_lookup_finds(ISBN)),
    "photo-looked-up-isbn-lost-race": AddPath(BY_ISBN, _photo(authors="A. Author"),
                                              _blind_photo(ISBN_GUARD, ISBN)),
}

BOUGHT = "was on your wishlist, now marked owned"


@pytest.fixture
def photo_covers(monkeypatch):
    """The item ids a confirm hands to the cover queue."""
    from app.routers import intake

    handed = []

    async def _nothing():
        pass

    def _enrich(item_ids):
        handed.extend(item_ids)
        return _nothing()

    monkeypatch.delenv("SHELF_DISABLE_COVER_ENRICH", raising=False)
    monkeypatch.setattr(items_common, "_enrich_import_covers", _enrich)
    monkeypatch.setattr(intake.background, "spawn", lambda coro: coro.close())
    return handed


@pytest.mark.parametrize("path", T4_PATHS.values(), ids=T4_PATHS.keys())
def test_a_book_bought_from_a_photo_is_reported_as_skipped(
        path, editor_client, db, monkeypatch, shelves, photo_covers):
    _seed(db, path, owned=0, wishlisted=True)

    data = _add(editor_client, db, monkeypatch, path, shelves.b).json()

    assert data["added"] == []
    assert data["skipped"] == [{"title": "Held", "reason": BOUGHT}]
    assert photo_covers == []


@pytest.mark.parametrize("blind", [None, "IFNULL(authors"], ids=["title", "title-re-check"])
def test_a_photo_with_no_authors_read_buys_the_only_item_of_that_title(
        blind, editor_client, db, monkeypatch, shelves):
    prepare = _blind_photo(blind) if blind else _photo_lookup_finds()
    path = AddPath({"isbn": None, "authors": "A. Author"}, _photo(), prepare)
    item_id = _seed(db, path, owned=0, wishlisted=True, location_id=shelves.a)

    data = _add(editor_client, db, monkeypatch, path, shelves.b).json()

    assert data["skipped"] == [{"title": "Held", "reason": BOUGHT}]
    assert _state(db, item_id) == (1, False, shelves.b, [shelves.b])


@pytest.mark.parametrize("blind", [None, ISBN_GUARD], ids=["looked-up", "looked-up-lost-race"])
def test_a_looked_up_isbn_buys_nothing_for_a_photo_with_no_authors_read(
        blind, editor_client, db, monkeypatch, shelves):
    """The item has another title, so only what the search made of ours finds it."""
    prepare = _blind_photo(blind, ISBN) if blind else _photo_lookup_finds(ISBN)
    path = AddPath({**BY_ISBN, "title": "Stored Spelling"}, _photo(), prepare)
    item_id = _seed(db, path, owned=0, wishlisted=True, location_id=shelves.a)
    before = _everything(db, item_id)

    data = _add(editor_client, db, monkeypatch, path, shelves.b).json()

    assert data["skipped"] == [{"title": "Held", "reason": "ISBN already in library"}]
    assert data["to_check"] == []
    assert _everything(db, item_id) == before


def test_a_photo_matched_on_the_providers_title_buys_nothing(
        editor_client, db, monkeypatch, shelves):
    """The provider's title moved the target; the row's authors do not vouch for it."""
    from tests.test_intake import FILM_META, _set_provider_creds, _stub_tmdb

    _stub_tmdb(monkeypatch, provider_result.found("tmdb", FILM_META))
    _set_provider_creds(monkeypatch)
    path = AddPath({"title": FILM_META["title"], "isbn": None, "media_type": "dvd"},
                   _photo(title="MAD MAX FURY ROAD", authors="George Miller", media_type="dvd"))
    item_id = _seed(db, path, owned=0, wishlisted=True, location_id=shelves.a)
    before = _everything(db, item_id)

    data = _add(editor_client, db, monkeypatch, path, shelves.b).json()

    assert data["skipped"] == [{"title": FILM_META["title"], "reason": "already in library"}]
    assert _everything(db, item_id) == before


def test_a_printed_isbn_beats_a_title_match_in_a_photo(
        editor_client, db, monkeypatch, shelves):
    """The ISBN names the copy in the photo when its title fits, so another book
    of that title hides nothing. Only the ISBN finds "Held!"."""
    other = _insert_item(db, title="Held", isbn=None, owned=0, wishlisted=True)
    wish = _insert_item(db, title="Held!", isbn=ISBN, owned=0, wishlisted=True)
    db.commit()
    before = _everything(db, other)

    data = _photo(isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert data["skipped"] == [{"title": "Held", "reason": BOUGHT}]
    assert _state(db, wish) == (1, False, shelves.b, [shelves.b])
    assert _everything(db, other) == before


@pytest.mark.parametrize("printed", [{}, {"isbn": ISBN}], ids=["title", "owned-isbn"])
def test_a_photo_of_an_owned_edition_buys_no_other(printed, editor_client, db, shelves):
    """The wish has the lower id, so finding it first would buy it."""
    wish = _insert_item(db, title="Held", authors="A. Author", isbn=None, owned=0, wishlisted=True)
    _insert_item(db, title="Stored Spelling" if printed else "Held", authors="A. Author", isbn=ISBN)
    db.commit()
    before = _everything(db, wish)

    data = _photo(authors="A. Author", **printed)(editor_client, shelves.b, "add").json()

    assert data["skipped"] == [{"title": "Held", "reason": "already in library"}]
    assert _everything(db, wish) == before


OTHER_ISBN = "9780441172719"  # another edition than ISBN


def _photo_lookup_misses(monkeypatch, meanwhile=lambda conn: None):
    """No provider knows the book; `meanwhile` is what a rival commits during the lookup."""
    from app.database import get_db

    async def _cascade(isbn13, hc_token, client, *, google_api_key=None):
        with get_db() as conn:
            meanwhile(conn)
        return None, None, {}, provider_result.no_match("openlibrary")

    async def _search(title, author, client, *, lang="en"):
        return []

    monkeypatch.setattr(items_common, "_lookup_metadata", _cascade)
    monkeypatch.setattr(openlibrary, "search_by_title_author", _search)


def _wish_by_title(db, isbn):
    return _insert_item(db, title="Held", authors="A. Author", isbn=isbn, owned=0, wishlisted=True)


@pytest.mark.parametrize("late", [False, True], ids=["early", "lost-race"])
@pytest.mark.parametrize("stored,bought", [
    (OTHER_ISBN, False),
    (isbn_svc.canonical_isbn_pair(OTHER_ISBN)[1], False),
    (isbn_svc.canonical_isbn_pair(ISBN)[1], True),  # the same edition, written the old way
    ("not an isbn", True),
    (None, True),
], ids=["other", "other-isbn10", "same-isbn10", "invalid", "none"])
def test_a_printed_isbn_of_another_edition_leaves_the_wish(
        stored, bought, late, editor_client, db, monkeypatch, shelves):
    held = []
    _photo_lookup_misses(
        monkeypatch, lambda conn: held.append(_wish_by_title(conn, stored)) if late else None)
    if not late:
        held.append(_wish_by_title(db, stored))
        db.commit()

    data = _photo(authors="A. Author", isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert data["added"] == []
    assert data["skipped"] == [
        {"title": "Held", "reason": BOUGHT if bought else "already in library"}]
    assert _state(db, held[0]) == (
        (1, False, shelves.b, [shelves.b]) if bought else (0, True, None, []))


@pytest.mark.parametrize("owned", [True, False], ids=["owned", "wished"])
def test_a_printed_isbn_beats_a_title_match_that_arrives_during_the_lookup(
        owned, editor_client, db, monkeypatch, shelves):
    """Both holders are new, and the title's has no ISBN to say it is another edition."""
    held = {}

    def _rival(conn):
        held["title"] = _wish_by_title(conn, None)
        held["isbn"] = _insert_item(conn, title="Held!", isbn=ISBN, owned=int(owned),
                                    wishlisted=not owned)

    _photo_lookup_misses(monkeypatch, _rival)

    data = _photo(authors="A. Author", isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert data["added"] == []
    assert data["skipped"] == [{"title": "Held", "reason": "already in library" if owned else BOUGHT}]
    assert _state(db, held["title"]) == (0, True, None, [])
    assert _state(db, held["isbn"]) == (
        (1, False, None, []) if owned else (1, False, shelves.b, [shelves.b]))


# --- a printed ISBN that belongs to a wish for another book -----------------

VOLUME_ONE, VOLUME_TWO = "Saga: Volume One", "Saga: Volume Two"


class Look(NamedTuple):
    """One place that asks who holds a printed ISBN, and how to get there.

    `found_by`  the lookup that knows the book: "printed", or None when none does.
    `blinded`   which looks before it miss the wish. `reads` counts them all.
    """

    found_by: str | None
    blinded: tuple[int, ...]
    reads: int


FIRST_LOOK = Look(None, (), 1)
LOOKS = {
    "first-look": FIRST_LOOK,
    "printed-re-check": Look("printed", (), 2),
    "printed-lost-race": Look("printed", (2,), 3),
    "weak-re-check": Look(None, (), 2),
    "weak-by-isbn": Look(None, (2,), 3),
    "weak-lost-race": Look(None, (2, 3), 4),
}
each_look = pytest.mark.parametrize("look", LOOKS.values(), ids=LOOKS.keys())


def _volume_two(db, **columns):
    return _insert_item(db, **{"title": "Saga", "subtitle": "Volume Two", "isbn": ISBN,
                               "authors": "S. Tored", **WISH, **columns})


def _count_lookups(monkeypatch):
    """The lookups that ran. A raise would not do: the route survives a failed one."""
    calls = []

    async def _cascade(isbn13, hc_token, client, *, google_api_key=None):
        calls.append(isbn13)
        return None, None, {}, provider_result.no_match("openlibrary")

    async def _search(title, author, client, *, lang="en"):
        calls.append(title)
        return []

    monkeypatch.setattr(items_common, "_lookup_metadata", _cascade)
    monkeypatch.setattr(openlibrary, "search_by_title_author", _search)
    return calls


def _reads_of_the_isbn(monkeypatch, blinded):
    """Every look for the ISBN's holder; those numbered in `blinded` find nothing."""
    from app.routers import intake
    from tests import test_intake

    reads = []

    def _count_only(sql):
        if ISBN_GUARD in sql:
            reads.append(sql)
        return False

    for number in blinded:
        _install_blind_once(monkeypatch, intake,
                            lambda sql, n=number: ISBN_GUARD in sql and len(reads) == n)
    # Installed last, so it sees a read before the blinds do.
    test_intake._install_blind_once(monkeypatch, intake, _count_only)
    return reads


def _arrange(db, monkeypatch, look, shelf, *, found=VOLUME_ONE, looked_up=None, **columns):
    """File the wish: now for the first look, else during the lookup. It is for
    volume two unless `columns` say otherwise. `found` is the title that a lookup
    which knows the book gives, and `looked_up` its author.

    Returns its id, in a list that stays empty until then; the lookups that ran,
    counted for the first look only, which allows none; and the ISBN reads.
    """
    wish = []

    def _file(conn):
        wish.append(_volume_two(conn, location_id=shelf, **columns))

    if look is FIRST_LOOK:
        _file(db)
        lookups = _count_lookups(monkeypatch)
    elif look.found_by:
        lookups = []
        _photo_lookups(monkeypatch, look.found_by, looked_up, _file, title=found)
    else:
        lookups = []
        _photo_lookup_misses(monkeypatch, _file)
    db.commit()
    return wish, lookups, _reads_of_the_isbn(monkeypatch, look.blinded)


@each_look
@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_a_printed_isbn_of_a_wish_with_another_title_leaves_the_row_to_check(
        mode, look, editor_client, db, monkeypatch, shelves, photo_covers):
    wish, lookups, reads = _arrange(db, monkeypatch, look, shelves.a)

    data = _photo(title=VOLUME_ONE, authors="A. Author", isbn=ISBN)(
        editor_client, shelves.b, mode).json()

    assert _state(db, wish[0]) == (0, True, shelves.a, [])
    assert data == {"ok": True, "added": [], "skipped": [], "to_check": [
        {"row": 0, "title": VOLUME_ONE, "wish": {"id": wish[0], "title": VOLUME_TWO}}]}
    assert _count(db) == 1
    assert photo_covers == []
    assert lookups == []
    assert len(reads) == look.reads


TOWERS = "The Lord of the Rings: The Two Towers"
KING = "The Lord of the Rings: The Return of the King"
KING_STORED = {"title": "The Lord of the Rings", "subtitle": "The Return of the King"}


@pytest.mark.parametrize("read,stored,named", [
    (VOLUME_ONE, {}, VOLUME_TWO),
    (VOLUME_ONE, {"title": "Stored Spelling", "subtitle": None}, "Stored Spelling"),
    (TOWERS, KING_STORED, KING),
    (TOWERS, {"title": KING, "subtitle": None}, KING),
], ids=["another-volume", "another-title", "another-subtitle", "another-subtitle-in-the-title"])
def test_a_row_to_check_changes_nothing_of_the_wish(
        read, stored, named, editor_client, db, shelves):
    wish = _volume_two(db, location_id=shelves.a, **stored)
    db.commit()
    before = _everything(db, wish)

    data = _photo(title=read, isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert [row["wish"] for row in data["to_check"]] == [{"id": wish, "title": named}]
    assert _everything(db, wish) == before


@each_look
def test_a_book_found_by_its_title_answers_before_the_other_wish(
        look, editor_client, db, monkeypatch, shelves):
    """The row has no author, so only without the printed ISBN does the title
    alone find a book stored under another one."""
    owned = _insert_item(db, title=VOLUME_ONE, authors="A. Author", isbn=OTHER_ISBN)
    wish, lookups, reads = _arrange(db, monkeypatch, look, shelves.a)

    data = _photo(title=VOLUME_ONE, isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert data == {"ok": True, "added": [], "to_check": [], "skipped": [
        {"title": VOLUME_ONE, "reason": "already in library"}]}
    assert _state(db, wish[0]) == (0, True, shelves.a, [])
    assert _state(db, owned) == (1, False, None, [])
    assert lookups == []
    assert len(reads) == look.reads


@pytest.mark.parametrize("stored", [None, OTHER_ISBN], ids=["no-isbn", "other-isbn"])
def test_a_wish_with_the_rows_title_is_bought_before_the_other_wish(
        stored, editor_client, db, monkeypatch, shelves):
    two = _volume_two(db, location_id=shelves.a)
    one = _insert_item(db, title=VOLUME_ONE, authors="A. Author", isbn=stored, **WISH)
    db.commit()
    before = _everything(db, two)
    lookups = _count_lookups(monkeypatch)

    data = _photo(title=VOLUME_ONE, authors="A. Author", isbn=ISBN)(
        editor_client, shelves.b, "add").json()

    assert data["skipped"] == [{"title": VOLUME_ONE, "reason": BOUGHT}]
    assert (data["added"], data["to_check"], lookups) == ([], [], [])
    assert _state(db, one) == (1, False, shelves.b, [shelves.b])
    assert _everything(db, two) == before


@pytest.mark.parametrize("read,stored", [
    (VOLUME_TWO, {}),
    ("Saga", {}),
    ("The Lord of the Rings", KING_STORED),
    ("Sapiens: A Brief History", {"title": "Sapiens", "subtitle": "A Brief History of Humankind"}),
    ("Held", {"title": "Held!", "subtitle": None}),
    ("Outliers: The Story of Success",
     {"title": "Outliers", "subtitle": None, "authors": "A. Author"}),
    ("Held", {"title": "Stored Spelling", "subtitle": None, "media_type": "dvd"}),
], ids=["volume", "no-subtitle-read", "no-book-name-read", "short-subtitle", "spelling", "no-subtitle-stored", "not-a-book"])
def test_a_printed_isbn_buys_the_wish_that_the_title_fits(
        read, stored, editor_client, db, monkeypatch, shelves):
    """Only the ISBN finds it: the authors differ, or for *Outliers* the stored
    title is shorter. A film's title is not compared."""
    wish = _volume_two(db, **stored)
    db.commit()
    lookups = _count_lookups(monkeypatch)

    data = _photo(title=read, authors="A. Author", isbn=ISBN,
                  media_type=stored.get("media_type", "book"))(
        editor_client, shelves.b, "add").json()

    assert [s["reason"] for s in data["skipped"]] == [BOUGHT]
    assert (data["added"], data["to_check"], lookups) == ([], [], [])
    assert _state(db, wish) == (1, False, shelves.b, [shelves.b])


ATREIDES = "Dune: House Atreides"
HERBERT = "Frank Herbert"
SON = "Brian Herbert, Kevin J. Anderson"
DUNE = {"title": "Dune", "subtitle": None, "authors": HERBERT}


@each_look
@pytest.mark.parametrize("authors,series,looked_up", [
    (None, "Dune", HERBERT),
    (HERBERT, "Dune Chronicles", None),
    (SON, None, HERBERT),
], ids=["named-like-the-series", "starts-the-series", "another-author"])
def test_a_longer_title_leaves_a_wish_that_may_be_another_book(
        authors, series, looked_up, look, editor_client, db, monkeypatch, shelves, photo_covers):
    """The lookup used the doubted ISBN, so the author it found decides nothing."""
    wish, lookups, reads = _arrange(db, monkeypatch, look, shelves.a, found="Dune",
                                    looked_up=looked_up, **DUNE, series_name=series)
    before = _everything(db, wish[0]) if wish else None

    data = _photo(title=ATREIDES, authors=authors, isbn=ISBN)(
        editor_client, shelves.b, "add").json()

    assert data == {"ok": True, "added": [], "skipped": [], "to_check": [
        {"row": 0, "title": ATREIDES, "wish": {"id": wish[0], "title": "Dune"}}]}
    assert _state(db, wish[0]) == (0, True, shelves.a, [])
    assert before in (None, _everything(db, wish[0]))
    assert _count(db) == 1
    assert photo_covers == []
    assert lookups == []
    assert len(reads) == look.reads


ONE_PIECE = {"title": "One Piece", "subtitle": "Volume Two", "authors": "Eiichiro Oda",
             "series_name": "One Piece"}
BUGGY = "One Piece: Volume Two: Buggy the Clown"


@pytest.mark.parametrize("read,authors,stored,named", [
    (ATREIDES, SON, {**DUNE, "subtitle": "A Novel"}, "Dune: A Novel"),
    (ATREIDES, None, {**DUNE, "subtitle": "A Novel", "series_name": "Dune"}, "Dune: A Novel"),
    (BUGGY, "S. Else", ONE_PIECE, "One Piece: Volume Two"),
    (BUGGY, None, {**ONE_PIECE, "subtitle": None}, "One Piece"),
    (f"{ATREIDES}, 2nd Edition", None,
     {**DUNE, "subtitle": "2nd Edition", "series_name": "Dune Chronicles"}, "Dune: 2nd Edition"),
], ids=["a-novel", "a-novel-in-a-series", "one-volume-another-author", "volume-not-stored",
        "one-edition-number"])
def test_a_longer_title_is_compared_with_the_whole_wish(
        read, authors, stored, named, editor_client, db, shelves):
    wish = _volume_two(db, location_id=shelves.a, **stored)
    db.commit()
    before = _everything(db, wish)

    data = _photo(title=read, authors=authors, isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert [row["wish"] for row in data["to_check"]] == [{"id": wish, "title": named}]
    assert _everything(db, wish) == before


OUTLIERS = {"title": "Outliers", "subtitle": None, "authors": "Malcolm Gladwell"}
SUCCESS = "Outliers: The Story of Success"
IN_CHRONICLES = {**DUNE, "series_name": "Dune Chronicles"}
MISTBORN = {"title": "Mistborn", "subtitle": None, "authors": "Brandon Sanderson",
            "series_name": "Mistborn"}


@pytest.mark.parametrize("read,authors,stored", [
    (SUCCESS, "Malcolm Gladwell", OUTLIERS),
    (SUCCESS, "M. Gladwell", OUTLIERS),
    (SUCCESS, None, OUTLIERS),
    (SUCCESS, "Malcolm Gladwell", {**OUTLIERS, "authors": None}),
    ("Dune: Deluxe Edition", SON, IN_CHRONICLES),
    ("Dune: A Novel", SON, IN_CHRONICLES),
    ("Dune: Dune Chronicles, Book 1", SON, IN_CHRONICLES),
    ("Dune: Second Edition", SON, IN_CHRONICLES),
    ("Dune: Dune Chronicles, Book the First", SON, IN_CHRONICLES),
    ("Dune: Book the First", SON, DUNE),
    ("Mistborn: Book the First", "Brandon Sanderson", MISTBORN),
    ("Dune", SON, DUNE),
    ("Dune", SON, {**DUNE, "subtitle": "House Atreides", "series_name": "Dune"}),
    (ATREIDES, SON, {**DUNE, "subtitle": "House Atreides", "series_name": "Dune"}),
    (BUGGY, "Eiichiro Oda", ONE_PIECE),
], ids=["same-author", "initial", "no-author-read", "no-author-stored", "edition", "a-novel",
        "place-in-the-series", "edition-in-words", "place-in-words", "volume-in-words", "volume-in-words-in-a-series", "same-title",
        "shorter-title", "same-subtitle", "same-volume"])
def test_a_printed_isbn_still_buys_a_wish_that_may_be_the_book(
        read, authors, stored, editor_client, db, monkeypatch, shelves):
    wish = _volume_two(db, **stored)
    db.commit()
    lookups = _count_lookups(monkeypatch)

    data = _photo(title=read, authors=authors, isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert [s["reason"] for s in data["skipped"]] == [BOUGHT]
    assert (data["added"], data["to_check"], lookups) == ([], [], [])
    assert _state(db, wish) == (1, False, shelves.b, [shelves.b])


BRACKETED = "Dune (House Atreides)"


@pytest.mark.parametrize("read,authors,series", [
    (BRACKETED, None, "Dune"), (BRACKETED, SON, None), ("Dune [House Atreides]", SON, None),
    (f"{BRACKETED} (Hardcover)", SON, None),
    (BRACKETED, None, None), (BRACKETED, HERBERT, None)],
    ids=["named-like-the-series", "another-author", "square", "with-a-format",
         "no-author-read", "same-author"])
def test_a_book_named_in_brackets_leaves_the_wish(read, authors, series, editor_client, db, shelves):
    wish = _volume_two(db, **DUNE, series_name=series)
    db.commit()
    before = _everything(db, wish)

    data = _photo(title=read, authors=authors, isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert [row["wish"] for row in data["to_check"]] == [{"id": wish, "title": "Dune"}]
    assert _everything(db, wish) == before


@pytest.mark.parametrize("words", ["Hardcover", "Paperback", "Deluxe Edition", "2nd ed.", "Illustrated",
                                   "Taschenbuch", "2. Auflage"])
def test_a_bracket_that_only_names_an_edition_buys_the_wish(words, editor_client, db, shelves):
    wish = _volume_two(db, **IN_CHRONICLES)
    db.commit()

    data = _photo(title=f"Dune ({words})", authors=SON, isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert ([s["reason"] for s in data["skipped"]], data["to_check"]) == ([BOUGHT], [])
    assert _state(db, wish) == (1, False, shelves.b, [shelves.b])


def test_an_owned_book_with_the_longer_title_answers_before_the_wish(
        editor_client, db, monkeypatch, shelves):
    wish = _volume_two(db, location_id=shelves.a, **DUNE, series_name="Dune")
    owned = _insert_item(db, title=ATREIDES, authors=SON, isbn=OTHER_ISBN)
    db.commit()
    before = _everything(db, wish), _everything(db, owned)
    lookups = _count_lookups(monkeypatch)

    data = _photo(title=ATREIDES, authors="Brian Herbert", isbn=ISBN)(
        editor_client, shelves.b, "add").json()

    assert data == {"ok": True, "added": [], "to_check": [], "skipped": [
        {"title": ATREIDES, "reason": "already in library"}]}
    assert (_everything(db, wish), _everything(db, owned)) == before
    assert lookups == []


@pytest.mark.parametrize("state", [
    {"owned": 1, "wishlisted": False}, {"owned": 0, "wishlisted": False}], ids=["owned", "neither"])
def test_a_printed_isbn_of_an_item_that_is_no_wish_still_skips_the_row(
        state, editor_client, db, shelves):
    held = _volume_two(db, **state)
    db.commit()
    before = _everything(db, held)

    data = _photo(title=VOLUME_ONE, authors="A. Author", isbn=ISBN)(
        editor_client, shelves.b, "add").json()

    assert data == {"ok": True, "added": [], "to_check": [], "skipped": [
        {"title": VOLUME_ONE, "reason": "ISBN already in library"}]}
    assert _everything(db, held) == before


def test_a_row_to_check_is_named_by_its_place_in_the_request(
        editor_client, db, monkeypatch, shelves, photo_covers):
    """A blank row counts, and two rows can have one title."""
    wish = _volume_two(db)
    db.commit()
    _count_lookups(monkeypatch)

    data = editor_client.post("/api/intake/confirm", json={"location_id": shelves.b, "books": [
        {"title": ""},
        {"title": VOLUME_ONE, "authors": "A. Author", "isbn": ISBN},
        {"title": VOLUME_ONE, "authors": "B. Writer"}]}).json()

    assert data["to_check"] == [
        {"row": 1, "title": VOLUME_ONE, "wish": {"id": wish, "title": VOLUME_TWO}}]
    assert data["skipped"] == []
    [added] = data["added"]
    assert photo_covers == [added["id"]]
    assert db.execute("SELECT authors, isbn FROM items WHERE id = ?",
                      (added["id"],)).fetchone()[:] == ("B. Writer", None)


def _trashed_wish(db, shelf):
    item_id = _insert_item(db, title="Stored Spelling", isbn=ISBN, owned=0, wishlisted=True,
                           location_id=shelf)
    item_write.trash_item(db, item_id)
    db.commit()
    return item_id


@pytest.mark.parametrize("book,looked_up", [
    ({"isbn": ISBN}, None), ({"authors": "A. Author"}, ISBN)], ids=["printed", "looked-up"])
def test_a_photo_brings_a_trashed_wish_back_on_the_chosen_shelf(
        book, looked_up, editor_client, db, monkeypatch, shelves):
    item_id = _trashed_wish(db, shelves.a)
    path = AddPath({}, _photo(**book), _photo_lookup_finds(looked_up))

    data = _add(editor_client, db, monkeypatch, path, shelves.b).json()

    assert [(a["id"], a["restored"]) for a in data["added"]] == [(item_id, True)]
    assert _state(db, item_id) == (1, False, shelves.b, [shelves.b])


def test_a_photo_title_alone_leaves_a_wish_in_trash(
        editor_client, db, monkeypatch, shelves, photo_covers):
    item_id = _trashed_wish(db, shelves.a)
    before = _everything(db, item_id)
    path = AddPath({}, _photo(), _photo_lookup_finds(ISBN))

    data = _add(editor_client, db, monkeypatch, path, shelves.b).json()

    assert data["added"] == []
    assert [s["title"] for s in data["skipped"]] == ["Held"]
    assert "Trash" in data["skipped"][0]["reason"]
    assert _everything(db, item_id) == before
    assert photo_covers == []


@pytest.mark.parametrize("trashed", [False, True], ids=["live", "trashed"])
@pytest.mark.parametrize("printed,found", [
    ("Held", "Held: Part Two"), ("Идиот 1", "Война 1"),
    ("三体 \u0661\u2013\u0662", "三体 12")], ids=["sequel", "same-number", "joined-number"])
def test_a_lookup_that_finds_another_book_by_the_author_adds_the_photographed_one(
        printed, found, trashed, editor_client, db, monkeypatch, shelves):
    """The search can rank a wished book by the same author first. Its answer
    names another title, so it says nothing about the book in the photo."""
    async def _search(title, author, client, *, lang="en"):
        return [{"title": found, "authors": "A. Author", "isbn": ISBN}]

    monkeypatch.setattr(openlibrary, "search_by_title_author", _search)
    wished = _insert_item(db, title=found, authors="A. Author", isbn=ISBN, owned=0,
                          wishlisted=True, location_id=shelves.a)
    if trashed:
        item_write.trash_item(db, wished)
    db.commit()
    before = _everything(db, wished)

    data = _photo(title=printed, authors="A. Author")(editor_client, shelves.b, "add").json()

    assert data["skipped"] == []
    assert [(a["title"], a["lookup"]) for a in data["added"]] == [(printed, "declined")]
    added = db.execute("SELECT title, isbn, owned FROM items WHERE id = ?",
                       (data["added"][0]["id"],)).fetchone()
    assert tuple(added) == (printed, None, 1)
    assert _everything(db, wished) == before


# --- a book the library holds, recognised by one author or by none ----------

from app.services import tags as tags_svc  # noqa: E402

BOTH = "Terry Pratchett, Neil Gaiman"
each_lookup = pytest.mark.parametrize("found_by", ["printed", "search"])
early_or_late = pytest.mark.parametrize("late", [False, True], ids=["early", "lost-race"])


def _photo_lookups(monkeypatch, found_by, authors, meanwhile=lambda conn: None, title="Held"):
    """One lookup knows the book, by `authors`: the printed ISBN's, or after its
    miss the title search. `meanwhile` is what a rival commits during the first."""
    from app.database import get_db

    pending = [meanwhile]
    meta = {"title": title, "authors": authors}

    def _rival():
        while pending:
            with get_db() as conn:
                pending.pop()(conn)

    async def _cascade(isbn13, hc_token, client, *, google_api_key=None):
        _rival()
        if found_by == "printed":
            return dict(meta), "openlibrary", {}, provider_result.found("openlibrary", meta)
        return None, None, {}, provider_result.no_match("openlibrary")

    async def _search(title, author, client, *, lang="en"):
        _rival()
        return [{**meta, "isbn": None}] if found_by == "search" else []

    monkeypatch.setattr(items_common, "_lookup_metadata", _cascade)
    monkeypatch.setattr(openlibrary, "search_by_title_author", _search)


def _hold(db, monkeypatch, late, found_by, looked_up, *items, title="Held"):
    """Put `items` in the library now, or during the lookup; their ids, in a
    list that stays empty until then."""
    ids = []

    def _write(conn):
        ids.extend(_insert_item(conn, **{"title": title, "isbn": None, **i}) for i in items)

    _photo_lookups(monkeypatch, found_by, looked_up, _write if late else lambda conn: None, title)
    if not late:
        _write(db)
        db.commit()
    return ids


WISH = {"owned": 0, "wishlisted": True}


def _count(db):
    return db.execute("SELECT COUNT(*) FROM items").fetchone()[0]


@each_lookup
@early_or_late
@pytest.mark.parametrize("state", [WISH, {}], ids=["wished", "owned"])
@pytest.mark.parametrize("stored", [None, ISBN, OTHER_ISBN], ids=["no-isbn", "same", "other"])
@pytest.mark.parametrize("read", [
    "Terry Pratchett", "Neil Gaiman", "N. Gaiman", "Neil Gaiman, Terry Pratchett", None,
], ids=["first", "second", "initial", "reversed", "none"])
def test_a_photo_finds_a_held_book_by_any_author_or_by_none(
        read, stored, state, late, found_by, editor_client, db, monkeypatch, shelves):
    """One item afterwards. A wish is bought, unless it is another edition."""
    ids = _hold(db, monkeypatch, late, found_by, BOTH, {"authors": BOTH, "isbn": stored, **state})

    data = _photo(authors=read, isbn=ISBN)(editor_client, shelves.b, "add").json()

    bought = bool(state) and stored != OTHER_ISBN
    assert data["added"] == []
    assert [s["reason"] for s in data["skipped"]] == [BOUGHT if bought else "already in library"]
    assert _count(db) == 1
    assert _state(db, ids[0]) == (
        (1, False, shelves.b, [shelves.b]) if bought else (0 if state else 1, bool(state), None, []))


@early_or_late
@pytest.mark.parametrize("looked_up", [None, "A. Author", "C. Other"])
def test_a_photo_without_an_author_buys_neither_of_two_books_with_its_title(
        looked_up, late, editor_client, db, monkeypatch, shelves):
    ids = _hold(db, monkeypatch, late, "search", looked_up,
                {"authors": "A. Author", **WISH}, {"authors": "B. Writer", **WISH})

    data = _photo()(editor_client, shelves.b, "add").json()

    assert data["skipped"] == [{"title": "Held", "reason": "already in library"}]
    assert _count(db) == 2
    assert [_state(db, i) for i in ids] == [(0, True, None, [])] * 2


@each_lookup
@early_or_late
def test_the_lookups_author_does_not_hide_the_only_item_of_that_title(
        late, found_by, editor_client, db, monkeypatch, shelves):
    """The author is a guess, so the answer must not depend on when the item came."""
    held = _hold(db, monkeypatch, late, found_by, "C. Other", {"authors": "A. Author", **WISH})

    data = _photo(isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert data["skipped"] == [{"title": "Held", "reason": BOUGHT}]
    assert _count(db) == 1
    assert _state(db, held[0]) == (1, False, shelves.b, [shelves.b])


@early_or_late
def test_the_same_signs_for_an_author_are_not_the_same_author(
        late, editor_client, db, monkeypatch, shelves):
    """Only signs is no author, so the title alone decides, and two items have it."""
    ids = _hold(db, monkeypatch, late, "search", None,
                {"authors": "---", **WISH}, {"authors": "B. Writer", **WISH})

    data = _photo(authors="---")(editor_client, shelves.b, "add").json()

    assert data["skipped"] == [{"title": "Held", "reason": "already in library"}]
    assert [_state(db, i) for i in ids] == [(0, True, None, [])] * 2


@each_lookup
@early_or_late
@pytest.mark.parametrize("wish_by,added", [("B. Writer", 1), ("A. Author", 0)],
                         ids=["another-author", "same-author"])
def test_the_lookups_author_says_whose_book_an_authorless_photo_shows(
        wish_by, added, late, found_by, editor_client, db, monkeypatch, shelves):
    """The wish has another ISBN: another edition of this book, or another book."""
    held = _hold(db, monkeypatch, late, found_by, "A. Author",
                    {"authors": wish_by, "isbn": OTHER_ISBN, **WISH})

    data = _photo(isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert (len(data["added"]), len(data["skipped"])) == (added, 1 - added)
    assert _state(db, held[0]) == (0, True, None, [])
    assert _count(db) == 1 + added


@early_or_late
def test_an_owned_copy_by_both_authors_protects_a_wish_by_one(
        late, editor_client, db, monkeypatch, shelves):
    """The wish has the lower id and the row's exact author text."""
    held = _hold(db, monkeypatch, late, "search", None,
                    {"authors": "Neil Gaiman", **WISH}, {"authors": BOTH})

    data = _photo(authors="Neil Gaiman")(editor_client, shelves.b, "add").json()

    assert data["skipped"] == [{"title": "Held", "reason": "already in library"}]
    assert _state(db, held[0]) == (0, True, None, [])


def test_the_exact_author_text_is_answered_before_a_shared_author(
        editor_client, db, monkeypatch, shelves):
    first, exact = _hold(db, monkeypatch, False, "search", None,
                         {"authors": BOTH, **WISH}, {"authors": "neil gaiman", **WISH})

    _photo(authors="Neil Gaiman")(editor_client, shelves.b, "add")

    assert _state(db, first) == (0, True, None, [])
    assert _state(db, exact) == (1, False, shelves.b, [shelves.b])


@early_or_late
def test_a_photo_of_another_authors_book_with_the_title_is_added(
        late, editor_client, db, monkeypatch, shelves):
    held = _hold(db, monkeypatch, late, "search", None, {"authors": "B. Writer", **WISH})

    data = _photo(authors="A. Author")(editor_client, shelves.b, "add").json()

    assert len(data["added"]) == 1
    assert _state(db, held[0]) == (0, True, None, [])


def test_a_stored_role_does_not_hide_the_author(editor_client, db, monkeypatch, shelves):
    held = _hold(db, monkeypatch, False, "search", None,
                    {"authors": "Cixin Liu, Ken Liu - translator", **WISH})

    _photo(authors="K. Liu")(editor_client, shelves.b, "add")

    assert _count(db) == 1
    assert _state(db, held[0]) == (1, False, shelves.b, [shelves.b])


@pytest.mark.parametrize("rivals,bought", [(0, True), (1, False)], ids=["only-one", "one-of-two"])
@pytest.mark.parametrize("stored", [None, " ", "---"])
def test_an_item_without_an_author_is_found_by_its_title(
        stored, rivals, bought, editor_client, db, monkeypatch, shelves):
    wish = _hold(db, monkeypatch, False, "search", None, {"authors": stored, **WISH},
                 *[{"authors": "B. Writer"}] * rivals)[0]

    data = _photo(authors="A. Author")(editor_client, shelves.b, "add").json()

    assert data["skipped"] == [
        {"title": "Held", "reason": BOUGHT if bought else "already in library"}]
    assert _state(db, wish)[:2] == ((1, False) if bought else (0, True))


@pytest.mark.parametrize("looked_up", [None, "A. Author"], ids=["no-author", "stored-author"])
def test_a_photo_without_an_author_confirmed_twice_is_one_book(
        looked_up, editor_client, db, monkeypatch, shelves):
    _photo_lookups(monkeypatch, "search", looked_up)

    first, second = (_photo()(editor_client, None, "add").json() for _ in range(2))

    assert len(first["added"]) == 1
    assert second["skipped"] == [{"title": "Held", "reason": "already in library"}]
    assert tuple(db.execute("SELECT authors FROM items").fetchone()) == (looked_up,)


@pytest.mark.parametrize("media_type", ["dvd", "video_game"])
@pytest.mark.parametrize("stored,items", [(None, 1), ("A. Author", 2)])
def test_a_disc_or_game_still_needs_the_same_author_text(
        stored, items, media_type, editor_client, db, shelves):
    """Its year or platform is not on the row, so a title alone must not buy."""
    wish = _insert_item(db, title="Held", isbn=None, media_type=media_type, authors=stored, **WISH)
    db.commit()

    _photo(media_type=media_type)(editor_client, shelves.b, "add")

    assert _count(db) == items
    assert _state(db, wish) == (0, True, None, [])


def test_a_films_director_from_the_provider_finds_no_item(
        editor_client, db, monkeypatch, shelves):
    from tests.test_intake import FILM_META, _set_provider_creds, _stub_tmdb

    read = "MAD MAX FURY ROAD"
    _stub_tmdb(monkeypatch, provider_result.found(
        "tmdb", {**FILM_META, "authors": "George Miller", "cover_url": None}))
    _set_provider_creds(monkeypatch)
    wish = _insert_item(db, title=read, isbn=None, media_type="dvd", authors="George Miller", **WISH)
    db.commit()

    data = _photo(title=read, media_type="dvd")(editor_client, shelves.b, "add").json()

    assert len(data["added"]) == 1
    assert _state(db, wish) == (0, True, None, [])


BOARD_BOOK = "Goodnight Moon (Board Book)"
MOON = "Goodnight Moon"
BROWN = "Margaret Wise Brown"


@early_or_late
@pytest.mark.parametrize("state", [WISH, {}], ids=["wished", "owned"])
@pytest.mark.parametrize("read", [BROWN, None], ids=["author", "no-author"])
def test_a_book_held_under_the_catalogues_title_is_not_added_again(
        read, state, late, editor_client, db, monkeypatch, shelves):
    """The photo's title is not the one that would be stored."""
    held = _hold(db, monkeypatch, late, "printed", BROWN, {"authors": BROWN, **state},
                    title=MOON)

    data = _photo(title=BOARD_BOOK, authors=read, isbn=ISBN)(
        editor_client, shelves.b, "add").json()

    assert data["added"] == []
    assert data["skipped"] == [
        {"title": BOARD_BOOK, "reason": BOUGHT if state else "already in library"}]
    assert _count(db) == 1
    assert _state(db, held[0]) == ((1, False, shelves.b, [shelves.b]) if state else (1, False, None, []))


def test_the_lookups_author_counts_under_the_catalogues_title_too(
        editor_client, db, monkeypatch, shelves):
    held = _hold(db, monkeypatch, False, "printed", BROWN, {"authors": "B. Writer", **WISH},
                 title=MOON)

    data = _photo(title=BOARD_BOOK, isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert [a["title"] for a in data["added"]] == [MOON]
    assert _state(db, held[0]) == (0, True, None, [])


@pytest.mark.parametrize("state", [WISH, {}], ids=["wished", "owned"])
@pytest.mark.parametrize("read,catalogue,stored", [
    ("Magic Tree House: Dinosaurs Before Dark", "Magic Tree House", OTHER_ISBN),
    ("One Piece 3", "One Piece", None),
    ("Foundation: Book Two", "Foundation", None),
    ("Foundation (Book Two)", "Foundation", None),
], ids=["another-isbn", "another-number", "a-subtitle", "a-volume-in-words"])
def test_another_book_held_under_the_catalogues_title_does_not_stop_the_add(
        read, catalogue, stored, state, editor_client, db, monkeypatch, shelves):
    """`titles_agree` accepts a series title for one of its books."""
    held = _hold(db, monkeypatch, False, "printed", "A. Author",
                    {"authors": "A. Author", "isbn": stored, **state}, title=catalogue)
    before = _everything(db, held[0])

    data = _photo(title=read, authors="A. Author", isbn=ISBN)(
        editor_client, shelves.b, "add").json()

    assert [a["title"] for a in data["added"]] == [catalogue]
    assert _everything(db, held[0]) == before


def test_a_misread_letter_still_finds_the_book_under_the_catalogues_title(
        editor_client, db, monkeypatch, shelves):
    """The printed ISBN names the book, so only a dropped subtitle is a doubt."""
    held = _hold(db, monkeypatch, False, "printed", "A. Author", {"authors": "A. Author", **WISH},
                 title="Foundation")

    data = _photo(title="Foundatian", authors="A. Author", isbn=ISBN)(
        editor_client, shelves.b, "add").json()

    assert data["skipped"] == [{"title": "Foundatian", "reason": BOUGHT}]
    assert _state(db, held[0]) == (1, False, shelves.b, [shelves.b])


@each_lookup
def test_a_failed_tag_write_is_not_reported_as_a_held_book(
        found_by, editor_client, db, monkeypatch):
    """G118: the row's own partial insert must be gone before a rival is looked for."""
    import sqlite3

    _photo_lookups(monkeypatch, found_by, "A. Author")
    payload = {"books": [{"title": "Held", "authors": "A. Author", "isbn": ISBN}],
               "tags": ["Cookbook"]}

    def _fail(*args, **kwargs):
        raise sqlite3.IntegrityError("simulated tag write failure")

    with monkeypatch.context() as broken:
        broken.setattr(tags_svc, "attach_tags", _fail)
        with pytest.raises(sqlite3.IntegrityError, match="simulated"):
            editor_client.post("/api/intake/confirm", json=payload)
    assert _count(db) == 0

    data = editor_client.post("/api/intake/confirm", json=payload).json()
    assert len(data["added"]) == 1
    assert [t["name"] for t in db.execute(
        "SELECT t.name FROM tags t JOIN item_tags it ON it.tag_id = t.id WHERE it.item_id = ?",
        (data["added"][0]["id"],))] == ["Cookbook"]


# ════════════════════════════════════════════════════════════════════════════
# T5 — adding a music release
# ════════════════════════════════════════════════════════════════════════════

from app.services import music_catalog  # noqa: E402

MERGED = "22222222-2222-2222-2222-222222222222"


def _holds(release_id):
    return lambda db, item_id: music_catalog.save_release(
        db, item_id, {"musicbrainz_release_id": release_id})


def _post_release(client, shelf, mode):
    """The Music page's Add. It opens the item's page, which the client follows."""
    return client.post("/api/music/add", data=_on_shelf(
        {"release_id": MBID, "media_type": "cd", "owned": int(mode == "add")}, shelf))


def _musicbrainz_answers(answer_id):
    """A lookup that answers `answer_id`, or no lookup at all when it is None."""
    def _prepare(monkeypatch):
        from tests.test_scan_music import _release

        async def _lookup(release_id, client):
            assert answer_id, "a held release needs no lookup"
            return provider_result.found("musicbrainz", _release(answer_id, barcode=CD_UPC))

        async def _no_artwork(release_id, client):
            raise AssertionError("a held item keeps its own artwork")

        monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)
        monkeypatch.setattr(musicbrainz, "cover_art", _no_artwork)

    return _prepare


CD = {"isbn": None, "media_type": "cd"}

T5_PATHS: dict[str, AddPath] = {
    "music-release": AddPath(CD, _post_release, _musicbrainz_answers(None), _holds(MBID)),
    "music-release-merged": AddPath(CD, _post_release, _musicbrainz_answers(MERGED), _holds(MERGED)),
    "music-release-barcode": AddPath(_by_upc(CD_UPC, "cd"), _post_release,
                                     _musicbrainz_answers(MBID)),
}


@pytest.mark.parametrize("path", T5_PATHS.values(), ids=T5_PATHS.keys())
def test_adding_a_wished_release_marks_it_owned(path, editor_client, db, monkeypatch):
    """The code review's acceptance test, for music. The page it opens says so."""
    item_id = _seed(db, path, owned=0, wishlisted=True)

    resp = _add(editor_client, db, monkeypatch, path, None)

    assert resp.url.path == f"/music/item/{item_id}"
    assert 'data-testid="music-owned">Owned<' in resp.text
    assert _state(db, item_id) == (1, False, None, [])


def test_the_page_of_a_wished_release_does_not_say_owned(editor_client, db, monkeypatch):
    path = T5_PATHS["music-release"]
    item_id = _seed(db, path, owned=0, wishlisted=True)

    resp = _add(editor_client, db, monkeypatch, path, None, mode="wishlist")

    assert resp.url.path == f"/music/item/{item_id}"
    assert "music-owned" not in resp.text


# ════════════════════════════════════════════════════════════════════════════
# The shared rules. Nothing below changes when a path is added.
# ════════════════════════════════════════════════════════════════════════════

PATHS = {**T1_PATHS, **T2_PATHS, **T3_PATHS, **T4_PATHS, **T5_PATHS}
every_path = pytest.mark.parametrize("path", PATHS.values(), ids=PATHS.keys())


class Shelves(NamedTuple):
    a: int  # the one noted on the held item
    b: int  # the one chosen with the add


@pytest.fixture
def shelves(db):
    found = Shelves(_insert_location(db, "Shelf A"), _insert_location(db, "Shelf B"))
    db.commit()
    return found


def _seed(db, path, **state):
    """The held item, written directly: no copy, whatever its shelf."""
    item_id = _insert_item(db, **{"title": "Held", **path.fields, **state})
    path.attach(db, item_id)
    db.commit()
    return item_id


def _state(db, item_id):
    """(owned, on the wishlist, shelf, the shelf of each copy)."""
    row = db.execute("SELECT owned, location_id FROM items_live WHERE id = ?", (item_id,)).fetchone()
    copies = [r["location_id"] for r in db.execute(
        "SELECT location_id FROM item_copies WHERE item_id = ? ORDER BY id", (item_id,))]
    return row["owned"], lists.is_member(db, lists.WISHLIST, item_id), row["location_id"], copies


def _everything(db, item_id):
    """The item's whole row, its copies and its membership, to compare unchanged."""
    return (tuple(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()),
            [tuple(r) for r in db.execute(
                "SELECT * FROM item_copies WHERE item_id = ? ORDER BY id", (item_id,))],
            lists.is_member(db, lists.WISHLIST, item_id))


def _add(client, db, monkeypatch, path, shelf, mode="add"):
    """Drive the add, and check that it filed no second item."""
    path.prepare(monkeypatch)
    resp = path.post(client, shelf, mode)
    assert resp.status_code == 200, resp.text
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
    return resp


@every_path
@pytest.mark.parametrize("noted", [False, True], ids=["no-shelf-noted", "shelf-noted"])
def test_a_wished_item_is_bought_onto_the_chosen_shelf(
        path, noted, editor_client, db, monkeypatch, shelves):
    item_id = _seed(db, path, owned=0, wishlisted=True, location_id=shelves.a if noted else None)

    _add(editor_client, db, monkeypatch, path, shelves.b)

    assert _state(db, item_id) == (1, False, shelves.b, [shelves.b])


@every_path
def test_a_wish_with_two_copies_is_bought_at_the_shelf_of_the_second(
        path, editor_client, db, monkeypatch, shelves):
    """The first copy stays where it is, and the one on the chosen shelf leads."""
    item_id = _seed(db, path, owned=0, wishlisted=True, location_id=shelves.a)
    _two_copies(db, item_id, shelves)

    _add(editor_client, db, monkeypatch, path, shelves.b)

    assert _state(db, item_id) == (1, False, shelves.b, [shelves.a, shelves.b])
    assert _copies(db, item_id) == [(1, 0, 3), (2, 1, 7)]


def _two_copies(db, item_id, shelves):
    """The first on shelf A, the second on shelf B, each with its place in the order."""
    for number, (shelf, place) in enumerate([(shelves.a, 3), (shelves.b, 7)], 1):
        db.execute("INSERT INTO item_copies (item_id, copy_number, is_primary, location_id, "
                   "position_order) VALUES (?, ?, ?, ?, ?)", (item_id, number, number == 1, shelf, place))
    db.commit()


def _copies(db, item_id):
    return [tuple(row) for row in db.execute(
        "SELECT copy_number, is_primary, position_order FROM item_copies WHERE item_id = ? "
        "ORDER BY copy_number", (item_id,))]


def _buy_on_the_edit_form(client, db, item_id, shelf):
    client.post(f"/api/items/{item_id}", data={"title": "Held", "owned": "1", "location_id": shelf})


def _buy_in_bulk(client, db, item_id, shelf):
    client.post("/api/items/bulk-update",
                json={"item_ids": [item_id], "updates": {"owned": 1, "location_id": shelf}})


def _buy_from_trash(client, db, item_id, shelf):
    item_write.trash_item(db, item_id)
    db.commit()
    _scan(ISBN, "book")(client, shelf, "add")


def _buy_in_shelf_fill(client, db, item_id, shelf):
    client.post("/api/shelf-fill/place", data={"item_id": item_id, "location_id": shelf})


def _buy_by_the_copy_label(client, db, item_id, shelf):
    copy = db.execute("SELECT id FROM item_copies WHERE item_id = ? AND copy_number = 2",
                      (item_id,)).fetchone()["id"]
    client.post("/api/shelf-fill/place", data={"item_id": item_id, "copy_id": copy, "location_id": shelf})


@pytest.mark.parametrize("buy", [_buy_on_the_edit_form, _buy_in_bulk, _buy_from_trash,
                                 _buy_in_shelf_fill, _buy_by_the_copy_label])
def test_every_other_way_to_buy_leaves_the_first_copy_too(buy, admin_client, db, monkeypatch, shelves):
    _the_book_is_known(monkeypatch)  # the scan of a book in Trash looks it up first
    item_id = _insert_item(db, title="Held", isbn=ISBN, owned=0, wishlisted=True, location_id=shelves.a)
    _two_copies(db, item_id, shelves)

    buy(admin_client, db, item_id, shelves.b)

    assert _state(db, item_id) == (1, False, shelves.b, [shelves.a, shelves.b])
    assert [copy[:2] for copy in _copies(db, item_id)] == [(1, 0), (2, 1)]


def test_a_missing_copy_is_not_on_the_shelf_of_the_purchase(db, shelves):
    item_id = _insert_item(db, title="Held", owned=0, wishlisted=True, location_id=shelves.a)
    _two_copies(db, item_id, shelves)
    db.execute("UPDATE item_copies SET missing_since = '2026-01-01' WHERE copy_number = 2")

    assert item_write.promote_wishlisted(db, item_id, location_id=shelves.b)

    assert _state(db, item_id) == (1, False, shelves.b, [shelves.b, shelves.b])
    assert [copy[:2] for copy in _copies(db, item_id)] == [(1, 1), (2, 0)]


def test_an_owned_item_that_moves_still_moves_its_first_copy(db, shelves):
    item_id = _insert_item(db, title="Held", location_id=shelves.a)
    _two_copies(db, item_id, shelves)

    item_write.update_item_fields(db, item_id, {"owned": 1, "location_id": shelves.b})

    assert _state(db, item_id) == (1, False, shelves.b, [shelves.b, shelves.b])


@every_path
@pytest.mark.parametrize("noted", [False, True], ids=["no-shelf-noted", "shelf-noted"])
def test_with_no_shelf_chosen_the_noted_shelf_stands(
        path, noted, editor_client, db, monkeypatch, shelves):
    shelf = shelves.a if noted else None
    item_id = _seed(db, path, owned=0, wishlisted=True, location_id=shelf)

    _add(editor_client, db, monkeypatch, path, None)

    assert _state(db, item_id) == (1, False, shelf, [shelf] if noted else [])


@every_path
def test_an_owned_item_does_not_move(path, editor_client, db, monkeypatch, shelves):
    item_id = item_write.insert_item(
        db, title="Held", source="test", location_id=shelves.a, **path.fields)
    path.attach(db, item_id)
    db.commit()
    before = _everything(db, item_id)
    assert _state(db, item_id) == (1, False, shelves.a, [shelves.a])

    _add(editor_client, db, monkeypatch, path, shelves.b)

    assert _everything(db, item_id) == before


@every_path
def test_an_item_neither_owned_nor_wished_is_left_alone(
        path, editor_client, db, monkeypatch, shelves):
    item_id = _seed(db, path, owned=0, location_id=shelves.a)
    before = _everything(db, item_id)

    _add(editor_client, db, monkeypatch, path, shelves.b)

    assert _everything(db, item_id) == before


@every_path
def test_a_wishlist_mode_add_buys_nothing(path, editor_client, db, monkeypatch, shelves):
    item_id = _seed(db, path, owned=0, wishlisted=True, location_id=shelves.a)
    before = _everything(db, item_id)

    _add(editor_client, db, monkeypatch, path, shelves.b, mode="wishlist")

    assert _everything(db, item_id) == before


# --- a printed ISBN that only an item in Trash holds ---------------------------

MESSIAH = {"title": "Dune Messiah", "authors": HERBERT, "isbn": ISBN}


def _gone(db, **columns):
    item_id = _insert_item(db, **{**MESSIAH, **columns})
    item_write.trash_item(db, item_id)
    db.commit()
    return item_id


@pytest.mark.parametrize("mode", ["add", "wishlist"])
@pytest.mark.parametrize("read, stored, named", [
    ("House Atreides", {}, "Dune Messiah"),
    ("House Atreides", {"isbn": isbn_svc.isbn13_to_isbn10(ISBN)}, "Dune Messiah"),
    (VOLUME_ONE, {"title": "Saga", "subtitle": "Volume Two"}, VOLUME_TWO),
    (ATREIDES, DUNE, "Dune"),
], ids=["another-title", "stored-as-isbn-10", "another-volume", "another-author"])
def test_a_misread_isbn_brings_no_other_book_back_from_trash(
        read, stored, named, mode, editor_client, db, monkeypatch, shelves, photo_covers):
    gone = _gone(db, **stored)
    before = _everything(db, gone)
    _photo_lookup_misses(monkeypatch)

    data = _photo(title=read, authors=SON, isbn=ISBN)(editor_client, shelves.b, mode).json()

    assert data == {"ok": True, "added": [], "skipped": [], "to_check": [
        {"row": 0, "title": read, "trashed": {"id": gone, "title": named}}]}
    assert _everything(db, gone) == before
    assert _count(db) == 1
    assert photo_covers == []


@pytest.mark.parametrize("read, authors, stored", [
    ("Dune Messiah", HERBERT, {}),
    ("dune messiah", None, {}),
    ("Dune Messiah: A Novel", "F. Herbert", {}),
    ("Something else", None, {"title": "A Film", "media_type": "dvd"}),
], ids=["same-title", "no-author", "a-novel", "not-a-book"])
def test_the_book_on_the_photo_still_comes_back_from_trash(
        read, authors, stored, editor_client, db, monkeypatch, shelves):
    gone = _gone(db, **stored)
    _photo_lookup_misses(monkeypatch)

    data = _photo(title=read, authors=authors, isbn=ISBN, media_type=stored.get("media_type", "book"))(
        editor_client, shelves.b, "add").json()

    assert [(a["id"], a["restored"]) for a in data["added"]] == [(gone, True)]
    assert data["to_check"] == []


def test_a_live_book_with_the_title_answers_before_the_other_one_in_trash(
        editor_client, db, monkeypatch, shelves):
    """The row has no author, so only without the printed ISBN does the title find it."""
    gone = _gone(db)
    before = _everything(db, gone)
    _insert_item(db, title="House Atreides", authors=SON, isbn=OTHER_ISBN)
    db.commit()
    _photo_lookup_misses(monkeypatch)

    data = _photo(title="House Atreides", isbn=ISBN)(editor_client, shelves.b, "add").json()

    assert data == {"ok": True, "added": [], "to_check": [], "skipped": [
        {"title": "House Atreides", "reason": "already in library"}]}
    assert _everything(db, gone) == before


@pytest.mark.parametrize("authors, live", [
    (HERBERT, {}), (HERBERT, {"isbn": None}), (HERBERT, {"owned": 0, "wishlisted": True}),
    ("F. Herbert", {}), (None, {"authors": None, "isbn": None}), (None, {}),
], ids=["same-author", "no-isbn-stored", "a-wish", "initial", "no-author",
        "author-known-from-trash"])
def test_an_edition_in_trash_beside_a_live_one_stays_there_and_is_named(
        authors, live, editor_client, db, monkeypatch, shelves):
    gone = _gone(db)
    held = _insert_item(db, **{**MESSIAH, "isbn": OTHER_ISBN, **live})
    db.commit()
    before = _everything(db, gone), _everything(db, held)
    lookups = _count_lookups(monkeypatch)

    data = _photo(title="Dune Messiah", authors=authors, isbn=ISBN)(
        editor_client, shelves.b, "add").json()

    assert data == {"ok": True, "added": [], "to_check": [], "skipped": [
        {"title": "Dune Messiah", "reason": "already in library; this edition is in Trash",
         "in_trash": True}]}
    assert (_everything(db, gone), _everything(db, held)) == before
    assert lookups == []


def test_a_wish_that_the_photo_buys_says_only_that(editor_client, db, monkeypatch, shelves):
    gone = _gone(db)
    wish = _insert_item(db, **{**MESSIAH, "isbn": None}, owned=0, wishlisted=True)
    db.commit()
    before = _everything(db, gone)

    data = _photo(title="Dune Messiah", authors=HERBERT, isbn=ISBN)(
        editor_client, shelves.b, "add").json()

    assert data["skipped"] == [{"title": "Dune Messiah", "reason": BOUGHT}]
    assert _state(db, wish)[0] == 1
    assert _everything(db, gone) == before


def test_another_book_in_trash_under_a_misread_isbn_is_not_named(editor_client, db, shelves):
    _gone(db, title="Children of Dune")
    _insert_item(db, **{**MESSIAH, "isbn": OTHER_ISBN})
    db.commit()

    data = _photo(title="Dune Messiah", authors=HERBERT, isbn=ISBN)(
        editor_client, shelves.b, "add").json()

    assert data["skipped"] == [{"title": "Dune Messiah", "reason": "already in library"}]
