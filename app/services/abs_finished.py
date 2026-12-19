"""A reader's finished Audiobookshelf listens as Shelf reads: what one finish
means beside the reads the reader already has, and how it is written.

`classify` is pure: it decides from rows the caller has read, so the preview
and the import, which reads them again under the write lock, cannot disagree
about a rule. The first rule that matches wins:

1. `IMPORTED`: a read already holds this finish's identity.
2. `IN_HISTORY`: a finished read ended within one day of it.
3. `MAYBE`: a read that may be the same one (finished with no end date, or
   with only a month or year that contains the finish; or Did not finish
   within a day). Importing adds a finished read.
4. `CLOSES`: an open read that had started by then. Importing closes it.
5. `NEW`: anything else. Importing adds a finished read.

`match_items` is the one answer to "which Shelf item does this finish belong
to", `preview` is what the Account page shows before anything is written, and
`run_import` writes the chosen finishes, one transaction each.

Every `user_reads` statement is in `app/services/reading.py`. `match_items`,
`preview` and `run_import` open their own connections, because a connection's
library is fixed when it opens (G174), so never call them with one open
(G112); everything else uses the caller's. Only `run_import` takes the write
lock, and it logs only after that connection has closed (G3).
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import date

from app import household, live_user
from app.config import BOOK_MEDIA_TYPES
from app.database import get_db, get_setting
from app.services import membership, reading, user_settings
from app.services.audiobookshelf import Finish, FinishedListens
from app.services.item_write import update_item_fields

logger = logging.getLogger(__name__)

IMPORTED, IN_HISTORY, MAYBE, CLOSES, NEW = 1, 2, 3, 4, 5

#: The rules whose finishes an import writes.
IMPORTABLE = (MAYBE, CLOSES, NEW)

#: The most rows one preview lists. Each is one form field when it is imported.
ABS_FINISHED_MAX = 500

_MONTH_OR_YEAR = re.compile(r"\d{4}(-\d{2})?")


@dataclass(frozen=True)
class Verdict:
    rule: int
    read: dict | None  # the read rule 2, 3 or 4 found
    start: str | None  # the start day the import will store, if any
    status_after: str | None  # the reading status the import will leave


def _within_a_day(stored: str | None, day: str) -> bool:
    """Whether `stored` is a full day at most one day from `day`. A month or a
    year is not a day, so it is never "within one"."""
    if not stored or len(stored) != 10:
        return False
    try:
        return abs((date.fromisoformat(stored) - date.fromisoformat(day)).days) <= 1
    except ValueError:
        return False


def _contains(stored: str, day: str) -> bool:
    """Whether `stored` is only a month or a year, and `day` falls in it."""
    return bool(_MONTH_OR_YEAR.fullmatch(stored)) and day.startswith(stored)


def _may_be_same(read: dict, day: str) -> bool:
    ended = read["ended_at"]
    if read["outcome"] == "finished":
        return not ended or _contains(ended, day)
    return read["outcome"] == "dnf" and _within_a_day(ended, day)


def _match(finish: Finish, reads: list[dict], held: bool) -> tuple[int, dict | None]:
    if held:
        return IMPORTED, None
    for read in reads:
        if read["outcome"] == "finished" and _within_a_day(read["ended_at"], finish.day):
            return IN_HISTORY, read
    for read in reads:
        if _may_be_same(read, finish.day):
            return MAYBE, read
    for read in reads:
        if read["outcome"] is None and not reading.start_after_end(read["started_at"], finish.day):
            return CLOSES, read
    return NEW, None


def _start(finish: Finish, reads: list[dict], closing: dict | None) -> str | None:
    """The finish's start day, unless it belongs to an earlier listen:
    Audiobookshelf keeps the first listen's start on a second one. An open
    read that has a start keeps its own."""
    if finish.start is None or (closing and closing["started_at"]):
        return None
    for read in reads:
        if (read["outcome"] == "finished" and read["ended_at"]
                and not reading.start_after_end(finish.start, read["ended_at"])):
            return None
    return finish.start


def _status_after(finish: Finish, reads: list[dict], closing: dict | None,
                  status: str | None) -> str | None:
    """The status `apply_finish` will leave, worked out without writing. It
    follows `reading.LATEST_ORDER` and `reading.summary_after_finish`; a test
    holds the two together over a matrix of histories."""
    # On the same day the higher id is the later read. A new read has the
    # highest id; a closed one keeps its own.
    finished_key = (False, finish.day, closing["id"] if closing else float("inf"))
    others = [(read["outcome"] is None, read["sort_day"], read["id"], read["outcome"])
              for read in reads if read is not closing]
    top = max(others, default=None)
    if top is None or finished_key > top[:3]:
        return "read"
    if closing is None:
        return status  # the latest read is the one it was
    # The closed read went behind a later one, and the summary follows that.
    if top[3] == "finished":
        return "read"
    return "dnf" if status in reading.PROJECTING else status


def classify(finish: Finish, reads: list[dict], status: str | None, held: bool) -> Verdict:
    """What `finish` means for a reader with these `reads` of the item.

    `reads` is `reading.finish_candidates`, `status` the reader's summary
    status, and `held` is `reading.finish_held` for the finish's identity.
    """
    rule, read = _match(finish, reads, held)
    if rule not in IMPORTABLE:
        return Verdict(rule, read, None, status)
    closing = read if rule == CLOSES else None
    return Verdict(rule, read, _start(finish, reads, closing),
                   _status_after(finish, reads, closing, status))


def apply_finish(db, user_id: int, item_id: int, finish: Finish, verdict: Verdict) -> int:
    """Write one finish and the summary that follows it; return the read's id.

    The caller holds `BEGIN IMMEDIATE` in the item's library and the reader's
    scope, and made `verdict` under that lock (G18).
    """
    if verdict.rule not in IMPORTABLE:
        raise ValueError(f"rule {verdict.rule} writes nothing")
    before = reading.latest(db, user_id, item_id)
    closing = verdict.read["id"] if verdict.rule == CLOSES else None
    read_id = reading.record_finish(db, user_id, item_id, verdict.start, finish.day,
                                    finish.identity, closing=closing)
    summary = reading.summary_after_finish(db, user_id, item_id, before)
    if summary is not None:
        # The summary of a read that exists, not a status change: without this
        # the status hook would make a second read (G96).
        with reading.writing_back():
            update_item_fields(db, item_id, summary)
    return read_id


# --- Which item a finish belongs to ------------------------------------------

@contextmanager
def open_library(user: dict, household_id: int) -> Iterator:
    """A connection on one of the reader's libraries, as the import may see it.

    `user["household_id"]` is the active library, read as every page reads it.
    Any other is read as the public sees it, whatever the reader's role there:
    a private item never crosses into another library.
    """
    other = household_id != user["household_id"]
    with household.household_scope(household_id), household.user_scope(user["id"]), \
            household.public_scope() if other else nullcontext(), get_db() as db:
        yield db


def linked_items(db, abs_ids: Iterable[str]) -> dict[str, dict]:
    """The item each Audiobookshelf id names in this connection's library, the
    first by id when several hold one: `{abs_id: item}`. `reading_status` is
    the scope user's own."""
    types = sorted(BOOK_MEDIA_TYPES)
    items: dict[str, dict] = {}
    for row in db.execute(
        "SELECT id, title, media_type, abs_id, reading_status, visibility FROM items_live "
        "WHERE abs_id IN (SELECT value FROM json_each(?)) "
        f"AND media_type IN ({', '.join('?' * len(types))}) ORDER BY id",
        [json.dumps(list(abs_ids)), *types],
    ):
        items.setdefault(row["abs_id"], dict(row))
    return items


