"""The trip list: whose status picks the suggestions, what fits in a bag, and
one packing list per library (app/services/trip.py)."""

import io
import json
import re
import zipfile
from html import unescape
from pathlib import Path

import pytest

from app import household
from app.database import get_db
from app.features import feature_enabled, set_feature_enabled
from app.services import api_tokens, item_copies, item_write, lists, trip
from tests.conftest import _create_reader, _create_user, _insert_borrower, _insert_item, _insert_location, signed_in
from tests.test_base_path_render import _escapes
from tests.test_features_gate import assert_disabled_page, assert_toast, off


APP_DIR = Path(__file__).resolve().parents[1] / "app"


def _item(db, title, **fields):
    fields.setdefault("owned", 1)
    fields.setdefault("isbn", None)
    return _insert_item(db, title=title, **fields)


def _status(item_id, user_id, status):
    with household.user_scope(user_id), get_db() as db:
        item_write.update_item_fields(db, item_id, {"reading_status": status})


def _suggest(user_id, q=""):
    with household.user_scope(user_id), get_db() as db:
        found = trip.suggestions(db, q, lending=feature_enabled("lending"), series=feature_enabled("series"))
    return {k: [r["title"] for r in v["rows"]] for k, v in found.items()}


def _add(*item_ids):
    """`trip.add` as the route calls it: how many are on the list afterwards."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        return trip.add(db, list(item_ids), lending=feature_enabled("lending"))


def _listing():
    with get_db() as db:
        return trip.listing(db, lending=feature_enabled("lending"))


def _copy(db, item_id, number=1, location_id=None, missing=None):
    return db.execute(
        "INSERT INTO item_copies (item_id, copy_number, is_primary, location_id, missing_since) "
        "VALUES (?, ?, ?, ?, ?) RETURNING id",
        (item_id, number, int(number == 1), location_id, missing)).fetchone()[0]


def _lend(db, item_id, name="Sam"):
    db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)",
               (item_id, _insert_borrower(db, name=name)))


@pytest.fixture
def reader():
    return _create_user("reader", "password123", "Reader", "editor")["id"]


MISSING = "2026-01-02"


def _depart(db, item_id, copy_id):
    """The last copy left, and the person still owns the book another way."""
    item_copies.depart_copy(db, copy_id, on="2026-01-02", reason="given_away", note=None)
    db.execute("UPDATE items SET owned = 1 WHERE id = ?", (item_id,))


def _case(db, name):
    """One book in the state `name` says."""
    if name in ("ebook", "audiobook", "dvd", "comic", "manga"):
        return _item(db, "Alpha", media_type=name)
    item = _item(db, "Alpha", owned=int(name != "not owned"))
    if name in ("one copy", "in trash", "not owned"):
        _copy(db, item)
    elif name == "one of two missing":
        _copy(db, item, missing=MISSING)
        _copy(db, item, 2)
    elif name == "the only one missing":
        _copy(db, item, missing=MISSING)
    elif name == "lent":
        _copy(db, item)
        _lend(db, item)
    elif name == "last copy left":
        _depart(db, item, _copy(db, item))
    elif name == "one of two left":
        _depart(db, item, _copy(db, item))
        _copy(db, item, 2)
    elif name == "copies only in trash":
        item_copies.trash_copy(db, _copy(db, item))
    elif name == "a left copy in trash":
        copy = _copy(db, item)
        _depart(db, item, copy)
        db.execute("UPDATE item_copies SET deleted_at = datetime('now') WHERE id = ?", (copy,))
    if name == "in trash":
        item_write.trash_item(db, item)
    return item


@pytest.mark.parametrize("name, fits", [
    ("no copy recorded", True), ("one copy", True), ("one of two missing", True),
    ("one of two left", True), ("copies only in trash", True), ("a left copy in trash", True),
    ("comic", True), ("manga", True),
    ("the only one missing", False), ("lent", False), ("last copy left", False),
    ("not owned", False), ("in trash", False),
    ("ebook", False), ("audiobook", False), ("dvd", False),
])
def test_what_can_go_in_the_bag(db, reader, name, fits):
    """One rule for the suggestions, the search and `add`."""
    item = _case(db, name)
    db.commit()
    assert _suggest(reader)["other"] == (["Alpha"] if fits else [])
    assert _suggest(reader, "alp") == {"found": ["Alpha"] if fits else []}
    assert _add(item) == int(fits)
    assert [r["id"] for r in _listing()] == ([item] if fits else [])


def test_with_lending_off_a_loan_hides_nothing(db, reader):
    """Nobody could see or end the loan that hides the book."""
    item = _case(db, "lent")
    db.commit()
    off("lending")
    assert _suggest(reader)["other"] == _suggest(reader, "alp")["found"] == ["Alpha"]
    assert _add(item) == 1
    assert [(r["title"], r["note"]) for r in _listing()] == [("Alpha", None)]


def test_a_started_series_gives_its_next_unread_volume_only(db, reader):
    vol = {n: _item(db, f"Saga {n}", series_name="Saga" if n != 3 else "saga", series_position=n)
           for n in (1, 2, 3, 4)}
    _item(db, "Fresh 1", series_name="Fresh", series_position=1)
    db.commit()
    _status(vol[1], reader, "read")
    _status(vol[2], reader, "reading")
    _status(vol[4], reader, "want_to_read")
    assert _suggest(reader) == {"next": ["Saga 3"], "want": ["Saga 4"], "other": ["Fresh 1"]}


def test_a_next_volume_the_library_does_not_own_is_not_skipped(db, reader):
    first = _item(db, "Saga 1", series_name="Saga", series_position=1)
    _item(db, "Saga 2", series_name="Saga", series_position=2, owned=0)
    _item(db, "Saga 3", series_name="Saga", series_position=3)
    db.commit()
    _status(first, reader, "read")
    assert _suggest(reader) == {"next": [], "want": [], "other": ["Saga 3"]}


def _saga(db, reader, statuses, **fields):
    """Volumes of one series, number -> the reader's status."""
    ids = {n: _item(db, f"Saga {n}", series_name="Saga", series_position=n, **fields) for n in statuses}
    db.commit()
    for n, status in statuses.items():
        if status:
            _status(ids[n], reader, status)
    return ids


