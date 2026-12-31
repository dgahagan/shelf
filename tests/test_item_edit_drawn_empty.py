"""An edit form that is older than a fetch keeps what the fetch filled in.

The form names the controls it drew empty (`drawn_empty`); the route skips one
of those that comes back empty. Without that rule a form opened before **Fetch
synopsis** or **Fetch Missing Series** emptied the result on Save.

A skipped key also leaves the route's `fields`, so a collision with another live
item is judged by the constraint SQLite names, not by which keys are left.
"""
import ast
import inspect
import re
import sqlite3
from html.parser import HTMLParser

import pytest

from app.routers import items
from app.services import edit_form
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
    """The keys of `_save_edit`'s loop, read from its source."""
    tree = ast.parse(inspect.getsource(items._save_edit))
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
    "min_players": 1, "max_players": 4, "min_age": 8, "piece_count": 500, "disc_format": "dvd", "platform": "switch",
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


# --- values that belong together ----------------------------------------------


BARCODE = "4006381333931"
PLAYERS = ("min_players", "max_players")
GAME = {"platform": "switch", "disc_format": "dvd", "min_players": 2, "max_players": 4, "min_age": 8}


def _opened_form(client, db, item_id, drawn=None, since=None):
    """The form as drawn over `drawn`; `since` is filled in after that."""
    _update(db, item_id, **(drawn or {"notes": None}))
    _, form = _rendered_form(client, item_id)
    if since:
        _update(db, item_id, **since)
    return form


def _new(db, media_type, **values):
    item_id = _insert_item(db, title="Tidefall", isbn=None, media_type=media_type)
    _update(db, item_id, **values) if values else db.commit()
    return item_id


@pytest.mark.parametrize("drawn, since, typed, saved", [
    # The person's number wins over a fetched one that contradicts it.
    ({}, (2, 4), {"min_players": "5"}, (5, None)),
    ({}, (2, 4), {"max_players": "1"}, (None, 1)),
    ({"min_players": 2}, (2, 4), {"min_players": "5"}, (5, None)),
    # A fetched number that fits stays, equal numbers included.
    ({}, (2, 4), {"min_players": "3"}, (3, 4)),
    ({}, (2, 4), {"min_players": "4"}, (4, 4)),
    ({}, (2, 4), {}, (2, 4)),
    ({}, (None, None), {"min_players": "5"}, (5, None)),
    ({}, (None, None), {"min_players": "4", "max_players": "4"}, (4, 4)),
    # Zero is a number, not an empty field.
    ({}, (2, 4), {"max_players": "0"}, (None, 0)),
    # A row that is inverted already does not block another edit.
    ({"min_players": 5, "max_players": 4}, (5, 4), {}, (5, 4)),
    ({"min_players": 5}, (5, 4), {}, (5, 4)),
    # A shown number that the person empties goes, and the other stays.
    ({"min_players": 5, "max_players": 4}, (5, 4), {"min_players": ""}, (None, 4)),
])
def test_the_players_are_judged_as_a_pair(editor_client, db, drawn, since, typed, saved):
    item_id = _new(db, "board_game")
    form = _opened_form(editor_client, db, item_id, drawn, dict(zip(PLAYERS, since)))
    _save(editor_client, item_id, form | {"notes": "x"} | typed)
    row = _row(db, item_id)
    assert (tuple(row[k] for k in PLAYERS), row["notes"]) == (saved, "x")


@pytest.mark.parametrize("drawn, typed", [
    ({}, {"min_players": "5", "max_players": "4"}),
    ({"min_players": 2, "max_players": 4}, {"min_players": "5"}),
    ({"min_players": 2, "max_players": 4}, {"max_players": "1"}),
    # A repair that still leaves them the wrong way round.
    ({"min_players": 5, "max_players": 4}, {"min_players": "6"}),
])
def test_two_numbers_the_person_knows_are_refused_and_never_cleared(editor_client, db, drawn, typed):
    item_id = _new(db, "board_game")
    form = _opened_form(editor_client, db, item_id, drawn)
    before = _row(db, item_id)
    resp = _save(editor_client, item_id, form | {"title": "Another title"} | typed, "players_order")
    assert resp.headers["location"] == f"/item/{item_id}/edit?error=players_order"
    assert _row(db, item_id) == before
    page = editor_client.get(resp.headers["location"]).text
    [banner] = re.findall(r'data-testid="edit-error"[^>]*>\s*([^<]*?)\s*<', page)
    assert banner == "The minimum number of players is above the maximum. Nothing was saved."


