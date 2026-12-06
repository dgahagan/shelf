"""Hardcover is asked only about a series with a book in it (#263).

A game franchise (IGDB items carry their franchise as `series_name`) is
refused by the check GET and the watch POST before any Hardcover request,
and watch-all never adds one, even from an old `hc_missing = 0` row. A mixed
series and a book series keep both. `watch=0` is never refused.
"""

import json
import sqlite3
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch
from urllib.parse import quote

import pytest

from tests.conftest import _insert_item

HX = {"HX-Request": "true"}
CHECK_REFUSAL = "Only a series with a book in it can be checked on Hardcover."
WATCH_REFUSAL = "Only a series with a book in it can be watched."
HC_BOOKS = [
    {"hardcover_book_id": 501, "title": "Volume One", "authors": "Someone",
     "cover_url": None, "year": 2001, "series_position": 1},
]


def _seed(db):
    _insert_item(db, title="Halo: Combat Evolved", isbn=None, media_type="video_game",
                 series_name="Halo")
    _insert_item(db, title="Halo 2", isbn=None, media_type="video_game", series_name="Halo")
    _insert_item(db, title="The Witcher 3", isbn=None, media_type="video_game",
                 series_name="Witcher")
    _insert_item(db, title="The Last Wish", isbn=None, media_type="book", series_name="Witcher")
    _insert_item(db, title="Dune", isbn=None, series_name="Dune Saga")
    _insert_item(db, title="Dune Messiah", isbn=None, series_name="Dune Saga")
    db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
    db.commit()


def _meta_count(db):
    return db.execute("SELECT COUNT(*) FROM series_meta").fetchone()[0]


def _watched(db):
    return sorted(r[0] for r in db.execute("SELECT series_name FROM release_watches").fetchall())


def _watch(client, name, value, **kw):
    return client.post(f"/api/series/{quote(name)}/watch", data={"watch": value}, **kw)


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]


def _check(client, name, books=HC_BOOKS):
    mock = AsyncMock(return_value=books)
    with patch("app.services.hardcover.get_series_books", new=mock):
        resp = client.get("/api/series/check", params={"name": name})
    return resp, mock


class TestCheck:
    @pytest.mark.parametrize("who", ["admin_client", "viewer_client"])
    def test_game_only_series_is_refused_before_hardcover(self, who, request, db):
        _seed(db)
        resp, mock = _check(request.getfixturevalue(who), "Halo")
        assert resp.status_code == 409
        assert resp.json() == {"ok": False, "message": CHECK_REFUSAL}
        mock.assert_not_awaited()
        assert _meta_count(db) == 0

    def test_refusal_matches_the_name_in_any_case(self, admin_client, db):
        _seed(db)
        resp, mock = _check(admin_client, "HALO")
        assert resp.status_code == 409
        mock.assert_not_awaited()

    @pytest.mark.parametrize("who", ["admin_client", "viewer_client"])
    @pytest.mark.parametrize("name", ["Witcher", "Dune Saga"])
    def test_mixed_and_book_series_are_checked(self, who, name, request, db):
        _seed(db)
        resp, mock = _check(request.getfixturevalue(who), name)
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        mock.assert_awaited_once()

    def test_series_with_no_items_answers_as_before(self, admin_client, db):
        # Decision 2: a name with no live items is not a game franchise; it
        # keeps today's answer and stores nothing (tests/test_series.py:492).
        _seed(db)
        resp, _mock = _check(admin_client, "Nope")
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        assert _meta_count(db) == 0