def test_the_next_volume_follows_the_one_being_read(db, reader):
    _saga(db, reader, {1: "read", 2: "reading", 3: None, 4: None})
    assert _suggest(reader) == {"next": ["Saga 3"], "want": [], "other": ["Saga 4"]}


def test_a_film_watched_does_not_move_the_books(db, reader):
    film = _item(db, "Saga film 5", series_name="Saga", series_position=5, media_type="dvd")
    _saga(db, reader, {1: "read", 2: None, 6: None})
    _status(film, reader, "read")
    assert _suggest(reader)["next"] == ["Saga 2"]


@pytest.mark.parametrize("there", ["wishlist", "ebook"])
def test_a_next_number_that_is_not_on_paper_here_suggests_nothing(db, reader, there):
    _saga(db, reader, {1: "read", 3: None})
    two = _item(db, "Saga 2", series_name="Saga", series_position=2,
                media_type="ebook" if there == "ebook" else "book", owned=int(there == "ebook"))
    if there == "wishlist":
        lists.add(db, lists.WISHLIST, two)
    db.commit()
    assert _suggest(reader) == {"next": [], "want": [], "other": ["Saga 3"]}


def test_a_missing_number_is_named_and_not_the_books_own(editor_client, db):
    """#2 is read, #3 is not here at all, #4 is suggested."""
    user = db.execute("SELECT id FROM users WHERE username = 'editor'").fetchone()[0]
    ids = _saga(db, user, {1: "read", 2: "read", 4: None})
    page = editor_client.get("/trip?plan=1").text
    assert 'data-testid="trip-section-next"' in page
    note = re.search(rf'data-testid="trip-missing-{ids[4]}">([^<]*)<', page)[1]
    assert note == "#3 is missing"
    assert "Saga #4" in page and "#4 is missing" not in page


def test_the_number_shown_is_the_books_own_label(editor_client, db):
    _item(db, "Odd one", series_name="Saga", series_position=3.10, series_label="3.10")
    db.commit()
    assert "Saga #3.10" in editor_client.get("/trip?plan=1").text


def test_with_series_off_there_is_no_first_part(editor_client, db):
    user = db.execute("SELECT id FROM users WHERE username = 'editor'").fetchone()[0]
    ids = _saga(db, user, {1: "read", 2: "want_to_read", 3: None})
    off("series")
    assert _suggest(user) == {"want": ["Saga 2"], "other": ["Saga 3"]}
    page = editor_client.get("/trip?plan=1").text
    assert "trip-section-next" not in page and f"trip-pick-{ids[2]}" in page


def test_a_listed_book_is_not_suggested_again(db, reader):
    ids = _saga(db, reader, {1: "read", 2: None, 3: None})
    assert _add(ids[2]) == 1
    # Volume 2 is on the list, and volume 3 does not take its place.
    assert _suggest(reader) == {"next": [], "want": [], "other": ["Saga 3"]}
    assert _suggest(reader, "saga") == {"found": ["Saga 1", "Saga 3"]}


def test_the_suggestions_follow_the_reader_who_asks(db, reader):
    other = _create_user("second", "password123", "Second", "editor")["id"]
    book = _item(db, "Shared")
    db.commit()
    _status(book, reader, "read")
    assert _suggest(reader)["other"] == []
    assert _suggest(other)["other"] == ["Shared"]


def test_the_other_unread_books_are_newest_first(db, reader, monkeypatch):
    """Two came in at the same moment: the one added last is first."""
    for title, day in (("Middle", 2), ("Tied, first", 3), ("Oldest", 1), ("Tied, last", 3)):
        book = _item(db, title)
        db.execute("UPDATE items SET created_at = ? WHERE id = ?", (f"2026-01-0{day} 10:00:00", book))
    db.commit()
    assert _suggest(reader)["other"] == ["Tied, last", "Tied, first", "Middle", "Oldest"]
    monkeypatch.setattr(trip, "SECTION_MAX", 1)
    assert _suggest(reader)["other"] == ["Tied, last"]


def test_search_reaches_a_book_past_the_limit(db, reader, monkeypatch):
    monkeypatch.setattr(trip, "SECTION_MAX", 1)
    _item(db, "100% Wool")
    _item(db, "Newest")
    db.commit()
    with household.user_scope(reader), get_db() as conn:
        other = trip.suggestions(conn, lending=True, series=True)["other"]
    assert (len(other["rows"]), other["total"]) == (1, 2)
    assert _suggest(reader, "0% w") == {"found": ["100% Wool"]}
    assert _suggest(reader, "_") == _suggest(reader, "\\") == _suggest(reader, "1%l") == {"found": []}


def test_search_reaches_every_volume_of_a_long_series_by_its_number(db, reader):
    """All 51 share title, author and series, so only the number tells them apart."""
    ids = [_item(db, "Saga", authors="Ann", series_name="Saga", series_position=n) for n in range(1, 52)]
    special = _item(db, "Saga", series_name="Saga", series_position=44, series_label="44a")
    half = _item(db, "Saga", series_name="Saga", series_position=2.5)
    _item(db, "Else", series_name="Other", series_position=51)
    db.commit()
    _status(ids[50], reader, "read")

    def found(q):
        with household.user_scope(reader), get_db() as conn:
            rows = trip.suggestions(conn, q, lending=True, series=True)["found"]
        return [r["id"] for r in rows["rows"]], rows["total"]
    assert found("saga")[1] == 53 and ids[50] not in found("saga")[0]
    for q in ("Saga 51", "51 saga", "  saga   #51 ", "ann saga 51"):
        assert found(q) == ([ids[50]], 1), q
    assert found("saga 44A") == ([special], 1)
    assert found("saga 44") == ([ids[43], special], 2)
    assert found("saga 2.5") == ([half], 1)
    # A number is a whole number, not a piece of one, and every word must fit.
    assert found("saga 5") == ([ids[4]], 1)
    assert found("saga 510")[1] == found("saga nosuch")[1] == found("saga " + "9" * 190)[1] == 0


