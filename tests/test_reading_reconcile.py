"""The one writer of reads: `reading.reconcile` behind the personal-state
funnel, and `reading.fit_to_summary` (reading life 3a, T2).

Every write here goes through `insert_item` / `update_item_fields` /
`update_items_fields` under `household_scope(1)` + `user_scope(user)`, so the
hook in `item_write._write_personal` is what is under test, not a direct call.
The design's § 3 table is keyed on the status *changing*; R3 makes the
projection exact; step 0 makes a write the latest read already projects a
no-op when the status is unchanged or the write is a projection write-back.

Each case ends with `_check`: the summary equals the projection of the latest
read, computed here from the design's rules and order key (not from
`reading`'s own helpers), and reconciling again as a write-back, with the
same before-state, changes no row of `user_reads` or `user_item_state`. A
status change reconciled twice without the write-back flag is two
transitions (codex-B2), so the re-run is a write-back.
"""

from contextlib import contextmanager

import pytest

from app import household
from app.database import get_db
from app.household import UserScopeMissing
from app.services import item_write, reading
from tests.conftest import _create_user, _insert_item

# The design's order key (R2), spelled out rather than imported, so a change
# to `reading.LATEST_ORDER` is a change this file sees.
_LATEST = ("ORDER BY (outcome IS NULL) DESC, "
           "substr(COALESCE(ended_at, created_at), 1, 10) DESC, id DESC")


@pytest.fixture
def users():
    a = _create_user("alice", "password123", "Alice", "editor")["id"]
    b = _create_user("bob", "password123", "Bob", "editor")["id"]
    return a, b


@contextmanager
def _as(user_id):
    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        yield db


def _item(title="Book", **state):
    """A committed item with no reads; `state` (with `state_user`) is a raw
    `user_item_state` seed, the shape existing fixtures use (G71)."""
    with household.household_scope(None), get_db() as db:
        item_id = _insert_item(db, title=title, isbn=None, with_read=False, **state)
        db.commit()
    return item_id


def _summary(user_id, item_id):
    with household.household_scope(None), get_db() as db:
        row = db.execute(
            "SELECT reading_status, date_started, date_finished FROM user_item_state "
            "WHERE user_id = ? AND item_id = ?", (user_id, item_id)).fetchone()
    return tuple(row) if row else None


def _reads(user_id, item_id):
    """Every read of the item for the user, oldest id first, as full rows."""
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT id, user_id, item_id, started_at, ended_at, outcome, created_at "
            "FROM user_reads WHERE user_id = ? AND item_id = ? ORDER BY id",
            (user_id, item_id))]


def _shape(user_id, item_id):
    """(started_at, ended_at, outcome) per read, oldest first."""
    return [r[3:6] for r in _reads(user_id, item_id)]


def _all_state():
    with household.household_scope(None), get_db() as db:
        return ([tuple(r) for r in db.execute("SELECT * FROM user_reads ORDER BY id")],
                [tuple(r) for r in db.execute(
                    "SELECT * FROM user_item_state ORDER BY user_id, item_id")])


def _write(user_id, item_id, **fields):
    """Write through the one-row funnel; return the before-state `reconcile`
    was handed (the summary, or None for no row)."""
    before = _summary(user_id, item_id)
    with _as(user_id) as db:
        item_write.update_item_fields(db, item_id, fields)
    return before


def _projects(user_id, item_id):
    """The invariant (design § 2, plan R3), from the rules, not the module."""
    status, started, finished = _summary(user_id, item_id) or (None, None, None)
    with household.household_scope(None), get_db() as db:
        latest = db.execute(
            "SELECT started_at, ended_at, outcome FROM user_reads "
            f"WHERE user_id = ? AND item_id = ? {_LATEST} LIMIT 1",
            (user_id, item_id)).fetchone()
        opened = db.execute(
            "SELECT COUNT(*) FROM user_reads WHERE user_id = ? AND item_id = ? "
            "AND outcome IS NULL", (user_id, item_id)).fetchone()[0]
    if status in ("reading", "paused"):
        return (opened == 1 and latest["outcome"] is None
                and latest["started_at"] == started and finished is None)
    if status == "read":
        return (opened == 0 and latest is not None and latest["outcome"] == "finished"
                and latest["started_at"] == started and latest["ended_at"] == finished)
    if status == "dnf":
        return (opened == 0 and latest is not None and latest["outcome"] == "dnf"
                and latest["started_at"] == started)
    return opened == 0


