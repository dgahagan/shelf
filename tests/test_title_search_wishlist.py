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
from app.services import bgg, covers, igdb, item_write, lists, provider_result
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
