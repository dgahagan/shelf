"""#270: Fetch synopsis only for a book series that still exists.

A game-only series is refused with a 409 before any Hardcover request, and
the card offers no Fetch synopsis button for it. The write re-checks the
series under the write lock (G18): a series removed during the await is not
written. A name with no live items keeps today's answer (decision 7).
"""
import re
import sqlite3
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

import pytest

from app.routers import series
from tests.conftest import _insert_item

# The re-check's own text, imported rather than retyped (G106). The route
# runs it twice: the pre-await `_is_book_family` and the locked re-check.
RECHECK_SQL = series._BOOK_FAMILY_SQL
TEXT = "A desert planet saga."


def _seed(db):
    _insert_item(db, title="Halo CE", isbn=None, media_type="video_game", series_name="Halo")
    _insert_item(db, title="Halo 2", isbn=None, media_type="video_game", series_name="Halo")
    _insert_item(db, title="The Witcher 3", isbn=None, media_type="video_game",
                 series_name="Witcher")
    _insert_item(db, title="The Last Wish", isbn=None, media_type="book", series_name="Witcher")
    _insert_item(db, title="Dune", isbn=None, series_name="Dune Saga")
    _insert_item(db, title="Dune Messiah", isbn=None, series_name="Dune Saga")
    _seed_token(db)


def _seed_token(db):
    db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
    db.commit()


def _meta_rows(db, name):
    return db.execute(
        "SELECT description, source FROM series_meta WHERE name = ? COLLATE NOCASE",
        (name,),
    ).fetchall()


def _fetch(client, name, side_effect=None):
    mock = AsyncMock(side_effect=side_effect, return_value=TEXT)
    with patch("app.services.hardcover.get_series_description", new=mock):
        resp = client.post(f"/api/series/{name.replace(' ', '%20')}/fetch-description")
    return resp, mock


def _remove_all(name):
    """What Remove all does to the series' items, committed."""
    from app.database import get_db
    with get_db() as conn:
        conn.execute(
            "UPDATE items SET series_name = NULL WHERE series_name = ? COLLATE NOCASE "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (name,),
        )
        conn.commit()


def test_a_game_only_series_is_refused_before_any_request(admin_client, db):
    _seed(db)
    resp, mock = _fetch(admin_client, "Halo")
    assert resp.status_code == 409
    data = resp.json()
    assert data["ok"] is False
    assert data["message"] == "Only a series with a book in it can be fetched from Hardcover."
    mock.assert_not_awaited()
    assert _meta_rows(db, "Halo") == []


def test_a_mixed_or_book_series_fetches_and_stores(admin_client, db):
    _seed(db)
    for name in ("Witcher", "Dune Saga"):
        resp, mock = _fetch(admin_client, name)
        assert resp.status_code == 200, name
        assert resp.json()["ok"] is True, name
        mock.assert_awaited_once()
        rows = _meta_rows(db, name)
        assert len(rows) == 1, name
        assert rows[0]["source"] == "hardcover"
        assert rows[0]["description"] == TEXT


def test_a_series_removed_during_the_await_stores_nothing(admin_client, db):
    _seed(db)

    async def remove_then_answer(name, token):
        _remove_all("Dune Saga")
        return TEXT

    resp, _ = _fetch(admin_client, "Dune Saga", side_effect=remove_then_answer)
    data = resp.json()
    assert data["ok"] is False
    assert data["message"] == "This series no longer exists."
    count = db.execute(
        "SELECT COUNT(*) FROM series_meta WHERE name = 'Dune Saga' COLLATE NOCASE"
    ).fetchone()[0]
    assert count == 0


def test_the_recheck_reads_under_the_write_lock(admin_client, db, monkeypatch):
    """G18: when the re-check runs, a rival writer is already locked out, so
    Remove all cannot land between the guard and the write. The first
    `_is_book_family` call is the pre-await read; the probe fires on the second."""
    import app.config
    import app.routers.series as series_mod

    _seed(db)
    calls = []
    probe_results = []
    real_get_db = series_mod.get_db

    class LockProbingConnection:
        def __init__(self, conn):
            self._conn = conn

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def execute(self, sql, *args, **kwargs):
            result = self._conn.execute(sql, *args, **kwargs)
            if RECHECK_SQL in sql:
                calls.append(sql)
                if len(calls) == 2:
                    rival = sqlite3.connect(str(app.config.DATABASE_PATH), timeout=0)
                    try:
                        rival.execute("BEGIN IMMEDIATE")
                        probe_results.append("acquired")
                        rival.rollback()
                    except sqlite3.OperationalError as exc:
                        probe_results.append(f"locked: {exc}")
                    finally:
                        rival.close()
            return result

    @contextmanager
    def probing_get_db():
        with real_get_db() as conn:
            yield LockProbingConnection(conn)

    monkeypatch.setattr(series_mod, "get_db", probing_get_db)
    resp, _ = _fetch(admin_client, "Dune Saga")
    assert resp.json()["ok"] is True
    assert len(calls) == 2, f"expected the pre-await read and the re-check, got {len(calls)}"
    assert probe_results, "re-check query never ran — the probe did not fire"
    assert all(r.startswith("locked") for r in probe_results), probe_results


def test_a_name_with_no_items_stores_as_today(admin_client, db):
    _seed_token(db)
    resp, mock = _fetch(admin_client, "Ghost")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    mock.assert_awaited_once()
    rows = _meta_rows(db, "Ghost")
    assert len(rows) == 1
    assert rows[0]["source"] == "hardcover"


def _cards(html):
    """Card body per series name, split on the card marker. data-series-name
    sits in the same tag, just before the marker."""
    parts = html.split('data-testid="series-card"')
    return {re.findall(r'data-series-name="([^"]*)"', before)[-1]: after
            for before, after in zip(parts, parts[1:])}


def test_the_card_offers_fetch_only_for_a_book_series(editor_client, db):
    _seed(db)
    cards = _cards(editor_client.get("/series").text)
    assert set(cards) >= {"Halo", "Witcher", "Dune Saga"}
    assert 'data-testid="fetch-synopsis"' not in cards["Halo"]
    for name in ("Witcher", "Dune Saga"):
        assert 'data-testid="fetch-synopsis"' in cards[name], name


def _book_leaves(name, how):
    """The series' book is trashed or moved out, committed; the game stays."""
    from app.database import get_db
    sets = "deleted_at = datetime('now')" if how == "trashed" else "series_name = NULL"
    with get_db() as conn:
        conn.execute(
            f"UPDATE items SET {sets} WHERE series_name = ? COLLATE NOCASE "
            "AND media_type = 'book' "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (name,),
        )
        conn.commit()


@pytest.mark.parametrize("how", ["trashed", "moved"])
def test_the_last_book_leaving_during_the_await_stores_nothing(admin_client, db, how):
    """A mixed series keeps a game after its book goes: the locked re-check
    answers the same refusal as a removed series and stores nothing (#263)."""
    _insert_item(db, title="Dune", isbn=None, series_name="Dune Saga")
    _insert_item(db, title="Dune: The Game", isbn=None, media_type="video_game",
                 series_name="Dune Saga")
    _seed_token(db)

    async def book_leaves_then_answer(name, token):
        _book_leaves("Dune Saga", how)
        return TEXT

    resp, _ = _fetch(admin_client, "Dune Saga", side_effect=book_leaves_then_answer)
    data = resp.json()
    assert data["ok"] is False
    assert data["message"] == "This series no longer exists."
    assert _meta_rows(db, "Dune Saga") == []
