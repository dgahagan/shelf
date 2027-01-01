"""Reads: the one writer of `user_reads` (reading life, part 3a).

A read is one row per time a user read an item: an open read (`outcome`
NULL) while they are reading or paused, closed as `finished` or `dnf`. This
module is the only code that inserts, updates or deletes `user_reads`;
`tests/test_item_write.py::TestSingleWritePath::test_only_reading_writes_user_reads`
pins that.

**The invariant.** For each user and item, the summary in `user_item_state`
(`reading_status`, `date_started`, `date_finished`) is a projection of one
of that user's reads, **the summary's read**:

| summary status | the summary's read is | `date_started` | `date_finished` |
|---|---|---|---|
| `reading`, `paused` | open (exactly one) | = `started_at` | NULL |
| `read` | closed `finished` | = `started_at` | = `ended_at` |
| `dnf` | closed `dnf` | = `started_at` | outside the projection |
| `want_to_read`, NULL | none; no read is open | outside | outside |

By default the summary's read is the latest read (`LATEST_ORDER`). A
backdated close, or a summary the user corrected (migration 119, a legacy
archive), may describe an older read, and that is allowed: the summary the
user wrote wins (R4), and no write of theirs is overridden from the reads.
What must never happen is a summary edit rewriting a read the summary did not
describe. So a date edit moves the read that projected the summary before
the edit (`_summary_read`), never simply the latest one.

A DNF read's `ended_at` is the day the reader stopped. It is never mirrored
into the summary's `date_finished`, which means *finished* (G211).

**"Latest" has one order key**, `LATEST_ORDER`: an open read first, then the
closed reads by the day they ended, or by the day the row was made if no end
date is known, then by id. The key compares days only: `created_at`
(`YYYY-MM-DD HH:MM:SS`) is cut to its first 10 characters, because as text
`'2026-12-09 07:00:00' > '2026-12-09'`, and an undated read made today would
otherwise sort after a read that ended today. On the same day, the higher
id (the later row) is the later read. Every read this module makes stores
`created_at` in local time (`LOCAL_NOW`), the clock the stamped days use.

**How it is reached.** `item_write._write_personal` snapshots the
before-state of every item a status or date write touches, runs its upsert,
and calls `reconcile`. Every writer of a reading status therefore records a
read with no code at its own call site. `reconcile` is keyed on the status
*changing*, so a write that leaves the status as it was creates no read.
A status that changes is a transition, and makes or closes a read even when
an existing read already projects the new summary (DNF -> Want to Read -> DNF
is a second attempt); only a projection write-back (`writing_back`) is
exempt. `reconciled` exposes the read each item's reconcile closed or made,
so `stamp_end` stamps that read and no other.

**Hardcover's pull is a writer path too**, and the one that writes reads
without a status change. `merge_remote_reads` brings an entry's reads in
(the scheduled sync and Import library): fill, never overwrite. A read
already linked by `hardcover_read_id` keeps its dates and only has missing
ones filled (an open one, or a `dnf` one with no end, is made finished
when its remote read finished); an
unlinked read the remote read describes is adopted (same end date at the
remote's precision, else an undated finish, else the open read); the rest
are inserted, an unfinished read that is not current as a `dnf` read with no
end. It never runs the status hook: the caller then writes the summary from
`remote_projection` inside `writing_back`, so the summary projects one of the
merged reads and the hook makes none. The push links the summary's read to
the Hardcover read it wrote (`link_hardcover_read`), Import library moves a
link that another item holds to the item it matched or added for the read's
entry (`release_hardcover_read_ids`), and a rebind forgets every link
(`clear_hardcover_read_ids`). `idx_user_reads_hardcover` allows
one read per Hardcover read id per user; every write of an id predicts it
first.

**An Audiobookshelf finish** (`record_finish`) adds a finished read, or
closes the open read, and stores the finish's identity in `abs_finish_id`.
`idx_user_reads_abs_finish` allows one read per identity per user, and
`finish_held` predicts it. As with the pull, the caller then writes the
summary (`summary_after_finish`) inside `writing_back`.

**A finish recorded for several people** goes through `record_finish` too, once
per person. `session_key` names the submission that made the read:
`idx_user_reads_session` allows one read per key per user, and `session_held`
predicts it. `shared` is 1 when the book was read together, and only on a
`finished` read: nothing sets it on an open or a `dnf` one (G211).

Every function here takes the caller's `db` and opens no connection of its
own (G112). None takes the write lock: the funnel's `_personal_user` has
already taken it through `live_user.require_live_user` (G18), and the
toggle and Quick Rate take it before they read the state `stamped_dates`
decides on. `stamp_end` re-checks its user through the same call. This module
must not import `item_write` at module top, because `item_write` imports it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, timedelta

from app import live_user
from app.services import archive_values, journal

#: The summary columns a read projects to. A write naming any of them is
#: reconciled; `item_write.fill_personal_if_unset` refuses them.
READ_COLUMNS = ("reading_status", "date_started", "date_finished")

#: "The latest read" and "newest first", everywhere they are meant (R2).
LATEST_ORDER = (
    "(outcome IS NULL) DESC, substr(COALESCE(ended_at, created_at), 1, 10) DESC, id DESC"
)

#: Not started, for an `items_live` row `i`: no status, or Want to Read. The
#: Status filter and the trip list share it. It says nothing of the item's type:
#: a CD has no status either, so each caller names the types it means.
#: COALESCE, not `IS NULL OR =`: the view looks the status up on every mention.
UNREAD_SQL = "COALESCE(NULLIF(i.reading_status, ''), 'want_to_read') = 'want_to_read'"

#: Statuses whose summary's read is open.
OPEN_STATUSES = ("reading", "paused")

#: Statuses whose summary's read is closed, and the outcome that closes it.
CLOSED_OUTCOMES = {"read": "finished", "dnf": "dnf"}

#: One item's summary before a write: (status, date_started, date_finished),
#: or None when the user had no `user_item_state` row for it.
Before = tuple[str | None, str | None, str | None] | None


def _summary(db, user_id: int, item_id: int) -> tuple:
    """The user's (status, date_started, date_finished) for the item; all
    None when they have no row."""
    row = db.execute(
        "SELECT reading_status, date_started, date_finished FROM user_item_state "
        "WHERE user_id = ? AND item_id = ?",
        (user_id, item_id),
    ).fetchone()
    return tuple(row) if row else (None, None, None)


# The three reads below are on the physical table and key on an explicit
# user and item, never on the connection's scope user. The funnel writes
# trashed items' summaries too (`_execute_update` matches them), and the
# merge and boot paths may run with another user or none in scope; the
# scoped view would hide exactly the reads they must reconcile. The item ids
# come from the funnel's household-scoped snapshot or from the caller.

def _open_reads(db, user_id: int, item_id: int) -> list:
    """The user's open reads of the item, lowest id first. At most one while
    `idx_user_reads_open` holds; a trashed item's open read still holds it."""
    return db.execute(
        "SELECT id, started_at FROM user_reads "
        "WHERE user_id = ? AND item_id = ? AND outcome IS NULL ORDER BY id",
        (user_id, item_id),
    ).fetchall()


