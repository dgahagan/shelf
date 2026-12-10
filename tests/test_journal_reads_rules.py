"""No machine path deletes an open read that has journal entries (reading
journal, design § 7; plan R4, T4).

A status write to Want to Read or none, a merge, and `fit_to_summary`'s
folds used to delete an open read. With entries on it, `reading._drop_open_read`
closes it as `dnf` instead and keeps it; with none it is deleted as before.
A merge moves the duplicate's entries onto the keeper's open read before it
deletes the duplicate's. The reader's own delete-read route still deletes,
and the entries cascade.

Each path is driven with an open read **with** an entry and, as the control,
the same path with an open read **without** one. After each, the entry count
is unchanged (except on the delete route) and the summary is still a
projection of one of the user's reads (`_holds`, computed from the design's
rules here, not from `reading`'s helpers). Rows are read on the physical
tables, on a connection of their own, after the writer's block has committed
(G48). The archive importer's end-to-end case is T5's
(`tests/test_archive_journal.py`, codex-R6); this file pins the service step
it folds through, `fit_to_summary`.
"""

import asyncio
import re
from contextlib import contextmanager
from datetime import date
from unittest.mock import AsyncMock

import pytest

from app import household
from app.database import get_db
from app.services import hardcover as hc
from app.services import item_merge, item_write, journal, reading
from tests.conftest import _create_user, _insert_item

TODAY = date.today()


@contextmanager
def _as(user_id):
    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        yield db


def _physical(sql, params=()):
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(sql, params)]


def _item(title="Book", **columns):
    with household.household_scope(None), get_db() as db:
        item_id = _insert_item(db, title=title, isbn=None, **columns)
        db.commit()
    return item_id


def _write(user_id, item_id, **fields):
    with _as(user_id) as db:
        item_write.update_item_fields(db, item_id, fields)


def _note(user_id, item_id, body="a thought"):
    """One entry on the read `entry_read` picks, the way the route will make it."""
    fields, error = journal.validate(journal.UNITS, "", "", "", "note", body, "", today=TODAY)
    assert error is None
    with _as(user_id) as db:
        entry_id = journal.create(db, user_id, reading.entry_read(db, user_id, item_id), fields)
    assert isinstance(entry_id, int)
    return entry_id


def _reading(user_id, title="Book", entries=1, started="2026-11-01", **columns):
    """An item the user is reading, with `entries` notes on its open read.
    Returns (item id, open read id)."""
    item_id = _item(title, **columns)
    _write(user_id, item_id, reading_status="reading", date_started=started)
    for n in range(entries):
        _note(user_id, item_id, f"note {n}")
    (read_id,) = _physical(
        "SELECT id FROM user_reads WHERE user_id = ? AND item_id = ? AND outcome IS NULL",
        (user_id, item_id))[0]
    return item_id, read_id


def _read(read_id):
    """(item_id, started_at, ended_at, outcome) of one read, or None."""
    rows = _physical("SELECT item_id, started_at, ended_at, outcome FROM user_reads "
                     "WHERE id = ?", (read_id,))
    return rows[0] if rows else None


def _entries_of(read_id):
    return _physical("SELECT body FROM reading_entries WHERE read_id = ? ORDER BY id", (read_id,))


def _entry_count():
    return _physical("SELECT COUNT(*) FROM reading_entries")[0][0]


def _holds(user_id, item_id):
    """The 3a invariant, from the design's rules: the summary is a projection
    of one of the user's reads (the summary's read, which after a backdated
    close or a kept read need not be the latest), and no read is open unless
    the status is an open one, which has exactly one."""
    summary = _physical(
        "SELECT reading_status, date_started, date_finished FROM user_item_state "
        "WHERE user_id = ? AND item_id = ?", (user_id, item_id))
    status, started, finished = summary[0] if summary else (None, None, None)
    reads = _physical("SELECT started_at, ended_at, outcome FROM user_reads "
                      "WHERE user_id = ? AND item_id = ?", (user_id, item_id))
    opened = [r for r in reads if r[2] is None]
    if status in ("reading", "paused"):
        return len(opened) == 1 and opened[0][0] == started and finished is None
    if status == "read":
        return not opened and (started, finished, "finished") in reads
    if status == "dnf":
        return not opened and any(r[0] == started and r[2] == "dnf" for r in reads)
    return not opened