def _no_entries():
    """The precondition of each delete pin below: no read carries a journal
    entry. With one, the read is kept as `dnf` instead (reading journal R4,
    `tests/test_journal_reads_rules.py`)."""
    with household.household_scope(None), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM reading_entries").fetchone()[0] == 0


def _check(user_id, item_id, before):
    """The invariant holds, and writing the projection back changes nothing."""
    assert _projects(user_id, item_id), (_summary(user_id, item_id), _reads(user_id, item_id))
    was = _all_state()
    with _as(user_id) as db, reading.writing_back():
        corrections = reading.reconcile(db, user_id, {item_id: before})
    assert corrections == {}
    assert _all_state() == was


# --- the design's § 3 table: from an open read --------------------------------

class TestFromAnOpenRead:

    @pytest.fixture
    def opened(self, users):
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="reading", date_started="2026-01-05")
        assert _shape(a, item_id) == [("2026-01-05", None, None)]
        return a, item_id, _reads(a, item_id)[0][0]

    def test_reading_from_paused_is_a_resume_on_the_same_read(self, opened):
        a, item_id, read_id = opened
        _write(a, item_id, reading_status="paused")
        before = _write(a, item_id, reading_status="reading")
        assert [r[0] for r in _reads(a, item_id)] == [read_id]
        assert _shape(a, item_id) == [("2026-01-05", None, None)]
        _check(a, item_id, before)

    def test_paused_keeps_the_open_read(self, opened):
        a, item_id, read_id = opened
        before = _write(a, item_id, reading_status="paused")
        assert [r[0] for r in _reads(a, item_id)] == [read_id]
        _check(a, item_id, before)

    def test_read_closes_it_as_finished_on_the_summarys_finish(self, opened):
        a, item_id, read_id = opened
        before = _write(a, item_id, reading_status="read", date_finished="2026-02-01")
        assert [r[0] for r in _reads(a, item_id)] == [read_id]
        assert _shape(a, item_id) == [("2026-01-05", "2026-02-01", "finished")]
        _check(a, item_id, before)

    def test_dnf_closes_it_as_dnf_and_invents_no_end(self, opened):
        a, item_id, read_id = opened
        before = _write(a, item_id, reading_status="dnf")
        assert [r[0] for r in _reads(a, item_id)] == [read_id]
        assert _shape(a, item_id) == [("2026-01-05", None, "dnf")]
        _check(a, item_id, before)

    @pytest.mark.parametrize("status", ["want_to_read", None])
    def test_want_to_read_or_clear_deletes_it(self, opened, status):
        a, item_id, _ = opened
        _no_entries()
        before = _write(a, item_id, reading_status=status)
        assert _reads(a, item_id) == []
        _check(a, item_id, before)


# --- the design's § 3 table: with no open read --------------------------------