def test_search_finds_read_books_by_title_author_and_series(editor_client, db):
    user = db.execute("SELECT id FROM users WHERE username = 'editor'").fetchone()[0]
    read = _item(db, "Zebra", authors="Ann Moon")
    _item(db, "Moon", authors="Bo")
    _item(db, "Apple", series_name="Moonlight", series_position=1)
    _item(db, "Else")
    db.commit()
    _status(read, user, "read")
    assert _suggest(user, "moon") == {"found": ["Apple", "Moon", "Zebra"]}
    page = editor_client.get("/trip?plan=1&q=moon").text
    assert 'data-testid="trip-section-found"' in page and f"trip-pick-{read}" in page
    assert 'data-testid="trip-add"' in page
    assert 'data-testid="trip-nothing"' in editor_client.get("/trip?plan=1&q=nosuch").text


def test_the_list_is_in_walking_order_and_says_why_a_book_is_not_there(db):
    attic, hall = _insert_location(db, name="attic"), _insert_location(db, name="Hall")
    both = _item(db, "Both")
    _copy(db, both, location_id=hall)
    _copy(db, both, 2, location_id=attic)
    half = _item(db, "Half")
    _copy(db, half, location_id=attic, missing=MISSING)
    _copy(db, half, 2, location_id=hall)
    lost, lent, gone = _item(db, "Lost"), _item(db, "Lent"), _item(db, "Gone")
    _copy(db, lost, location_id=hall)
    unplaced = _item(db, "Unplaced", location_id=hall)
    _copy(db, unplaced)
    nowhere = _item(db, "A nowhere")
    sold = _item(db, "Sold", location_id=hall)
    legacy = _item(db, "Legacy", location_id=hall)
    departed = _copy(db, gone, location_id=hall)
    db.commit()
    ids = (both, half, lost, lent, gone, unplaced, nowhere, sold, legacy)
    assert _add(*ids) == len(ids)
    db.execute("UPDATE item_copies SET missing_since = ? WHERE item_id = ?", (MISSING, lost))
    _depart(db, gone, departed)
    db.execute("UPDATE items SET owned = 0 WHERE id = ?", (sold,))
    _lend(db, lent)
    _lend(db, sold, "Kim")  # a book that is gone says only that
    db.commit()
    rows = [(r["title"], r["location"], r["note"], r["lent_to"] if r["note"] == "lent" else None)
            for r in _listing()]
    assert rows == [
        ("Both", "attic, Hall", None, None),
        ("Half", "Hall", None, None),
        ("Legacy", "Hall", None, None),
        ("Lost", "Hall", "missing", None),
        ("Sold", "Hall", "gone", None),
        ("A nowhere", None, None, None),
        ("Gone", None, "gone", None),
        ("Lent", None, "lent", "Sam"),
        ("Unplaced", None, None, None),
    ]
    with get_db() as conn:
        assert [r["title"] for r in trip.listing(conn, lending=True, item_id=lent)] == ["Lent"]
        assert trip.counts(conn) == {"total": 9, "packed": 0}
    off("lending")
    assert {r["title"]: r["note"] for r in _listing()}["Lent"] is None


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]


def _press(client, item_id, state):
    return client.post(f"/api/trip/{item_id}", data={"state": state})


def _box(html, item_id):
    """What the box says: True, False, or None when the row has none."""
    m = re.search(rf'<button[^>]*id="trip-pack-{item_id}"[^>]*aria-checked="(true|false)"', html, re.S)
    return m and m[1] == "true"


def _clear(client):
    """Press the button of the page as it is drawn now."""
    vals = re.search(r"""/api/trip/clear" hx-vals='([^']*)'""", client.get("/trip").text)[1]
    return client.post("/api/trip/clear", data=json.loads(vals))


def test_plan_pack_and_clear(editor_client, db):
    loc = _insert_location(db, name="Hall")
    a = _item(db, "Alpha", location_id=loc, authors="Ann")
    b = _item(db, "Beta")
    ebook = _item(db, "Ebook", media_type="ebook")
    db.commit()
    empty = editor_client.get("/trip")
    assert 'data-testid="trip-empty"' in empty.text and 'id="trip-progress"' in empty.text
    assert empty.headers["cache-control"] == "no-store"
    page = editor_client.get("/trip?plan=1").text
    assert f'data-testid="trip-pick-{a}"' in page and f"trip-pick-{ebook}" not in page

    # Some fit and one does not: the ones that fit go on the list.
    added = editor_client.post("/api/trip/add", data={"item_ids": [a, b, ebook]})
    assert (added.status_code, added.headers["HX-Redirect"], added.text) == (200, f"/trip?left_out={ebook}", "")
    html = editor_client.get("/trip").text
    assert "0 of 2 packed" in html and "Hall" in html and "Ann" in html
    assert (_box(html, a), _box(html, b), _box(html, ebook)) == (False, False, None)
    assert f"trip-pick-{a}" not in editor_client.get("/trip?plan=1").text

    assert _box(_press(editor_client, a, "packed").text, a) is True
    assert _box(editor_client.get("/trip").text, a) is True
    cleared = _clear(editor_client)
    assert (cleared.status_code, cleared.headers["HX-Redirect"]) == (200, "/trip")
    assert 'data-testid="trip-empty"' in editor_client.get("/trip").text


@pytest.mark.parametrize("state, sends, rows", [
    ("packed", "listed", [1]), ("listed", "packed", [0]),
    ("removed", "back", []), ("back", "listed", [1]),
    ("", "listed", [1]), ("toggle", "listed", [1]),
])
def test_a_press_sent_twice_gives_the_same_answer(editor_client, db, state, sends, rows):
    """The answer is the one row as it is stored, with the state its next press
    sends, and the count out of band. An unknown state writes nothing."""
    book, other = _item(db, "Alpha"), _item(db, "Beta")
    db.commit()
    _add(book, other)
    _press(editor_client, book, "packed")
    first, second = _press(editor_client, book, state), _press(editor_client, book, state)
    assert first.status_code == 200 and first.text == second.text
    assert [r[2] for r in _rows(db) if r[0] == book] == rows
    html = first.text
    assert html.count("<li") == 1 and f'id="trip-row-{book}"' in html
    assert f'"state": "{sends}"' in html
    assert _box(html, book) is (bool(rows[0]) if rows else None)
    assert re.search(r'id="trip-progress"[^>]*hx-swap-oob="true"', html)
    assert f"{sum(rows)} of {1 + len(rows)} packed" in html