def _kept_as_dnf(read_id, item_id, started="2026-11-01"):
    """The read is still there, closed as dnf, with no end date invented."""
    assert _read(read_id) == (item_id, started, None, "dnf")


# --- 1. the toggle ---------------------------------------------------------------

@pytest.mark.parametrize("status", ["want_to_read", ""])
class TestTheToggle:
    def test_an_open_read_with_entries_is_kept_as_dnf(self, admin_client, admin_user, status):
        me = admin_user["id"]
        item_id, read_id = _reading(me, entries=2)
        resp = admin_client.post(f"/api/items/{item_id}/reading-status", data={"status": status})
        assert resp.status_code == 200
        _kept_as_dnf(read_id, item_id)
        assert _entries_of(read_id) == [("note 0",), ("note 1",)]
        assert _holds(me, item_id)

    def test_control_without_entries_it_is_deleted(self, admin_client, admin_user, status):
        me = admin_user["id"]
        item_id, read_id = _reading(me, entries=0)
        resp = admin_client.post(f"/api/items/{item_id}/reading-status", data={"status": status})
        assert resp.status_code == 200
        assert _read(read_id) is None
        assert _holds(me, item_id)


# --- 2. bulk update ----------------------------------------------------------------

def test_bulk_update_to_want_to_read_keeps_only_the_journalled_read(admin_client, admin_user):
    me = admin_user["id"]
    kept_item, kept = _reading(me, "Journalled", entries=1)
    gone_item, gone = _reading(me, "Plain", entries=0)
    resp = admin_client.post("/api/items/bulk-update", json={
        "item_ids": [kept_item, gone_item], "updates": {"reading_status": "want_to_read"}})
    assert resp.json()["ok"] is True
    _kept_as_dnf(kept, kept_item)
    assert _entries_of(kept) == [("note 0",)]
    assert _read(gone) is None
    assert _holds(me, kept_item) and _holds(me, gone_item)


# --- 3. a Hardcover sync status flip -----------------------------------------------

def _pull(monkeypatch, user_id, books):
    async def fake_books(token, uid, status_ids=None, client=None):
        return books

    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=1))
    monkeypatch.setattr(hc, "get_user_books", fake_books)
    with household.household_scope(1), household.user_scope(user_id):
        return asyncio.run(hc.sync_reading_statuses("token"))


def test_a_hardcover_flip_to_want_to_read_keeps_only_the_journalled_read(reader, monkeypatch):
    me = reader["id"]
    kept_item, kept = _reading(me, "Journalled", entries=1, hardcover_book_id=7)
    gone_item, gone = _reading(me, "Plain", entries=0, hardcover_book_id=8)
    books = [{"hardcover_book_id": book_id, "reading_status": "want_to_read", "rating": None}
             for book_id in (7, 8)]
    assert _pull(monkeypatch, me, books)["total"] == 2
    assert _physical("SELECT reading_status FROM user_item_state WHERE user_id = ? "
                     "ORDER BY item_id", (me,)) == [("want_to_read",), ("want_to_read",)]
    _kept_as_dnf(kept, kept_item)
    assert _entries_of(kept) == [("note 0",)]
    assert _read(gone) is None
    assert _holds(me, kept_item) and _holds(me, gone_item)


# --- 4 and 5. a merge -----------------------------------------------------------------

def _merge(keep, other, as_user):
    with household.household_scope(1), household.user_scope(as_user), get_db() as db:
        item_merge.reparent_children(db, keep, other)
        db.commit()