class TestWithNoOpenRead:

    def test_reading_opens_a_read_from_the_summarys_start(self, users):
        a, _ = users
        item_id = _item()
        before = _write(a, item_id, reading_status="reading", date_started="2026-03-01")
        assert before is None
        assert _shape(a, item_id) == [("2026-03-01", None, None)]
        _check(a, item_id, before)

    def test_paused_opens_a_read(self, users):
        a, _ = users
        item_id = _item()
        before = _write(a, item_id, reading_status="paused")
        assert _shape(a, item_id) == [(None, None, None)]
        _check(a, item_id, before)

    def test_read_makes_a_finished_read_from_the_summarys_dates(self, users):
        a, _ = users
        item_id = _item()
        before = _write(a, item_id, reading_status="read",
                        date_started="2025-01-01", date_finished="2025-02-01")
        assert _shape(a, item_id) == [("2025-01-01", "2025-02-01", "finished")]
        _check(a, item_id, before)

    def test_read_with_no_dates_is_an_undated_read(self, users):
        """The Hardcover flip: the reconciler invents no date."""
        a, _ = users
        item_id = _item()
        before = _write(a, item_id, reading_status="read")
        assert _shape(a, item_id) == [(None, None, "finished")]
        _check(a, item_id, before)

    def test_dnf_makes_a_dnf_read(self, users):
        a, _ = users
        item_id = _item()
        before = _write(a, item_id, reading_status="dnf", date_started="2025-05-01")
        assert _shape(a, item_id) == [("2025-05-01", None, "dnf")]
        _check(a, item_id, before)

    @pytest.mark.parametrize("status", ["want_to_read", None])
    def test_want_to_read_or_clear_keeps_closed_reads(self, users, status):
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read", date_finished="2025-02-01")
        before = _write(a, item_id, reading_status=status)
        assert _shape(a, item_id) == [(None, "2025-02-01", "finished")]
        _check(a, item_id, before)

    def test_insert_item_with_a_status_makes_its_read(self, users):
        a, _ = users
        with _as(a) as db:
            item_id = item_write.insert_item(db, title="New", reading_status="read",
                                             date_finished="2024-06-01")
        assert _shape(a, item_id) == [(None, "2024-06-01", "finished")]
        _check(a, item_id, None)


# --- unchanged status ---------------------------------------------------------

class TestAnUnchangedStatus:

    def test_a_seeded_summary_with_no_read_gains_none(self, users):
        """A raw seed (G71) or a pre-migration row: no read behind it, and an
        unchanged status creates none."""
        a, _ = users
        item_id = _item(reading_status="read", date_finished="2024-01-01", state_user=a)
        _write(a, item_id, reading_status="read", date_finished="2024-01-02")
        assert _reads(a, item_id) == []

    def test_read_written_twice_is_one_read(self, users):
        """Mutation (b) — the hook keyed on the after-status alone — reds
        this: the second write's dates differ, so step 0 does not absorb it."""
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read", date_finished="2024-01-01")
        before = _write(a, item_id, reading_status="read", date_finished="2024-01-02")
        assert _shape(a, item_id) == [(None, "2024-01-02", "finished")]
        _check(a, item_id, before)

    def test_read_pressed_twice_with_the_same_dates_is_one_read(self, users):
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read", date_finished="2024-01-01")
        first = _reads(a, item_id)
        before = _write(a, item_id, reading_status="read", date_finished="2024-01-01")
        assert _reads(a, item_id) == first
        _check(a, item_id, before)

    def test_an_edited_start_moves_the_open_read(self, users):
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="reading", date_started="2026-01-05")
        before = _write(a, item_id, date_started="2026-01-01")
        assert _shape(a, item_id) == [("2026-01-01", None, None)]
        _check(a, item_id, before)

    def test_edited_dates_move_the_latest_finished_read_only(self, users):
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read", date_finished="2020-01-01")
        _write(a, item_id, reading_status="reading", date_started="2024-01-01")
        _write(a, item_id, reading_status="read", date_finished="2024-02-01")
        before = _write(a, item_id, date_started="2024-01-10", date_finished="2024-02-10")
        assert _shape(a, item_id) == [
            (None, "2020-01-01", "finished"), ("2024-01-10", "2024-02-10", "finished")]
        _check(a, item_id, before)

    def test_a_dnf_reads_end_is_outside_the_projection(self, users):
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="dnf", date_started="2025-01-01")
        with household.household_scope(None), get_db() as db:
            db.execute("UPDATE user_reads SET ended_at = '2025-03-03' WHERE item_id = ?",
                       (item_id,))
        before = _write(a, item_id, date_started="2025-01-02", date_finished="2025-09-09")
        assert _shape(a, item_id) == [("2025-01-02", "2025-03-03", "dnf")]
        _check(a, item_id, before)


# --- re-read, and the R3 correction -------------------------------------------

