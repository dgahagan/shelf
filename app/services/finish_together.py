"""One finish of a book, recorded for several people at once.

A person may record for themselves and for the managed readers they look
after. `panel` says who that is, for the item page; `record` writes it.

"The person" is always the one signed in (`household.actor`), never the reader
they may be reading as, so both offer and allow the same people either way
(G274).

`record` gives each person a transaction of their own, on a connection of
their own. The write funnel and every `*_live` view work for the connection's
scope user, and a scope is fixed when the connection opens (G174), so one
transaction cannot write for two people. A run that stops halfway therefore
keeps what it wrote. The submission's key repairs that: sent again, the same
key skips whoever already has it and fills in the rest.

Nothing here sends anything to Hardcover, and nothing logs (G3).
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

from app import household, live_user
from app.config import BOOK_MEDIA_TYPES
from app.database import get_db
from app.services import guardians, membership, reading
from app.services.item_write import update_item_fields

_KEY = re.compile(r"[A-Za-z0-9_-]{22}")


class FinishError(Exception):
    """Base of the typed refusals. `recorded` names the people whose finish
    was written before it, as `Result.recorded` does."""

    def __init__(self, message: str, recorded: Iterable[dict] = ()):
        super().__init__(message)
        self.recorded = list(recorded)


class NoSuchBook(FinishError):
    """The item is missing, trashed, hidden from the person, or not a book, or
    the person is no longer a member of the library."""


class NotYours(FinishError):
    """Somebody named is neither the person nor a reader they look after."""


@dataclass
class Result:
    """Who was recorded now, and who already held the submission's key. Each
    person is `{"id", "name", "me"}`."""

    recorded: list[dict] = field(default_factory=list)
    already: list[dict] = field(default_factory=list)


def new_key() -> str:
    return secrets.token_urlsafe(16)


def is_key(value: str) -> bool:
    """Whether `value` has the shape of a key `new_key` made."""
    return _KEY.fullmatch(value) is not None


def _actor_name(db, actor_id: int) -> str:
    """The person's name, or `UserGone` when their account is.

    A plain read, not `require_live_user`: that takes the write lock, and
    `record` keeps this connection open while others write.
    """
    row = db.execute(
        "SELECT COALESCE(NULLIF(display_name, ''), username) FROM users WHERE id = ?",
        (actor_id,),
    ).fetchone()
    if row is None:
        raise live_user.UserGone(actor_id)
    return row[0]


def _people(db, actor_id: int) -> list[dict]:
    """The person, then the readers they look after, by name."""
    return [{"id": actor_id, "name": _actor_name(db, actor_id), "me": True},
            *({**reader, "me": False} for reader in guardians.guarded_by(db, actor_id))]


def _is_book(db, item_id: int) -> bool:
    """Whether the item is on `items_live`, and so visible here, and a book."""
    row = db.execute("SELECT media_type FROM items_live WHERE id = ?", (item_id,)).fetchone()
    return row is not None and row["media_type"] in BOOK_MEDIA_TYPES


def panel(db, item) -> dict | None:
    """What the item page's **Record a finish** panel offers, or None when it
    has nothing to offer: not a book, or a person who looks after no reader.

    `people` is the person first, then their readers, each with `ticked`. The
    person starts ticked, and so does the reader when there is only one, or
    the one being read as.
    `key` is a new submission key on every call.
    """
    actor_id = household.actor(db)
    if actor_id is None or item["media_type"] not in BOOK_MEDIA_TYPES:
        return None
    if not guardians.guarded_by(db, actor_id):
        return None
    people = _people(db, actor_id)
    shown = household.scope_user(db)
    for person in people:
        person["ticked"] = person["me"] or len(people) == 2 or person["id"] == shown
    return {"people": people, "today": date.today().isoformat(),
            "last_day": reading.last_finish_day(), "key": new_key()}


def check_item(db, item_id: int) -> int:
    """The person's id, when they may record a finish of this item.

    Raises `UserGone` before it looks at the item: deleting a user also takes
    their membership, and a private item would then read as missing (G210).
    It asks again before it answers "missing": the account can go in between.
    The membership is a plain read, for the reason `_actor_name` gives, and
    `_record_one` reads it again under the lock.
    """
    actor_id = household.actor(db)
    if actor_id is None:
        raise NotYours("nobody is signed in")
    _actor_name(db, actor_id)
    if membership.role_of(db, household.scope_id(db), actor_id) is None:
        _actor_name(db, actor_id)
        raise NoSuchBook("the person is not in this library")
    if not _is_book(db, item_id):
        _actor_name(db, actor_id)
        raise NoSuchBook(f"item {item_id} is not a book here")
    return actor_id


def _record_one(item_id: int, person_id: int, actor_id: int, day: str, key: str,
                shared: bool) -> bool:
    """Record one person's finish in its own transaction. False when they
    already hold the key. Everything is checked again under the lock (G18)."""
    scope = (household.user_scope(actor_id) if person_id == actor_id
             else household.acting_scope(person_id, actor_id))
    with scope, get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        # Also answers a deleted account (`UserGone`). Before the guardian
        # check: a removal takes the guardian rows too.
        if not membership.actor_is_member(db):
            raise NoSuchBook("the person is not in this library")
        if person_id != actor_id:
            # Before the reader's own row is asked for: a reader deleted
            # meanwhile is "not yours", not `UserGone`, which would sign the
            # person out.
            try:
                guardians.require_guardian(db, person_id, actor_id)
            except guardians.GuardianError as exc:
                raise NotYours(str(exc)) from None
        if not _is_book(db, item_id):
            raise NoSuchBook(f"item {item_id} is not a book here")
        if reading.session_held(db, person_id, key):
            return False
        before = reading.latest(db, person_id, item_id)
        reading.record_finish(db, person_id, item_id, None, day, None,
                              closing=reading.open_read_by(db, person_id, item_id, day),
                              session_key=key, shared=shared)
        summary = reading.summary_after_finish(db, person_id, item_id, before)
        if summary is not None:
            # The summary of a read that exists, not a status change: without
            # this the status hook would make a second read (G96).
            with reading.writing_back():
                update_item_fields(db, item_id, summary)
    return True


def record(item_id: int, people: Iterable[int], day: str, *, together: bool, key: str) -> Result:
    """Record a finish on `day` (`YYYY-MM-DD`) for each user id in `people`.

    Everyone is checked before the first write, so an id that is not the
    person or a reader they look after writes nothing for anybody. After that
    each person is their own transaction, readers first; a refusal then leaves
    the earlier ones written and names them in `FinishError.recorded`.

    The reads are marked as shared when `together` and at least two people
    were named. Opens its own connections, so never call it inside a write
    transaction (G112).
    """
    wanted = set(people)
    if not wanted:
        raise ValueError("a finish needs at least one person")
    result = Result()
    with get_db() as db:
        actor_id = check_item(db, item_id)
        known = {person["id"]: person for person in _people(db, actor_id)}
        if not wanted <= known.keys():
            # A removal since the first check takes the guardian rows too, and
            # is answered as itself.
            check_item(db, item_id)
            raise NotYours("somebody named is not theirs")
        shared = together and len(wanted) > 1
        # `db` stays open round the loop, with no transaction and so no lock:
        # SQLite checkpoints the WAL each time the last connection closes (G264).
        for person_id in sorted(wanted, key=lambda i: (i == actor_id, i)):
            try:
                wrote = _record_one(item_id, person_id, actor_id, day, key, shared)
            except FinishError as exc:
                exc.recorded = result.recorded
                raise
            (result.recorded if wrote else result.already).append(known[person_id])
    return result
