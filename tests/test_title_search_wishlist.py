"""A title search result picked in Wishlist mode goes on the wishlist.

The forms send the mode the Scan page is in when Add is pressed. A scan's
choice card sends the mode it was scanned in.

Items the library already holds are covered in `test_add_paths_holder.py`.
"""

import json
import re
from unittest.mock import AsyncMock

import pytest

from app.routers import items_board_games, items_catalog, items_common
from app.services import bgg, covers, igdb, item_write, lists, provider_result, restore_report
from tests.conftest import _insert_item

ISBN = "9780441013593"

# type -> (route, what the form sends besides the mode)
RESULTS = {
    "book": ("/api/books/add", {"isbn": ISBN, "media_type": "book"}),
    "game": ("/api/games/add", {"igdb_id": 5, "platform": "switch"}),
    "film": ("/api/dvds/add", {"title": "Provider Title", "publish_year": "2021"}),
    "season": ("/api/dvds/add", {"title": "Provider Title", "tmdb_id": 7, "kind": "season",
                                 "season_number": "1"}),
    "board-game": ("/api/board-games/add", {"bgg_id": 13}),
}
every_type = pytest.mark.parametrize("route,data", RESULTS.values(), ids=RESULTS.keys())


@pytest.fixture(autouse=True)
def providers(monkeypatch):
    """Every provider answers "Provider Title", and no cover is fetched."""
    meta = {"title": "Provider Title"}
    monkeypatch.setattr(items_common, "_lookup_metadata", AsyncMock(
        return_value=(meta, "openlibrary", {}, provider_result.found("openlibrary", meta))))
    monkeypatch.setattr(items_catalog.covers, "download_cover", AsyncMock(return_value=None))
    monkeypatch.setattr(covers, "_download_to_item", AsyncMock(return_value=None))
    monkeypatch.setattr(igdb, "lookup_game", AsyncMock(return_value=meta))
    monkeypatch.setattr(items_board_games, "_credentials", lambda: ("secret", None))
    monkeypatch.setattr(bgg, "lookup_game", AsyncMock(
        return_value=provider_result.found("bgg", {**meta, "bgg_id": 13})))


@pytest.fixture
def igdb_key(db):
    db.executemany("INSERT INTO settings (key, value) VALUES (?, ?)",
                   [("igdb_client_id", "id"), ("igdb_client_secret", "secret")])
    db.commit()


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]["message"]


def _only_item(db):
    """(title, owned, on the wishlist) of the one item in the library."""
    (row,) = db.execute("SELECT id, title, owned FROM items_live").fetchall()
    return row["title"], row["owned"], lists.is_member(db, lists.WISHLIST, row["id"])


def _last_log(db):
    return tuple(db.execute("SELECT result, mode FROM scan_log ORDER BY id DESC LIMIT 1").fetchone())


@every_type
def test_a_new_item_goes_on_the_wishlist(route, data, editor_client, db, igdb_key):
    resp = editor_client.post(route, data={**data, "mode": "wishlist"})

    assert 'data-scan-status="wishlisted"' in resp.text
    assert _only_item(db)[1:] == (0, True)
    assert _last_log(db) == ("wishlisted", "wishlist")
    # The recent list takes a scan's title and link from its item.
    assert db.execute("SELECT item_id FROM scan_log ORDER BY id DESC LIMIT 1").fetchone()[0] \
        == db.execute("SELECT id FROM items_live").fetchone()[0]
    assert _toast(resp).startswith("Added to wishlist: Provider Title")


@every_type
@pytest.mark.parametrize("mode", [{}, {"mode": "lend"}], ids=["no-mode", "another-mode"])
def test_any_other_mode_is_an_owned_add(route, data, mode, editor_client, db, igdb_key):
    resp = editor_client.post(route, data={**data, **mode})

    assert 'data-scan-status="added"' in resp.text
    assert _only_item(db)[1:] == (1, False)
    assert _last_log(db) == ("added", "add")
    assert _toast(resp).startswith("Added: Provider Title")


def _trashed_book(db, **state):
    item_id = _insert_item(db, title="Stored Title", isbn=ISBN, **state)
    item_write.trash_item(db, item_id)
    db.commit()


@pytest.mark.parametrize("owned", [0, 1], ids=["unowned", "owned"])
def test_a_trashed_book_returns_to_the_wishlist_unless_it_was_owned(owned, editor_client, db):
    _trashed_book(db, owned=owned)
    route, data = RESULTS["book"]

    resp = editor_client.post(route, data={**data, "mode": "wishlist"})

    assert 'data-scan-status="restored"' in resp.text
    assert _only_item(db) == ("Stored Title", owned, not owned)
    assert _last_log(db) == ("restored", "wishlist")
    assert _toast(resp) == "Restored from Trash: Stored Title"


# The two adds that can restore a book and also show a toast.
def _search_add(client, mode):
    route, data = RESULTS["book"]
    return client.post(route, data={**data, "mode": mode})


def _manual_add(client, mode):
    return client.post("/api/items/manual", data={
        "title": "Provider Title", "authors": "Typed Author", "isbn": ISBN,
        "media_type": "book", "mode": mode})


def _card_title(resp):
    return re.search(r'data-scan-title>\s*<a [^>]*>([^<]*)</a>', resp.text)[1]


both_modes = pytest.mark.parametrize("mode", ["add", "wishlist"])
both_adds = pytest.mark.parametrize("add", [_search_add, _manual_add], ids=["search", "manual"])


@both_modes
@both_adds
def test_the_toast_names_the_title_a_trashed_book_kept(add, mode, editor_client, db):
    _trashed_book(db)

    resp = add(editor_client, mode)

    assert 'data-scan-status="restored"' in resp.text
    assert _card_title(resp) == "Stored Title"
    assert "Stored Title" in _toast(resp) and "Provider Title" not in _toast(resp)