@pytest.mark.parametrize("state", ["packed", "listed"])
def test_packing_a_book_somebody_took_off_does_not_put_it_back(editor_client, db, state):
    book = _item(db, "Alpha")
    db.commit()
    html = _press(editor_client, book, state).text
    assert _rows(db) == []
    assert "Not on the list: Alpha" in html and _box(html, book) is None
    # The pressed box is gone, so Put back takes the focus; after Remove htmx
    # finds the same id by itself.
    toggle = rf'<button[^>]*id="trip-toggle-{book}"[^>]*\sautofocus'
    assert re.search(toggle, html)
    assert not re.search(toggle, _press(editor_client, book, "removed").text)


def test_put_back_lists_a_book_unpacked_and_leaves_a_listed_one_alone(editor_client, db):
    book = _item(db, "Alpha")
    db.commit()
    _add(book)
    _press(editor_client, book, "packed")
    _press(editor_client, book, "removed")
    assert _rows(db) == []
    _press(editor_client, book, "back")
    assert _rows(db) == [(book, 1, 0)]


def test_no_press_changes_the_item(editor_client, db):
    book = _item(db, "Alpha")
    db.execute("UPDATE items SET updated_at = '2020-01-01 00:00:00'")
    db.commit()

    def stored():
        return [tuple(r) for r in db.execute("SELECT * FROM items")]
    before = stored()
    assert editor_client.post("/api/trip/add", data={"item_ids": [book]}).status_code == 200
    for state in ("packed", "listed", "removed", "back"):
        assert _press(editor_client, book, state).status_code == 200
    _clear(editor_client)
    assert stored() == before


def test_a_row_says_why_the_book_cannot_be_packed(editor_client, db):
    lent, lost, gone = _item(db, "Lent"), _item(db, "Lost"), _item(db, "Gone")
    digital = _item(db, "Digital")
    db.commit()
    _add(lent, lost, gone, digital)
    _lend(db, lent, "Sam <b>")
    _copy(db, lost, missing=MISSING)
    db.execute("UPDATE items SET owned = 0 WHERE id = ?", (gone,))
    db.execute("UPDATE items SET media_type = 'ebook' WHERE id = ?", (digital,))
    db.commit()

    def note(item_id):
        return re.search(r'data-testid="trip-note">\s*([^<]*?)\s*</p>',
                         _press(editor_client, item_id, "").text)[1]
    assert [note(i) for i in (lent, lost, gone, digital)] == [
        "Lent to Sam &lt;b&gt;", "Missing", "No longer here", "No longer here"]
    # Taken off and put back, it still says so.
    for state in ("removed", "back"):
        _press(editor_client, digital, state)
    assert note(digital) == "No longer here"


@pytest.mark.parametrize("ids", [
    [], ["x"], ["-1"], ["0"], ["1.5"], ["²"], ["99999999999999999999"], ["9" * 5000],
    ["1", "x"], ["12345"]])
def test_a_bad_selection_is_refused_and_adds_nothing(editor_client, db, ids):
    """htmx swaps no 4xx body, so the toast is what is seen, and the ticks stay (G145)."""
    _item(db, "Alpha", id=1)
    db.commit()
    resp = editor_client.post("/api/trip/add", data={"item_ids": ids})
    assert resp.status_code == 400 and "HX-Redirect" not in resp.headers
    assert _toast(resp) == {"message": "No book was added", "type": "error"}
    assert _rows(db) == []


def test_more_books_than_one_add_takes_says_how_many_it_takes(editor_client, db):
    """Ticks are carried from search to search, so one can hold more than a page."""
    ids = [_item(db, f"Book {n}") for n in range(trip.ADD_MAX + 1)]
    db.commit()
    resp = editor_client.post("/api/trip/add", data={"item_ids": ids})
    assert resp.status_code == 400
    assert _toast(resp) == {"message": "Choose at most 150 books at a time", "type": "error"}
    assert _rows(db) == []


def _picks(html):
    """The boxes of the page in order: item id, ticked."""
    return [(int(m[1]), " checked" in m[0]) for m in re.finditer(
        r'<input type="checkbox"[^>]*data-testid="trip-pick-(\d+)"[^>]*>', html)]


def _search(client, q, *ids):
    return client.get("/trip", params={"plan": "1", "q": q, "item_ids": list(ids)}).text


def test_a_search_keeps_the_ticks_made_before_it(editor_client, db):
    """The search is the same form as the boxes, so it sends them; the page shows
    them first, ticked, and never twice."""
    a, b, c = _item(db, "Alpha"), _item(db, "Beta"), _item(db, "Gamma")
    db.commit()
    page = _search(editor_client, "gamma", a, b)
    assert _picks(page) == [(a, True), (b, True), (c, False)]
    assert "Ticked before you searched: 2" in page
    # A ticked book that the search finds too is one box.
    assert _picks(_search(editor_client, "beta", b)) == [(b, True)]
    # Nothing found: the ticks are there, and can be added.
    page = _search(editor_client, "nosuch", a)
    assert _picks(page) == [(a, True)] and 'data-testid="trip-add"' in page
    assert "No book fits." in page
    # Without words, all the others are back.
    assert _picks(_search(editor_client, "", b)) == [(b, True), (c, False), (a, False)]
    assert "Ticked before" not in _search(editor_client, "")
    # The search box and every box are in one form.
    form = re.search(r'<form method="get".*?</form>', page, re.S)[0]
    assert 'name="q"' in form and f"trip-pick-{a}" in form and page.count("trip-pick-") == 1


def test_every_tick_is_kept_past_the_limit_of_a_section(editor_client, db):
    ids = [_item(db, f"Book {n:03}") for n in range(120)]
    other = _item(db, "Other")
    db.commit()
    picks = _picks(_search(editor_client, "other", *ids))
    assert picks == [(i, True) for i in ids] + [(other, False)]


def test_a_tick_that_cannot_be_added_any_more_is_not_kept(client, db, two_libraries):
    """As Add does it: left out, and no fault. A page of the other library, a
    listed book and a broken address are the same."""
    fits, sold = _item(db, "Fits"), _item(db, "Sold", owned=0)
    db.commit()
    page = _search(client, "nosuch", sold, two_libraries[1], two_libraries[2],
                   fits, fits, "x", "-1", "9" * 5000, "9" * 19)
    assert _picks(page) == [(fits, True)]
    # Those of this library are named, in the order of the ticks. The other
    # library's book is not: it counts as gone, with the number that is no item.
    assert _dropped(page) == ("Sold, Book of 1", "2 ticked books are no longer in the library.")
    assert "Book of 2" not in page
    assert _picks(_search(client, "nosuch", sold)) == []


