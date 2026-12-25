"""Writing one finish as a read: `reading.finish_held`, `finish_candidates`,
`record_finish` and `summary_after_finish`, and `abs_finished.apply_finish`
over them; and the parts a finish recorded for several people adds,
`session_held`, `open_read_by`, the session key and the shared mark.

Driven the way the import drives them: `BEGIN IMMEDIATE` under the library's
and the reader's scope, classify under the lock, then write. What was written
is read back on the physical tables, outside every scope.
"""

import itertools
import json
import zipfile
from contextlib import contextmanager

import pytest

from app import household, live_user
from app.database import get_db
from app.services import abs_finished, archive_export, item_write, reading, up_next
from app.services.abs_finished import CLOSES, IMPORTABLE, IMPORTED, IN_HISTORY, MAYBE, NEW
from app.services.audiobookshelf import Finish
from tests.conftest import _create_user, _insert_item

DAY = "2026-03-14"


@pytest.fixture
def me():
    return _create_user("alice", "password123", "Alice", "editor")["id"]


@contextmanager
def _as(user_id):
    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        yield db


@contextmanager
def _physical():
    with household.household_scope(None), get_db() as db:
        yield db


def _rows(sql, params=()):
    with _physical() as db:
        return [tuple(r) for r in db.execute(sql, params)]


def _item(user_id, title="Book", **state):
    """A committed item with the given raw summary and no read behind it."""
    with _physical() as db:
        item_id = _insert_item(db, title=title, isbn=None, with_read=False,
                               state_user=user_id, **state)
        db.commit()
    return item_id


def _seed(user_id, item_id, outcome="finished", ended=None, started=None,
          created="2026-06-01 12:00:00", hc=None, finish_id=None):
    with _physical() as db:
        return db.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome, "
            "created_at, hardcover_read_id, abs_finish_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (user_id, item_id, started, ended, outcome, created, hc, finish_id)).fetchone()[0]


def _reads(user_id, item_id):
    """{id: (started_at, ended_at, outcome, abs_finish_id)}"""
    return {r[0]: r[1:] for r in _rows(
        "SELECT id, started_at, ended_at, outcome, abs_finish_id FROM user_reads "
        "WHERE user_id = ? AND item_id = ?", (user_id, item_id))}


def _state(user_id, item_id):
    rows = _rows("SELECT reading_status, date_started, date_finished FROM user_item_state "
                 "WHERE user_id = ? AND item_id = ?", (user_id, item_id))
    return rows[0] if rows else (None, None, None)


def _finish(day=DAY, start=None, ident="p1:1"):
    return Finish(ident, "li_1", 0, day, start)


def _classify(db, user_id, item_id, finish):
    return abs_finished.classify(
        finish, reading.finish_candidates(db, item_id),
        reading._summary(db, user_id, item_id)[0],
        reading.finish_held(db, user_id, finish.identity))


def _import(user_id, item_id, finish=None):
    """Classify and, for an importable rule, write. Returns the verdict."""
    finish = finish or _finish()
    with _as(user_id) as db:
        db.execute("BEGIN IMMEDIATE")
        verdict = _classify(db, user_id, item_id, finish)
        if verdict.rule in IMPORTABLE:
            abs_finished.apply_finish(db, user_id, item_id, finish, verdict)
    return verdict


# --- what is written -------------------------------------------------------------------

def test_a_new_finish_on_a_want_to_read_item_makes_it_read(me):
    item = _item(me, reading_status="want_to_read")
    v = _import(me, item, _finish(start="2026-03-10"))
    assert (v.rule, v.status_after) == (NEW, "read")
    assert list(_reads(me, item).values()) == [("2026-03-10", DAY, "finished", "p1:1")]
    assert _state(me, item) == ("read", "2026-03-10", DAY)


def test_the_same_finish_again_is_already_imported(me):
    item = _item(me)
    _import(me, item)
    before = _reads(me, item)
    assert _import(me, item).rule == IMPORTED
    assert _reads(me, item) == before