def _reads_newest_first(db, user_id: int, item_id: int) -> list:
    """Every read of the item by the user, latest first by `LATEST_ORDER`.
    No LIMIT: reads per item are bounded by a human's reading."""
    return db.execute(
        "SELECT id, started_at, ended_at, outcome FROM user_reads "
        f"WHERE user_id = ? AND item_id = ? ORDER BY {LATEST_ORDER}",
        (user_id, item_id),
    ).fetchall()


def _latest_read(db, user_id: int, item_id: int):
    """The user's latest read of the item by `LATEST_ORDER`, or None."""
    reads = _reads_newest_first(db, user_id, item_id)
    return reads[0] if reads else None


def _latest_closed_read(db, user_id: int, item_id: int):
    """The user's latest closed read of the item, or None."""
    return db.execute(
        "SELECT id, started_at, ended_at, outcome FROM user_reads "
        "WHERE user_id = ? AND item_id = ? AND outcome IS NOT NULL "
        f"ORDER BY {LATEST_ORDER} LIMIT 1",
        (user_id, item_id),
    ).fetchone()


#: A new read's `created_at`. The schema default is UTC (`datetime('now')`),
#: but the day the toggle stamps is local (`date.today()`), and `LATEST_ORDER`
#: compares the two: near midnight a UTC day sorts an undated read on the
#: wrong side of a read that ended today. Every read made here is stamped in
#: local time instead.
LOCAL_NOW = "datetime('now', 'localtime')"


def _insert_read(db, user_id: int, item_id: int, started_at, ended_at, outcome,
                 hardcover_read_id: int | None = None,
                 abs_finish_id: str | None = None,
                 session_key: str | None = None, shared: bool = False) -> int:
    """Insert one read and return its id. `hardcover_read_id` is set only by
    `merge_remote_reads`, after it has predicted `idx_user_reads_hardcover`;
    `abs_finish_id`, `session_key` and `shared` only by `record_finish`, whose
    caller has predicted `idx_user_reads_abs_finish` through `finish_held` and
    `idx_user_reads_session` through `session_held`."""
    return db.execute(
        "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome, "
        "hardcover_read_id, abs_finish_id, session_key, shared, created_at) "
        f"VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, {LOCAL_NOW}) RETURNING id",
        (user_id, item_id, started_at, ended_at, outcome, hardcover_read_id, abs_finish_id,
         session_key, int(shared)),
    ).fetchone()[0]


def _set_read(db, read_id: int, **columns) -> None:
    """Set the named columns of one read. Called only with names this module
    spells, never with caller input."""
    sets = ", ".join(f"{name} = ?" for name in columns)
    db.execute(f"UPDATE user_reads SET {sets} WHERE id = ?", [*columns.values(), read_id])


def _delete_read(db, read_id: int) -> None:
    db.execute("DELETE FROM user_reads WHERE id = ?", (read_id,))


def _drop_open_read(db, read_id: int) -> None:
    """Delete an open read, or close it as `dnf` and keep it when it has
    journal entries (reading journal, design § 7; plan R4). Every machine
    path that would delete an open read comes here: a status write to Want
    to Read or none, `fit_to_summary`'s folds, and the archive import. Its
    `ended_at` stays NULL: the funnel invents no date (the rule at
    `_reconcile_one`'s dnf branch). Closing it frees `idx_user_reads_open`,
    so a fresh open read can still be inserted after it.

    `journal.has_entries` reads the physical table, for the reason given
    there. `delete_read`, the reader's own delete, does not come here: it
    deletes the read and its entries cascade."""
    if journal.has_entries(db, read_id):
        _set_read(db, read_id, outcome="dnf")
    else:
        _delete_read(db, read_id)


def _projects(read, summary: tuple) -> bool:
    """Whether `read` (one read, or None) projects to `summary`."""
    status, started, finished = summary
    is_open = read is not None and read["outcome"] is None
    if status in OPEN_STATUSES:
        return is_open and read["started_at"] == started and finished is None
    if status in CLOSED_OUTCOMES:
        if read is None or read["outcome"] != CLOSED_OUTCOMES[status]:
            return False
        if read["started_at"] != started:
            return False
        return status == "dnf" or read["ended_at"] == finished
    return not is_open


def _summary_read(db, user_id: int, item_id: int, summary: tuple):
    """The read that `summary` projects: for an open status the open read
    with the summary's start, for `read` a `finished` read with both its
    dates, for `dnf` a `dnf` read with its start; the first by
    `LATEST_ORDER` when several match. None when none does, or when the
    status is not a projecting one (`want_to_read`, none)."""
    if summary is None or summary[0] not in (*OPEN_STATUSES, *CLOSED_OUTCOMES):
        return None
    return next((read for read in _reads_newest_first(db, user_id, item_id)
                 if _projects(read, summary)), None)


#: Set inside `writing_back`: the funnel write is a projection of an
#: existing read, not a transition.
_write_back: ContextVar[bool] = ContextVar("reading_write_back", default=False)

#: Set inside `reconciled`: item id -> the read its reconcile closed or made.
_touched: ContextVar[dict[int, int] | None] = ContextVar("reading_touched", default=None)


@contextmanager
def writing_back() -> Iterator[None]:
    """Within this block, a funnel write is the summary written back from a
    read that already exists (`items_reads._project`, G96). Step 0 then
    applies even when the status changed, so the write makes no read."""
    token = _write_back.set(True)
    try:
        yield
    finally:
        _write_back.reset(token)


@contextmanager
def reconciled() -> Iterator[dict[int, int]]:
    """Yield a dict that, after the block, maps each item a reconcile inside
    the block closed or made a read for to that read's id. An item whose
    reads were left as they were is absent. The toggle hands the id to
    `stamp_end` (codex-B2)."""
    touched: dict[int, int] = {}
    token = _touched.set(touched)
    try:
        yield touched
    finally:
        _touched.reset(token)