def _dropped(html):
    """The two sentences about ticks that went: the names, and the count's text."""
    names = _line(html, "trip-dropped")
    gone = re.search(r'data-testid="trip-gone">([^<]*)<', html)
    start = "No longer ticked, because they are on the list already or cannot be packed now: "
    assert names is None or names.startswith(start)
    return names and names[len(start):], gone and gone[1]


def _line(html, name):
    """The whole text of one line, as a person reads it, or None."""
    found = re.search(rf'<p data-testid="{name}">(.*?)</p>', html, re.S)
    return found and unescape(re.sub(r"<[^>]+>", "", found[1]))


def test_ticked_books_that_fell_out_are_named_or_counted(editor_client, db):
    lent, listed, binned, kept = (_item(db, t) for t in ("<b>Lent</b>", "Listed", "Binned", "Kept"))
    saga = _item(db, "Saga", series_name="Saga", series_position=2, owned=0)
    db.commit()
    _lend(db, lent)
    db.commit()
    _add(listed)
    _trash(binned)
    page = _search(editor_client, "nosuch", listed, lent, binned, kept, saga, lent)
    assert _dropped(page) == ("Listed, <b>Lent</b>, Saga #2", "1 ticked book is no longer in the library.")
    assert "<b>Lent" not in page and _picks(page) == [(kept, True)]
    # Also when no ticked book is left, and never when nothing fell out.
    assert _dropped(_search(editor_client, "nosuch", listed)) == ("Listed", None)
    assert _dropped(_search(editor_client, "nosuch", binned)) == (None, "1 ticked book is no longer in the library.")
    assert _dropped(_search(editor_client, "nosuch", kept)) == (None, None)


def test_more_dropped_ticks_than_one_add_takes(editor_client, db):
    page = _search(editor_client, "nosuch", *range(500_000, 500_000 + trip.ADD_MAX + 5))
    assert _dropped(page) == (None, f"{trip.ADD_MAX} ticked books are no longer in the library.")


# --- books that an add left out ------------------------------------------------


def _left_out(html):
    """The whole lines above the list, as a person reads them, or None each."""
    return tuple(_line(html, name) for name in ("trip-left-out", "trip-gone"))


NOT_ADDED = "Not added – cannot be packed now: "


@pytest.mark.parametrize("binned, gone", [
    (0, None),
    (1, "1 ticked book is no longer in the library."),
    (2, "2 ticked books are no longer in the library."),
])
def test_an_add_names_the_books_it_left_out(editor_client, db, binned, gone):
    good, lent = _item(db, "Good"), _item(db, "<b>Lent</b>")
    saga = _item(db, "Saga", series_name="Saga", series_position=2, owned=0)
    trashed = [_item(db, f"Binned {n}") for n in range(binned)]
    db.commit()
    _lend(db, lent)
    db.commit()
    for item in trashed:
        _trash(item)
    ticked = [saga, *trashed, good, lent, saga]
    added = editor_client.post("/api/trip/add", data={"item_ids": ticked})
    # In the order of the ticks, each once, and no name in the address.
    left = ",".join(map(str, [saga, *trashed, lent]))
    assert (added.status_code, added.headers["HX-Redirect"]) == (200, f"/trip?left_out={left}")
    assert _rows(db) == [(good, 1, 0)]
    page = editor_client.get(added.headers["HX-Redirect"]).text
    assert _left_out(page) == (NOT_ADDED + "Saga #2, <b>Lent</b>", gone)
    assert "<b>Lent" not in page and "Binned" not in page and _box(page, good) is False
    # Refresh leads to the plain page, which says nothing about them.
    assert re.search(r'href="([^"]*)" data-testid="trip-refresh"', page)[1] == "/trip"
    assert _left_out(editor_client.get("/trip").text) == (None, None)


def test_an_add_that_took_every_book_says_nothing(editor_client, db):
    fresh, listed = _item(db, "Fresh"), _item(db, "Listed")
    db.commit()
    _add(listed)
    added = editor_client.post("/api/trip/add", data={"item_ids": [fresh, listed]})
    assert (added.status_code, added.headers["HX-Redirect"]) == (200, "/trip")


def test_an_add_that_took_no_book_is_refused_and_names_none(editor_client, db):
    lent = _item(db, "Lent")
    db.commit()
    _lend(db, lent)
    db.commit()
    refused = editor_client.post("/api/trip/add", data={"item_ids": [lent]})
    assert refused.status_code == 400 and "HX-Redirect" not in refused.headers
    assert _toast(refused) == {"message": "No book was added", "type": "error"}


def test_a_book_that_is_listed_by_now_is_not_named_as_left_out(editor_client, db):
    book, other = _item(db, "Alpha"), _item(db, "Beta")
    db.commit()
    _add(book)
    _lend(db, other)
    db.commit()
    assert _left_out(editor_client.get(f"/trip?left_out={book}").text) == (None, None)
    page = editor_client.get(f"/trip?left_out={book},{other}").text
    assert _left_out(page) == (NOT_ADDED + "Beta", None)


def test_a_book_that_can_be_packed_again_is_not_named_as_left_out(editor_client, db):
    """The address stays in the browser, so a reload asks again."""
    back, lent, binned = (_item(db, t) for t in ("Back", "Lent", "Binned"))
    db.commit()
    _lend(db, back)
    _lend(db, lent, "Kim")
    db.commit()
    _trash(binned)
    address = f"/trip?left_out={back},{lent},{binned}"
    assert _left_out(editor_client.get(address).text) == (
        NOT_ADDED + "Back, Lent", "1 ticked book is no longer in the library.")
    db.execute("UPDATE checkouts SET checked_in = '2026-12-31' WHERE item_id = ?", (back,))
    db.commit()
    _trash(binned, restore=True)
    assert _left_out(editor_client.get(address).text) == (NOT_ADDED + "Lent", None)
    db.execute("UPDATE checkouts SET checked_in = '2026-12-31'")
    db.commit()
    assert _left_out(editor_client.get(address).text) == (None, None)


