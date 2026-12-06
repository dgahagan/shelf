"""#262: a series check stores its result only while the series still exists.

`check_series` reads the series, awaits Hardcover, then writes `series_meta`.
Remove all can run during the await; the write re-checks under the write lock
(G18) and stores nothing for a series that is gone.
"""
import sqlite3
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

from app.routers import series
from tests.conftest import _insert_item

NAME = "Dune Saga"
BOOKS = [
    {"hardcover_book_id": 101, "title": "Dune", "authors": "Frank Herbert",
     "cover_url": None, "year": 1965, "series_position": 1},
    {"hardcover_book_id": 102, "title": "Dune Messiah", "authors": "Frank Herbert",
     "cover_url": None, "year": 1969, "series_position": 2},
]
# The re-check's own text, imported rather than retyped (G106). It is the
# whole `_series_exists` statement, so neither the `local` read nor
# `_is_book_family`'s unlocked query (which continues `AND media_type IN`)
# matches it (triage gemini-R5).
RECHECK_SQL = series._EXISTS_SQL


def _seed(db):
    _insert_item(db, title="Dune", isbn="9789000009015", series_name=NAME,
                 series_position=1, hardcover_book_id=101)
    db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
    db.commit()


def _meta(db):
    return db.execute(
        "SELECT hc_total, hc_missing, hc_books FROM series_meta WHERE name = ? COLLATE NOCASE",
        (NAME,),
    ).fetchone()


def _check(client, during_await=None):
    async def fake(name, token):
        if during_await is not None:
            during_await()
        return [dict(b) for b in BOOKS]

    with patch("app.services.hardcover.get_series_books", new=AsyncMock(side_effect=fake)):
        return client.get("/api/series/check", params={"name": NAME}).json()


def _remove_all():
    """What Remove all does to the series' items, committed."""
    from app.database import get_db
    with get_db() as conn:
        conn.execute(
            "UPDATE items SET series_name = NULL WHERE series_name = ? COLLATE NOCASE "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (NAME,),
        )
        conn.commit()


def test_a_series_removed_during_the_await_stores_nothing(admin_client, db):
    _seed(db)
    data = _check(admin_client, during_await=_remove_all)
    assert data["ok"] is True
    assert data["total"] == 2
    count = db.execute("SELECT COUNT(*) FROM series_meta WHERE name = ? COLLATE NOCASE",
                       (NAME,)).fetchone()[0]
    assert count == 0


def test_a_series_still_there_stores_as_before(admin_client, db):
    _seed(db)
    assert _check(admin_client)["ok"] is True
    row = _meta(db)
    assert row is not None
    assert row["hc_total"] == 2
    assert row["hc_missing"] == 1
    assert row["hc_books"]


def test_a_volume_added_during_the_await_still_stores(admin_client, db):
    def add_volume():
        from app.database import get_db
        with get_db() as conn:
            _insert_item(conn, title="Dune Messiah", isbn="9789000009022", series_name=NAME,
                         series_position=2, hardcover_book_id=102)
            conn.commit()

    _seed(db)
    assert _check(admin_client, during_await=add_volume)["ok"] is True
    row = _meta(db)
    assert row is not None
    assert row["hc_total"] == 2
    assert row["hc_books"]


def test_the_recheck_reads_under_the_write_lock(admin_client, db, monkeypatch):
    """G18: when the re-check runs, a rival writer is already locked out, so
    Remove all cannot land between the guard and the write."""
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
            if RECHECK_SQL in sql:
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
    assert _check(admin_client)["ok"] is True
    assert probe_results, "re-check query never ran — the probe did not fire"
    assert all(r.startswith("locked") for r in probe_results), probe_results