def _reconcile_one(db, user_id: int, item_id: int, before: Before) -> tuple[bool, int | None]:
    """Make one item's reads fit the summary the funnel just wrote, per the
    design's § 3 table. Returns whether the summary's `date_finished` must
    be cleared (the R3 correction), and the id of the read a status change
    closed or made (None when it touched none)."""
    after = _summary(db, user_id, item_id)
    status, started, finished = after
    old_status = before[0] if before is not None else None
    # Step 0 (R3): a summary one of the reads already projects to changes
    # nothing, when the status is unchanged (Read pressed twice, a date edit
    # that lands on a read's exact dates) or the write is a projection
    # write-back (G96, a re-projection after a read edit or delete). A status
    # that changes is a transition even when an old read projects the new
    # summary: DNF -> Want to Read -> DNF, or Read -> Want to Read -> Read
    # on one day, is a second read, never the old one reused (codex-B2).
    if (old_status == status or _write_back.get()) and _summary_read(
            db, user_id, item_id, after) is not None:
        return False, None

    opened = _open_reads(db, user_id, item_id)
    open_read = opened[0] if opened else None

    if old_status == status:
        # Unchanged status, edited dates: the read the summary described
        # before the edit follows it, and no other (codex-B1a). After a
        # backdated close that is not the latest read. Only a summary no
        # read projected (a raw seed, a pre-migration row) falls back to the
        # latest read, when it is the read this status describes. No read is
        # created, so a summary with no read behind it stays as it is.
        target = _summary_read(db, user_id, item_id, before)
        if target is None:
            target = _latest_read(db, user_id, item_id)
        if target is None:
            return False, None
        if status in OPEN_STATUSES and target["outcome"] is None:
            _set_read(db, target["id"], started_at=started)
            return finished is not None, None
        if status == "read" and target["outcome"] == "finished":
            _set_read(db, target["id"], started_at=started, ended_at=finished)
        elif status == "dnf" and target["outcome"] == "dnf":
            # A DNF read's ended_at is outside the projection.
            _set_read(db, target["id"], started_at=started)
        return False, None

    if status in OPEN_STATUSES:
        if open_read is not None:
            # A resume: the same read continues.
            _set_read(db, open_read["id"], started_at=started)
            return finished is not None, open_read["id"]
        # A new read; after a closed one this is a re-read.
        return finished is not None, _insert_read(db, user_id, item_id, started, None, None)
    if status in CLOSED_OUTCOMES:
        outcome = CLOSED_OUTCOMES[status]
        ended = finished if status == "read" else None
        if open_read is None:
            return False, _insert_read(db, user_id, item_id, started, ended, outcome)
        if status == "read":
            _set_read(db, open_read["id"], outcome=outcome, started_at=started,
                      ended_at=ended)
        else:
            # dnf: the day the reader stopped is stamped separately, by
            # the "I did this now" paths; the funnel invents no date.
            _set_read(db, open_read["id"], outcome=outcome, started_at=started)
        return False, open_read["id"]
    # want_to_read, or cleared: an open read goes, unless it has journal
    # entries, when it is kept closed as dnf (R4); closed reads stay. Not a
    # status change the toggle stamps, so the read is not reported.
    if open_read is not None:
        _drop_open_read(db, open_read["id"])
    return False, None


def reconcile(db, user_id: int, before: Mapping[int, Before]) -> dict[int, dict]:
    """Reconcile `user_id`'s reads of every item in `before` with the summary
    the funnel has just written.

    `before` maps item id to that item's summary before the write, as
    `(status, date_started, date_finished)`, or None when the user had no
    row. Returns the R3 correction map, `{item_id: {"date_finished": None}}`,
    for each item now `reading` or `paused` whose summary still carries a
    finish date beside its open read; the funnel applies it. Inside
    `reconciled`, records the read each item's status change closed or made.

    Running it again with the same `before` changes nothing when the status
    did not change, or inside `writing_back`. A status change run twice is
    two transitions, so it makes a second read (codex-B2).
    """
    corrections: dict[int, dict] = {}
    touched = _touched.get()
    for item_id, prior in before.items():
        clear, read_id = _reconcile_one(db, user_id, item_id, prior)
        if clear:
            corrections[item_id] = {"date_finished": None}
        if touched is not None and read_id is not None:
            touched[item_id] = read_id
    return corrections


def has_open_read(db, user_id: int | None, item_id: int) -> bool:
    """Whether the user has an open read of the item. Physical, through
    `_open_reads`, for the reason given there; False with no user."""
    return user_id is not None and bool(_open_reads(db, user_id, item_id))


def start_after_end(start: str | None, end: str | None) -> bool:
    """Whether `start` falls after `end`, compared at the coarser precision:
    a start in the month a read ended is not after it. False when either is empty."""
    if not start or not end:
        return False
    n = min(len(start), len(end))
    return start[:n] > end[:n]


def last_finish_day() -> str:
    """The latest day a finish may have. One day after the server's today, as for
    a journal entry: a reader east of the server is a day ahead of it."""
    return (date.today() + timedelta(days=1)).isoformat()


def in_future(day: str | None) -> bool:
    """Whether a finish on `day` (`YYYY-MM-DD`, `YYYY-MM` or `YYYY`) has not come yet.
    False for anything else: an archive can hold a number or a word there."""
    if not isinstance(day, str) or not re.match(r"[0-9]{4}", day):
        return False
    return day > last_finish_day()


def stamped_dates(old_status: str | None, open_read: bool, new_status: str | None,
                  today: str, *, started: str | None) -> dict:
    """The summary dates an "I did this now" tap stamps (R5): the status
    toggle and Quick Rate, the only two paths that stamp a date.

    `old_status` and `started` are the summary's status and `date_started`
    before the tap; `open_read` is `has_open_read` for the same user. Read on
    the caller's connection under the write lock (G18). Every other writer
    lands exactly the dates it carries.

    - The same status again moves no date: Read pressed twice is a no-op,
      and a Quick Rate rescan of a `read` item keeps its finish date.
    - `reading` with an open read is a resume; with none it is a new read
      whose start is today, which replaces a stale start and clears the old
      finish.
    - `read` stamps today's finish, and today's start too unless an open
      read with a start is being closed: a read without a start is a one-day
      read, and the old start belonged to the old read.
    - `dnf` stamps no summary date (G211); the caller stamps the read's
      `ended_at` with `stamp_end` after the write.
    - `""` or None clears both dates. `paused` and `want_to_read` stamp none.
    """
    old, new = old_status or None, new_status or None
    if new == old:
        return {}
    if new == "reading":
        return {} if open_read else {"date_started": today, "date_finished": None}
    if new == "read":
        if open_read and started:
            return {"date_finished": today}
        return {"date_started": today, "date_finished": today}
    if new is None:
        return {"date_started": None, "date_finished": None}
    return {}


def stamp_end(db, user_id: int, read_id: int | None, day: str) -> None:
    """Stamp `day` as the day the user stopped reading: the `ended_at` of
    read `read_id`, when it is that user's `dnf` read. A no-op otherwise,
    and for None. No summary column moves (G211).

    `read_id` is the read the toggle's status write closed or made, from
    `reconciled`; never "the latest closed read", which after DNF -> Want to
    Read -> DNF was the old attempt (codex-B2). Called on the same connection
    and in the same transaction as that write (G118). Re-checks the user
    first, so a reader deleted since auth answers `UserGone` rather than
    writing (G209).
    """
    live_user.require_live_user(db, user_id)
    if read_id is not None:
        db.execute(
            "UPDATE user_reads SET ended_at = ? "
            "WHERE id = ? AND user_id = ? AND outcome = 'dnf'",
            (day, read_id, user_id),
        )