@both_modes
@both_adds
def test_a_book_trashed_again_meanwhile_still_answers(add, mode, editor_client, db, monkeypatch):
    """The stored row cannot be read any more, and the add itself succeeded."""
    _trashed_book(db)
    monkeypatch.setattr(restore_report, "restored_card", lambda item_id, mode="add": {})

    resp = add(editor_client, mode)

    assert resp.status_code == 200
    assert _card_title(resp) == "Provider Title" and "Provider Title" in _toast(resp)


@both_modes
def test_the_toast_of_a_new_manual_add_names_the_typed_title(mode, editor_client):
    resp = _manual_add(editor_client, mode)

    assert _card_title(resp) == "Provider Title"
    assert _toast(resp) == {"add": "Added: ", "wishlist": "Added to wishlist: "}[mode] + "Provider Title"


# ── a shelf deleted since the page was opened ───────────────────────────────

GONE_SHELF = 999


@pytest.mark.parametrize("state", [{"owned": 1}, {"owned": 0, "wishlisted": True}], ids=["owned", "wished"])
def test_a_held_book_is_answered_before_a_missing_shelf_in_wishlist_mode(state, editor_client, db):
    held = _insert_item(db, title="Stored Title", isbn=ISBN, **state)
    db.commit()
    before = tuple(db.execute("SELECT * FROM items WHERE id = ?", (held,)).fetchone())
    route, data = RESULTS["book"]

    resp = editor_client.post(route, data={**data, "mode": "wishlist", "location_id": GONE_SHELF})

    assert 'data-scan-status="duplicate"' in resp.text and "Stored Title" in resp.text
    assert tuple(db.execute("SELECT * FROM items WHERE id = ?", (held,)).fetchone()) == before
    assert _only_item(db)[1:] == (state["owned"], "wishlisted" in state)
    items_common._lookup_metadata.assert_not_awaited()


@pytest.mark.parametrize("held,mode", [(False, "wishlist"), (True, "add"), (False, "add")])
def test_any_other_add_still_refuses_a_missing_shelf(held, mode, editor_client, db):
    if held:
        _insert_item(db, title="Stored Title", isbn=ISBN, owned=0, wishlisted=True)
        db.commit()
    route, data = RESULTS["book"]

    resp = editor_client.post(route, data={**data, "mode": mode, "location_id": GONE_SHELF})

    assert 'data-scan-status="error"' in resp.text
    assert db.execute("SELECT COUNT(*) FROM items WHERE owned = 1").fetchone()[0] == 0
    items_common._lookup_metadata.assert_not_awaited()


def test_a_book_no_provider_knows_is_logged_in_wishlist_mode(editor_client, db, monkeypatch):
    monkeypatch.setattr(items_common, "_lookup_metadata", AsyncMock(
        return_value=(None, None, {}, provider_result.no_match("openlibrary"))))
    route, data = RESULTS["book"]

    resp = editor_client.post(route, data={**data, "mode": "wishlist"})

    assert 'data-scan-status="error"' in resp.text
    assert _last_log(db) == ("not_found", "wishlist")
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


# ── what the forms send ─────────────────────────────────────────────────────

INCLUDE = 'hx-include="#scan-mode"'


def _forms(html):
    return re.findall(r"<form\b.*?</form>", html, re.S)


def _assert_sends_the_pages_mode(form):
    # On the form's own tag: htmx ignores an hx-include on the button inside it.
    assert INCLUDE in re.match(r"<form\b[^>]*>", form).group()
    assert form.count(INCLUDE) == 1
    assert 'name="mode"' not in form


def _render(fragment, **context):
    from tests.e2e.conftest import template_env

    return _forms(template_env().get_template(f"fragments/{fragment}.html").render(
        base_path="", **context))


def _row(kind="movie", **fields):
    return {"title": "Result", "isbn": ISBN, "igdb_id": 5, "tmdb_id": 7, "bgg_id": 13,
            "kind": kind, **fields}


@pytest.mark.parametrize("fragment,rows", [
    ("book_search_results", [_row()]),
    ("game_search_results", [_row()]),
    ("dvd_search_results", [_row()]),
    ("dvd_search_results", [_row("tv"), _row("season", season_number=1)]),
    ("board_game_search_results", [_row()]),
], ids=["book", "game", "film", "opened-series", "board-game"])
def test_a_title_result_sends_the_mode_the_page_is_in(fragment, rows):
    forms = _render(fragment, results=rows)

    assert len(forms) == len(rows)
    for form in forms:
        _assert_sends_the_pages_mode(form)


@pytest.mark.parametrize("fragment,count", [
    ("dvd_search_results", 2),  # the film, and "without details"
    ("board_game_search_results", 1),
], ids=["film", "board-game"])
def test_a_scans_choice_card_keeps_the_mode_it_was_scanned_in(fragment, count):
    forms = _render(fragment, results=[_row()], from_scan=True, mode="wishlist",
                    upc="085391163121", fallback_title="Result")

    assert len(forms) == count
    for form in forms:
        assert form.count('name="mode" value="wishlist"') == 1
        assert "hx-include" not in form


def test_the_board_game_title_search_sends_the_mode_the_page_is_in(editor_client, monkeypatch):
    monkeypatch.setattr(bgg, "search_games", AsyncMock(return_value=provider_result.found(
        "bgg", [{"title": "Catan", "bgg_id": 13}])))

    resp = editor_client.get("/api/title-search", params={"q": "catan", "media_type": "board_game"})

    (form,) = _forms(resp.text)
    _assert_sends_the_pages_mode(form)