def test_a_new_read_is_stamped_in_local_time(me):
    item = _item(me)
    _import(me, item)
    assert _rows("SELECT abs(julianday(created_at) - julianday('now', 'localtime')) < 0.01 "
                 "FROM user_reads") == [(1,)]


def test_a_finish_closes_the_open_read_and_keeps_its_start_journal_and_link(me):
    item = _item(me, reading_status="reading", date_started="2026-03-02")
    read = _seed(me, item, None, started="2026-03-02", hc=55)
    with _physical() as db:
        db.execute("INSERT INTO reading_entries (read_id, entered_on, kind, body) "
                   "VALUES (?, '2026-03-05', 'note', 'a thought')", (read,))
        db.commit()
    v = _import(me, item, _finish(start="2026-03-10"))
    assert v.rule == CLOSES
    assert _reads(me, item) == {read: ("2026-03-02", DAY, "finished", "p1:1")}
    assert _rows("SELECT hardcover_read_id FROM user_reads") == [(55,)]
    assert _rows("SELECT read_id, body FROM reading_entries") == [(read, "a thought")]
    assert _state(me, item) == ("read", "2026-03-02", DAY)


def test_closing_never_replaces_a_start_it_is_handed_one_for(me):
    """`classify` offers no start for a dated open read; the writer refuses one too."""
    item = _item(me)
    read = _seed(me, item, None, started="2026-03-02")
    with _as(me) as db:
        assert reading.record_finish(
            db, me, item, "2026-03-10", DAY, "p1:1", closing=read) == read
    assert _reads(me, item) == {read: ("2026-03-02", DAY, "finished", "p1:1")}


def test_a_blank_start_on_the_open_read_is_filled(me):
    item = _item(me, reading_status="paused")
    read = _seed(me, item, None)
    _import(me, item, _finish(start="2026-03-10"))
    assert _reads(me, item) == {read: ("2026-03-10", DAY, "finished", "p1:1")}
    assert _state(me, item) == ("read", "2026-03-10", DAY)


def test_a_later_reread_stays_open_beside_the_past_finish(me):
    item = _item(me, reading_status="reading", date_started="2026-03-15")
    read = _seed(me, item, None, started="2026-03-15")
    assert _import(me, item).rule == NEW
    reads = _reads(me, item)
    assert reads.pop(read) == ("2026-03-15", None, None, None)
    assert list(reads.values()) == [(None, DAY, "finished", "p1:1")]
    assert _state(me, item) == ("reading", "2026-03-15", None)


def test_a_finish_older_than_an_undated_read_made_today_leaves_want_to_read(me):
    item = _item(me, reading_status="want_to_read")
    with _as(me) as db:
        reading.add_read(db, me, item, None, None)
    v = _import(me, item)
    assert (v.rule, v.status_after) == (MAYBE, "want_to_read")
    assert len(_reads(me, item)) == 2
    assert _state(me, item) == ("want_to_read", None, None)


def test_an_existing_hardcover_read_keeps_its_dates_and_id(me):
    item = _item(me, reading_status="read", date_finished="2026-03")
    read = _seed(me, item, ended="2026-03", started="2026-02-20", hc=77)
    assert _import(me, item).rule == MAYBE
    assert _reads(me, item)[read] == ("2026-02-20", "2026-03", "finished", None)
    assert _rows("SELECT hardcover_read_id FROM user_reads WHERE id = ?", (read,)) == [(77,)]


def test_becoming_read_takes_the_item_out_of_up_next(me):
    item = _item(me, reading_status="want_to_read")
    with _as(me) as db:
        db.execute("BEGIN IMMEDIATE")
        up_next.add(db, db.execute("SELECT * FROM items_live WHERE id = ?", (item,)).fetchone())
    assert _rows("SELECT item_id FROM user_up_next") == [(item,)]
    _import(me, item)
    assert _rows("SELECT item_id FROM user_up_next") == []