def history(db, item_id: int) -> dict:
    """The scope user's reads of one item, for `fragments/reading_status.html`.

    Returns `{"reads": [...], "finished": n, "years": [...]}`:

    - `reads` is every read, newest first by `LATEST_ORDER`, each as
      `{id, outcome, started_at, ended_at, shared, entries}` with `outcome`
      None while open, `shared` 1 when it was read together, and `entries` its
      journal entry count (the delete button's confirm names it);
    - `finished` counts the `finished` reads only, shared ones included. A DNF
      is listed, not counted, and neither is an open read;
    - `years` are the distinct years in which a finished read ended,
      ascending. A finished read with no end date names no year.

    The fragment has three renderers, `pages.item_detail`,
    `items.set_reading_status` and `items_reads._render`, and **each must pass
    this and `finish_together.panel`**: one that does not leaves the history or
    the panel silently missing after its swap.

    Reads `user_reads_live`, so only the scope user's reads of a visible,
    untrashed item; a connection with no user reads none. No LIMIT: the
    count must be the true count, and reads per item are bounded by a
    human's reading.
    """
    rows = db.execute(
        "SELECT r.id, r.outcome, r.started_at, r.ended_at, r.shared, "
        "(SELECT COUNT(*) FROM reading_entries_live e WHERE e.read_id = r.id) AS entries "
        f"FROM user_reads_live r WHERE r.item_id = ? ORDER BY {LATEST_ORDER}",
        (item_id,),
    ).fetchall()
    reads = [dict(r) for r in rows]
    finished = [r for r in reads if r["outcome"] == "finished"]
    years = sorted({r["ended_at"][:4] for r in finished if r["ended_at"]})
    return {"reads": reads, "finished": len(finished), "years": years}


def fit_to_summary(db, user_id: int, item_id: int) -> None:
    """Make `user_id`'s reads of `item_id` fit their summary. Never changes
    the summary: the summary wins (R4).

    For the merge (design § 7) and the archive import (§ 6), which both end
    with a summary and a set of reads that may disagree:

    - `reading` / `paused`: keep the open read with the lowest id (the
      keeper's under a merge, whose rows were there first), drop any other
      (`_drop_open_read`), and set its start to the summary's; with none,
      insert one.
    - `read` / `dnf`: drop any open read. If a closed read already
      projects the summary (`_summary_read`), rewrite no read: a merge then
      keeps both users' histories' dates (codex-B3). Otherwise, if the
      latest closed read has the matching outcome, set its dates to the
      projection (a DNF's `ended_at` is left alone); otherwise insert a
      closed read from the summary. The summary may then describe a read
      older than the latest one (migration 119's corrected summaries, a
      legacy archive); it is not re-projected (codex-B4).
    - `want_to_read`, no status or no summary row: drop any open read.

    To drop an open read is to delete it, or, when it has journal entries,
    to close it as `dnf` and keep it (R4). A read so closed is a closed read
    like any other in the steps that follow.

    Every read and write keys on the explicit `user_id` and `item_id`, on the
    physical `user_reads` and `user_item_state`, never on the connection's
    scope user. A merge may run with another user in scope, and the boot
    merge with none, so the caller names whose reads these are.
    """
    status, started, finished = _summary(db, user_id, item_id)
    opened = _open_reads(db, user_id, item_id)
    if status in OPEN_STATUSES:
        for extra in opened[1:]:
            _drop_open_read(db, extra["id"])
        if opened:
            if opened[0]["started_at"] != started:
                _set_read(db, opened[0]["id"], started_at=started)
        else:
            _insert_read(db, user_id, item_id, started, None, None)
        return
    for read in opened:
        _drop_open_read(db, read["id"])
    if status not in CLOSED_OUTCOMES:
        return
    if _summary_read(db, user_id, item_id, (status, started, finished)) is not None:
        return
    outcome = CLOSED_OUTCOMES[status]
    latest = _latest_closed_read(db, user_id, item_id)
    if latest is not None and latest["outcome"] == outcome:
        if status == "read":
            _set_read(db, latest["id"], started_at=started, ended_at=finished)
        else:
            _set_read(db, latest["id"], started_at=started)
        return
    _insert_read(db, user_id, item_id, started,
                 finished if status == "read" else None, outcome)


#: An archived read's outcome: open (None), or the two that close a read.
ARCHIVED_OUTCOMES = (None, "finished", "dnf")


def _archived_read(row: Mapping) -> tuple:
    """One archive read row as `(started_at, ended_at, outcome, created_at,
    shared)`.

    An end date in the future is left out, as in every other import.

    Raises ValueError for an outcome that is not one of `ARCHIVED_OUTCOMES`,
    a date that is neither text nor absent, an end date on an open read, or
    journal `entries` that are present and not a list (plan R7; absent and
    `[]` both mean none, G87).
    A blank date is absent. A `created_at` that is not text is dropped, so
    the row takes the database's local time, as an absent one does (codex-R4).
    `shared` is 1 only for a finished read marked `1` or `true`; any other
    value is 0, not an error.
    """
    outcome = row.get("outcome")
    if outcome not in ARCHIVED_OUTCOMES:
        raise ValueError(archive_values.read_refused("outcome"))
    dates = []
    for key in ("started_at", "ended_at"):
        value = row.get(key)
        if value is not None and not isinstance(value, str):
            raise ValueError(archive_values.read_refused(key))
        dates.append(value if value and value.strip() else None)
    if outcome is None and dates[1] is not None:
        raise ValueError(archive_values.open_read_with_end())
    if row.get("entries") is not None and not isinstance(row.get("entries"), list):
        raise ValueError(archive_values.read_refused("entries"))
    created = row.get("created_at")
    if not isinstance(created, str) or not created.strip():
        created = None
    shared = int(outcome == "finished" and row.get("shared") in (1, True))
    started, ended = dates
    return (started, None if in_future(ended) else ended, outcome, created, shared)


