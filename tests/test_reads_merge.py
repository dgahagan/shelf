"""Reads through a merge, trash, purge and user delete (reading life 3a, T7).

`reading.reparent` runs from `item_merge.reparent_children`, after the state
fold. It enumerates users from physical rows on both items, never from the
scope: a web merge runs as one member and the boot merge (`_retire_kids_book`)
runs with nobody in scope, yet every member's reads must follow the item.
Reads are asserted on the physical `user_reads`, with the expected rows spelled
out as literals.
"""

import pytest

from app import household
from app.database import get_db
from app.services import item_merge, membership, trash
from app.services.item_write import restore_item, trash_item
from tests.conftest import _create_user, _insert_item


@pytest.fixture
def two(client):
    a = _create_user("alice", "password123", "Alice", "editor")
    b = _create_user("bob", "password123", "Bob", "editor")
    with get_db() as db:
        keep = _insert_item(db, title="Keep", isbn="9780000007001")
        other = _insert_item(db, title="Other", isbn="9780000007002")
    return a["id"], b["id"], keep, other


def _state(db, user, item, status, started=None, finished=None):
    db.execute(
        "INSERT INTO user_item_state (user_id, item_id, reading_status, date_started, "
        "date_finished) VALUES (?, ?, ?, ?, ?)", (user, item, status, started, finished))


def _read(db, user, item, started, ended, outcome):
    db.execute(
        "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
        "VALUES (?, ?, ?, ?, ?)", (user, item, started, ended, outcome))


def _reads(db, item):
    return sorted(tuple(r) for r in db.execute(
        "SELECT user_id, started_at, ended_at, outcome FROM user_reads WHERE item_id = ?",
        (item,)))


def _no_entries(db):
    """The precondition of the open-read delete pins: no read carries a
    journal entry. With one, the merge moves or keeps it instead (reading
    journal R4, `tests/test_journal_reads_rules.py`)."""
    assert db.execute("SELECT COUNT(*) FROM reading_entries").fetchone()[0] == 0


def _merge(db, keep, other, as_user=None):
    with household.household_scope(1), household.user_scope(as_user):
        item_merge.reparent_children(db, keep, other)


def test_every_users_reads_end_on_the_keeper(two):
    a, b, keep, other = two
    with get_db() as db:
        _read(db, a, keep, "2024-01-01", "2024-01-05", "finished")
        _read(db, a, other, "2025-01-01", "2025-01-05", "finished")
        _read(db, b, other, "2025-02-01", "2025-02-09", "finished")
        _state(db, a, keep, "read", "2025-01-01", "2025-01-05")
        _state(db, b, other, "read", "2025-02-01", "2025-02-09")
        _merge(db, keep, other, as_user=a)
        assert _reads(db, other) == []
        assert _reads(db, keep) == [
            (a, "2024-01-01", "2024-01-05", "finished"),
            (a, "2025-01-01", "2025-01-05", "finished"),
            (b, "2025-02-01", "2025-02-09", "finished")]


def test_a_same_user_merge_keeps_both_reads_dates(two):
    """codex-B3: the folded summary is the keeper's 2024 read, which a read
    already projects, so no read is rewritten and the duplicate's 2025 read
    keeps its own dates."""
    a, _b, keep, other = two
    with get_db() as db:
        _read(db, a, keep, "2024-01-01", "2024-01-05", "finished")
        _read(db, a, other, "2025-01-01", "2025-01-05", "finished")
        _state(db, a, keep, "read", "2024-01-01", "2024-01-05")
        _state(db, a, other, "read", "2025-01-01", "2025-01-05")
        _merge(db, keep, other, as_user=a)
        assert _reads(db, keep) == [
            (a, "2024-01-01", "2024-01-05", "finished"),
            (a, "2025-01-01", "2025-01-05", "finished")]
        assert tuple(db.execute(
            "SELECT reading_status, date_started, date_finished FROM user_item_state "
            "WHERE user_id = ? AND item_id = ?", (a, keep)).fetchone()) == (
            "read", "2024-01-01", "2024-01-05")


def test_an_open_read_on_both_keeps_the_keepers(two):
    a, _b, keep, other = two
    with get_db() as db:
        _read(db, a, keep, "2026-01-01", None, None)
        _read(db, a, other, "2026-03-01", None, None)
        _state(db, a, keep, "reading", "2026-01-01")
        _state(db, a, other, "reading", "2026-03-01")
        _no_entries(db)
        _merge(db, keep, other, as_user=a)
        assert _reads(db, keep) == [(a, "2026-01-01", None, None)]


