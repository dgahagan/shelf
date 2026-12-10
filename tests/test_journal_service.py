"""The journal service: `app/services/journal.py`, the one writer of
`reading_entries`, and `reading.entry_read` (reading journal, T3).

Reads are made the way a reader makes them, through the personal-state
funnel (`item_write.update_item_fields`) under `household_scope(1)` +
`user_scope(user)`, so `reading.reconcile` builds them. Entries are written
through `_submit`, which does what the entry-create route will do: resolve
the read at submit time, validate against the item's offered units, then
create. Every assertion reads on a connection of its own, after the writer's
block has committed (G48).
"""

from contextlib import contextmanager
from datetime import date

import pytest

from app import household, live_user
from app.database import get_db
from app.services import item_write, journal, reading
from tests.conftest import _create_user, _insert_item

TODAY = date(2026, 12, 9)


@pytest.fixture
def users():
    a = _create_user("alice", "password123", "Alice", "editor")["id"]
    b = _create_user("bob", "password123", "Bob", "editor")["id"]
    return a, b


@contextmanager
def _as(user_id):
    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        yield db


def _item(title="Book", **columns):
    with household.household_scope(None), get_db() as db:
        item_id = _insert_item(db, title=title, isbn=None, **columns)
        db.commit()
    return item_id


def _write(user_id, item_id, **fields):
    with _as(user_id) as db:
        item_write.update_item_fields(db, item_id, fields)


def _physical(sql, params=()):
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(sql, params)]


def _entries():
    return _physical("SELECT * FROM reading_entries ORDER BY id")


def _submit(user_id, item_id, *, entered_on="", progress="", unit="", kind="note",
            body="", quote_ref=""):
    """The entry-create route's order: the read at submit time, the item's
    units, `validate`, then `create`. Returns the new id, or the refusal
    sentence, or None for "no read"."""
    with _as(user_id) as db:
        live_user.require_live_user(db, user_id)
        item = db.execute(
            "SELECT page_count, duration_mins FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        read_id = reading.entry_read(db, user_id, item_id)
        fields, error = journal.validate(
            journal.offered_units(item), entered_on, progress, unit, kind, body, quote_ref,
            today=TODAY)
        if error:
            return error
        return journal.create(db, user_id, read_id, fields)


def _reading(user_id, title="Book", **columns):
    """An item the user is reading (one open read)."""
    item_id = _item(title, **columns)
    _write(user_id, item_id, reading_status="reading", date_started="2026-11-01")
    return item_id


def _v(units=journal.UNITS, entered_on="", progress="", unit="", kind="note", body="",
       quote_ref="", today=TODAY, keep_unit=None):
    return journal.validate(units, entered_on, progress, unit, kind, body, quote_ref,
                            today=today, keep_unit=keep_unit)


# --- which read an entry attaches to (plan R3) ---------------------------------

class TestEntryRead:
    def test_the_open_read_wins(self, users):
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read", date_started="2025-01-01",
               date_finished="2025-02-01")
        _write(a, item_id, reading_status="reading", date_started="2026-11-01")
        (open_id,) = _physical(
            "SELECT id FROM user_reads WHERE item_id = ? AND outcome IS NULL", (item_id,))[0]
        with _as(a) as db:
            assert reading.entry_read(db, a, item_id) == open_id

    def test_after_a_backdated_close_it_is_the_summarys_read_not_the_latest(self, users):
        """3a's answer A. Mutation: `entry_read` trying `_latest_read` before
        `_summary_read` reds this — it returns the 2024 read."""
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read", date_started="2024-01-01",
               date_finished="2024-02-01")
        _write(a, item_id, reading_status="reading", date_started="2023-01-01")
        _write(a, item_id, reading_status="read", date_finished="2023-02-01")
        reads = dict(_physical(
            "SELECT started_at, id FROM user_reads WHERE item_id = ?", (item_id,)))
        with _as(a) as db:
            assert reading._latest_read(db, a, item_id)["id"] == reads["2024-01-01"]
            assert reading.entry_read(db, a, item_id) == reads["2023-01-01"]

    def test_with_no_summarys_read_it_is_the_latest_read(self, users):
        """A Want to Read summary keeps the closed read as history; an entry
        (a final thought) still lands on it."""
        a, _ = users
        item_id = _item()
        _write(a, item_id, reading_status="read", date_started="2025-01-01",
               date_finished="2025-02-01")
        _write(a, item_id, reading_status="want_to_read")
        (read_id,) = _physical("SELECT id FROM user_reads WHERE item_id = ?", (item_id,))[0]
        with _as(a) as db:
            assert reading.entry_read(db, a, item_id) == read_id

    def test_no_read_is_none_and_create_writes_nothing(self, users):
        a, _ = users
        item_id = _item()
        assert _submit(a, item_id, body="a thought") is None
        assert _entries() == []