class TestAReRead:

    def test_reading_after_read_opens_a_second_read_and_leaves_the_first(self, users):
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read",
               date_started="2023-01-01", date_finished="2023-02-01")
        first = _reads(a, item_id)
        before = _write(a, item_id, reading_status="reading", date_started="2026-01-01")
        rows = _reads(a, item_id)
        assert rows[0] == first[0]
        assert _shape(a, item_id) == [
            ("2023-01-01", "2023-02-01", "finished"), ("2026-01-01", None, None)]
        _check(a, item_id, before)

    def test_a_carried_finish_date_is_cleared_from_the_summary(self, users):
        """Mutation (c) — the R3 correction removed — reds this."""
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read",
               date_started="2023-01-01", date_finished="2023-02-01")
        # The edit form posting a `read` book's dates while switching it to Reading.
        before = _write(a, item_id, reading_status="reading",
                        date_started="2023-01-01", date_finished="2023-02-01")
        assert _summary(a, item_id) == ("reading", "2023-01-01", None)
        assert _shape(a, item_id) == [
            ("2023-01-01", "2023-02-01", "finished"), ("2023-01-01", None, None)]
        _check(a, item_id, before)

    def test_read_again_finishes_the_second_read(self, users):
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read", date_finished="2023-02-01")
        _write(a, item_id, reading_status="reading", date_started="2026-01-01")
        before = _write(a, item_id, reading_status="read", date_finished="2026-02-01")
        assert _shape(a, item_id) == [
            (None, "2023-02-01", "finished"), ("2026-01-01", "2026-02-01", "finished")]
        _check(a, item_id, before)

    def test_a_read_ending_the_day_an_undated_read_was_made_is_the_later_one(self, users):
        """codex-B1 case 2 (B1b): the order key compares days. An undated
        finished read made at 09:00 and a DNF stopped the same day tie on the
        day, and the later row wins. Compared as raw text, `created_at`
        ('2024-05-01 09:00:00') sorted after the stop date ('2024-05-01'), so
        the old read stayed latest and the `dnf` summary projected nothing."""
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read")
        [(undated, *_)] = _reads(a, item_id)
        # `created_at` is the clock's; pin it to a fixed day for the tie.
        with household.household_scope(None), get_db() as db:
            db.execute("UPDATE user_reads SET created_at = '2024-05-01 09:00:00' "
                       "WHERE id = ?", (undated,))
        _write(a, item_id, reading_status="reading")
        with reading.reconciled() as touched:
            before = _write(a, item_id, reading_status="dnf")
        with _as(a) as db:
            reading.stamp_end(db, a, touched[item_id], "2024-05-01")
        assert _shape(a, item_id) == [(None, None, "finished"), (None, "2024-05-01", "dnf")]
        with _as(a) as db:
            assert reading._latest_read(db, a, item_id)["outcome"] == "dnf"
            assert [r["outcome"] for r in reading.history(db, item_id)["reads"]] == [
                "dnf", "finished"]
        _check(a, item_id, before)


# --- the summary's read (codex-B1a, owner's option A) --------------------------

class TestTheSummarysRead:
    """The summary the user wrote wins (R4). It projects one read, the
    summary's read, which after a backdated close is not the latest; a later
    summary edit moves that read and no other."""

    def test_a_date_edit_after_a_backdated_close_moves_the_backdated_read(self, users):
        """Mutation: the unchanged-status branch moving `_latest_read`
        instead of `_summary_read(before)` reds this: the 2024 read takes
        the 2023 dates."""
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read",
               date_started="2024-01-01", date_finished="2024-02-01")
        _write(a, item_id, reading_status="reading", date_started="2023-01-01")
        _write(a, item_id, reading_status="read", date_finished="2023-02-01")
        assert _summary(a, item_id) == ("read", "2023-01-01", "2023-02-01")
        assert _shape(a, item_id) == [("2024-01-01", "2024-02-01", "finished"),
                                      ("2023-01-01", "2023-02-01", "finished")]
        _write(a, item_id, date_finished="2023-02-05")
        assert _summary(a, item_id) == ("read", "2023-01-01", "2023-02-05")
        assert _shape(a, item_id) == [("2024-01-01", "2024-02-01", "finished"),
                                      ("2023-01-01", "2023-02-05", "finished")]

    def test_a_date_edit_landing_on_another_reads_dates_changes_no_read(self, users):
        """Step 0: the edited summary is already projected by an older read,
        so no read is made or rewritten (the latest read is not moved onto
        the older one's dates)."""
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read",
               date_started="2020-01-01", date_finished="2020-02-01")
        _write(a, item_id, reading_status="reading", date_started="2024-01-01")
        _write(a, item_id, reading_status="read", date_finished="2024-02-01")
        rows = _reads(a, item_id)
        _write(a, item_id, date_started="2020-01-01", date_finished="2020-02-01")
        assert _reads(a, item_id) == rows
        assert _summary(a, item_id) == ("read", "2020-01-01", "2020-02-01")