def replace_closed_reads(db, user_id: int, item_id: int, rows: list, guard) -> None:
    """Make an item the archive import just created carry the archive's
    reads, exactly (design § 6, R7).

    The import wrote the item's summary through the funnel, whose hook may
    already have made a read from it. So: delete every closed read of the
    item, delete the open read too when the archive carries one, insert
    each row of `rows`, then `fit_to_summary`. Without the delete an
    imported `read` item would carry its archived read twice.

    Each row is inserted inside `with guard():`, which the importer makes a
    savepoint that reports a bad row as one error and lets the rest attach
    (G85). A row's journal entries follow it inside that guard, each in a
    guard of its own nested in the row's (`journal.attach_archived`, plan
    R7): a bad entry is one error, and its read and siblings keep.
    Physical rows keyed on the explicit user and item, as `fit_to_summary`:
    a create that ends in Trash is trashed before this runs, and the view
    would hide its reads.
    """
    live_user.require_live_user(db, user_id)
    db.execute(
        "DELETE FROM user_reads WHERE user_id = ? AND item_id = ? AND outcome IS NOT NULL",
        (user_id, item_id),
    )
    if any(row.get("outcome") is None for row in rows):
        # Defensive: a just-created item's open read has no entries yet.
        for read in _open_reads(db, user_id, item_id):
            _drop_open_read(db, read["id"])
    for row in rows:
        with guard():
            started, ended, outcome, created, shared = _archived_read(row)
            read_id = db.execute(
                "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome, "
                f"created_at, shared) VALUES (?, ?, ?, ?, ?, COALESCE(?, {LOCAL_NOW}), ?) "
                "RETURNING id",
                (user_id, item_id, started, ended, outcome, created, shared),
            ).fetchone()[0]
            journal.attach_archived(db, read_id, row.get("entries"), guard)
    fit_to_summary(db, user_id, item_id)


def reparent(db, keep_id: int, other_id: int) -> None:
    """Carry every user's reads of `other_id` onto `keep_id` (design § 7,
    G208). Called from `item_merge.reparent_children` after `_reparent_state`,
    because the reads are then fitted to the folded summary.

    Where a user has an open read on both items the keeper's stays and the
    other's goes (the open-read index allows one). Its journal entries move
    to the keeper's open read first (design § 7, plan R4), the read
    `fit_to_summary` keeps, so the delete that follows cascades nothing.
    Every read and write is on the physical table: the "other" may be
    trashed, and the merge may run with another member in scope (a web
    merge) or none (the boot merge in `_retire_kids_book`). The users come
    from physical rows on both items, never from the scope.
    """
    pairs = db.execute(
        "SELECT o.id AS other_read, k.id AS keep_read FROM user_reads o "
        "JOIN user_reads k ON k.user_id = o.user_id AND k.item_id = ? "
        "AND k.outcome IS NULL WHERE o.item_id = ? AND o.outcome IS NULL",
        (keep_id, other_id),
    ).fetchall()
    for pair in pairs:
        journal.move_entries(db, pair["other_read"], pair["keep_read"])
        # Now empty, so this deletes it.
        _drop_open_read(db, pair["other_read"])
    db.execute("UPDATE user_reads SET item_id = ? WHERE item_id = ?", (keep_id, other_id))
    users = db.execute(
        "SELECT user_id FROM user_item_state WHERE item_id = ? "
        "UNION SELECT user_id FROM user_reads WHERE item_id = ?",
        (keep_id, keep_id),
    ).fetchall()
    for row in users:
        fit_to_summary(db, row["user_id"], keep_id)


# --- The item page's history controls (T6) -----------------------------------
#
# Add a past read, edit a read's dates, delete a read: the three routes in
# `app/routers/items_reads.py`. Each function re-checks its user first, so a
# reader deleted since auth answers `UserGone` rather than a 404 or a foreign
# key error (G209), and each finds the read through `user_reads_live`, so a
# read id that is another member's, or on another item, is refused as unknown.
# The caller holds the write lock and has already gated the item on
# `items_live`; the caller also writes the summary back (`projected_summary`),
# because this module must not import `item_write` at module top.

#: The statuses whose summary is a projection of one read. A summary
#: of `want_to_read` or none keeps closed reads as history and is never
#: rewritten from them (codex-R5).
PROJECTING = (*OPEN_STATUSES, *CLOSED_OUTCOMES)


class OpenReadEnd(ValueError):
    """An end date was given for an open read, which has none."""


def _own_read(db, item_id: int, read_id: int):
    """The scope user's read `read_id` of `item_id`, through the view, or None."""
    return db.execute(
        "SELECT id, started_at, ended_at, outcome FROM user_reads_live "
        "WHERE id = ? AND item_id = ?",
        (read_id, item_id),
    ).fetchone()


def owns_read(db, item_id: int, read_id: int) -> bool:
    """Whether `read_id` is the scope user's read of `item_id`."""
    return _own_read(db, item_id, read_id) is not None


def entry_read(db, user_id: int, item_id: int) -> int | None:
    """The read a new journal entry on the item attaches to (reading journal,
    plan R3; design § 2): the user's open read (lowest id); else the
    summary's read (`_summary_read`), which after a backdated close is the
    backdated read, not the newest one (3a's answer A); else the latest read
    by `LATEST_ORDER`; else None, and the item offers no entry form.

    Physical reads keyed on an explicit user, like the rest of this module.
    The caller resolves it at submit time, under the write lock, and gates
    the item on `items_live`; `journal.create` re-checks the read through
    `user_reads_live`."""
    opened = _open_reads(db, user_id, item_id)
    if opened:
        return opened[0]["id"]
    read = _summary_read(db, user_id, item_id, _summary(db, user_id, item_id))
    if read is None:
        read = _latest_read(db, user_id, item_id)
    return read["id"] if read is not None else None


def latest(db, user_id: int, item_id: int) -> tuple | None:
    """The user's latest read of the item as `(id, started_at, ended_at,
    outcome)`, or None. A route compares it before and after a change to
    know whether the summary may need to follow."""
    row = _latest_read(db, user_id, item_id)
    return tuple(row) if row is not None else None


def add_read(db, user_id: int, item_id: int, started: str | None, ended: str | None) -> int:
    """Add a past read: always a closed `finished` read (R6), with an end
    date (the route refuses one without). Returns its id.

    It sorts by `LATEST_ORDER` like any other read, so a dated past read
    added behind an open read, or behind an undated read made today, is not
    the latest one.
    """
    live_user.require_live_user(db, user_id)
    return db.execute(
        "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome, created_at) "
        f"VALUES (?, ?, ?, ?, 'finished', {LOCAL_NOW}) RETURNING id",
        (user_id, item_id, started, ended),
    ).fetchone()[0]


def edit_read(db, user_id: int, item_id: int, read_id: int,
              started: str | None, ended: str | None) -> bool | None:
    """Set one read's dates. None when the read is not the scope user's read
    of this item. Raises `OpenReadEnd` for an end date on an open read,
    before writing anything."""
    live_user.require_live_user(db, user_id)
    read = _own_read(db, item_id, read_id)
    if read is None:
        return None
    if read["outcome"] is None:
        if ended is not None:
            raise OpenReadEnd(read_id)
        _set_read(db, read_id, started_at=started)
    else:
        _set_read(db, read_id, started_at=started, ended_at=ended)
    return True


def delete_read(db, user_id: int, item_id: int, read_id: int) -> bool | None:
    """Delete one read. None when it is not the scope user's read of this item."""
    live_user.require_live_user(db, user_id)
    if _own_read(db, item_id, read_id) is None:
        return None
    _delete_read(db, read_id)
    return True