# --- validation (plan R5) ------------------------------------------------------

class TestValidate:
    def test_body_at_the_limit_is_accepted(self, users):
        a, _ = users
        item_id = _reading(a)
        body = "x" * journal.MAX_BODY
        assert isinstance(_submit(a, item_id, body=f"  {body}\n"), int)
        assert _physical("SELECT body FROM reading_entries") == [(body,)]

    def test_body_over_the_limit_is_refused_and_nothing_is_written(self, users):
        """Refused, never cut (design § 2). Mutation: cutting the body to
        `MAX_BODY` instead of refusing reds this — a row is written."""
        a, _ = users
        item_id = _reading(a)
        result = _submit(a, item_id, body="x" * (journal.MAX_BODY + 1))
        assert isinstance(result, str) and str(journal.MAX_BODY) in result
        assert _entries() == []

    def test_quote_ref_over_the_limit_is_refused(self):
        fields, error = _v(kind="quote", body="q", quote_ref="r" * (journal.MAX_REF + 1))
        assert fields is None and error
        fields, error = _v(kind="quote", body="q", quote_ref="r" * journal.MAX_REF)
        assert error is None and fields["quote_ref"] == "r" * journal.MAX_REF

    def test_a_notes_quote_ref_is_dropped(self):
        fields, error = _v(kind="note", body="n", quote_ref="p. 12")
        assert error is None and fields["quote_ref"] is None
        fields, error = _v(kind="quote", body="q", quote_ref=" p. 12 ")
        assert error is None and fields["quote_ref"] == "p. 12"

    def test_a_quote_needs_a_body(self):
        assert _v(kind="quote", progress="12", unit="percent", quote_ref="p. 1")[0] is None

    def test_progress_only_and_text_only_are_each_accepted_neither_is_refused(self):
        fields, error = _v(progress="40", unit="percent")
        assert error is None and (fields["progress"], fields["body"]) == (40, None)
        fields, error = _v(body="it has finally got going")
        assert error is None and (fields["progress"], fields["progress_unit"]) == (None, None)
        fields, error = _v(body="   ")
        assert fields is None and error

    def test_a_unit_the_item_does_not_offer_is_refused(self):
        none = journal.offered_units({"page_count": None, "duration_mins": None})
        assert none == ("percent",)
        assert _v(units=none, progress="12", unit="page", body="")[0] is None
        assert _v(units=none, progress="12", unit="minute")[0] is None
        both = journal.offered_units({"page_count": 340, "duration_mins": 600})
        assert both == ("page", "minute", "percent")
        assert _v(units=both, progress="12", unit="page")[1] is None

    def test_an_edit_keeps_its_unit_when_the_item_no_longer_offers_it(self):
        fields, error = _v(units=("percent",), progress="120", unit="page", keep_unit="page")
        assert error is None and fields["progress_unit"] == "page"

    def test_unit_and_value_come_together(self):
        assert _v(progress="12", unit="")[0] is None
        assert _v(progress="", unit="page", body="text")[0] is None
        assert _v(progress="0", unit="page")[0] == {
            "entered_on": "2026-12-09", "progress": 0, "progress_unit": "page",
            "kind": "note", "body": None, "quote_ref": None}

    @pytest.mark.parametrize("raw", ["-1", "1.5", "abc", "1e3", True])
    def test_progress_is_a_whole_number_from_zero(self, raw):
        assert _v(progress=raw, unit="page")[0] is None

    def test_progress_ceilings(self):
        assert _v(progress="100", unit="percent")[1] is None
        assert _v(progress="101", unit="percent")[0] is None
        assert _v(progress=str(journal.MAX_PROGRESS), unit="page")[1] is None
        assert _v(progress=str(journal.MAX_PROGRESS + 1), unit="minute")[0] is None

    @pytest.mark.parametrize("unit, sentence", [
        ("percent", "A percent is at most 100"),
        ("page", "That progress value is too large"),
    ])
    def test_a_value_past_pythons_digit_limit_is_the_ceiling_refusal(self, unit, sentence):
        """codex-D3: `int()` raises past 4,300 digits; the value is bounded
        first, so it reads as over the ceiling, not as a server error."""
        assert _v(progress="9" * 4301, unit=unit) == (None, sentence)
        assert _v(progress="1" + "0" * 30, unit=unit) == (None, sentence)

    def test_leading_zeros_do_not_count_toward_the_bound(self):
        assert _v(progress="0" * 4301 + "42", unit="page")[0]["progress"] == 42

    def test_unknown_unit_and_kind_are_refused(self):
        assert _v(progress="3", unit="chapter")[0] is None
        assert _v(kind="highlight", body="x")[0] is None

    def test_dates(self):
        assert _v(body="x")[0]["entered_on"] == "2026-12-09"
        assert _v(body="x", entered_on="2020-02-29")[0]["entered_on"] == "2020-02-29"
        assert _v(body="x", entered_on="2026-12-10")[1] is None      # tomorrow: slack
        assert _v(body="x", entered_on="2026-12-11")[0] is None      # later: refused
        for bad in ("2026-13-01", "2026-2-1", "yesterday", "2021-02-29"):
            assert _v(body="x", entered_on=bad)[0] is None, bad

    def test_the_archive_path_checks_stored_fields_only(self):
        """codex-R10: with every unit and no `today`, a page entry on an
        item whose page count was cleared restores, and any valid date is
        kept; a missing date is still refused."""
        none = journal.offered_units({"page_count": None, "duration_mins": None})
        assert _v(units=none, progress="120", unit="page")[0] is None
        fields, error = _v(units=journal.UNITS, progress="120", unit="page",
                           entered_on="2030-01-01", today=None)
        assert error is None and fields["entered_on"] == "2030-01-01"
        assert _v(units=journal.UNITS, body="x", today=None)[0] is None