@pytest.fixture
def far_from_utc():
    """The process clock moved to a zone whose day is not UTC's right now:
    +14 when UTC is past noon, -12 before it. Restored after."""
    import datetime as dt
    import os
    import time
    old = os.environ.get("TZ")
    utc_hour = dt.datetime.now(dt.timezone.utc).hour
    os.environ["TZ"] = "Pacific/Kiritimati" if utc_hour >= 12 else "Etc/GMT+12"
    time.tzset()
    try:
        assert dt.date.today() != dt.datetime.now(dt.timezone.utc).date()
        yield
    finally:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()


def test_a_new_reads_created_at_is_the_local_day(users, far_from_utc):
    """`created_at` is compared with the toggle's local `date.today()` by
    `LATEST_ORDER`, so a read made here carries the local day, not UTC's.
    Mutation: `_insert_read` without `LOCAL_NOW` reds this."""
    import datetime as dt
    a, _ = users
    today = dt.date.today().isoformat()
    item_id = _item()
    _write(a, item_id, reading_status="read")
    with _as(a) as db:
        added = reading.add_read(db, a, item_id, None, "2020-01-01")
    rows = _reads(a, item_id)
    assert [r[6][:10] for r in rows] == [today, today]
    assert rows[1][0] == added


# --- step 0: idempotence ------------------------------------------------------

class TestIdempotence:

    def test_reconciling_again_as_a_write_back_adds_no_read(self, users):
        """Mutation (a) — step 0 dropped — reds this: the before-state still
        says the status changed, so the table would add a second read. Only
        the write-back flag lets step 0 absorb a status change (codex-B2)."""
        a, _ = users
        item_id = _item()
        before = _write(a, item_id, reading_status="read", date_finished="2024-01-01")
        rows = _reads(a, item_id)
        assert len(rows) == 1
        with _as(a) as db, reading.writing_back():
            reading.reconcile(db, a, {item_id: before})
        assert _reads(a, item_id) == rows

    def test_writing_the_projection_back_changes_no_read(self, users):
        """G96: a route that edits a read writes the projected summary back
        through the funnel; that pass must leave `user_reads` as it is, ids
        included."""
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read", date_finished="2022-01-01")
        _write(a, item_id, reading_status="reading", date_started="2024-01-01")
        # As a delete of the open read would leave it: the finished read is
        # latest, and the route writes its projection back.
        with household.household_scope(None), get_db() as db:
            db.execute("DELETE FROM user_reads WHERE item_id = ? AND outcome IS NULL",
                       (item_id,))
        rows = _reads(a, item_id)
        with reading.writing_back():
            _write(a, item_id, reading_status="read", date_started=None,
                   date_finished="2022-01-01")
        assert _reads(a, item_id) == rows


# --- scope --------------------------------------------------------------------