@pytest.mark.parametrize("value, gone", [
    ("", None), ("abc", None), (",,", None), ("0", None), ("-1", None), ("1.5", None), ("\u0663", None),
    ("9" * 25, None), ("9" * 5000, None),
    ("9" * 19, "1 ticked book is no longer in the library."),
    ("x,987654,", "1 ticked book is no longer in the library."),
    (",".join(map(str, range(500_000, 500_000 + trip.ADD_MAX + 5))),
     f"{trip.ADD_MAX} ticked books are no longer in the library."),
])
def test_an_address_with_other_things_in_it_names_nothing(editor_client, db, value, gone):
    book = _item(db, "Alpha")
    db.commit()
    _add(book)
    page = editor_client.get("/trip", params={"left_out": value})
    assert page.status_code == 200 and _left_out(page.text) == (None, gone)


def test_a_book_of_another_library_is_not_named_as_left_out(client, db, two_libraries):
    page = client.get(f"/trip?left_out={two_libraries[2]}").text
    assert _left_out(page) == (None, "1 ticked book is no longer in the library.")
    assert "Book of 2" not in page


def test_the_lines_and_refresh_stay_when_somebody_empties_the_list(editor_client, db):
    good, lent = _item(db, "Good"), _item(db, "Lent")
    db.commit()
    _lend(db, lent)
    db.commit()
    added = editor_client.post("/api/trip/add", data={"item_ids": [good, lent]})
    _clear(editor_client)
    page = editor_client.get(added.headers["HX-Redirect"]).text
    assert _left_out(page) == (NOT_ADDED + "Lent", None) and 'data-testid="trip-empty"' in page
    assert 'data-testid="trip-refresh"' in page and "trip-clear" not in page and "Add more books" not in page
    page = editor_client.get("/trip").text
    assert _left_out(page) == (None, None) and "trip-refresh" not in page


def test_the_plan_does_not_read_the_ids_of_the_list(editor_client, db):
    lent = _item(db, "Lent")
    db.commit()
    assert _left_out(editor_client.get(f"/trip?plan=1&left_out={lent}").text) == (None, None)


def test_show_all_suggestions_drops_the_words_and_keeps_the_ticks(editor_client, db):
    a, b, c = _item(db, "Alpha"), _item(db, "Beta"), _item(db, "Gamma")
    db.commit()
    page = _search(editor_client, "gamma", a)
    form = re.search(r'<form method="get".*?</form>', page, re.S)[0]
    # Search stays the first submit button, so Enter in the field still searches (G116).
    submits = re.findall(r'<button type="submit"[^>]*>([^<]*)<', form)
    assert submits == ["Search", "Show all suggestions"] and 'name="all" value="1"' in form
    page = editor_client.get("/trip", params={"plan": "1", "q": "gamma", "item_ids": [a], "all": "1"}).text
    assert _picks(page) == [(a, True), (c, False), (b, False)]
    assert 'name="q" value=""' in page and "trip-show-all" not in page
    assert "trip-show-all" not in _search(editor_client, "")


def test_volumes_with_one_title_are_told_apart(editor_client, db):
    """In what is seen and in the name of every control."""
    second = _item(db, "Saga", authors="Ann", series_name="Saga", series_position=11)
    first = _item(db, "Saga", authors="Ann", series_name="Saga", series_position=2)
    extra = _item(db, "Prequel", series_name="Saga", series_position=3.1, series_label="3.10")
    plain, unnumbered = _item(db, "Plain"), _item(db, "Zero", series_name="Saga")
    db.commit()
    _add(first, second, extra, plain, unnumbered)
    page = editor_client.get("/trip").text
    # Same title and place: in the order of the numbers.
    assert re.findall(r'<li id="trip-row-(\d+)"', page) == [str(i) for i in (plain, extra, first, second, unnumbered)]
    names = {plain: "Plain", extra: "Prequel (Saga #3.10)", first: "Saga #2", second: "Saga #11",
             unnumbered: "Zero"}
    for book, name in names.items():
        html = _press(editor_client, book, "").text
        assert f'aria-label="Packed: {name}"' in html and f'aria-label="Remove {name}"' in html
        off = _press(editor_client, book, "removed").text
        assert f"Not on the list: {name}<" in off and f'aria-label="Put {name} back on the list"' in off
    assert re.search(r">\s*Ann · Saga #11\s*<", page) and re.search(r">\s*Saga #3\.10\s*<", page)


def test_as_many_books_as_the_page_shows_can_be_added_at_once(editor_client, db):
    ids = [_item(db, f"Book {n}") for n in range(trip.ADD_MAX)]
    db.commit()
    assert editor_client.post("/api/trip/add", data={"item_ids": ids}).status_code == 200
    assert len(_rows(db)) == 150


def test_only_books_that_do_not_fit_is_a_refusal(editor_client, db):
    ids = [_item(db, "Film", media_type="dvd"), _item(db, "Not ours", owned=0)]
    db.commit()
    assert editor_client.post("/api/trip/add", data={"item_ids": ids}).status_code == 400
    assert _rows(db) == []


@pytest.fixture
def two_libraries(db, client):
    """Olive is an owner of both libraries, and each has one listed, packed book."""
    olive = _create_user("olive", "password123", "Olive", "admin")
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (2, ?, 'owner')",
               (olive["id"],))
    ids = {hid: _item(db, f"Book of {hid}", household_id=hid) for hid in (1, 2)}
    db.executemany("INSERT INTO trip_items (item_id, household_id, packed) VALUES (?, ?, 1)",
                   [(item, hid) for hid, item in ids.items()])
    db.commit()
    signed_in(client, olive)
    return ids


def _switch(client, hid):
    resp = client.post(f"/api/libraries/{hid}/switch", follow_redirects=False)
    assert resp.status_code == 303