# --- progress changes nothing else (design § 2) --------------------------------

def test_an_entry_at_the_last_page_changes_no_status_and_no_read(users):
    a, _ = users
    item_id = _reading(a, page_count=340)
    state = "SELECT * FROM user_item_state WHERE item_id = ?"
    reads = "SELECT * FROM user_reads WHERE item_id = ? ORDER BY id"
    before = (_physical(state, (item_id,)), _physical(reads, (item_id,)))
    assert before[0] and before[1]
    assert isinstance(_submit(a, item_id, progress="340", unit="page", body="done!"), int)
    assert (_physical(state, (item_id,)), _physical(reads, (item_id,))) == before
    assert _physical("SELECT reading_status FROM user_item_state WHERE item_id = ?",
                     (item_id,)) == [("reading",)]


# --- ownership -----------------------------------------------------------------

class TestOwnership:
    def _fields(self, body):
        return _v(body=body)[0]

    def test_another_members_entry_is_unknown_to_edit_and_delete(self, users):
        a, b = users
        item_id = _item()
        for user in users:
            _write(user, item_id, reading_status="reading", date_started="2026-11-01")
        mine = {a: _submit(a, item_id, body="alice"), b: _submit(b, item_id, body="bob")}
        rows = _entries()
        for user, other in ((a, b), (b, a)):
            with _as(user) as db:
                assert journal.own_entry(db, mine[other]) is None
                assert journal.edit(db, user, mine[other], self._fields("taken")) is None
                assert journal.delete(db, user, mine[other]) is None
                assert journal.own_entry(db, mine[user])["item_id"] == item_id
        assert _entries() == rows

    def test_the_owner_edits_and_deletes(self, users):
        a, _ = users
        item_id = _reading(a)
        entry = _submit(a, item_id, body="first")
        with _as(a) as db:
            assert journal.edit(db, a, entry, self._fields("second")) is True
        assert _physical("SELECT body FROM reading_entries") == [("second",)]
        with _as(a) as db:
            assert journal.delete(db, a, entry) is True
        assert _entries() == []

    def test_a_gone_user_is_refused_before_no_read_is_decided(self, users):
        """codex-R13: `create` re-checks the user first, so a deleted
        reader (whose reads cascaded away) answers `UserGone`, not None.
        Mutation: returning None for a missing read before the re-check
        reds this."""
        _, b = users
        with _as(b) as db:
            with pytest.raises(live_user.UserGone):
                journal.create(db, 999_999, None, self._fields("x"))
            with pytest.raises(live_user.UserGone):
                journal.edit(db, 999_999, 1, self._fields("x"))
            with pytest.raises(live_user.UserGone):
                journal.delete(db, 999_999, 1)