class TestScope:

    def test_one_users_write_never_touches_anothers_reads(self, users):
        a, b = users
        item_id = _item()
        _write(b, item_id, reading_status="reading", date_started="2026-01-01")
        theirs = _reads(b, item_id)
        _write(a, item_id, reading_status="read", date_finished="2026-02-01")
        _write(a, item_id, reading_status=None)
        assert _reads(b, item_id) == theirs
        assert _shape(a, item_id) == [(None, "2026-02-01", "finished")]

    def test_a_bulk_write_reconciles_every_item(self, users):
        a, _ = users
        ids = [_item(title=f"Bulk {n}") for n in range(3)]
        _write(a, ids[0], reading_status="reading", date_started="2026-01-01")
        with _as(a) as db:
            item_write.update_items_fields(db, ids, {"reading_status": "read"})
        assert _shape(a, ids[0]) == [("2026-01-01", None, "finished")]
        assert _shape(a, ids[1]) == [(None, None, "finished")]
        assert _shape(a, ids[2]) == [(None, None, "finished")]
        for item_id in ids:
            assert _projects(a, item_id)

    def test_a_trashed_items_status_write_is_reconciled(self, users):
        """`_execute_update` matches trashed rows, so reconcile reads the
        physical table: through the view it would see no open read and mint a
        second, which the partial unique index refuses."""
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="reading", date_started="2026-01-01")
        with household.household_scope(None), get_db() as db:
            db.execute("UPDATE items SET deleted_at = '2026-06-01 00:00:00' WHERE id = ?",
                       (item_id,))
        with _as(a) as db:
            item_write.update_items_fields(db, [item_id], {"reading_status": "read"})
        assert _shape(a, item_id) == [("2026-01-01", None, "finished")]

    def test_a_rating_only_write_takes_no_snapshot(self, users):
        a, _ = users
        item_id = _item(reading_status="reading", state_user=a)
        statements = []
        with _as(a) as db:
            db.set_trace_callback(statements.append)
            item_write.update_item_fields(db, item_id, {"rating": 8})
            db.set_trace_callback(None)
        assert any("user_item_state" in s for s in statements)  # the upsert ran
        assert not any("LEFT JOIN user_item_state" in s for s in statements)
        assert not any("user_reads" in s for s in statements)
        assert _reads(a, item_id) == []

    def test_no_user_in_scope_writes_nothing(self, users):
        item_id = _item()
        with pytest.raises(UserScopeMissing):
            with _as(None) as db:
                item_write.update_item_fields(db, item_id, {"reading_status": "read"})
        with household.household_scope(None), get_db() as db:
            assert db.execute("SELECT COUNT(*) FROM user_reads").fetchone()[0] == 0


@pytest.mark.parametrize("name", reading.READ_COLUMNS)
def test_fill_personal_if_unset_refuses_a_reading_column(users, name):
    a, _ = users
    item_id = _item()
    with _as(a) as db:
        with pytest.raises(ValueError, match="reading column"):
            item_write.fill_personal_if_unset(db, item_id, name, "read")
    assert _summary(a, item_id) is None
    assert _reads(a, item_id) == []


def test_read_columns_are_the_three_summary_columns():
    assert reading.READ_COLUMNS == ("reading_status", "date_started", "date_finished")


# --- fit_to_summary (R4) ------------------------------------------------------

def _seed(user_id, item_id, *reads, summary=None):
    """Raw reads and summary, bypassing the funnel: the disagreement a merge
    or an archive import leaves behind."""
    with household.household_scope(None), get_db() as db:
        for started, ended, outcome in reads:
            db.execute(
                "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
                "VALUES (?, ?, ?, ?, ?)", (user_id, item_id, started, ended, outcome))
        if summary is not None:
            db.execute(
                "INSERT INTO user_item_state (user_id, item_id, reading_status, "
                "date_started, date_finished) VALUES (?, ?, ?, ?, ?)",
                (user_id, item_id, *summary))


def _fit(user_id, item_id, scope_user="same"):
    """`fit_to_summary` keys on the explicit user, whoever is in scope."""
    with _as(user_id if scope_user == "same" else scope_user) as db:
        reading.fit_to_summary(db, user_id, item_id)