class TestMerge:
    def test_both_open_the_duplicates_entries_move_to_the_keepers_read(self, admin_user):
        """Mutation: skipping `journal.move_entries` in `reading.reparent`
        reds this — the entries stay on the duplicate's read."""
        me = admin_user["id"]
        keep, keep_read = _reading(me, "Keep", entries=1, started="2026-10-01")
        other, other_read = _reading(me, "Other", entries=2, started="2026-11-01")
        _merge(keep, other, me)
        assert _read(other_read) is None
        assert _read(keep_read) == (keep, "2026-10-01", None, None)
        assert _entries_of(keep_read) == [("note 0",), ("note 0",), ("note 1",)]
        assert _entry_count() == 3
        assert _holds(me, keep)

    def test_control_both_open_with_no_entries(self, admin_user):
        me = admin_user["id"]
        keep, keep_read = _reading(me, "Keep", entries=0, started="2026-10-01")
        other, other_read = _reading(me, "Other", entries=0)
        _merge(keep, other, me)
        assert _read(other_read) is None
        assert _physical("SELECT id FROM user_reads WHERE item_id = ?", (keep,)) == [(keep_read,)]
        assert _holds(me, keep)

    def test_a_read_keeper_keeps_the_duplicates_journalled_open_read_as_dnf(self, admin_user):
        me = admin_user["id"]
        keep = _item("Keep")
        _write(me, keep, reading_status="read", date_started="2025-01-01",
               date_finished="2025-01-05")
        other, other_read = _reading(me, "Other", entries=1)
        _merge(keep, other, me)
        _kept_as_dnf(other_read, keep)
        assert _entries_of(other_read) == [("note 0",)]
        assert _physical("SELECT reading_status, date_started, date_finished "
                         "FROM user_item_state WHERE user_id = ? AND item_id = ?",
                         (me, keep)) == [("read", "2025-01-01", "2025-01-05")]
        assert _holds(me, keep)

    def test_control_a_read_keeper_deletes_the_duplicates_plain_open_read(self, admin_user):
        me = admin_user["id"]
        keep = _item("Keep")
        _write(me, keep, reading_status="read", date_started="2025-01-01",
               date_finished="2025-01-05")
        other, other_read = _reading(me, "Other", entries=0)
        _merge(keep, other, me)
        assert _read(other_read) is None
        assert _physical("SELECT outcome FROM user_reads WHERE item_id = ?", (keep,)) == [
            ("finished",)]
        assert _holds(me, keep)


# --- 6 and 7. fit_to_summary (the merge's and the archive import's fold) ---------------

def _set_summary(user_id, item_id, status, started=None, finished=None):
    """A raw summary, bypassing the funnel: the disagreement a merge or an
    archive import leaves for `fit_to_summary`."""
    with household.household_scope(None), get_db() as db:
        db.execute(
            "UPDATE user_item_state SET reading_status = ?, date_started = ?, "
            "date_finished = ? WHERE user_id = ? AND item_id = ?",
            (status, started, finished, user_id, item_id))
        db.commit()


def _fit(user_id, item_id):
    with _as(user_id) as db:
        reading.fit_to_summary(db, user_id, item_id)


@pytest.fixture
def me():
    return _create_user("alice", "password123", "Alice", "editor")["id"]