@pytest.mark.parametrize("stored, typed", [("max_players", "min_players"), ("min_players", "max_players")])
def test_a_limit_that_is_text_does_not_stop_the_save(editor_client, db, stored, typed):
    """An archive edited by hand can put a word there while the form is open."""
    item_id = _new(db, "board_game")
    form = _opened_form(editor_client, db, item_id, since={stored: "many"})
    _save(editor_client, item_id, form | {"notes": "x", typed: "3"})
    row = _row(db, item_id)
    assert (row[stored], row[typed], row["notes"]) == ("many", 3, "x")


@pytest.mark.parametrize("limits, saved", [(("5", "4"), (None, None)), (("2", "4"), (2, 4))])
def test_an_impossible_pair_that_left_the_screen_does_not_stop_the_save(editor_client, db, limits, saved):
    """Typed, and then another type hid the fields. Nobody could see what is refused."""
    item_id = _new(db, "board_game", upc=BARCODE)
    form = _opened_form(editor_client, db, item_id)
    row = _retype(editor_client, db, item_id, form, "book", min_players=limits[0], max_players=limits[1])
    assert tuple(row[k] for k in PLAYERS) == saved


@pytest.mark.parametrize("drawn", [{"min_players": 2}, {"max_players": 4}, {"min_age": 8}])
def test_an_impossible_pair_that_is_on_the_screen_is_refused_for_every_type(editor_client, db, drawn):
    """The form keeps the three fields in sight when it was opened with one of them."""
    item_id = _new(db, "board_game", upc=BARCODE)
    form = _opened_form(editor_client, db, item_id, drawn)
    before = _row(db, item_id)
    _save(editor_client, item_id, form | {"media_type": "book", "min_players": "5", "max_players": "4"},
          "players_order")
    assert _row(db, item_id) == before


def test_a_form_without_the_list_never_loses_a_number(editor_client, db):
    """Without `drawn_empty` nothing is known to be unseen, so the pair is refused."""
    item_id = _new(db, "board_game", min_players=2, max_players=4)
    before = _row(db, item_id)
    _save(editor_client, item_id, {"title": "New", "min_players": "5"}, "players_order")
    assert _row(db, item_id) == before
    _save(editor_client, item_id, {"title": "New", "min_players": "3"})
    assert [_row(db, item_id)[k] for k in PLAYERS] == [3, 4]


def _retype(client, db, item_id, form, media_type, **typed):
    """Save another media type, and see that the barcode came through (G303)."""
    _save(client, item_id, form | {"media_type": media_type} | typed)
    row = _row(db, item_id)
    assert (row["media_type"], row["upc"]) == (media_type, BARCODE)
    return row


def test_a_new_type_drops_what_the_form_never_showed(editor_client, db):
    item_id = _new(db, "board_game", upc=BARCODE)
    form = _opened_form(editor_client, db, item_id, since=GAME)
    assert set(GAME) <= set(form["drawn_empty"].split())
    row = _retype(editor_client, db, item_id, form, "book")
    assert {k: row[k] for k in GAME} == dict.fromkeys(GAME)


def test_a_new_type_keeps_its_own_unseen_fields(editor_client, db):
    item_id = _new(db, "board_game", upc=BARCODE)
    form = _opened_form(editor_client, db, item_id, since=GAME)
    row = _retype(editor_client, db, item_id, form, "video_game")
    assert {k: row[k] for k in GAME} == dict.fromkeys(GAME) | {"platform": "switch"}


def test_a_new_type_keeps_what_the_form_showed(editor_client, db):
    shown = {"platform": "switch", "disc_format": "dvd", "min_players": 2, "max_players": 4, "min_age": 0,
             "narrator": "Ada", "asin": "B0D1234567"}
    item_id = _new(db, "board_game", upc=BARCODE)
    form = _opened_form(editor_client, db, item_id, shown)
    row = _retype(editor_client, db, item_id, form, "book")
    assert {k: row[k] for k in shown} == shown


def test_a_new_type_keeps_what_was_typed(editor_client, db):
    item_id = _new(db, "board_game", upc=BARCODE)
    form = _opened_form(editor_client, db, item_id, since=GAME | {"narrator": "Fetched"})
    row = _retype(editor_client, db, item_id, form, "book", narrator="Ada", min_age="6", platform="ps5",
                  min_players="9")
    assert [row[k] for k in ("narrator", "min_age", "platform", "min_players", "max_players", "disc_format")] == \
        ["Ada", 6, "ps5", 9, None, None]