# --- the identity ----------------------------------------------------------------------

def test_an_identity_on_a_trashed_items_read_is_still_held(me):
    """The unique index spans it, so a view read would promise a free slot and
    the insert would fail."""
    gone, item = _item(me, "Gone"), _item(me, "Here")
    _import(me, gone)
    with _as(me) as db:
        item_write.trash_item(db, gone)
    with _as(me) as db:
        assert reading.finish_held(db, me, "p1:1")
    assert _import(me, item).rule == IMPORTED
    assert _reads(me, item) == {}


def test_an_identity_is_held_per_reader(me):
    other = _create_user("bob", "password123", "Bob", "editor")["id"]
    item = _item(me)
    _import(me, item)
    with _as(other) as db:
        assert not reading.finish_held(db, other, "p1:1")
        assert reading.finish_candidates(db, item) == []
    _import(other, item)
    assert len(_reads(me, item)) == len(_reads(other, item)) == 1


def test_the_archive_carries_no_finish_identity(me):
    item = _item(me)
    _import(me, item)
    with _as(me) as db:
        path = archive_export.build_archive(db)
    with zipfile.ZipFile(path) as zf:
        (read,) = json.loads(zf.read("library.json"))["reads"]
    assert read["ended_at"] == DAY
    assert "abs_finish_id" not in read


# --- refusals --------------------------------------------------------------------------

def test_a_reader_deleted_since_writes_nothing(me):
    gone = _create_user("bob", "password123", "Bob", "editor")["id"]
    item = _item(me)
    with _physical() as db:
        db.execute("DELETE FROM users WHERE id = ?", (gone,))
        db.commit()
    with pytest.raises(live_user.UserGone), _as(gone) as db:
        reading.record_finish(db, gone, item, None, DAY, "p1:1")
    assert _rows("SELECT COUNT(*) FROM user_reads") == [(0,)]


def test_closing_a_read_that_is_not_the_readers_open_one_is_refused(me):
    other = _create_user("bob", "password123", "Bob", "editor")["id"]
    item = _item(me)
    closed = _seed(me, item, ended="2020-01-01")
    theirs = _seed(other, item, None)
    for read in (closed, theirs):
        with pytest.raises(LookupError), _as(me) as db:
            reading.record_finish(db, me, item, None, DAY, "p1:1", closing=read)
    assert _reads(other, item) == {theirs: (None, None, None, None)}


def test_a_finish_the_reader_already_has_is_never_written(me):
    item = _item(me, reading_status="read", date_finished=DAY)
    _seed(me, item, ended=DAY)
    with _as(me) as db:
        verdict = _classify(db, me, item, _finish())
        assert verdict.rule == IN_HISTORY
        with pytest.raises(ValueError):
            abs_finished.apply_finish(db, me, item, _finish(), verdict)


def test_a_past_read_added_by_hand_still_leaves_want_to_read_alone(me):
    """`projected_summary` keeps its rule; only a finish moves such a summary."""
    item = _item(me, reading_status="want_to_read")
    with _as(me) as db:
        before = reading.latest(db, me, item)
        reading.add_read(db, me, item, None, DAY)
        assert reading.projected_summary(db, me, item) is None
        assert reading.summary_after_finish(db, me, item, before) == {
            "reading_status": "read", "date_started": None, "date_finished": DAY}


# --- the session key and the shared mark -----------------------------------------------

KEY = "k" * 22


def _marks(user_id, item_id):
    """{id: (session_key, shared)}"""
    return {r[0]: r[1:] for r in _rows(
        "SELECT id, session_key, shared FROM user_reads "
        "WHERE user_id = ? AND item_id = ?", (user_id, item_id))}