def match_items(user: dict, abs_ids: Iterable[str], read: Callable) -> dict:
    """`{abs_id: read(db, library, item)}` for each id that names an item.

    The reader's libraries are asked in id order and the first item found
    takes the id. `read` runs on that library's connection. `user["households"]`
    names the libraries; one the reader has left since the request began is
    not asked.
    """
    with get_db() as db:
        current = set(user_settings.user_household_ids(db, user["id"]))
    missing, found = set(abs_ids), {}
    for library in sorted(user["households"], key=lambda h: h["id"]):
        if library["id"] not in current or not missing:
            continue
        with open_library(user, library["id"]) as db:
            for abs_id, item in linked_items(db, missing).items():
                found[abs_id] = read(db, library, item)
        missing -= found.keys()
    return found


def classify_item(db, user_id: int, item: dict, finish: Finish) -> Verdict:
    """`classify` for an item of `linked_items`, from the same connection."""
    return classify(finish, reading.finish_candidates(db, item["id"]), item["reading_status"],
                    reading.finish_held(db, user_id, finish.identity))


# --- The preview --------------------------------------------------------------

@dataclass(frozen=True)
class Row:
    finish: Finish
    item: dict
    library: dict
    verdict: Verdict

    @property
    def pick(self) -> str:
        """What the form posts for this row: `rule:item id:read id or 0:identity`.
        The identity is last, because it holds a colon of its own."""
        read_id = self.verdict.read["id"] if self.verdict.read else 0
        return f"{self.verdict.rule}:{self.item['id']}:{read_id}:{self.finish.identity}"