class TestFitToSummary:

    def test_reading_keeps_the_lowest_open_read_and_deletes_the_rest(self, users):
        """After a merge two open reads can meet; the index is dropped here
        only to stage that."""
        a, _ = users
        item_id = _item()
        with household.household_scope(None), get_db() as db:
            db.execute("DROP INDEX idx_user_reads_open")
        _seed(a, item_id, ("2026-01-01", None, None), ("2026-02-02", None, None),
              summary=("reading", "2026-03-03", None))
        keeper = _reads(a, item_id)[0][0]
        _no_entries()
        _fit(a, item_id)
        assert [r[0] for r in _reads(a, item_id)] == [keeper]
        assert _shape(a, item_id) == [("2026-03-03", None, None)]
        assert _summary(a, item_id) == ("reading", "2026-03-03", None)

    def test_paused_with_no_open_read_inserts_one(self, users):
        a, _ = users
        item_id = _item()
        _seed(a, item_id, (None, "2020-01-01", "finished"),
              summary=("paused", "2026-01-01", None))
        _fit(a, item_id)
        assert _shape(a, item_id) == [(None, "2020-01-01", "finished"),
                                      ("2026-01-01", None, None)]

    def test_read_drops_the_open_read_and_fits_the_latest_finished(self, users):
        a, _ = users
        item_id = _item()
        _seed(a, item_id, (None, "2020-01-01", "finished"), ("2026-01-01", None, None),
              summary=("read", "2025-01-01", "2025-02-01"))
        _no_entries()
        _fit(a, item_id)
        assert _shape(a, item_id) == [("2025-01-01", "2025-02-01", "finished")]
        assert _projects(a, item_id)

    def test_read_over_a_latest_dnf_inserts_a_finished_read(self, users):
        a, _ = users
        item_id = _item()
        _seed(a, item_id, ("2025-01-01", "2025-01-09", "dnf"),
              summary=("read", "2026-01-01", "2026-02-01"))
        _fit(a, item_id)
        assert _shape(a, item_id) == [("2025-01-01", "2025-01-09", "dnf"),
                                      ("2026-01-01", "2026-02-01", "finished")]
        assert _projects(a, item_id)

    def test_dnf_fits_the_start_and_leaves_the_end(self, users):
        a, _ = users
        item_id = _item()
        _seed(a, item_id, ("2025-01-01", "2025-01-09", "dnf"),
              summary=("dnf", "2025-01-02", "2024-12-12"))
        _fit(a, item_id)
        assert _shape(a, item_id) == [("2025-01-02", "2025-01-09", "dnf")]
        assert _summary(a, item_id) == ("dnf", "2025-01-02", "2024-12-12")

    def test_dnf_with_no_closed_read_inserts_one(self, users):
        a, _ = users
        item_id = _item()
        _seed(a, item_id, summary=("dnf", "2025-01-02", None))
        _fit(a, item_id)
        assert _shape(a, item_id) == [("2025-01-02", None, "dnf")]

    @pytest.mark.parametrize("summary", [("want_to_read", None, None), (None, None, None), None])
    def test_no_reading_status_drops_the_open_read_and_keeps_history(self, users, summary):
        a, _ = users
        item_id = _item()
        _seed(a, item_id, (None, "2020-01-01", "finished"), ("2026-01-01", None, None),
              summary=summary)
        _no_entries()
        _fit(a, item_id)
        assert _shape(a, item_id) == [(None, "2020-01-01", "finished")]
        assert _summary(a, item_id) == summary

    @pytest.mark.parametrize("scope_user", [None, "other"])
    def test_it_keys_on_the_named_user_not_the_scope_user(self, users, scope_user):
        """The merge may run with another user in scope, the boot merge with
        none (codex-R2): the named user's reads are fitted, no one else's."""
        a, b = users
        item_id = _item()
        _seed(a, item_id, summary=("read", None, "2026-02-01"))
        _seed(b, item_id, ("2026-01-01", None, None), summary=("reading", "2026-01-01", None))
        theirs = _reads(b, item_id)
        _fit(a, item_id, scope_user=b if scope_user == "other" else None)
        assert _shape(a, item_id) == [(None, "2026-02-01", "finished")]
        assert _reads(b, item_id) == theirs

    def test_it_fits_a_trashed_items_reads(self, users):
        a, _ = users
        item_id = _item(deleted_at="2026-06-01 00:00:00")
        _seed(a, item_id, ("2026-01-01", None, None), summary=("read", None, None))
        _fit(a, item_id)
        assert _shape(a, item_id) == [(None, None, "finished")]