def _record(user_id, item_id, **kw):
    """A finish on DAY and its summary, as a caller records it."""
    with _as(user_id) as db:
        db.execute("BEGIN IMMEDIATE")
        before = reading.latest(db, user_id, item_id)
        read_id = reading.record_finish(db, user_id, item_id, None, DAY, None, **kw)
        summary = reading.summary_after_finish(db, user_id, item_id, before)
        if summary is not None:
            with reading.writing_back():
                item_write.update_item_fields(db, item_id, summary)
    return read_id


def test_a_finish_carries_its_key_and_the_shared_mark(me):
    item = _item(me)
    read = _record(me, item, session_key=KEY, shared=True)
    assert _reads(me, item) == {read: (None, DAY, "finished", None)}
    assert _marks(me, item) == {read: (KEY, 1)}
    assert _state(me, item) == ("read", None, DAY)


def test_a_finish_given_neither_has_no_key_and_is_not_shared(me):
    new, closed = _item(me, "New"), _item(me, "Closed", reading_status="reading")
    open_read = _seed(me, closed, None)
    added = _record(me, new)
    assert _record(me, closed, closing=open_read) == open_read
    assert _marks(me, new) == {added: (None, 0)}
    assert _marks(me, closed) == {open_read: (None, 0)}


def test_a_shared_finish_closes_the_open_read_and_keeps_what_it_had(me):
    item = _item(me, reading_status="reading", date_started="2026-03-02")
    read = _seed(me, item, None, started="2026-03-02", hc=55, finish_id="p1:1")
    with _physical() as db:
        db.execute("INSERT INTO reading_entries (read_id, entered_on, kind, body) "
                   "VALUES (?, '2026-03-05', 'note', 'a thought')", (read,))
        db.commit()
    assert _record(me, item, closing=read, session_key=KEY, shared=True) == read
    # No finish id was given, so the one it had is not cleared.
    assert _reads(me, item) == {read: ("2026-03-02", DAY, "finished", "p1:1")}
    assert _marks(me, item) == {read: (KEY, 1)}
    assert _rows("SELECT hardcover_read_id FROM user_reads") == [(55,)]
    assert _rows("SELECT read_id, body FROM reading_entries") == [(read, "a thought")]
    assert _state(me, item) == ("read", "2026-03-02", DAY)


def test_a_key_on_a_trashed_items_read_is_still_held(me):
    """The unique index spans it, so a view read would promise a free slot."""
    gone = _item(me, "Gone")
    _record(me, gone, session_key=KEY)
    with _as(me) as db:
        item_write.trash_item(db, gone)
    with _as(me) as db:
        assert reading.session_held(db, me, KEY)
        assert not reading.session_held(db, me, "x" * 22)


def test_a_key_is_held_per_reader(me):
    other = _create_user("bob", "password123", "Bob", "editor")["id"]
    item = _item(me)
    _record(me, item, session_key=KEY, shared=True)
    with _as(other) as db:
        assert not reading.session_held(db, other, KEY)
    _record(other, item, session_key=KEY, shared=True)
    assert len(_reads(me, item)) == len(_reads(other, item)) == 1


@pytest.mark.parametrize("started, closes", [
    ("2026-03-13", True), (DAY, True), ("2026-03", True), (None, True),
    ("2026-03-15", False), ("2026-04", False),
])
def test_a_finish_closes_only_a_read_that_had_started_by_its_day(me, started, closes):
    item = _item(me)
    _seed(me, item, ended="2020-01-01")
    read = _seed(me, item, None, started=started)
    with _as(me) as db:
        assert reading.open_read_by(db, me, item, DAY) == (read if closes else None)


def test_a_closed_read_or_someone_elses_open_one_is_not_open_for_the_reader(me):
    other = _create_user("bob", "password123", "Bob", "editor")["id"]
    item = _item(me)
    _seed(me, item, ended="2020-01-01")
    _seed(other, item, None)
    with _as(me) as db:
        assert reading.open_read_by(db, me, item, DAY) is None


