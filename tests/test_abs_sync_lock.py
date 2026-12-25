"""An Audiobookshelf sync decides and writes each item under one write lock,
and logs and reports only after it has let go (G3, G18)."""

import logging
import sqlite3

import pytest

import app.config
import app.services.audiobookshelf as abs_svc
from app.services.item_write import ItemValueError, trash_item
from tests.test_abs_sync_keeps_values import (
    ISBN, OTHER_ISBN, UPC, _record, _run, _seed, _stats,
)
from tests.test_intake import _install_lock_probe

ISBN_C = "9780306406157"


def _writer_can_start() -> bool:
    """Whether another connection gets the write lock at once."""
    rival = sqlite3.connect(str(app.config.DATABASE_PATH), timeout=0)
    try:
        rival.execute("BEGIN IMMEDIATE")
        rival.rollback()
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        rival.close()


def _trash(db, item_id):
    trash_item(db, item_id)
    db.commit()


# Each sets up one item and returns the record whose sync ends that way.


def _added(db, monkeypatch):
    return _record("li_new", "New")


def _updated(db, monkeypatch):
    _seed(db, abs_id="li_up", title="Old title")
    return _record("li_up", "Updated")


def _unchanged(db, monkeypatch):
    _seed(db, abs_id="li_same", title="Same")
    return _record("li_same", "Same")


def _isbn_conflict(db, monkeypatch):
    _seed(db, abs_id="li_isbn", title="Linked")
    _seed(db, abs_id=None, title="Holder", isbn=ISBN)
    return _record("li_isbn", "ISBN clash", isbn=ISBN)


def _barcode_conflict(db, monkeypatch):
    _seed(db, abs_id="li_upc", title="Linked ebook", media_type="ebook", upc=UPC)
    _seed(db, abs_id=None, title="Barcode holder", upc=UPC)
    return _record("li_upc", "Barcode clash")


def _trashed_by_id(db, monkeypatch):
    _trash(db, _seed(db, abs_id="li_gone", title="Gone"))
    return _record("li_gone", "Gone")


def _trashed_by_insert(db, monkeypatch):
    _trash(db, _seed(db, abs_id=None, title="Twin", isbn=OTHER_ISBN))
    return _record("li_twin", "Twin", isbn=OTHER_ISBN)


def _trashed_by_update(db, monkeypatch):
    _seed(db, abs_id="li_late", title="Late")
    _trash(db, _seed(db, abs_id=None, title="Late twin", isbn=ISBN_C))
    return _record("li_late", "Late", isbn=ISBN_C)


def _refused(db, monkeypatch):
    real = abs_svc.insert_item

    def insert(conn, **fields):
        if fields["title"] == "Refused":
            raise ItemValueError("bad value")
        return real(conn, **fields)

    monkeypatch.setattr(abs_svc, "insert_item", insert)
    return _record("li_bad", "Refused")


OUTCOMES = [
    (_added, "added"), (_updated, "updated"), (_unchanged, "unchanged"),
    (_isbn_conflict, "skipped"), (_barcode_conflict, "skipped"),
    (_trashed_by_id, "in_trash"), (_trashed_by_insert, "in_trash"),
    (_trashed_by_update, "in_trash"), (_refused, "error"),
]


@pytest.mark.parametrize("arrange, status", OUTCOMES)
def test_progress_is_reported_after_the_lock_is_released(db, monkeypatch, arrange, status):
    record = arrange(db, monkeypatch)
    seen = []

    async def on_progress(current, total, title, status):
        seen.append((status, _writer_can_start()))

    _run(record, on_progress=on_progress)
    assert seen == [(status, True)]


@pytest.mark.parametrize("arrange, text", [
    (_isbn_conflict, f"ISBN {ISBN} already belongs"),
    (_barcode_conflict, f"barcode {UPC} already belongs"),
])
def test_a_conflict_is_logged_after_the_lock_is_released(client, db, monkeypatch, arrange, text):
    """The `log_entries` row is the proof: a blocked log write fails silently
    (G3). `client` imports app.main, which attaches the database handler."""
    record = arrange(db, monkeypatch)
    free = []

    class Rival(logging.Handler):
        def emit(self, log_record):
            if text in log_record.getMessage():
                free.append(_writer_can_start())

    handler = Rival()
    abs_svc.logger.addHandler(handler)
    try:
        assert _run(record) == _stats(skipped=1)
    finally:
        abs_svc.logger.removeHandler(handler)
    assert free == [True]
    assert db.execute("SELECT COUNT(*) FROM log_entries WHERE message LIKE ?",
                      (f"%{text}%",)).fetchone()[0] == 1


# The literal text of each deciding read in `_sync_item` (G106).
READS = {
    "abs_id": "FROM items WHERE abs_id = ?",
    "isbn of a linked item": "WHERE isbn = ? AND media_type = ? AND id != ?",
    "isbn of a new item": "WHERE isbn = ? AND media_type = ?\n",
    "adopted item": "FROM items_live WHERE id = ?",
    "barcode": "JOIN items_live other ON other.upc = mine.upc",
}


@pytest.mark.parametrize("read", READS)
def test_every_deciding_read_runs_under_the_write_lock(db, monkeypatch, read):
    _seed(db, abs_id="li_linked", title="Linked")
    _seed(db, abs_id=None, title="Manual", isbn=OTHER_ISBN)
    probed = []
    _install_lock_probe(monkeypatch, abs_svc, lambda sql: READS[read] in sql, probed)

    stats = _run(_record("li_linked", "Linked", isbn=ISBN),
                 _record("li_manual", "Manual", isbn=OTHER_ISBN))

    assert stats == _stats(updated=2)
    assert probed, "the probe did not fire: has the statement's text changed?"
    assert all(p.startswith("locked") for p in probed), probed


def test_the_counts_and_the_progress_of_a_mixed_library(db, monkeypatch):
    """Recorded from the code before the work moved into `_sync_item`."""
    records = [arrange(db, monkeypatch) for arrange, _ in OUTCOMES]
    records[3:3] = [_record("li_untitled", None), _record(None, "No id")]
    ids = {r["title"]: r["id"] for r in db.execute("SELECT id, title FROM items")}
    progress = []

    async def on_progress(*event):
        progress.append(event)

    assert _run(*records, on_progress=on_progress) == {
        "added": 1, "updated": 1, "unchanged": 1, "skipped": 4, "errors": 1, "in_trash": 3}
    assert progress == [
        (1, 11, "New", "added"),
        (2, 11, "Updated", "updated"),
        (3, 11, "Same", "unchanged"),
        (4, 11, "Missing title — Audiobookshelf item li_untitled", "skipped"),
        (5, 11, "Missing Audiobookshelf item ID — No id", "skipped"),
        (6, 11, f"ISBN conflict with Shelf item {ids['Holder']} — ISBN clash ({ISBN})", "skipped"),
        (7, 11, f"Barcode conflict with Shelf item {ids['Barcode holder']} — "
                f"Barcode clash ({UPC})", "skipped"),
        (8, 11, "Gone", "in_trash"),
        (9, 11, "Twin", "in_trash"),
        (10, 11, "Late", "in_trash"),
        (11, 11, "Refused: bad value", "error"),
    ]