class TestFitToSummary:
    @pytest.mark.parametrize("summary", [
        ("read", "2025-01-01", "2025-02-01"), ("want_to_read", None, None), (None, None, None)])
    def test_a_fold_off_an_open_status_keeps_a_journalled_open_read(self, me, summary):
        """Case 6 at the service step (codex-R6): an archive's summary that
        folds an open read away. Mutation: `_drop_open_read` always deleting
        reds this."""
        item_id, read_id = _reading(me, entries=1)
        _set_summary(me, item_id, *summary)
        _fit(me, item_id)
        _kept_as_dnf(read_id, item_id)
        assert _entries_of(read_id) == [("note 0",)]
        assert _holds(me, item_id)

    def test_control_a_fold_deletes_a_plain_open_read(self, me):
        item_id, read_id = _reading(me, entries=0)
        _set_summary(me, item_id, "want_to_read")
        _fit(me, item_id)
        assert _read(read_id) is None
        assert _holds(me, item_id)

    @pytest.mark.parametrize("entries", [1, 0])
    def test_two_open_reads_the_second_is_kept_as_dnf_only_with_entries(self, me, entries):
        """Case 7. Two open reads meet after a merge; the index is dropped
        here only to stage that. The lowest id stays open either way."""
        item_id, first = _reading(me, entries=0)
        with household.household_scope(None), get_db() as db:
            db.execute("DROP INDEX idx_user_reads_open")
            second = db.execute(
                "INSERT INTO user_reads (user_id, item_id, started_at) VALUES (?, ?, ?) "
                "RETURNING id", (me, item_id, "2026-11-20")).fetchone()[0]
            db.commit()
        for n in range(entries):
            with _as(me) as db:
                journal.create(db, me, second, {
                    "entered_on": "2026-11-21", "progress": None, "progress_unit": None,
                    "kind": "note", "body": f"second {n}", "quote_ref": None})
        _fit(me, item_id)
        assert _read(first) == (item_id, "2026-11-01", None, None)
        if entries:
            assert _read(second) == (item_id, "2026-11-20", None, "dnf")
            assert _entries_of(second) == [("second 0",)]
        else:
            assert _read(second) is None
        assert _holds(me, item_id)


# --- 8 and 9. the reader's own read routes ---------------------------------------------

def test_a_reads_date_edit_keeps_its_entries(admin_client, admin_user):
    me = admin_user["id"]
    item_id, read_id = _reading(me, entries=2)
    resp = admin_client.post(f"/api/items/{item_id}/reads/{read_id}",
                             data={"started": "2026-10-15"})
    assert resp.status_code == 200
    assert _read(read_id) == (item_id, "2026-10-15", None, None)
    assert _entries_of(read_id) == [("note 0",), ("note 1",)]
    assert _holds(me, item_id)


def _confirm(html, read_id):
    button = re.search(rf'<button[^>]*id="read-delete-{read_id}"[^>]*>', html, re.S).group(0)
    return re.search(r'hx-confirm="([^"]*)"', button).group(1)


def test_the_delete_confirm_names_the_entry_count(admin_client, admin_user):
    me = admin_user["id"]
    item_id = _item()
    _write(me, item_id, reading_status="read", date_started="2024-01-01",
           date_finished="2024-02-01")
    _note(me, item_id, "only")
    _write(me, item_id, reading_status="reading", date_started="2026-11-01")
    _note(me, item_id, "one")
    _note(me, item_id, "two")
    _write(me, item_id, reading_status="read", date_finished="2026-11-30")
    _write(me, item_id, reading_status="reading", date_started="2026-12-01")
    reads = dict((r[1], r[0]) for r in _physical(
        "SELECT id, started_at FROM user_reads WHERE item_id = ?", (item_id,)))
    html = admin_client.get(f"/item/{item_id}").text
    assert _confirm(html, reads["2024-01-01"]) == "Delete this read and its 1 journal entry?"
    assert _confirm(html, reads["2026-11-01"]) == "Delete this read and its 2 journal entries?"
    assert _confirm(html, reads["2026-12-01"]) == "Delete this read?"


def test_the_delete_route_deletes_the_reads_entries(admin_client, admin_user):
    me = admin_user["id"]
    item_id, read_id = _reading(me, entries=2)
    other_item, other_read = _reading(me, "Control", entries=1)
    resp = admin_client.post(f"/api/items/{item_id}/reads/{read_id}/delete",
                             data={"entries": "2"})  # the count the confirm named (codex-D1)
    assert resp.status_code == 200
    assert _read(read_id) is None
    assert _entries_of(read_id) == []
    assert _entries_of(other_read) == [("note 0",)]
    assert _holds(me, item_id)
