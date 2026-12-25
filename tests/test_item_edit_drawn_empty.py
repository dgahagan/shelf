"""An edit form that is older than a fetch keeps what the fetch filled in.

The form names the controls it drew empty (`drawn_empty`); the route skips one
of those that comes back empty. Without that rule a form opened before **Fetch
synopsis** or **Fetch Missing Series** emptied the result on Save.

A skipped key also leaves the route's `fields`, so a collision with another live
item is judged by the constraint SQLite names, not by which keys are left.
"""
import ast
import inspect
import sqlite3

import pytest

from app.routers import items
from tests.conftest import _insert_item, _insert_location
from tests.test_item_edit_asin import _rendered_form

FETCHED = {
    "description": "A long way home.", "series_name": "Tides", "series_position": 2.0,
    "series_label": "2A", "publisher": "Harbour", "page_count": 320, "language": "fr",
}
# Always submitted with a value of their own.
NEVER_EMPTY = {"title", "media_type", "owned", "wishlisted"}


def _row(db, item_id):
    return dict(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())


def _update(db, item_id, **values):
    db.execute(f"UPDATE items SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
               (*values.values(), item_id))
    db.commit()


def _save(client, item_id, data, error=None):
    resp = client.post(f"/api/items/{item_id}", data=data, follow_redirects=False)
    assert resp.status_code == 303, resp.text[:200]
    if error is None:
        assert "error=" not in resp.headers["location"]
    else:
        assert f"error={error}" in resp.headers["location"]
    return resp


def _loop_keys():
    """The keys of `update_item`'s loop, read from its source."""
    tree = ast.parse(inspect.getsource(items.update_item))
    [loop] = [n for n in ast.walk(tree) if isinstance(n, ast.For)
              and isinstance(n.target, ast.Name) and n.target.id == "key" and isinstance(n.iter, ast.Tuple)]
    return {e.value for e in loop.iter.elts}


# --- an older form keeps what was filled in since ----------------------------


def test_a_form_older_than_a_fetch_keeps_the_fetched_values(editor_client, db):
    item_id = _insert_item(db, title="Moon", isbn="9780000000111")
    shelf = _insert_location(db, "Rack")
    db.commit()
    _, form = _rendered_form(editor_client, item_id)
    _update(db, item_id, location_id=shelf, **FETCHED)

    _save(editor_client, item_id, form | {"notes": "Signed by the author"})
    row = _row(db, item_id)
    assert {k: row[k] for k in FETCHED} == FETCHED
    assert row["location_id"] == shelf
    assert row["notes"] == "Signed by the author"


SERIES = ("series_name", "series_position", "series_label")


@pytest.mark.parametrize("drawn, typed, saved", [
    # Another series: the number belongs to the fetched one and goes with it.
    ({}, {"series_name": "Mine"}, ("Mine", None, None)),
    ({"series_name": "Old"}, {"series_name": "Mine"}, ("Mine", None, None)),
    ({"series_name": "Old"}, {"series_name": ""}, (None, None, None)),
    # The form saves the old name over a fetched one: still not its number.
    ({"series_name": "Old"}, {}, ("Old", None, None)),
    ({}, {"series_name": "Mine", "series_position": "7"}, ("Mine", 7.0, None)),
    # The same series, or only a number: the other half is kept.
    ({}, {"series_name": "Tides"}, ("Tides", 2.0, "2A")),
    ({}, {"series_position": "7"}, ("Tides", 7.0, None)),
], ids=["typed", "renamed", "emptied", "older name", "both typed", "same name", "number only"])
def test_a_series_name_and_its_number_stay_together(editor_client, db, drawn, typed, saved):
    item_id = _insert_item(db, title="Moon", isbn="9780000000111")
    db.commit()
    if drawn:
        _update(db, item_id, **drawn)
    _, form = _rendered_form(editor_client, item_id)
    _update(db, item_id, **{k: FETCHED[k] for k in SERIES})

    _save(editor_client, item_id, form | typed)
    row = _row(db, item_id)
    assert tuple(row[k] for k in SERIES) == saved


def test_a_form_without_the_list_behaves_as_before(editor_client, db):
    """A page opened before the upgrade, or a client of its own."""
    item_id = _insert_item(db, title="Moon", isbn="9780000000111")
    db.commit()
    _, form = _rendered_form(editor_client, item_id)
    del form["drawn_empty"]
    _update(db, item_id, **FETCHED)
    _save(editor_client, item_id, form)
    assert [_row(db, item_id)[k] for k in FETCHED] == [None] * len(FETCHED)


def test_a_value_that_was_shown_and_emptied_is_cleared(editor_client, db):
    item_id = _insert_item(db, title="Moon", isbn="9780000000111")
    _update(db, item_id, **FETCHED)
    _, form = _rendered_form(editor_client, item_id)
    assert form["series_position"] == "2A"
    _save(editor_client, item_id, form | {"description": "", "series_position": ""})
    row = _row(db, item_id)
    assert (row["description"], row["series_position"], row["series_label"]) == (None, None, None)
    assert row["series_name"] == "Tides"