# --- order and percent (plan R6) -------------------------------------------------

class TestOrderAndPercent:
    def test_the_timeline_groups_by_read_and_sorts_backdated_entries(self, users):
        a, _ = users
        item_id = _item(page_count=340)
        _write(a, item_id, reading_status="read", date_started="2025-01-01",
               date_finished="2025-02-01")
        closed = _submit(a, item_id, body="old read")
        _write(a, item_id, reading_status="reading", date_started="2026-11-01")
        first = _submit(a, item_id, entered_on="2026-12-05", progress="120", unit="page")
        backdated = _submit(a, item_id, entered_on="2026-12-01", body="earlier")
        same_day = _submit(a, item_id, entered_on="2026-12-05", body="later that day")
        with _as(a) as db:
            t = journal.timeline(db, item_id)
        open_id = t["reads"][0]["read"]["id"]
        assert t["target_read_id"] == open_id
        assert [r["read"]["outcome"] for r in t["reads"]] == [None, "finished"]
        assert [e["id"] for e in t["reads"][0]["entries"]] == [same_day, first, backdated]
        assert [e["id"] for e in t["reads"][1]["entries"]] == [closed]
        assert t["reads"][0]["entries"][1]["percent"] == 35
        assert t["reads"][0]["entries"][0]["percent"] is None

    def test_the_timeline_is_empty_for_another_member(self, users):
        a, b = users
        item_id = _reading(a)
        _submit(a, item_id, body="mine")
        with _as(b) as db:
            assert journal.timeline(db, item_id) == {"reads": [], "target_read_id": None}

    def test_percent(self):
        assert journal.percent(120, "page", 340, None) == 35
        assert journal.percent(312, "minute", None, 600) == 52
        assert journal.percent(42, "percent", None, None) == 42
        assert journal.percent(400, "page", 340, None) == 100
        assert journal.percent(120, "page", None, 600) is None
        assert journal.percent(312, "minute", 340, None) is None
        assert journal.percent(None, None, 340, 600) is None


# --- latest progress (the home strip) ----------------------------------------------

def test_latest_progress_ignores_text_only_entries_and_closed_reads(users):
    a, _ = users
    reading_now = _reading(a, "Now", page_count=340)
    _submit(a, reading_now, entered_on="2026-12-01", progress="40", unit="page")
    _submit(a, reading_now, entered_on="2026-12-03", progress="120", unit="page")
    _submit(a, reading_now, entered_on="2026-12-04", body="text only, newest")
    finished = _item("Done", page_count=200)
    _write(a, finished, reading_status="reading", date_started="2026-11-01")
    _submit(a, finished, progress="200", unit="page")
    _write(a, finished, reading_status="read", date_finished="2026-12-02")
    text_only = _reading(a, "Words")
    _submit(a, text_only, body="no numbers")
    with _as(a) as db:
        latest = journal.latest_progress(db, [reading_now, finished, text_only])
    assert latest == {reading_now: {
        "entered_on": "2026-12-03", "progress": 120, "progress_unit": "page",
        "page_count": 340, "duration_mins": None, "percent": 35, "total": 340}}


def test_recent_filters_by_kind_and_pages(users):
    a, _ = users
    item_id = _reading(a, page_count=340)
    progress = _submit(a, item_id, entered_on="2026-12-01", progress="10", unit="page")
    note = _submit(a, item_id, entered_on="2026-12-02", body="a note")
    quote = _submit(a, item_id, entered_on="2026-12-03", kind="quote", body="a quote")
    with _as(a) as db:
        rows, has_next = journal.recent(db, kind=None, page=1, size=2)
        assert ([r["id"] for r in rows], has_next) == ([quote, note], True)
        rows, has_next = journal.recent(db, kind=None, page=2, size=2)
        assert ([r["id"] for r in rows], has_next) == ([progress], False)
        assert rows[0]["title"] == "Book" and rows[0]["percent"] == 3
        assert [r["id"] for r in journal.recent(db, kind="note", page=1)[0]] == [note]
        assert [r["id"] for r in journal.recent(db, kind="quote", page=0)[0]] == [quote]