def projected_summary(db, user_id: int, item_id: int) -> dict | None:
    """The summary write that makes the user's summary the R3 projection of
    their latest read again, or None when nothing must be written.

    None when the summary already is that projection (step 0's test), and
    None when the summary's status is not a projecting one: a cleared or
    `want_to_read` summary keeps its closed reads as history, so deleting or
    editing one of them must not bring `read` back (codex-R5).

    Otherwise, by the latest read:

    - none left: status and both dates cleared ("deleting the only read
      clears the status", design § 4);
    - open: its start, no finish, and the status kept when it is already
      `paused` (a surviving open read stays Paused), else `reading`;
    - `finished`: `read` with its dates;
    - `dnf`: `dnf` with its start; `date_finished` is outside the
      projection and is not named (G211).

    Call it after the read change, so the latest read it projects is the new
    one: an edited end date can move another read to the top.
    """
    summary = _summary(db, user_id, item_id)
    status = summary[0]
    if status not in PROJECTING:
        return None
    read = _latest_read(db, user_id, item_id)
    if _projects(read, summary):
        return None
    if read is None:
        return {"reading_status": None, "date_started": None, "date_finished": None}
    if read["outcome"] is None:
        return {"reading_status": status if status in OPEN_STATUSES else "reading",
                "date_started": read["started_at"], "date_finished": None}
    if read["outcome"] == "finished":
        return {"reading_status": "read", "date_started": read["started_at"],
                "date_finished": read["ended_at"]}
    return {"reading_status": "dnf", "date_started": read["started_at"]}


# --- Hardcover's reads (Hardcover sync v2) -----------------------------------
#
# The pull (the scheduled sync and Import library) brings an entry's reads in
# through `merge_remote_reads`; the push links the summary's read to the
# Hardcover read it wrote (`summary_read_link`, `link_hardcover_read`); a
# rebind forgets every link (`clear_hardcover_read_ids`). Like the rest of
# the module, each keys on an explicit user over the physical table, opens no
# connection, takes no lock and logs nothing: the caller holds `BEGIN
# IMMEDIATE` and has checked `hardcover.ids_still_bound` (G18). The merge is
# not a status write and never runs the status hook (G217); the caller writes
# the summary afterwards, inside `writing_back`, from `remote_projection`.

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")

#: Hardcover's `finished_at_precision` -> how many characters of the day to
#: keep: 2 is a month (`YYYY-MM`), 3 a year (`YYYY`). 1, None and anything
#: unknown keep the day.
_PRECISION_LENGTH = {2: 7, 3: 4}


def remote_date(value, precision=None) -> str | None:
    """Hardcover's `date` (`YYYY-MM-DD`) at its precision, or None when
    `value` is not a string that is exactly a day. A timestamp is refused,
    not cut: only a day says which day."""
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        return None
    if isinstance(precision, bool):
        precision = None
    return value[: _PRECISION_LENGTH.get(precision, 10)]


def _read_holding(db, user_id: int, hardcover_read_id: int):
    """The user's read that holds `hardcover_read_id`, on any item and in any
    household, or None. Physical, because it predicts
    `idx_user_reads_hardcover`, which a trashed item's read still holds (G107)."""
    return db.execute(
        "SELECT id, item_id, started_at, ended_at, outcome FROM user_reads "
        "WHERE user_id = ? AND hardcover_read_id = ?",
        (user_id, hardcover_read_id),
    ).fetchone()


def _unlinked_reads(db, user_id: int, item_id: int) -> list:
    """The user's reads of the item that no Hardcover read is linked to,
    lowest id first: the candidates a remote read may adopt."""
    return db.execute(
        "SELECT id, started_at, ended_at, outcome FROM user_reads "
        "WHERE user_id = ? AND item_id = ? AND hardcover_read_id IS NULL ORDER BY id",
        (user_id, item_id),
    ).fetchall()


def _remote_reads(remote, status: str | None = None) -> list[dict]:
    """The remote reads that carry an int id, as `{id, started, ended, finished}`
    with Shelf's dates, in Hardcover id order, each id once. The start is a day;
    only the finish has a precision. A finish in the future is left out, as in
    every other import. Such a read still counts as finished, with no end date,
    unless it is the latest one and `status` says the book is not finished."""
    reads, seen = [], set()
    for entry in remote or ():
        hc_id = entry.get("id") if isinstance(entry, Mapping) else None
        if not isinstance(hc_id, int) or isinstance(hc_id, bool) or hc_id in seen:
            continue
        seen.add(hc_id)
        ended = remote_date(entry.get("finished_at"), entry.get("precision"))
        reads.append({
            "id": hc_id,
            "started": remote_date(entry.get("started_at")),
            "ended": None if in_future(ended) else ended,
            "finished": ended is not None,
        })
    reads.sort(key=lambda r: r["id"])
    if reads and reads[-1]["ended"] is None and status != "read":
        reads[-1]["finished"] = False
    return reads


def _fill(db, read, remote: dict, **extra) -> bool:
    """Fill `read`'s missing start (and, for a `finished` read or one `extra`
    closes as finished, its missing end) from `remote`, and set `extra`.
    Never replaces a date. Returns whether it wrote."""
    columns = dict(extra)
    if read["started_at"] is None and remote["started"] is not None:
        columns["started_at"] = remote["started"]
    outcome = extra.get("outcome", read["outcome"])
    if outcome == "finished" and read["ended_at"] is None and remote["ended"] is not None:
        columns["ended_at"] = remote["ended"]
    if columns:
        _set_read(db, read["id"], **columns)
    return bool(columns)