def test_a_typed_value_wins_over_a_fetched_one(editor_client, db):
    item_id = _insert_item(db, title="Moon", isbn="9780000000111")
    db.commit()
    _, form = _rendered_form(editor_client, item_id)
    _update(db, item_id, **FETCHED)
    _save(editor_client, item_id, form | {"description": "Mine", "page_count": "12"})
    row = _row(db, item_id)
    assert (row["description"], row["page_count"], row["publisher"]) == ("Mine", 12, "Harbour")


# --- which names the form lists -----------------------------------------------


EMPTY = {}
FULL = FETCHED | {
    "subtitle": "S", "original_title": "O", "authors": "A", "upc": "0012345678905", "publish_year": 1999,
    "narrator": "N", "duration_mins": 90, "notes": "N", "manual_value": 4.5, "asin": "B0D1234567",
    "min_players": 1, "max_players": 4, "min_age": 8, "disc_format": "dvd", "platform": "switch",
}
ZEROS = {"publish_year": 0, "page_count": 0, "series_position": 0.0, "manual_value": 0.0, "min_age": 0}
UNLISTED = {"platform": "no-such-console", "disc_format": "laserdisc", "language": "tlh"}


@pytest.mark.parametrize("values", [EMPTY, FULL, ZEROS, UNLISTED], ids=["empty", "full", "zeros", "unlisted"])
def test_the_form_lists_exactly_the_controls_it_shows_empty(editor_client, db, values):
    item_id = _insert_item(db, title="Moon", isbn="9780000000111")
    _update(db, item_id, **{"notes": None} | values)
    _, form = _rendered_form(editor_client, item_id)
    listed = form["drawn_empty"].split()
    assert set(listed) == {k for k in _loop_keys() - NEVER_EMPTY if form[k] == ""}
    assert len(listed) == len(set(listed))
    if values is UNLISTED:
        assert {"platform", "disc_format"} <= set(listed) and "language" not in listed


def test_an_unlisted_reading_status_counts_as_empty(editor_client, db):
    """A status its type's select does not offer shows as None."""
    item_id = _insert_item(db, title="Moon", isbn="9780000000111")
    owner = db.execute("SELECT id FROM users ORDER BY id DESC LIMIT 1").fetchone()["id"]
    db.execute("INSERT OR REPLACE INTO user_item_state (user_id, item_id, reading_status) VALUES (?, ?, 'skimmed')",
               (owner, item_id))
    db.commit()
    _, form = _rendered_form(editor_client, item_id)
    assert form["reading_status"] == "" and "reading_status" in form["drawn_empty"].split()


def test_an_empty_item_lists_every_name_of_the_route(editor_client, db):
    """A field added to the route's loop has to be added to the form's list."""
    item_id = _insert_item(db, title="Moon", isbn=None)
    db.commit()
    _, form = _rendered_form(editor_client, item_id)
    assert set(form["drawn_empty"].split()) == _loop_keys() - NEVER_EMPTY


# --- a collision with another live item is still refused ----------------------


def test_an_isbn_another_item_holds_is_refused_from_a_form_with_no_upc(editor_client, db):
    _insert_item(db, title="Sun", isbn="9780306406157")
    item_id = _insert_item(db, title="Moon", isbn="9780000000111")
    db.commit()
    _, form = _rendered_form(editor_client, item_id)
    assert "upc" in form["drawn_empty"].split()
    before = _row(db, item_id)
    resp = _save(editor_client, item_id, form | {"isbn": "9780306406157", "notes": "x"}, "isbn_conflict")
    assert _row(db, item_id) == before
    page = editor_client.get(resp.headers["location"]).text
    assert "That ISBN is already assigned to another item of this media type." in page


def test_a_new_type_that_collides_on_a_upc_filled_in_since_is_refused(editor_client, db):
    """`media_type` is half of both unique keys (G279)."""
    other = _insert_item(db, title="Sun", isbn=None, media_type="dvd")
    item_id = _insert_item(db, title="Moon", isbn=None, media_type="cd")
    db.commit()
    _update(db, other, upc="0012345678905")
    _, form = _rendered_form(editor_client, item_id)
    _update(db, item_id, upc="0012345678905")
    before = _row(db, item_id)
    _save(editor_client, item_id, form | {"media_type": "dvd"}, "upc_conflict")
    assert _row(db, item_id) == before


def test_another_integrity_error_is_not_swallowed(editor_client, db, monkeypatch):
    item_id = _insert_item(db, title="Moon", isbn="9780000000111")
    db.commit()

    def broken(*args, **kwargs):
        raise sqlite3.IntegrityError("FOREIGN KEY constraint failed")

    monkeypatch.setattr(items, "update_item_fields", broken)
    with pytest.raises(sqlite3.IntegrityError):
        editor_client.post(f"/api/items/{item_id}", data={"title": "x", "upc": ""})
