"""A Hardcover read id names a read in one Hardcover account (reading life,
Hardcover sync v2, design § 3). It is cleared when the reader's token moves to
another account, it never travels in the archive, and a duplicate merge moves
a linked read with its id.

Reads are seeded on the physical table with the id set directly: this file
pins what the rebind, the archive and the merge do with a stored id.
"""
import asyncio
import json
import zipfile
from unittest.mock import AsyncMock


from app import household
from app.database import get_db
from app.services import archive_export, item_merge
from app.services import hardcover as hc
from app.services.archive_apply import merge_archive
from app.services.archive_reader import read_archive
from tests.conftest import _create_user, _insert_item
from tests.test_archive import _zip_for
from tests.test_hardcover_account_integrity import _seed_reader_ids
from tests.test_journal_reads_rules import _as, _physical


def _read(user_id, item_id, ended, hc_id):
    with household.household_scope(None), get_db() as db:
        db.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome, "
            "hardcover_read_id) VALUES (?, ?, NULL, ?, 'finished', ?)",
            (user_id, item_id, ended, hc_id))


def _read_ids(user_id):
    return {tuple(r) for r in _physical(
        "SELECT item_id, hardcover_read_id FROM user_reads WHERE user_id = ?", (user_id,))}


def _bind(monkeypatch, me_id, user_id):
    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=me_id))
    return asyncio.run(hc.bind_account("tok", user_id))


def _seed_reads():
    me, other, items = _seed_reader_ids()
    _read(me, items["one"], "2024-01-05", 11)
    _read(me, items["two"], "2024-02-05", 12)
    _read(me, items["gone"], "2024-03-05", 13)
    _read(other, items["one"], "2024-04-05", 21)
    return me, other, items


# --- the rebind --------------------------------------------------------------------------

def test_another_account_clears_every_read_id_in_every_household(monkeypatch):
    me, other, items = _seed_reads()
    _bind(monkeypatch, 7, me)
    assert _read_ids(me) == {(items["one"], 11), (items["two"], 12), (items["gone"], 13)}
    assert _bind(monkeypatch, 8, me) == 8
    assert _read_ids(me) == {(items["one"], None), (items["two"], None), (items["gone"], None)}
    # Another reader's links stay.
    assert _read_ids(other) == {(items["one"], 21)}


def test_the_same_account_again_clears_no_read_id(monkeypatch):
    me, other, items = _seed_reads()
    _bind(monkeypatch, 7, me)
    assert _bind(monkeypatch, 7, me) == 7
    assert _read_ids(me) == {(items["one"], 11), (items["two"], 12), (items["gone"], 13)}


# --- the archive -------------------------------------------------------------------------

def test_the_export_carries_no_read_id():
    me = _create_user("exporter", "password123", "Exporter", "editor")["id"]
    with household.household_scope(1), get_db() as db:
        item = _insert_item(db, title="Linked", isbn=None)
        db.commit()
    _read(me, item, "2024-05", 99)
    with _as(me) as db:
        path = archive_export.build_archive(db)
    with zipfile.ZipFile(path) as zf:
        library = json.loads(zf.read("library.json"))
    assert len(library["reads"]) == 1
    assert "hardcover_read_id" not in library["reads"][0]


def test_an_import_ignores_a_read_id_in_the_archive(tmp_path):
    me = _create_user("importer", "password123", "Importer", "editor")["id"]
    library = {"items": [{"id": 1, "title": "Archived", "media_type": "book"}], "reads": [{
        "item_id": 1, "outcome": "finished", "started_at": "2024-04-01",
        "ended_at": "2024-05", "hardcover_read_id": 77}]}
    with _as(me) as db, read_archive(_zip_for(tmp_path, library)) as reader:
        report = merge_archive(db, reader, mode="skip")
        if db.in_transaction:
            db.commit()
    assert not report["errors"], report
    assert _physical("SELECT ended_at, hardcover_read_id FROM user_reads") == [("2024-05", None)]


# --- the duplicate merge -----------------------------------------------------------------

def test_a_merge_moves_a_linked_read_with_its_id():
    me = _create_user("merger", "password123", "Merger", "editor")["id"]
    with household.household_scope(1), get_db() as db:
        keep = _insert_item(db, title="Keep", isbn="9780000008001")
        other = _insert_item(db, title="Other", isbn="9780000008002")
        db.commit()
    _read(me, other, "2025-01-05", 55)
    with get_db() as db, household.household_scope(1), household.user_scope(me):
        item_merge.reparent_children(db, keep, other)
    assert _physical("SELECT item_id, hardcover_read_id FROM user_reads") == [(keep, 55)]