def test_a_stale_page_never_touches_the_other_librarys_list(client, db, two_libraries):
    """Library 1's page is open in one tab; another tab switches to library 2,
    which moves every tab there (G226)."""
    one = two_libraries[1]
    stale = client.get("/trip").text
    assert "Book of 1" in stale and "Book of 2" not in stale
    vals = json.loads(re.search(r"""/api/trip/clear" hx-vals='([^']*)'""", stale)[1])
    assert vals == {"household_id": "1"}
    _switch(client, 2)
    before = _rows(db)

    for sent in (vals, {}, {"household_id": "x"}):
        refused = client.post("/api/trip/clear", data=sent)
        assert refused.status_code == 409 and "HX-Redirect" not in refused.headers
        assert _toast(refused)["type"] == "error"
        assert "active library has changed" in _toast(refused)["message"]
    for state in ("packed", "listed", "removed", "back"):
        assert _press(client, one, state).status_code == 404
    assert client.post("/api/trip/add", data={"item_ids": [one]}).status_code == 400
    assert _rows(db) == before

    # Library 2's own page clears library 2, and only that.
    page = client.get("/trip").text
    assert "Book of 2" in page and "Book of 1" not in page
    assert _clear(client).status_code == 200
    assert _rows(db) == [(one, 1, 1)]


def test_one_answer_for_an_item_that_is_foreign_in_the_trash_or_gone(client, db, two_libraries):
    binned = _item(db, "Binned")
    item_write.trash_item(db, binned)
    db.commit()
    for state in ("packed", "back"):
        answers = [_press(client, i, state) for i in (two_libraries[2], binned, 987654)]
        assert {(a.status_code, a.content, a.headers["HX-Trigger"]) for a in answers} == {
            (404, b"That item no longer exists", answers[0].headers["HX-Trigger"])}
    assert _toast(answers[0]) == {"message": "That item no longer exists", "type": "error"}


def test_every_address_carries_the_base_path(editor_client, db, with_base_path):
    """The two redirects get theirs from BasePathHeadersMiddleware, which only an
    app started with the setting has: tests/e2e/test_base_path.py follows them."""
    book = _item(db, "Alpha")
    db.commit()
    for url in ("/trip", "/trip?plan=1", "/trip?plan=1&q=alpha", "/trip?plan=1&q=nosuch"):
        assert _escapes(editor_client.get(url).text) == [], url
    _add(book)
    page = editor_client.get("/trip").text
    assert _escapes(page) == [] and f'hx-post="{with_base_path}/api/trip/{book}"' in page
    assert _escapes(_press(editor_client, book, "removed").text) == []


def test_the_fixed_addresses_are_not_read_as_an_item(editor_client):
    """`/add` and `/clear` stand before `/{item_id}` (G119)."""
    assert editor_client.post("/api/trip/add").status_code == 400
    assert editor_client.post("/api/trip/clear").status_code == 409


def test_a_viewer_is_refused_on_every_route(viewer_client, db):
    book = _item(db, "Alpha")
    db.execute("INSERT INTO trip_items (item_id, household_id, packed) VALUES (?, 1, 1)", (book,))
    db.commit()
    for url in ("/trip", "/trip?plan=1"):
        page = viewer_client.get(url, follow_redirects=False)
        assert page.status_code in (302, 303, 403) and "Alpha" not in page.text
    for path, data in (("add", {"item_ids": [book]}), ("clear", {"household_id": "1"}),
                       (book, {"state": "removed"}), (book, {"state": "listed"})):
        assert viewer_client.post(f"/api/trip/{path}", data=data).status_code == 403
    assert _rows(db) == [(book, 1, 1)]
    assert "/trip" not in viewer_client.get("/browse").text


def _trash(item_id, restore=False):
    with get_db() as conn:
        (item_write.restore_item if restore else item_write.trash_item)(conn, item_id)


def test_the_trash_hides_a_book_and_restoring_it_brings_back_its_box(editor_client, db):
    kept, binned = _item(db, "Kept"), _item(db, "Binned")
    db.commit()
    _add(kept, binned)
    _press(editor_client, binned, "packed")
    _trash(binned)
    page = editor_client.get("/trip").text
    assert "Binned" not in page and "0 of 1 packed" in page
    assert "0 of 1 packed" in _press(editor_client, kept, "listed").text
    _trash(binned, restore=True)
    page = editor_client.get("/trip").text
    assert _box(page, binned) is True and "1 of 2 packed" in page


def test_an_old_trip_does_not_come_back_from_the_trash(editor_client, db):
    kept, binned = _item(db, "Kept"), _item(db, "Binned")
    db.commit()
    _add(kept, binned)
    _trash(binned)
    assert _clear(editor_client).status_code == 200
    _trash(binned, restore=True)
    assert 'data-testid="trip-empty"' in editor_client.get("/trip").text


@pytest.mark.parametrize("binned, text", [
    (1, "1 book on this list is in Trash. It comes back here when it is restored. Clear list takes it off for good."),
    (2, "2 books on this list are in Trash. They come back here when they are restored. "
        "Clear list takes them off for good.")])
def test_a_list_with_only_trashed_books_says_so_and_can_be_cleared(editor_client, db, binned, text):
    ids = [_item(db, f"Binned {n}") for n in range(binned)]
    db.commit()
    _add(*ids)
    for item in ids:
        _trash(item)
    page = editor_client.get("/trip").text
    assert re.search(r'data-testid="trip-in-trash">([^<]*)<', page)[1] == text
    assert 'data-testid="trip-refresh"' in page and "Add more books" not in page
    assert page.count('data-testid="trip-plan"') == 1 and "Nothing to pack yet" in page
    assert _clear(editor_client).status_code == 200
    page = editor_client.get("/trip").text
    assert _rows(db) == [] and "trip-in-trash" not in page and "trip-clear" not in page


def test_a_list_with_a_book_to_pack_does_not_mention_trash(editor_client, db):
    kept, binned = _item(db, "Kept"), _item(db, "Binned")
    db.commit()
    _add(kept, binned)
    _trash(binned)
    page = editor_client.get("/trip").text
    assert "trip-in-trash" not in page and "Add more books" in page


@pytest.mark.parametrize("role", ["admin", "editor"])
def test_a_listed_private_book_is_never_counted_as_trashed(client, db, role):
    """The count is what the view hides, so it holds only while everybody who gets
    here sees private items. A managed reader does not get here by a switch: the
    guardian's own role opens the page."""
    person = _create_user("packer", "password123", "Packer", role)
    child = _create_reader("Child", person["id"])
    book = _item(db, "Secret", visibility="private")
    db.commit()
    _add(book)
    assert _rows(db) == [(book, 1, 0)]
    signed_in(client, person)
    for scope in (household.user_scope(person["id"]), household.acting_scope(child, person["id"])):
        with scope, get_db() as conn:
            assert trip.in_trash(conn) == 0
            assert [r["title"] for r in trip.listing(conn, lending=False)] == ["Secret"]
    page = client.get("/trip").text
    assert "Secret" in page and "trip-in-trash" not in page


