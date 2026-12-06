"""Hardcover lists books, so only book rows are compared with its list (#271).

A mixed series whose game holds `series_position` N must not fill novel #N's
slot, on the check route or on the detail page's stored list.
"""

import html
import json
from unittest.mock import AsyncMock, patch

from tests.conftest import _insert_item

HC_BOOKS = [
    {"hardcover_book_id": 9001, "title": "The Last Wish", "authors": "Sapkowski",
     "cover_url": None, "year": 1993, "series_position": 1},
    {"hardcover_book_id": 9002, "title": "Sword of Destiny", "authors": "Sapkowski",
     "cover_url": None, "year": 1992, "series_position": 2},
]


def _seed(db, game_title="The Witcher 2"):
    _insert_item(db, title="Blood of Elves", isbn=None, media_type="book",
                 series_name="Witcher", series_position=1, owned=1)
    _insert_item(db, title=game_title, isbn=None, media_type="video_game",
                 series_name="Witcher", series_position=2, owned=1)
    db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
    db.commit()


def _check(client, name="Witcher"):
    mock = AsyncMock(return_value=HC_BOOKS)
    with patch("app.services.hardcover.get_series_books", new=mock):
        return client.get("/api/series/check", params={"name": name}), mock


def _status(body, hc_id):
    return next(b["status"] for b in body["books"] if b["hardcover_book_id"] == hc_id)


def test_game_at_a_position_does_not_fill_a_novel(admin_client, db):
    _seed(db)
    resp, _mock = _check(admin_client)
    body = resp.json()
    assert body["ok"] is True
    assert _status(body, 9002) == "missing"
    assert body["missing"] == 1
    meta = db.execute("SELECT hc_missing FROM series_meta WHERE name = 'Witcher'").fetchone()
    assert meta["hc_missing"] == 1


def test_a_tie_in_game_with_the_novels_title_is_still_missing(admin_client, db):
    _seed(db, game_title="Sword of Destiny")
    resp, _mock = _check(admin_client)
    body = resp.json()
    assert _status(body, 9002) == "missing"
    assert body["missing"] == 1


def test_detail_page_stored_list_marks_the_novel_missing(admin_client, db):
    _seed(db)
    db.execute(
        "INSERT INTO series_meta (name, hc_total, hc_missing, hc_checked_at, hc_books, household_id) "
        "VALUES ('Witcher', 2, 1, '2026-01-01T00:00:00', ?, "
        "(SELECT household_id FROM temp._scope))",
        (json.dumps(HC_BOOKS),),
    )
    db.commit()
    resp = admin_client.get("/series/Witcher")
    assert resp.status_code == 200
    marker = "data-stored-result='"
    start = resp.text.index(marker) + len(marker)
    raw = resp.text[start:resp.text.index("'", start)]
    stored = json.loads(html.unescape(raw))
    assert _status(stored, 9002) == "missing"
    assert _status(stored, 9001) == "owned"


def test_game_only_series_still_answers_409_without_a_hardcover_call(admin_client, db):
    _insert_item(db, title="The Witcher 3", isbn=None, media_type="video_game",
                 series_name="Witcher")
    db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
    db.commit()
    resp, mock = _check(admin_client)
    assert resp.status_code == 409
    mock.assert_not_awaited()


def test_name_with_no_items_still_answers_ok(admin_client, db):
    db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
    db.commit()
    resp, mock = _check(admin_client, "Nope")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    mock.assert_awaited_once()