class TestWatch:
    def test_game_only_series_is_refused_with_409(self, editor_client, db):
        _seed(db)
        resp = _watch(editor_client, "Halo", "1")
        assert resp.status_code == 409
        assert resp.json() == {"ok": False, "message": WATCH_REFUSAL}
        assert _watched(db) == []

    def test_htmx_refusal_is_a_toast_not_a_4xx(self, editor_client, db):
        # G145: htmx never swaps a 4xx, so the HTMX caller keeps the route's
        # 200-plus-error-toast refusal.
        _seed(db)
        resp = _watch(editor_client, "Halo", "1", headers=HX)
        assert resp.status_code == 200 and resp.content == b""
        assert "HX-Refresh" not in resp.headers
        assert _toast(resp) == {"message": WATCH_REFUSAL, "type": "error"}
        assert _watched(db) == []

    @pytest.mark.parametrize("name", ["Witcher", "Dune Saga"])
    def test_mixed_and_book_series_are_watched(self, name, editor_client, db):
        _seed(db)
        resp = _watch(editor_client, name, "1")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True, "watched": True}
        assert _watched(db) == [name]

    def test_an_old_game_watch_can_still_be_stopped(self, editor_client, db):
        # Decision 4: stopping asks Hardcover nothing, and a watch made
        # before #263 can only be stopped from the card.
        _seed(db)
        db.execute("INSERT INTO release_watches (series_name) VALUES ('Halo')")
        db.commit()
        resp = _watch(editor_client, "Halo", "0")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True, "watched": False}
        assert _watched(db) == []

    def test_book_family_guard_reads_under_the_write_lock(self, editor_client, db, monkeypatch):
        """G18: the book-family guard runs inside the watch's BEGIN IMMEDIATE.
        The probe keys on the guard's own statement (G106), not the count
        guard's, which tests/test_release_watch_routes.py already pins."""
        import app.config
        import app.routers.series as series_mod

        _seed(db)
        probe_results = []
        real_get_db = series_mod.get_db

        class LockProbingConnection:
            def __init__(self, conn):
                self._conn = conn

            def __getattr__(self, name):
                return getattr(self._conn, name)

            def execute(self, sql, *args, **kwargs):
                result = self._conn.execute(sql, *args, **kwargs)
                if f"SELECT EXISTS(SELECT 1 FROM items_live WHERE {series_mod._MATCH_SERIES} AND media_type IN" in sql:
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
        assert _watch(editor_client, "Dune Saga", "1").json()["ok"] is True
        assert probe_results, "book-family guard never ran — the probe did not fire"
        assert len(probe_results) == 1 and probe_results[0].startswith("locked"), probe_results


class TestWatchAll:
    def _meta(self, db, name):
        db.execute(
            "INSERT INTO series_meta (name, hc_total, hc_missing, hc_checked_at) "
            "VALUES (?, 3, 0, datetime('now'))",
            (name,),
        )

    def _post(self, client):
        return client.post("/api/series/watch-all", headers=HX)

    def test_skips_a_game_series_with_an_old_complete_row(self, editor_client, db):
        _seed(db)
        for name in ("Halo", "Witcher", "Dune Saga"):
            self._meta(db, name)
        db.commit()
        resp = self._post(editor_client)
        assert resp.status_code == 200 and resp.content == b""
        assert _toast(resp)["message"] == "Watching 2 more series"
        assert _watched(db) == ["Dune Saga", "Witcher"]

    def test_the_count_reads_under_the_write_lock(self, editor_client, db, monkeypatch):
        """G18, diff-review codex-M3: the eligible COUNT shares the INSERT's
        locked transaction, so a no-op toast describes the set the INSERT saw.
        The probe keys on the watch-all COUNT's own text (G106)."""
        import app.config
        import app.routers.series as series_mod

        self._meta(db, "Dune Saga")
        _insert_item(db, title="Dune", isbn=None, media_type="book",
                     series_name="Dune Saga")
        db.commit()
        probe_results = []
        real_get_db = series_mod.get_db

        class LockProbingConnection:
            def __init__(self, conn):
                self._conn = conn

            def __getattr__(self, name):
                return getattr(self._conn, name)

            def execute(self, sql, *args, **kwargs):
                result = self._conn.execute(sql, *args, **kwargs)
                if "SELECT m.name, m.household_id, m.hc_books FROM series_meta_live m WHERE m.hc_missing = 0" in sql:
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
        assert _toast(self._post(editor_client))["message"] == "Watching 1 more series"
        assert probe_results, "watch-all COUNT never ran — the probe did not fire"
        assert len(probe_results) == 1 and probe_results[0].startswith("locked"), probe_results

    def test_only_a_game_series_eligible_adds_nothing(self, editor_client, db):
        _seed(db)
        self._meta(db, "Halo")
        db.commit()
        resp = self._post(editor_client)
        assert _toast(resp)["message"] == (
            "No checked, complete series to add — run Check completeness first")
        assert _watched(db) == []