def test_no_export_names_the_list(admin_client, db):
    """The archive, the CSV and the API leave it out on purpose (G147): a
    packing list is for this week. Two exports, with and without a list, hold
    the same."""
    book = _item(db, "Alpha", isbn="9780306406157")
    db.commit()
    user = db.execute("SELECT id FROM users").fetchone()[0]
    bearer = {"Authorization": f"Bearer {api_tokens.create(db, user, 'script', household_id=1)['token']}"}
    db.commit()

    def carried():
        archive = admin_client.get("/api/export/archive")
        assert archive.status_code == 200
        with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
            names = sorted(z.namelist())
            out = [names, [re.sub(rb'"[a-z_]*(?:exported|created|generated)[a-z_]*": *"[^"]*"', b"", z.read(n))
                           for n in names]]
        resp = admin_client.get("/api/export/csv")
        assert resp.status_code == 200 and "Alpha" in resp.text
        out.append(resp.text)
        resp = admin_client.get(f"/api/v1/items/{book}", headers=bearer)
        assert resp.status_code == 200 and "Alpha" in resp.text
        return out + [resp.json()]
    before = carried()
    assert _add(book) == 1
    assert _press(admin_client, book, "packed").status_code == 200
    after = carried()
    assert after == before
    assert not any(re.search(rb"trip|packed", part) for part in after[1])


def _rows(db):
    return [tuple(r) for r in db.execute(
        "SELECT item_id, household_id, packed FROM trip_items ORDER BY item_id")]


def test_clear_takes_the_rows_of_items_in_the_trash_too(editor_client, db):
    """An old trip must never come back out of the Trash."""
    here, binned = _item(db, "Here"), _item(db, "Binned")
    db.commit()
    editor_client.post("/api/trip/add", data={"item_ids": [here, binned]})
    with get_db() as conn:
        item_write.trash_item(conn, binned)
    assert _rows(db) == [(here, 1, 0), (binned, 1, 0)]
    assert _clear(editor_client).status_code == 200
    assert _rows(db) == []


def test_adding_a_packed_book_again_never_unpacks_it(editor_client, db):
    book = _item(db, "Alpha")
    db.commit()
    editor_client.post("/api/trip/add", data={"item_ids": [book]})
    _press(editor_client, book, "packed")
    assert editor_client.post("/api/trip/add", data={"item_ids": [book]}).status_code == 200
    assert _rows(db) == [(book, 1, 1)]


def test_deleting_an_item_for_good_takes_its_row(db):
    book = _item(db, "Alpha")
    db.execute("INSERT INTO trip_items (item_id, household_id) VALUES (?, 1)", (book,))
    db.execute("DELETE FROM items WHERE id = ?", (book,))
    assert _rows(db) == []


HTMX = {"HX-Request": "true"}


def _refused_while_off(client, item_id):
    """Every route answers with the feature's own refusal, so that a missing
    route cannot pass for one."""
    for url in ("/trip", "/trip?plan=1"):
        assert_disabled_page(client.get(url), "Trip list", enable_form=False)
    for path, data in (("add", {"item_ids": [item_id]}), ("clear", {}),
                       (item_id, {"state": "packed"}), (item_id, {"state": "removed"})):
        assert_toast(client.post(f"/api/trip/{path}", data=data, headers=HTMX), "Trip list")


def test_off_refuses_every_route_and_keeps_the_list(editor_client, db):
    listed, other = _item(db, "Alpha"), _item(db, "Beta")
    db.commit()
    editor_client.post("/api/trip/add", data={"item_ids": [listed]})
    off("trip")
    _refused_while_off(editor_client, listed)
    _refused_while_off(editor_client, other)
    assert _rows(db) == [(listed, 1, 0)]
    with get_db() as conn:
        set_feature_enabled(conn, "trip", True)
    assert "Alpha" in editor_client.get("/trip").text


@pytest.mark.parametrize("profile", ["minimal", "standard", "upgrade"])
def test_off_shows_nothing_and_reads_nothing(client, db, profile, monkeypatch):
    """A new install, made with the setup page, and an upgraded one. The list
    has a book, and no page that stays on names the feature or asks for the list."""
    if profile == "upgrade":
        _create_user("boss", "password123", "Boss", "admin")
        db.execute("INSERT INTO settings (key, value) VALUES ('feature.trip', '0')")
        db.commit()
        client.post("/login", data={"username": "boss", "password": "password123"})
    else:
        assert client.post("/setup", data={
            "username": "boss", "password": "password123", "password_confirm": "password123",
            "display_name": "Boss", "profile": profile}, follow_redirects=False).status_code == 303
    item = _item(db, "Alpha")
    db.execute("INSERT INTO trip_items (item_id, household_id) VALUES (?, 1)", (item,))
    db.commit()

    def spent(*args, **kwargs):
        raise AssertionError("the trip list was asked for while it is off")
    for name in ("listing", "suggestions", "counts", "add", "set_packed", "remove", "put_back", "clear"):
        monkeypatch.setattr(trip, name, spent)
    for url in ("/", "/browse", f"/item/{item}", "/scan", "/account", "/trash", "/locations",
                f"/item/{item}/edit"):
        page = client.get(url)
        assert page.status_code in (200, 404), url
        assert not re.search(r"trip list|/trip\b|\btrip-", page.text, re.I), url
    settings = client.get("/settings").text
    # The switch's own address, and nothing else.
    assert re.findall(r'[\w/-]*/trip\b', settings) == ["/api/settings/features/trip"]
    assert {m for m in re.findall(r'data-testid="([^"]*trip[^"]*)"', settings)} == {
        "feature-toggle-trip", "feature-row-trip"}


def test_only_the_page_and_the_merge_use_the_module():
    """No job, sync, count or other page spends anything on it. The guide reads
    only the types it is for."""
    users = {str(p.relative_to(APP_DIR)) for p in APP_DIR.rglob("*.py")
             if re.search(r"\b(trip_items|trip\.[a-z]\w*\(|from app\.services import .*\btrip\b)", p.read_text())}
    assert users == {"database.py", "services/trip.py", "services/item_merge.py", "routers/trip.py",
                     "services/setup_guide.py"}