def test_a_read_keeper_deletes_the_others_open_read(two):
    a, _b, keep, other = two
    with get_db() as db:
        _read(db, a, keep, "2025-01-01", "2025-01-05", "finished")
        _read(db, a, other, "2026-03-01", None, None)
        _state(db, a, keep, "read", "2025-01-01", "2025-01-05")
        _state(db, a, other, "reading", "2026-03-01")
        _no_entries(db)
        _merge(db, keep, other, as_user=a)
        assert _reads(db, keep) == [(a, "2025-01-01", "2025-01-05", "finished")]


def test_the_invariant_holds_for_each_user(two):
    a, b, keep, other = two
    with get_db() as db:
        _read(db, a, keep, "2026-01-01", None, None)
        _read(db, b, other, "2026-02-01", None, None)
        _state(db, a, keep, "reading", "2026-01-01")
        _state(db, b, other, "reading", "2026-02-01")
        _merge(db, keep, other, as_user=a)
        opens = db.execute(
            "SELECT user_id, COUNT(*) FROM user_reads WHERE item_id = ? "
            "AND outcome IS NULL GROUP BY user_id ORDER BY user_id", (keep,)).fetchall()
        assert [tuple(r) for r in opens] == [(a, 1), (b, 1)]


def test_a_second_members_history_survives_a_merge_run_by_the_first(two):
    a, b, keep, other = two
    with get_db() as db:
        _read(db, b, other, "2023-05-01", "2023-05-09", "finished")
        _read(db, b, other, "2024-05-01", "2024-05-09", "finished")
        _state(db, b, other, "read", "2024-05-01", "2024-05-09")
        _merge(db, keep, other, as_user=a)
        assert _reads(db, keep) == [
            (b, "2023-05-01", "2023-05-09", "finished"),
            (b, "2024-05-01", "2024-05-09", "finished")]


def test_a_merge_with_no_user_in_scope_keeps_every_read_once(two):
    a, b, keep, other = two
    with get_db() as db:
        for user in (a, b):
            _read(db, user, other, "2025-01-01", "2025-01-05", "finished")
            _state(db, user, other, "read", "2025-01-01", "2025-01-05")
        _merge(db, keep, other, as_user=None)
        assert _reads(db, keep) == [
            (a, "2025-01-01", "2025-01-05", "finished"),
            (b, "2025-01-01", "2025-01-05", "finished")]


def test_a_folded_reading_summary_carries_no_finish_date(two):
    """codex-R3: the column fold can give a `reading` keeper the other row's
    finish date; an open read has none."""
    a, _b, keep, other = two
    with get_db() as db:
        _state(db, a, keep, "reading", "2026-01-01")
        _state(db, a, other, "read", "2025-01-01", "2025-01-05")
        _merge(db, keep, other, as_user=a)
        row = db.execute(
            "SELECT reading_status, date_finished FROM user_item_state "
            "WHERE user_id = ? AND item_id = ?", (a, keep)).fetchone()
        assert tuple(row) == ("reading", None)
        assert _reads(db, keep) == [(a, "2026-01-01", None, None)]


def test_trash_hides_reads_and_restore_shows_them(two):
    a, _b, keep, _other = two
    with get_db() as db:
        _read(db, a, keep, "2025-01-01", "2025-01-05", "finished")
    with household.household_scope(1), household.user_scope(a), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM user_reads_live").fetchone()[0] == 1
        db.execute("BEGIN IMMEDIATE")
        trash_item(db, keep)
        db.commit()
        assert db.execute("SELECT COUNT(*) FROM user_reads_live").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM user_reads").fetchone()[0] == 1
        db.execute("BEGIN IMMEDIATE")
        restore_item(db, keep)
        db.commit()
        assert db.execute("SELECT COUNT(*) FROM user_reads_live").fetchone()[0] == 1


def test_purge_removes_the_reads(two):
    a, _b, keep, other = two
    with get_db() as db:
        _read(db, a, keep, "2025-01-01", "2025-01-05", "finished")
        _read(db, a, other, "2025-02-01", "2025-02-05", "finished")
    with household.household_scope(1), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        trash_item(db, keep)
        assert trash.purge_item(db, keep)
        db.commit()
        assert _reads(db, keep) == []
        assert _reads(db, other) == [(a, "2025-02-01", "2025-02-05", "finished")]


def test_user_delete_removes_that_users_reads_only(two):
    a, b, keep, _other = two
    with get_db() as db:
        _read(db, a, keep, "2025-01-01", "2025-01-05", "finished")
        _read(db, b, keep, "2025-02-01", "2025-02-05", "finished")
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        membership.delete_user(db, a, high_water_key="test_hw")
        db.commit()
        assert _reads(db, keep) == [(b, "2025-02-01", "2025-02-05", "finished")]