def merge_remote_reads(db, user_id: int, item_id: int, remote, *, status: str | None) -> bool:
    """Bring one Hardcover entry's reads into the user's reads of the item.
    Fill, never overwrite (design § 4). Returns whether it wrote anything.

    `remote` is a list of `{"id", "started_at", "finished_at", "precision"}`
    dicts; a read whose id is not an int is skipped. `status` is the pull's
    **target** status, resolved by the caller before the merge, not
    Hardcover's raw one: an open read is adopted or made only when it is
    `reading` or `paused`. A remote read is *finished* when it has a finish
    date, also one in the future, which is left out (`_remote_reads`). Each remote read becomes at most one Shelf read and each Shelf read
    takes at most one remote read; among several candidates the lowest id wins.

    - **Linked** (a read of this user holds its id): keeps every date it has;
      a missing start, or a `finished` read's missing end, is filled; an open
      linked read, or a linked `dnf` read with no end, whose remote read has
      finished becomes `finished` with the remote end (codex-B1). A `dnf`
      read with an end keeps it. Nothing is reopened. An id held by a read of another
      item is left there, and the remote read is skipped.
    - **Adopted**, in four passes (plan R2, R3): each finished remote read by
      a closed `finished` read with the same end at the remote's precision,
      days before months before years (id order within one); then the
      newest unmatched finished remote reads by closed `finished`
      reads with no end; then the user's open read, by the remote's latest
      read when that is unfinished and `status` is open, or by its latest
      finished read under `read` (closed `finished` with its end) or latest
      unfinished read under `dnf` (closed `dnf`, no end, G211). Adoption
      stores the id and fills a missing date, never a present one.
    - **Inserted**, the rest, in id order: finished -> a closed `finished`
      read with both dates; the latest remote read, unfinished, under an open
      `status` -> the open read when the user has none; any other unfinished
      read -> a closed `dnf` read with no end date (Hardcover gives no stop day).

    Re-checks the user first (G209), so a reader deleted since the caller
    began answers `UserGone` before anything is written.
    """
    live_user.require_live_user(db, user_id)
    reads = _remote_reads(remote, status)
    wrote = False
    # The index prediction (G107): an id no read of this user holds now is
    # pending, and each pending id is stored at most once below (the ids are
    # distinct), so no store can collide with `idx_user_reads_hardcover`.
    pending: list[dict] = []
    for r in reads:
        holder = _read_holding(db, user_id, r["id"])
        if holder is None:
            pending.append(r)
            continue
        if holder["item_id"] != item_id:
            continue
        # A remote finish advances an open read, and a `dnf` read with no
        # end: the shape Pass 4 gives an unfinished remote read that was not
        # current (codex-B1). Its present start is kept. A `dnf` read with
        # an end is the reader's stop day and is never overwritten.
        if r["finished"] and (
                holder["outcome"] is None
                or (holder["outcome"] == "dnf" and holder["ended_at"] is None)):
            wrote |= _fill(db, holder, r, outcome="finished")
        else:
            wrote |= _fill(db, holder, r)

    def adopt(read, r, **extra) -> None:
        nonlocal wrote
        _fill(db, read, r, hardcover_read_id=r["id"], **extra)
        pending.remove(r)
        wrote = True

    # Pass 1: a finished read by its end date, at the remote's precision.
    # Most precise first (days, then months, then years; id order within
    # one), so a month cannot take the local day an exact-day read needed
    # and leave that day to be inserted as an extra finish. Adoption never
    # changes a candidate's present end, so the candidates are read once.
    dated = [s for s in _unlinked_reads(db, user_id, item_id)
             if s["outcome"] == "finished" and s["ended_at"] is not None]
    for r in sorted((r for r in pending if r["ended"] is not None),
                    key=lambda r: (-len(r["ended"]), r["id"])):
        match = next((s for s in dated if s["ended_at"][: len(r["ended"])] == r["ended"]), None)
        if match is not None:
            dated.remove(match)
            adopt(match, r)
    # Pass 2: an undated finished read, by the newest unmatched finish.
    for r in [r for r in reversed(pending) if r["finished"]]:
        match = next((s for s in _unlinked_reads(db, user_id, item_id)
                      if s["outcome"] == "finished" and s["ended_at"] is None), None)
        if match is None:
            break
        adopt(match, r)
    # Pass 3: the open read (R3).
    open_read = next((s for s in _unlinked_reads(db, user_id, item_id)
                      if s["outcome"] is None), None)
    if open_read is not None and reads:
        if status in OPEN_STATUSES:
            r = None if reads[-1]["finished"] else reads[-1]
            extra = {}
        elif status in CLOSED_OUTCOMES:
            finished = status == "read"
            r = next((r for r in reversed(reads) if r["finished"] == finished), None)
            extra = {"outcome": CLOSED_OUTCOMES[status]}
        else:
            r = None
        if r is not None and r in pending:
            adopt(open_read, r, **extra)
    # Pass 4: insert the rest.
    for r in list(pending):
        if r["finished"]:
            _insert_read(db, user_id, item_id, r["started"], r["ended"], "finished", r["id"])
        elif (r is reads[-1] and status in OPEN_STATUSES
              and not _open_reads(db, user_id, item_id)):
            _insert_read(db, user_id, item_id, r["started"], None, None, r["id"])
        else:
            _insert_read(db, user_id, item_id, r["started"], None, "dnf", r["id"])
        wrote = True
    return wrote


def _fits(read, status: str) -> bool:
    """Whether `read` can be the summary's read under `status`: open for
    `reading`/`paused`, `finished` for `read`, `dnf` for `dnf`."""
    if status in OPEN_STATUSES:
        return read["outcome"] is None
    return read["outcome"] == CLOSED_OUTCOMES.get(status)


def remote_projection(db, user_id: int, item_id: int, status: str | None) -> dict | None:
    """The summary write that makes `status` the projection of the user's
    latest read that fits it (plan R4), for the pull after a merge.

    The latest read *that fits*, not the latest read overall: an undated
    `dnf` read made today sorts ahead of an older dated finish under
    `LATEST_ORDER`, and a `read` target must then project the finish, or the
    caller's status write would make a second finished read. The summary may
    then describe an older read, which the invariant allows.

    None when `status` is not a projecting one (`want_to_read`, none), when
    no read fits it, or when the summary already is that projection. A `dnf`
    projection names no `date_finished` (G211). The caller writes the result
    inside `writing_back`; on None it runs its status write as before.

    None too when `status` is closed (`read`, `dnf`) and the user still has
    an open read that the merge did not close: a re-read in progress in Shelf
    beside an old Hardcover finish. Written back, the summary would say `read`
    beside an open read, which the invariant forbids. The caller's status
    write then runs, and its hook closes the open read, as before this plan.
    """
    if status not in PROJECTING:
        return None
    if status in CLOSED_OUTCOMES and _open_reads(db, user_id, item_id):
        return None
    read = next((r for r in _reads_newest_first(db, user_id, item_id) if _fits(r, status)), None)
    if read is None:
        return None
    summary = _summary(db, user_id, item_id)
    if summary[0] == status and _projects(read, summary):
        return None
    if status == "dnf":
        return {"reading_status": "dnf", "date_started": read["started_at"]}
    return {"reading_status": status, "date_started": read["started_at"],
            "date_finished": read["ended_at"] if status == "read" else None}


def summary_read_link(db, user_id: int, item_id: int) -> dict | None:
    """The summary's read (`_summary_read`) as `{"id", "started_at",
    "ended_at", "hardcover_read_id", "shared"}`, or None when no read
    projects the summary. For the push, which sends the finish onto that
    read's Hardcover read, and sends none for a shared read."""
    read = _summary_read(db, user_id, item_id, _summary(db, user_id, item_id))
    if read is None:
        return None
    linked = db.execute(
        "SELECT hardcover_read_id, shared FROM user_reads WHERE id = ? AND user_id = ?",
        (read["id"], user_id),
    ).fetchone()
    return {"id": read["id"], "started_at": read["started_at"], "ended_at": read["ended_at"],
            "hardcover_read_id": linked["hardcover_read_id"],
            "shared": bool(linked["shared"])}


