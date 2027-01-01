"""What a save of the edit form answers: with htmx its reason alone, or the
address to go to; without htmx the same redirects as ever.

htmx swaps no 4xx and follows a 303 by itself, so a refusal is a 200 with the
fragment (G145) and a save an empty 200 with `HX-Redirect`.
"""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services.item_write import trash_item
from tests.conftest import _insert_item

HTMX = {"HX-Request": "true"}
ISBN = "9780306406157"
EAN = "4006381333931"
FRAGMENT = Path(__file__).resolve().parents[1] / "app/templates/fragments/item_edit_refusal.html"

# code -> (stored values, what is posted, words of its sentence as the page shows them)
REFUSALS = {
    "blank_title": ({}, {"title": " "}, "Title is required"),
    "invalid_isbn": ({}, {"isbn": "9780306406158"}, "check digit doesn't add up"),
    "invalid_upc": ({}, {"upc": "4006381333932"}, "isn't a valid retail barcode"),
    "date_order": ({}, {"date_started": "2026-02-02", "date_finished": "2026-01-01"},
                   "The start date is after the end date"),
    "finish_future": ({}, {"date_finished": "2099-01-01"}, "The date cannot be in the future"),
    "players_order": ({"media_type": "board_game"}, {"min_players": "5", "max_players": "2"},
                      "The minimum number of players is above the maximum."),
    "invalid_asin": ({}, {"asin": "short"}, "An ASIN is ten letters or digits"),
    "identifier_in_trash": ({}, {"isbn": ISBN}, "is in Trash and already uses that identifier."),
    "isbn_conflict": ({}, {"isbn": ISBN}, "That ISBN is already assigned to another item"),
    "upc_conflict": ({}, {"upc": EAN}, "That UPC / EAN is already assigned to another item"),
    "unknown_media_type": ({}, {"media_type": "scroll"}, "That media type isn't one Shelf knows"),
    "unknown_location": ({}, {"location_id": "987654"}, "That location no longer exists"),
    "unknown_platform": ({"media_type": "video_game"}, {"platform": "Abacus"},
                         "That game platform isn't in your platform list"),
    "invalid_disc_format": ({"media_type": "dvd"}, {"disc_format": "wax"},
                            "That disc format isn't one Shelf knows"),
    "invalid_piece_count": ({"media_type": "puzzle"}, {"piece_count": "0"}, "A piece count is a whole number from 1"),
    "invalid_reading_status": ({}, {"reading_status": "skimmed"}, "That status isn't one Shelf recognises."),
    "invalid_rating": ({}, {"rating": "11"}, "A rating runs from half a star to five stars."),
    "invalid_owned": ({}, {"owned": "2"}, "Owned must be on or off."),
    "invalid_visibility": ({}, {"visibility": "secret"}, "That isn't a visibility Shelf recognises."),
    "invalid_wishlisted": ({}, {"wishlisted": "2"}, "An item you own can't also be on your wishlist."),
    "owned_borrowed": ({}, {"owned": "1", "borrowed": "1"}, "An item you own can't also be borrowed"),
    "invalid_due_date": ({}, {"owned": "0", "borrowed": "1", "borrowed_due": "soon"},
                         "Due back needs a valid date, or nothing."),
    "lender_too_long": ({}, {"owned": "0", "borrowed": "1", "lender": "x" * 101},
                        "Borrowed from can have at most 100 characters."),
    "invalid_number": ({}, {"page_count": "many"}, "A number field (year, pages"),
}


def _seed(db, code):
    """The item of a refusal, and the id of the trashed holder if it needs one."""
    holder = None
    if code == "identifier_in_trash":
        holder = _insert_item(db, title="Salt & <b>Sea</b>", isbn=ISBN)
        trash_item(db, holder)
    elif code == "isbn_conflict":
        _insert_item(db, title="Sun", isbn=ISBN)
    elif code == "upc_conflict":
        _insert_item(db, title="Sun", isbn=None, upc=EAN)
    item_id = _insert_item(db, title="Moon", isbn=None, **REFUSALS[code][0])
    db.commit()
    return item_id, holder