def test_a_finish_older_than_the_latest_read_leaves_the_summary_alone(me):
    item = _item(me, reading_status="read", date_finished="2026-05-01")
    latest = _seed(me, item, ended="2026-05-01")
    read = _record(me, item, session_key=KEY, shared=True)
    assert set(_reads(me, item)) == {latest, read}
    assert _state(me, item) == ("read", None, "2026-05-01")


def test_the_history_marks_a_shared_read_and_counts_it(me):
    item = _item(me)
    alone = _seed(me, item, ended="2020-01-01")
    together = _record(me, item, session_key=KEY, shared=True)
    with _as(me) as db:
        history = reading.history(db, item)
    assert [(r["id"], r["shared"]) for r in history["reads"]] == [(together, 1), (alone, 0)]
    assert (history["finished"], history["years"]) == (2, ["2020", "2026"])


# --- the preview's status is the import's ----------------------------------------------

_OPEN = [None, ("open", None), ("open", "2026-03-01"), ("open", "2026-04-01")]
#: Closed reads as (outcome, ended_at, created_at).
_CLOSED = [
    ("finished", "2026-01-05", "2026-06-01 12:00:00"),
    ("finished", "2026-05-01", "2026-06-01 12:00:00"),
    ("finished", "2026-03", "2026-06-01 12:00:00"),
    ("finished", None, "2026-06-01 12:00:00"),
    ("finished", None, "2026-03-14 12:00:00"),  # a tie on the finish day
    ("finished", None, "2026-01-01 12:00:00"),
    ("dnf", "2026-03-13", "2026-06-01 12:00:00"),
    ("dnf", None, "2026-06-01 12:00:00"),
    ("dnf", None, "2026-03-14 12:00:00"),
]
_HISTORIES = [
    (open_read, closed, open_first)
    for open_read in _OPEN
    for closed in [(), *itertools.combinations(_CLOSED, 1), *itertools.combinations(_CLOSED, 2)]
    for open_first in ((True, False) if open_read and closed else (True,))
]


@pytest.mark.parametrize("status", [None, "want_to_read", "reading", "paused", "read", "dnf"])
def test_the_status_shown_is_the_status_left(me, status):
    """Every history under every status, one read added or closed each time.
    Some pairs are ones the app never leaves; the two must agree there too."""
    item = _item(me)
    rules = set()
    read_rows = "SELECT id, ended_at, outcome, abs_finish_id, started_at FROM user_reads"
    for open_read, closed, open_first in _HISTORIES:
        case = (status, open_read, closed, open_first)
        rows = [(outcome, ended, None, created) for outcome, ended, created in closed]
        if open_read:
            rows.insert(0 if open_first else len(rows),
                        (None, None, open_read[1], "2026-02-01 12:00:00"))
        with _as(me) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO user_item_state (user_id, item_id, reading_status) "
                       "VALUES (?, ?, ?)", (me, item, status))
            db.executemany(
                "INSERT INTO user_reads (user_id, item_id, outcome, ended_at, started_at, "
                f"created_at) VALUES ({me}, {item}, ?, ?, ?, ?)", rows)
            before = {r["id"]: tuple(r) for r in db.execute(read_rows)}
            verdict = _classify(db, me, item, _finish())
            read_id = abs_finished.apply_finish(db, me, item, _finish(), verdict)
            after = {r["id"]: tuple(r) for r in db.execute(read_rows)}
            left = reading._summary(db, me, item)[0]
            db.rollback()
        rules.add(verdict.rule)
        assert left == verdict.status_after, case
        assert [i for i in after if after[i] != before.get(i)] == [read_id], case
        assert before.keys() <= after.keys(), case
        assert (len(after) == len(before)) == (verdict.rule == CLOSES), case
        assert after[read_id][1:4] == (DAY, "finished", "p1:1"), case
    assert rules == {MAYBE, CLOSES, NEW}