def link_hardcover_read(db, user_id: int, read_id: int, hardcover_read_id: int) -> bool:
    """Link the user's read `read_id` to `hardcover_read_id`. Writes only
    when that read is the user's and unlinked, and no read of the user
    already holds the id (`idx_user_reads_hardcover`, G107). Returns whether
    it wrote. The caller has checked `ids_still_bound` under the lock."""
    if not isinstance(hardcover_read_id, int) or isinstance(hardcover_read_id, bool):
        return False
    if _read_holding(db, user_id, hardcover_read_id) is not None:
        return False
    return db.execute(
        "UPDATE user_reads SET hardcover_read_id = ? "
        "WHERE id = ? AND user_id = ? AND hardcover_read_id IS NULL",
        (hardcover_read_id, read_id, user_id),
    ).rowcount > 0


def release_hardcover_read_ids(db, user_id: int, item_id: int, remote) -> int:
    """Forget the links of the user's reads to the `remote` reads where another
    live item of the household holds them, before `item_id`, the item that
    Import library matched or added for their entry, takes them in. A Hardcover
    read belongs to one entry, so a link elsewhere is left from an import that
    put two books in one item, and a push of that item would write to the wrong
    entry.

    Only the links go: the reads keep their dates, outcomes and journal. The
    links on `item_id` itself stay: two records of one book share an item, and
    an unfinished read that lost its link would be inserted again at every
    import. Returns the rows cleared."""
    return sum(db.execute(
        "UPDATE user_reads SET hardcover_read_id = NULL "
        "WHERE user_id = ? AND hardcover_read_id = ? "
        "AND item_id IN (SELECT id FROM items_live WHERE id != ?)",
        (user_id, read["id"], item_id),
    ).rowcount for read in _remote_reads(remote))


def clear_hardcover_read_ids(db, user_id: int) -> int:
    """Forget every Hardcover read link of the user, in every household: a
    rebind to another account (`item_write.clear_hardcover_user_book_ids`)
    makes them name another account's reads. Returns the rows cleared."""
    return db.execute(
        "UPDATE user_reads SET hardcover_read_id = NULL "
        "WHERE user_id = ? AND hardcover_read_id IS NOT NULL",
        (user_id,),
    ).rowcount


# --- Recorded finishes -------------------------------------------------------
#
# The reader's own import of finished listens (`app/services/abs_finished.py`),
# and a finish recorded for several people at once. The caller decides what a
# finish means and writes the summary. It holds `BEGIN IMMEDIATE` in the item's
# library and the reader's scope, has gated the item on `items_live`, and made
# its decision under that lock (G18).

def finish_held(db, user_id: int, finish_id: str) -> bool:
    """Whether any read of the user holds this finish's identity, on any item
    and in any library. Physical, because it predicts
    `idx_user_reads_abs_finish`, which a trashed item's read still holds (G107)."""
    return db.execute(
        "SELECT 1 FROM user_reads WHERE user_id = ? AND abs_finish_id = ?",
        (user_id, finish_id),
    ).fetchone() is not None


def session_held(db, user_id: int, session_key: str) -> bool:
    """Whether any read of the user holds this submission's key, on any item
    and in any library. Physical, because it predicts
    `idx_user_reads_session`, which a trashed item's read still holds (G107)."""
    return db.execute(
        "SELECT 1 FROM user_reads WHERE user_id = ? AND session_key = ?",
        (user_id, session_key),
    ).fetchone() is not None


def open_read_by(db, user_id: int, item_id: int, day: str) -> int | None:
    """The id of the user's open read of the item, the one a finish on `day`
    closes. None when there is none, or when it started after `day`: that
    finish belongs to an earlier read, and the open one goes on."""
    read = next(iter(_open_reads(db, user_id, item_id)), None)
    if read is None or start_after_end(read["started_at"], day):
        return None
    return read["id"]


def finish_candidates(db, item_id: int) -> list[dict]:
    """The scope user's reads of the item that a finish is compared with,
    latest first, each as `{id, started_at, ended_at, outcome, sort_day}`.
    `sort_day` is the day `LATEST_ORDER` sorts a closed read by."""
    return [dict(row) for row in db.execute(
        "SELECT id, started_at, ended_at, outcome, "
        "substr(COALESCE(ended_at, created_at), 1, 10) AS sort_day "
        f"FROM user_reads_live WHERE item_id = ? ORDER BY {LATEST_ORDER}",
        (item_id,),
    )]


def record_finish(db, user_id: int, item_id: int, started: str | None, ended: str,
                  finish_id: str | None, *, closing: int | None = None,
                  session_key: str | None = None, shared: bool = False) -> int:
    """Record one finish as a `finished` read and return the read's id.

    Without `closing`, a new read. With it, the user's open read `closing` is
    closed as finished: its start is filled only when blank, and its journal
    entries and Hardcover link stay, and `finish_id`, `session_key` and
    `shared` are written only when given. Raises LookupError when `closing` is
    not the user's open read of the item. Re-checks the user first (G209).
    """
    live_user.require_live_user(db, user_id)
    if closing is None:
        return _insert_read(db, user_id, item_id, started, ended, "finished",
                            abs_finish_id=finish_id, session_key=session_key, shared=shared)
    read = next((r for r in _open_reads(db, user_id, item_id) if r["id"] == closing), None)
    if read is None:
        raise LookupError(f"read {closing} is not open")
    given = {}
    if finish_id is not None:
        given["abs_finish_id"] = finish_id
    if session_key is not None:
        given["session_key"] = session_key
    if shared:
        given["shared"] = 1
    _set_read(db, closing, outcome="finished", started_at=read["started_at"] or started,
              ended_at=ended, **given)
    return closing


def summary_after_finish(db, user_id: int, item_id: int, before: tuple | None) -> dict | None:
    """The summary write that follows `record_finish`, or None when nothing
    must be written. `before` is `latest` as it was before the finish.

    None when the latest read did not change: the finish is older than what
    the summary describes, or an open read is still there. Otherwise as
    `projected_summary`, with one difference: a summary of no status or Want
    to Read becomes Read when the latest read is now a finished one, because
    an unread book that was listened to is what the import is for.
    `projected_summary` itself must keep leaving such a summary alone, for a
    past read added by hand (codex-R5).
    """
    if latest(db, user_id, item_id) == before:
        return None
    if _summary(db, user_id, item_id)[0] in PROJECTING:
        return projected_summary(db, user_id, item_id)
    read = _latest_read(db, user_id, item_id)
    if read is None or read["outcome"] != "finished":
        return None
    return {"reading_status": "read", "date_started": read["started_at"],
            "date_finished": read["ended_at"]}