def _tables(db):
    return [[tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY rowid")]
            for t in ("items", "user_item_state", "list_items", "item_copies")]


def _post(client, item_id, data, htmx):
    return client.post(f"/api/items/{item_id}", data=data, headers=HTMX if htmx else {},
                       follow_redirects=False)


def test_every_sentence_has_a_request_here():
    assert set(re.findall(r'error == "(\w+)"', FRAGMENT.read_text(encoding="utf-8"))) == set(REFUSALS)


@pytest.mark.parametrize("code", REFUSALS)
def test_a_refusal_over_htmx_is_its_sentence_alone(editor_client, db, code):
    item_id, _ = _seed(db, code)
    before = _tables(db)
    resp = _post(editor_client, item_id, {"title": "Typed"} | REFUSALS[code][1], htmx=True)
    assert resp.status_code == 200
    assert "hx-redirect" not in resp.headers and "location" not in resp.headers
    assert REFUSALS[code][2] in resp.text
    assert resp.text.count('data-testid="edit-error"') == 1
    assert "<form" not in resp.text and "<html" not in resp.text
    assert _tables(db) == before


@pytest.mark.parametrize("back", ["", "series"])
@pytest.mark.parametrize("code", REFUSALS)
def test_a_refusal_without_htmx_goes_back_to_the_form(editor_client, db, code, back):
    item_id, holder = _seed(db, code)
    before = _tables(db)
    resp = _post(editor_client, item_id,
                 {"title": "Typed", "from": back} | REFUSALS[code][1], htmx=False)
    assert resp.status_code == 303
    assert "hx-redirect" not in resp.headers
    assert resp.headers["location"] == (
        f"/item/{item_id}/edit?" + ("from=series&" if back else "") + f"error={code}"
        + (f"&trashed={holder}" if holder else ""))
    assert _tables(db) == before
    page = editor_client.get(resp.headers["location"]).text
    assert page.count('data-testid="edit-error"') == 1 and REFUSALS[code][2] in page


def test_the_item_in_trash_is_named_and_escaped(editor_client, db):
    item_id, _ = _seed(db, "identifier_in_trash")
    text = _post(editor_client, item_id, {"isbn": ISBN}, htmx=True).text
    assert "“Salt &amp; &lt;b&gt;Sea&lt;/b&gt;” is in Trash" in text
    assert "<b>" not in text


# What each way to a success posts: only a save changes the row.
SAVES = {
    "nothing in the form": {},
    "nothing left after the drops": {"location_id": ""},
    "a save": {"title": "Typed"},
}


@pytest.mark.parametrize("back,query", [(None, ""), ("series", "?from=series"), ("//evil.example", "")])
@pytest.mark.parametrize("data", SAVES.values(), ids=SAVES)
def test_a_save_goes_to_the_item(editor_client, db, data, back, query):
    item_id = _insert_item(db, title="Moon", isbn=None)
    db.commit()
    form = data | ({"from": back} if back else {})
    address = f"/item/{item_id}{query}"

    resp = _post(editor_client, item_id, form, htmx=True)
    assert (resp.status_code, resp.content) == (200, b"")
    assert resp.headers["hx-redirect"] == address and "location" not in resp.headers

    resp = _post(editor_client, item_id, form, htmx=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == address and "hx-redirect" not in resp.headers

    title = db.execute("SELECT title FROM items WHERE id = ?", (item_id,)).fetchone()["title"]
    assert title == data.get("title", "Moon")


def test_the_address_carries_the_sub_path_once(editor_client, db, with_base_path):
    from app.base_path import BasePathHeadersMiddleware

    item_id = _insert_item(db, title="Moon", isbn=None)
    db.commit()
    outer = TestClient(BasePathHeadersMiddleware(editor_client.app, with_base_path),
                       base_url="https://testserver", cookies=editor_client.cookies,
                       headers={"X-CSRF-Token": editor_client.headers["X-CSRF-Token"]})
    resp = _post(outer, item_id, {"title": "Typed", "from": "series"}, htmx=True)
    assert resp.headers["hx-redirect"] == f"{with_base_path}/item/{item_id}?from=series"


@pytest.mark.parametrize("htmx", [True, False])
def test_a_missing_item_stays_a_404_with_its_text(editor_client, htmx):
    resp = _post(editor_client, 987654, {"title": "Typed"}, htmx)
    assert (resp.status_code, resp.text) == (404, "Not found")
    assert "hx-redirect" not in resp.headers


def test_an_unknown_code_shows_no_banner(editor_client, db):
    item_id = _insert_item(db, title="Moon", isbn=None)
    db.commit()
    resp = editor_client.get(f"/item/{item_id}/edit?error=nonsense")
    assert resp.status_code == 200 and 'data-testid="edit-error"' not in resp.text