@dataclass(frozen=True)
class Preview:
    # Rules 3 to 5, newest finish first, at most ABS_FINISHED_MAX. Over that,
    # rows of rule 3 are left out before any other.
    rows: list[Row]
    more: int  # importable finishes beyond those
    imported: int
    in_history: int
    not_in_shelf: int  # also an item the reader cannot see: never say which
    unusable: int


def preview(user: dict, listens: FinishedListens) -> Preview:
    """What an import of `listens` would do for `user`. Writes nothing."""
    by_item: dict[str, list[Finish]] = {}
    for finish in listens.finishes:
        by_item.setdefault(finish.library_item_id, []).append(finish)

    def rows_of(db, library, item):
        return [Row(finish, item, library, classify_item(db, user["id"], item, finish))
                for finish in by_item[item["abs_id"]]]

    found = {row.finish.identity: row
             for rows in match_items(user, by_item, rows_of).values() for row in rows}
    rules = Counter(row.verdict.rule for row in found.values())
    # Back in the order of `listens`: newest first, across libraries.
    rows = [found[f.identity] for f in listens.finishes
            if f.identity in found and found[f.identity].verdict.rule in IMPORTABLE]
    # A possible duplicate gives way when the list is full. It is unticked, so
    # 500 of them would stay after every import and hide what is older.
    chosen = {row.finish.identity for row in
              sorted(rows, key=lambda row: row.verdict.rule == MAYBE)[:ABS_FINISHED_MAX]}
    return Preview(
        rows=[row for row in rows if row.finish.identity in chosen],
        more=max(0, len(rows) - ABS_FINISHED_MAX),
        imported=rules[IMPORTED],
        in_history=rules[IN_HISTORY],
        not_in_shelf=len(listens.finishes) - len(found),
        unusable=listens.unusable,
    )


# --- The import ---------------------------------------------------------------

_PICK = re.compile(r"([345]):([0-9]{1,19}):([0-9]{1,19}):(.+)")


@dataclass(frozen=True)
class Pick:
    """One ticked row as it was previewed. The ids are only compared with the
    fresh match, never used to look anything up: the form is not trusted."""
    rule: int
    item_id: int
    read_id: int  # 0 when the rule found none
    identity: str


