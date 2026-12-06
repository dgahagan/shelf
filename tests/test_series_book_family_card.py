"""The series card offers Check and Watch only for a book-family series (#263).

A game-only franchise gets neither control. A mixed series and a book series
keep both. A watched game series keeps its toggle so the watch can be stopped.
"""

import re

from app.services.series_list import series_list
from tests.conftest import _insert_item


def _seed(db):
    _insert_item(db, title="Halo CE", isbn=None, media_type="video_game", series_name="Halo")
    _insert_item(db, title="Halo 2", isbn=None, media_type="video_game", series_name="Halo")
    _insert_item(db, title="The Witcher 3", isbn=None, media_type="video_game",
                 series_name="Witcher")
    _insert_item(db, title="The Last Wish", isbn=None, media_type="book", series_name="Witcher")
    _insert_item(db, title="Dune", isbn=None, series_name="Dune Saga")
    db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
    db.commit()


def _cards(html):
    """Card body per series name, split on the card marker. data-series-name
    sits in the same tag, just before the marker."""
    parts = html.split('data-testid="series-card"')
    return {re.findall(r'data-series-name="([^"]*)"', before)[-1]: after
            for before, after in zip(parts, parts[1:])}


def _has(body, testid):
    return f'data-testid="{testid}"' in body


def test_list_cards_follow_book_family(editor_client, db):
    _seed(db)
    cards = _cards(editor_client.get("/series").text)
    assert not _has(cards["Halo"], "check-series")
    assert not _has(cards["Halo"], "watch-series")
    for name in ("Witcher", "Dune Saga"):
        assert _has(cards[name], "check-series"), name
        assert _has(cards[name], "watch-series"), name


def test_detail_page_follows_book_family(editor_client, db):
    _seed(db)
    halo = editor_client.get("/series/Halo").text
    assert not _has(halo, "check-series") and not _has(halo, "watch-series")
    dune = editor_client.get("/series/Dune%20Saga").text
    assert _has(dune, "check-series") and _has(dune, "watch-series")


def test_watched_game_series_keeps_its_toggle(editor_client, db):
    _seed(db)
    db.execute("INSERT INTO release_watches (series_name, check_state) VALUES ('Halo', 'ok')")
    db.commit()
    halo = _cards(editor_client.get("/series").text)["Halo"]
    assert _has(halo, "watch-series")
    assert ">Watching</button>" in halo
    assert not _has(halo, "check-series")


def test_series_list_book_family_flag(db):
    _seed(db)
    flags = {s["name"]: s["book_family"] for s in series_list(db)}
    assert flags == {"Halo": False, "Witcher": True, "Dune Saga": True}


def test_viewer_sees_no_check_on_game_series(viewer_client, db):
    _seed(db)
    cards = _cards(viewer_client.get("/series").text)
    assert not _has(cards["Halo"], "check-series")
