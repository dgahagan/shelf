"""#272: every series route matches a name the same way (TRIM plus ASCII NOCASE).

A legacy name stored with outer spaces (`" Dune Saga "`) and a clean one
(`"Dune Saga"`) are one series: Check, Watch, Complete, Rename and Remove all
reach every item of it. ASCII case twins are one series; `Élan` and `élan`
are two, because NOCASE folds ASCII only (app/services/series_names.py).
"""

from unittest.mock import AsyncMock, patch
from urllib.parse import quote

from app.routers import series
from tests.conftest import _insert_item

NAME = "Dune Saga"
PADDED = " Dune Saga "
HC_BOOKS = [
    {"hardcover_book_id": 101, "title": "Dune", "authors": "Frank Herbert",
     "cover_url": None, "year": 1965, "series_position": 1},
    {"hardcover_book_id": 102, "title": "Dune Messiah", "authors": "Frank Herbert",
     "cover_url": None, "year": 1969, "series_position": 2},
    {"hardcover_book_id": 103, "title": "Children of Dune", "authors": "Frank Herbert",
     "cover_url": None, "year": 1976, "series_position": 3},
]


def _seed(db):
    """Two books stored padded, one stored clean, all one series."""
    _insert_item(db, title="Dune", isbn=None, series_name=PADDED,
                 series_position=1, hardcover_book_id=101)
    _insert_item(db, title="Dune Messiah", isbn=None, series_name=PADDED,
                 series_position=2, hardcover_book_id=102)
    _insert_item(db, title="Children of Dune", isbn=None, series_name=NAME,
                 series_position=3, hardcover_book_id=103)
    db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
    db.commit()


def _post(client, name, action, **data):
    return client.post(f"/api/series/{quote(name)}/{action}", data=data)


def _names(db):
    return sorted(r[0] for r in db.execute(
        "SELECT series_name FROM items WHERE series_name IS NOT NULL").fetchall())


def test_check_reaches_every_item_of_a_padded_series(admin_client, db):
    _seed(db)
    with patch("app.services.hardcover.get_series_books",
               new=AsyncMock(return_value=[dict(b) for b in HC_BOOKS])):
        data = admin_client.get("/api/series/check", params={"name": NAME}).json()
    assert data["ok"] is True
    assert data["total"] == 3
    assert data["missing"] == 0
    assert db.execute("SELECT COUNT(*) FROM series_meta WHERE name = ?",
                      (NAME,)).fetchone()[0] == 1


def test_watch_and_unwatch_reach_a_padded_series(editor_client, db):
    """gemini-F1: only padded rows, so no clean row can satisfy the match."""
    _insert_item(db, title="Dune", isbn=None, series_name=PADDED)
    db.commit()
    assert _post(editor_client, NAME, "watch", watch="1").json() == {"ok": True, "watched": True}
    assert [r[0] for r in db.execute("SELECT series_name FROM release_watches")] == [NAME]
    assert _post(editor_client, NAME, "watch", watch="0").json() == {"ok": True, "watched": False}
    assert db.execute("SELECT COUNT(*) FROM release_watches").fetchone()[0] == 0


def test_unwatch_removes_a_legacy_padded_watch_row(editor_client, db):
    """gemini-F1: a watch stored padded is removed by the clean name."""
    _insert_item(db, title="Dune", isbn=None, series_name=PADDED)
    db.execute("INSERT INTO release_watches (series_name) VALUES (?)", (PADDED,))
    db.commit()
    assert _post(editor_client, NAME, "watch", watch="0").json() == {"ok": True, "watched": False}
    assert db.execute("SELECT COUNT(*) FROM release_watches").fetchone()[0] == 0


def test_complete_reaches_a_padded_series(editor_client, db):
    _insert_item(db, title="Dune", isbn=None, series_name=PADDED)
    db.commit()
    assert _post(editor_client, NAME, "complete", complete="1").json() == {
        "ok": True, "name": NAME, "complete": True}


def test_rename_moves_every_item_and_cleans_the_padding(editor_client, db):
    _seed(db)
    data = _post(editor_client, NAME, "rename", new_name="Arrakis").json()
    assert data["ok"] is True
    assert data["count"] == 3
    assert db.execute("SELECT COUNT(*) FROM items WHERE TRIM(series_name) = ? COLLATE NOCASE",
                      (NAME,)).fetchone()[0] == 0
    assert _names(db) == ["Arrakis"] * 3


def test_remove_all_reaches_every_item_of_a_padded_series(editor_client, db):
    _seed(db)
    data = _post(editor_client, NAME, "remove-all").json()
    assert data == {"ok": True, "count": 3}
    assert _names(db) == []


def test_remove_all_reaches_ascii_case_twins(editor_client, db):
    _insert_item(db, title="Dune", isbn=None, series_name="Dune Saga")
    _insert_item(db, title="Dune Messiah", isbn=None, series_name="DUNE SAGA")
    db.commit()
    assert _post(editor_client, "Dune Saga", "remove-all").json() == {"ok": True, "count": 2}
    assert _names(db) == []


def test_remove_all_leaves_a_non_ascii_case_twin_alone(editor_client, db):
    _insert_item(db, title="Élan One", isbn=None, series_name="Élan")
    _insert_item(db, title="élan two", isbn=None, series_name="élan")
    db.commit()
    assert _post(editor_client, "Élan", "remove-all").json() == {"ok": True, "count": 1}
    assert _names(db) == ["élan"]


def test_all_series_names_lists_a_padded_and_a_clean_spelling_once(db):
    _insert_item(db, title="Dune", isbn=None, series_name=PADDED)
    _insert_item(db, title="Dune Messiah", isbn=None, series_name=NAME)
    db.commit()
    assert series._all_series_names(db) == [NAME]


def test_rename_onto_a_non_ascii_case_twin_merges(editor_client, db):
    """`Élan` and `élan` are two series, so the rename is real, not a no-op."""
    _insert_item(db, title="Élan One", isbn=None, series_name="Élan")
    _insert_item(db, title="élan two", isbn=None, series_name="élan")
    db.commit()
    data = _post(editor_client, "Élan", "rename", new_name="élan").json()
    assert data == {"ok": True, "name": "élan", "merged": True, "count": 1}
    assert _names(db) == ["élan", "élan"]
