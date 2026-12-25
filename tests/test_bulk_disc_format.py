"""POST /api/items/bulk-update with a `disc_format` update, and the admin-only
disc format control in the Browse bulk bar."""
import pytest

from app.services import item_copies
from app.services.item_write import trash_item
from tests.conftest import _insert_item, _insert_location

URL = "/api/items/bulk-update"


def _film(db, n, **kw):
    return _insert_item(db, title=f"Film {n}", isbn=None, upc=f"0123456789{n:02d}",
                        media_type="dvd", **kw)


def _fmt(db, i):
    return db.execute("SELECT disc_format FROM items WHERE id = ?", (i,)).fetchone()["disc_format"]


def _row(db, i):
    return tuple(db.execute("SELECT * FROM items WHERE id = ?", (i,)).fetchone())


def _post(client, ids, updates):
    return client.post(URL, json={"item_ids": ids, "updates": updates})


def _mixed(db):
    films = [_film(db, 1), _film(db, 2)]
    book = _insert_item(db, title="A book", isbn="9780000000026", media_type="book")
    cd = _insert_item(db, title="A cd", isbn=None, upc="0987654321098", media_type="cd")
    db.commit()
    return films, book, cd


def test_mixed_selection_writes_films_only(admin_client, db):
    films, book, cd = _mixed(db)
    before = [_row(db, book), _row(db, cd)]
    body = _post(admin_client, films + [book, cd], {"disc_format": "bluray"}).json()
    assert body == {"ok": True, "updated": 2}
    assert [_fmt(db, i) for i in films] == ["bluray", "bluray"]
    assert [_row(db, book), _row(db, cd)] == before


def test_clear_writes_films_only(admin_client, db):
    films, book, cd = _mixed(db)
    _post(admin_client, films, {"disc_format": "dvd,bluray"})
    before = [_row(db, book), _row(db, cd)]
    body = _post(admin_client, films + [book, cd], {"disc_format": "__clear__"}).json()
    assert body == {"ok": True, "updated": 2}
    assert [_fmt(db, i) for i in films] == [None, None]
    assert [_row(db, book), _row(db, cd)] == before


def test_no_film_refuses_and_writes_nothing(admin_client, db):
    _, book, cd = _mixed(db)
    before = [_row(db, book), _row(db, cd)]
    body = _post(admin_client, [book, cd], {"disc_format": "dvd"}).json()
    assert body["ok"] is False
    assert "None of the selected items is a DVD or Blu-ray" in body["message"]
    assert [_row(db, book), _row(db, cd)] == before


@pytest.mark.parametrize("other", [
    {"language": "de"}, {"title": "Another"}, {"notes": "x"}, {"no_such_field": 1}])
def test_another_field_alongside_is_refused_whole(admin_client, db, other):
    """Also a field bulk edit does not support: the request is not half done."""
    films, _, _ = _mixed(db)
    before = [_row(db, i) for i in films]
    body = _post(admin_client, films, {"disc_format": "dvd", **other}).json()
    assert body["ok"] is False
    assert "on its own" in body["message"]
    assert [_row(db, i) for i in films] == before


@pytest.mark.parametrize("value,status", [("laserdisc", 200), (4, 200), (["dvd"], 400)])
def test_unknown_values_are_refused(admin_client, db, value, status):
    films, _, _ = _mixed(db)
    resp = _post(admin_client, films, {"disc_format": value})
    assert resp.status_code == status
    assert resp.json()["ok"] is False
    assert [_fmt(db, i) for i in films] == [None, None]


def test_trashed_film_is_not_written_or_counted(admin_client, db):
    films, _, _ = _mixed(db)
    trash_item(db, films[1])
    db.commit()
    body = _post(admin_client, films, {"disc_format": "uhd"}).json()
    assert body == {"ok": True, "updated": 1}
    assert _fmt(db, films[0]) == "uhd"
    assert _fmt(db, films[1]) is None


def _around(db, i):
    """Everything a film has beside its format: its own columns, then its rows
    in the tables that hang off it."""
    item = dict(db.execute("SELECT * FROM items WHERE id = ?", (i,)).fetchone())
    del item["disc_format"], item["updated_at"]
    return item, {
        table: [tuple(r) for r in db.execute(
            f"SELECT * FROM {table} WHERE item_id = ? ORDER BY rowid", (i,))]
        for table in ("user_item_state", "user_reads", "item_copies", "item_tags")}


def test_status_reads_copies_and_tags_of_a_film_are_unchanged(admin_client, db):
    shelf = _insert_location(db, "Shelf 1")
    film = _film(db, 1, location_id=shelf, reading_status="read", rating=8,
                 date_started="2026-01-02", date_finished="2026-01-03")
    item_copies.add_copy(db, film, {"location_id": shelf})
    tag = db.execute("INSERT INTO tags (name, household_id) VALUES ('Keep', 1)").lastrowid
    db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (film, tag))
    db.commit()
    before = _around(db, film)
    assert all(before[1].values()), before[1]

    for value, stored in (("dvd", "dvd"), ("__clear__", None)):
        assert _post(admin_client, [film], {"disc_format": value}).json() == {"ok": True, "updated": 1}
        assert _fmt(db, film) == stored
        assert _around(db, film) == before


def test_editor_is_refused(editor_client, db):
    films, _, _ = _mixed(db)
    assert _post(editor_client, films, {"disc_format": "dvd"}).status_code == 403
    assert [_fmt(db, i) for i in films] == [None, None]


def test_browse_shows_control_to_admin(admin_client, db):
    assert 'data-testid="bulk-disc-format"' in admin_client.get("/browse").text


def test_browse_hides_control_from_editor(editor_client, db):
    assert 'data-testid="bulk-disc-format"' not in editor_client.get("/browse").text
