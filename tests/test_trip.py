"""The trip list: whose status picks the suggestions, what fits in a bag, and
one packing list per library (app/services/trip.py)."""

import pytest

from app import household
from app.database import get_db
from app.services import item_write, trip
from tests.conftest import _create_user, _insert_borrower, _insert_item, _insert_location


def _item(db, title, **fields):
    fields.setdefault("owned", 1)
    fields.setdefault("isbn", None)
    return _insert_item(db, title=title, **fields)


def _status(item_id, user_id, status):
    with household.user_scope(user_id), get_db() as db:
        item_write.update_item_fields(db, item_id, {"reading_status": status})


def _suggest(user_id, q=""):
    with household.user_scope(user_id), get_db() as db:
        return {k: [r["title"] for r in v["rows"]] for k, v in trip.suggestions(db, q).items()}


@pytest.fixture
def reader():
    return _create_user("reader", "password123", "Reader", "editor")["id"]


def test_only_unread_paper_books_at_home_are_suggested(db, reader):
    _item(db, "Fits")
    _item(db, "Not owned", owned=0)
    _item(db, "On a device", media_type="ebook")
    _item(db, "A film", media_type="dvd")
    lent = _item(db, "Lent")
    done = _item(db, "Done")
    borrower = _insert_borrower(db)
    db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (lent, borrower))
    db.commit()
    _status(done, reader, "read")
    assert _suggest(reader) == {"next": [], "want": [], "other": ["Fits"]}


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


def test_the_suggestions_follow_the_reader_who_asks(db, reader):
    other = _create_user("second", "password123", "Second", "editor")["id"]
    book = _item(db, "Shared")
    db.commit()
    _status(book, reader, "read")
    assert _suggest(reader)["other"] == []
    assert _suggest(other)["other"] == ["Shared"]


def test_search_reaches_a_book_past_the_limit(db, reader, monkeypatch):
    monkeypatch.setattr(trip, "SECTION_MAX", 1)
    _item(db, "100% Wool")
    _item(db, "Newest")
    db.commit()
    with household.user_scope(reader), get_db() as conn:
        other = trip.suggestions(conn)["other"]
    assert (len(other["rows"]), other["total"]) == (1, 2)
    assert _suggest(reader, "0% w")["other"] == ["100% Wool"]
    assert _suggest(reader, "_")["other"] == []


def test_plan_pack_and_clear(editor_client, db):
    loc = _insert_location(db, name="Hall")
    a = _item(db, "Alpha", location_id=loc)
    b = _item(db, "Beta")
    ebook = _item(db, "Ebook", media_type="ebook")
    db.commit()
    assert 'data-testid="trip-empty"' in editor_client.get("/trip").text
    page = editor_client.get("/trip?plan=1").text
    assert f'data-testid="trip-pick-{a}"' in page and f"trip-pick-{ebook}" not in page

    html = editor_client.post("/api/trip/add", data={"item_ids": [a, b, ebook]}).text
    assert f'data-testid="trip-row-{a}"' in html and f"trip-row-{ebook}" not in html
    assert "Hall" in html and "0 of 2 packed" in html
    assert f"trip-pick-{a}" not in editor_client.get("/trip?plan=1").text

    assert "1 of 2 packed" in editor_client.post(f"/api/trip/{a}/packed", data={"packed": "1"}).text
    # Adding it again must not unpack it.
    assert "1 of 2 packed" in editor_client.post("/api/trip/add", data={"item_ids": [a]}).text
    assert "0 of 2 packed" in editor_client.post(f"/api/trip/{a}/packed").text

    assert f"trip-row-{b}" not in editor_client.post(f"/api/trip/{b}/remove").text
    assert editor_client.post(f"/api/trip/{b}/packed", data={"packed": "1"}).status_code == 404
    assert 'data-testid="trip-empty"' in editor_client.post("/api/trip/clear").text


@pytest.mark.parametrize("ids", [[], ["x"], ["-1"], ["99999999999999999999"], ["1"] * 200])
def test_a_bad_selection_adds_nothing(editor_client, db, ids):
    _item(db, "Alpha")
    db.commit()
    resp = editor_client.post("/api/trip/add", data={"item_ids": ids})
    assert resp.status_code == 200 and 'data-testid="trip-empty"' in resp.text


def test_the_list_is_one_librarys_own(admin_client, db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    foreign = _item(db, "Foreign", household_id=2)
    db.commit()
    admin_client.post("/api/trip/add", data={"item_ids": [foreign]})
    db.execute("UPDATE items SET trip = 'listed' WHERE id = ?", (foreign,))
    db.commit()
    assert "Foreign" not in admin_client.get("/trip").text
    assert admin_client.post(f"/api/trip/{foreign}/packed", data={"packed": "1"}).status_code == 404
    admin_client.post("/api/trip/clear")
    assert db.execute("SELECT trip FROM items WHERE id = ?", (foreign,)).fetchone()[0] == "listed"


def test_a_viewer_cannot_open_or_change_it(viewer_client):
    assert viewer_client.get("/trip", follow_redirects=False).status_code in (302, 303, 403)
    assert viewer_client.post("/api/trip/clear").status_code == 403