def test_a_new_type_keeps_every_field_that_several_types_use(editor_client, db):
    since = FETCHED | {"duration_mins": 90, "subtitle": "S", "authors": "A", "publish_year": 1999}
    item_id = _new(db, "audiobook", upc=BARCODE)
    form = _opened_form(editor_client, db, item_id, since=since)
    row = _retype(editor_client, db, item_id, form, "ebook")
    assert {k: row[k] for k in since} == since


def test_an_audiobook_that_becomes_an_ebook_drops_only_the_unseen(editor_client, db):
    item_id = _new(db, "audiobook", upc=BARCODE)
    form = _opened_form(editor_client, db, item_id, {"narrator": "Ada"}, {"asin": "B0D1234567"})
    row = _retype(editor_client, db, item_id, form, "ebook")
    assert (row["narrator"], row["asin"]) == ("Ada", None)


@pytest.mark.parametrize("values", [{"platform": "no-such-console"}, {"disc_format": "laserdisc"}])
def test_a_new_type_keeps_a_choice_that_left_the_list(editor_client, db, values):
    """Its select shows it as empty, but a person chose it once: no search did."""
    [(key, value)] = values.items()
    item_id = _new(db, "board_game", upc=BARCODE)
    form = _opened_form(editor_client, db, item_id, values)
    assert key in form["drawn_empty"].split()
    assert _retype(editor_client, db, item_id, form, "book")[key] == value


@pytest.mark.parametrize("stored, posted", [("book", "book"), ("book", "kids_book")])
def test_the_same_type_drops_nothing(editor_client, db, stored, posted):
    """`kids_book` is what an old form sends for a book."""
    item_id = _new(db, stored, upc=BARCODE)
    form = _opened_form(editor_client, db, item_id, since=GAME)
    _save(editor_client, item_id, form | {"media_type": posted})
    row = _row(db, item_id)
    assert row["media_type"] == stored and {k: row[k] for k in GAME} == GAME


def test_a_new_type_without_the_list_drops_only_what_was_sent_empty(editor_client, db):
    item_id = _new(db, "board_game", upc=BARCODE, **GAME)
    _save(editor_client, item_id, {"media_type": "book", "min_age": ""})
    row = _row(db, item_id)
    assert {k: row[k] for k in GAME} == GAME | {"min_age": None}


@pytest.mark.parametrize("type_now", ["video_game", "ebook"])
def test_a_form_whose_type_nobody_changed_drops_nothing(editor_client, db, type_now):
    """The type changed in another tab, where somebody chose the platform too. This
    form posts the type it was drawn with, as every save does."""
    item_id = _new(db, "board_game", upc=BARCODE)
    form = _opened_form(editor_client, db, item_id, since=GAME | {"media_type": type_now})
    row = _retype(editor_client, db, item_id, form, "board_game")
    assert {k: row[k] for k in GAME} == GAME


def test_a_form_that_does_not_say_its_type_drops_nothing(editor_client, db):
    """A page of 0.160.2, open during the upgrade."""
    item_id = _new(db, "board_game", upc=BARCODE)
    form = _opened_form(editor_client, db, item_id, since=GAME)
    assert form.pop("drawn_media_type") == "board_game"
    row = _retype(editor_client, db, item_id, form, "book")
    assert {k: row[k] for k in GAME} == GAME


def test_a_refused_save_drops_nothing(editor_client, db):
    item_id = _new(db, "board_game", upc=BARCODE)
    form = _opened_form(editor_client, db, item_id, since=GAME)
    before = _row(db, item_id)
    _save(editor_client, item_id, form | {"media_type": "book", "isbn": "9780306406158"}, "invalid_isbn")
    assert _row(db, item_id) == before


class _Homes(HTMLParser):
    """Each named control of the edit form -> the types of the nearest block that names some."""

    def __init__(self):
        super().__init__()
        self.open, self.homes = [], {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("input", "select", "textarea") and a.get("name"):
            self.homes[a["name"]] = next((t for _, t in reversed(self.open) if t), None)
        if tag in ("div", "section", "form"):
            self.open.append((tag, a.get("data-media-types")))

    def handle_endtag(self, tag):
        if tag in ("div", "section", "form"):
            self.open.pop()


def test_the_type_table_is_what_the_form_shows(editor_client, db):
    item_id = _new(db, "book")
    parser = _Homes()
    parser.feed(_rendered_form(editor_client, item_id)[0])
    one_type = {k: v for k, v in parser.homes.items() if v and len(v.split()) == 1}
    assert one_type.pop("duration_mins") == "audiobook"  # several types use it
    assert edit_form.TYPE_FIELDS == one_type