def parse_pick(value) -> Pick | None:
    """The reverse of `Row.pick`, or None when `value` is not one."""
    match = _PICK.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    rule, item_id, read_id, identity = match.groups()
    return Pick(int(rule), int(item_id), int(read_id), identity)


@dataclass(frozen=True)
class Account:
    """What the key was when it was read: the server address, and the key's
    stored ciphertext. Every save encrypts anew, so saving even the same key
    again counts as a change."""
    url: str
    stored_key: str


class AccountChanged(Exception):
    """The reader's key or the server address is not the one the run began with."""


@dataclass
class ImportResult:
    imported: int = 0
    skipped: int = 0  # already imported when its turn came
    changed: int = 0  # not what the preview showed any more
    failed: int = 0
    stopped: bool = False  # the account changed, so the rest was not tried


def _require_same_account(db, user_id: int, account: Account) -> None:
    """Raise `AccountChanged` unless the key and the address are as they were.
    Ciphertexts are compared, so nothing is decrypted, or logged, under the lock."""
    if (user_settings.raw(db, user_id, "abs_token") != account.stored_key
            or (get_setting(db, "abs_url") or "").strip() != account.url):
        raise AccountChanged


def _import_one(user: dict, library_id: int, finish: Finish, pick: Pick, account: Account) -> str:
    """Import one finish in its own transaction; return the count it belongs to.

    Everything the preview decided is decided again under the write lock (G18).
    """
    with open_library(user, library_id) as db:
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, user["id"])
        _require_same_account(db, user["id"], account)
        if reading.finish_held(db, user["id"], finish.identity):
            return "skipped"
        role = membership.role_of(db, library_id, user["id"])
        if role is None:
            return "changed"
        item = linked_items(db, [finish.library_item_id]).get(finish.library_item_id)
        if item is None or item["id"] != pick.item_id:
            return "changed"
        # The view fixed what it admits when the connection opened, before the
        # wait for the lock. The reader may have been made a viewer since.
        if role == "viewer" and item["visibility"] == "private":
            return "changed"
        verdict = classify_item(db, user["id"], item, finish)
        if (verdict.rule, verdict.read["id"] if verdict.read else 0) != (pick.rule, pick.read_id):
            return "changed"
        apply_finish(db, user["id"], item["id"], finish, verdict)
    return "imported"


def run_import(user: dict, listens: FinishedListens, picks: list[Pick],
               account: Account) -> ImportResult:
    """Write the picked finishes, oldest first. Dates come from `listens`, read
    from Audiobookshelf for this import, never from the form.

    `account` was read with the key that fetched `listens`. One finish that
    fails is counted and the run goes on. A changed account ends it and keeps
    what is written; `live_user.UserGone` is the caller's to answer.
    """
    result = ImportResult()
    current = {finish.identity: finish for finish in listens.finishes}
    known = [(current[pick.identity], pick) for pick in picks if pick.identity in current]
    result.changed = len(picks) - len(known)
    known.sort(key=lambda pair: pair[0].finished_ms)
    libraries = match_items(user, {finish.library_item_id for finish, _ in known},
                            lambda _db, library, _item: library["id"])
    # An idle connection, held open for the run: SQLite checkpoints the WAL each
    # time the last connection closes, which more than doubles the run's time.
    # It has no transaction, so it holds no lock and no old snapshot.
    with get_db():
        for finish, pick in known:
            # With no match any library will do: the finish may still be one that
            # is already imported, and otherwise the item is not found there either.
            library_id = libraries.get(finish.library_item_id, user["household_id"])
            try:
                outcome = _import_one(user, library_id, finish, pick, account)
            except live_user.UserGone:
                raise
            except AccountChanged:
                result.stopped = True
                break
            except Exception as exc:
                # The type only: a message could quote the reply.
                logger.warning("Audiobookshelf finish for item %d not imported: %s",
                               pick.item_id, type(exc).__name__)
                outcome = "failed"
            setattr(result, outcome, getattr(result, outcome) + 1)
    return result
