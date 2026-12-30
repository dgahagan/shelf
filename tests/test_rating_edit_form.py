"""The rating select on the edit form (reading-life T5).

Every save posts what the form rendered, scraped from the HTML (G36). The
form carries `original_rating`; an unchanged value is dropped, so a stale
form cannot overwrite a rating set since it was rendered.

One `TestClient` (G173): users are created first, and each test switches
identity with `signed_in`.
"""

import re

import pytest

from app import household
from app.database import get_db
from tests.conftest import _create_user, _insert_item, signed_in
from tests.test_items import _rendered_form


@pytest.fixture
def people(client):
    return {
        "owner": _create_user("owner", "password123", "Owner", "admin"),
        "editor": _create_user("editor", "password123", "Editor", "editor"),
    }


@pytest.fixture
def item_id(people, db):
    iid = _insert_item(db, title="Rated Volume", isbn="9780000000026", owned=1)
    db.commit()  # G48
    return iid


def _live(iid, user_id, column="rating"):
    with household.user_scope(user_id), get_db() as conn:
        return conn.execute(f"SELECT {column} FROM items_live WHERE id = ?", (iid,)).fetchone()[column]


def _rate(client, iid, value):
    resp = client.post(f"/api/items/{iid}/rating", data={"rating": value})
    assert resp.status_code == 200
    return resp


def _save(client, iid, fields):
    return client.post(f"/api/items/{iid}", data=fields, follow_redirects=False)


def test_the_form_renders_the_select_with_the_stored_value(client, people, item_id):
    signed_in(client, people["owner"])
    _rate(client, item_id, "7")
    fields, html = _rendered_form(client, item_id)
    assert fields["rating"] == "7"
    assert fields["original_rating"] == "7"
    m = re.search(r'<select id="rating" name="rating" data-testid="edit-rating"[^>]*>(.*?)</select>', html, re.S)
    assert m
    assert m.group(1).count("<option") == 11
    assert re.search(r'<option value="7"[^>]*\bselected\b[^>]*>3½</option>', m.group(1))


def test_an_unrated_form_renders_not_rated(client, people, item_id):
    signed_in(client, people["owner"])
    fields, _ = _rendered_form(client, item_id)
    assert (fields["rating"], fields["original_rating"]) == ("", "")


def test_an_unchanged_scraped_form_keeps_the_rating(client, people, item_id):
    signed_in(client, people["owner"])
    _rate(client, item_id, "6")
    fields, _ = _rendered_form(client, item_id)
    assert _save(client, item_id, fields).status_code == 303
    assert _live(item_id, people["owner"]["id"]) == 6


def test_a_stale_scraped_form_keeps_a_rating_set_since(client, people, item_id):
    signed_in(client, people["owner"])
    _rate(client, item_id, "6")
    fields, _ = _rendered_form(client, item_id)  # rendered at 6
    _rate(client, item_id, "8")  # set from the item page meanwhile
    fields["title"] = "Rated Volume, retitled"
    assert _save(client, item_id, fields).status_code == 303
    assert _live(item_id, people["owner"]["id"]) == 8
    assert _live(item_id, people["owner"]["id"], "title") == "Rated Volume, retitled"


def test_changing_the_select_writes_the_new_rating(client, people, item_id):
    signed_in(client, people["owner"])
    _rate(client, item_id, "6")
    fields, _ = _rendered_form(client, item_id)
    fields["rating"] = "9"
    assert _save(client, item_id, fields).status_code == 303
    assert _live(item_id, people["owner"]["id"]) == 9


def test_choosing_not_rated_clears_the_rating(client, people, item_id):
    signed_in(client, people["owner"])
    _rate(client, item_id, "6")
    fields, _ = _rendered_form(client, item_id)
    fields["rating"] = ""
    assert _save(client, item_id, fields).status_code == 303
    assert _live(item_id, people["owner"]["id"]) is None


def test_rating_an_unrated_item_from_the_form(client, people, item_id):
    signed_in(client, people["owner"])
    fields, _ = _rendered_form(client, item_id)
    fields["rating"] = "1"
    assert _save(client, item_id, fields).status_code == 303
    assert _live(item_id, people["owner"]["id"]) == 1


@pytest.mark.parametrize("bad", ["11", "0", "3.5", "abc"])
def test_a_crafted_bad_rating_is_refused_with_the_banner(client, people, item_id, bad):
    signed_in(client, people["owner"])
    _rate(client, item_id, "6")
    fields, _ = _rendered_form(client, item_id)
    fields["rating"] = bad
    fields["title"] = "Should not save"
    resp = _save(client, item_id, fields)
    assert resp.status_code == 303
    assert resp.headers["location"].endswith(f"/item/{item_id}/edit?error=invalid_rating")
    assert _live(item_id, people["owner"]["id"]) == 6
    assert _live(item_id, people["owner"]["id"], "title") == "Rated Volume"
    banner = client.get(resp.headers["location"]).text
    assert 'data-testid="edit-error"' in banner
    assert "A rating runs from half a star to five stars" in banner


def test_saving_status_and_dates_leaves_the_rating(client, people, item_id):
    signed_in(client, people["owner"])
    _rate(client, item_id, "5")
    fields, _ = _rendered_form(client, item_id)
    fields.update(reading_status="read", date_started="2026-01-02", date_finished="2026-02-03")
    assert _save(client, item_id, fields).status_code == 303
    uid = people["owner"]["id"]
    assert _live(item_id, uid) == 5
    assert _live(item_id, uid, "reading_status") == "read"
    assert _live(item_id, uid, "date_finished") == "2026-02-03"


def test_an_editors_rating_is_the_editors_own(client, people, item_id):
    signed_in(client, people["editor"])
    fields, _ = _rendered_form(client, item_id)
    fields["rating"] = "4"
    assert _save(client, item_id, fields).status_code == 303
    assert _live(item_id, people["editor"]["id"]) == 4
    assert _live(item_id, people["owner"]["id"]) is None


def test_a_rated_item_keeps_the_status_block_visible_for_any_type(client, people, db):
    """The block hides for types without a status; a rating keeps it shown."""
    iid = _insert_item(db, title="Rated Album", isbn="9780000000033", media_type="cd")
    db.commit()
    signed_in(client, people["owner"])
    block = re.compile(r'data-media-types="book audiobook ebook comic manga dvd video_game board_game puzzle" data-always-visible="(\w+)"')
    assert block.search(client.get(f"/item/{iid}/edit").text).group(1) == "false"
    _rate(client, iid, "3")
    assert block.search(client.get(f"/item/{iid}/edit").text).group(1) == "true"


@pytest.mark.parametrize("value,original,expected", [
    (None, "6", (False, None)),     # field absent: leave the rating
    ("6", "6", (False, None)),      # unchanged: dropped
    (" 6 ", "6", (False, None)),
    ("", None, (False, None)),      # unrated, still unrated
    ("8", "6", (True, "8")),
    ("", "6", (True, "")),          # "Not rated" clears
    ("11", "6", (True, "11")),      # validation is the funnel's
])
def test_form_change(value, original, expected):
    from app.services import rating
    assert rating.form_change(value, original) == expected
