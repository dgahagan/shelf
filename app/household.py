"""The household scope — Households 1a, the tenancy seam.

Every connection `get_db()` opens carries a TEMP table, `_scope`, with
columns `(household_id, user_id, sees_private, actor_id)`. It holds one row when a household is set
and none otherwise. The scoped `*_live` views filter on its household, so a
connection opened with no household reads nothing: the seam fails closed.
The user rides in the same row (Households 2b): the signed-in user whose
personal state the connection reads and writes, or NULL when there is none
(a share page, a background loop outside `user_scope`, a migration).

The fourth value, `actor_id` (managed readers), is the signed-in person when
they are reading as a managed reader: `user_id` is then the reader, whose
reading state the connection reads and writes, and `actor_id` the guardian
who is acting. It is NULL otherwise, and `ACTOR_SQL` / `actor()` fall back to
`user_id`, so with no reader in play every statement reads as it always has.
What is the person's own rather than the reader's goes to the actor: audit
columns (`decided_by`, `started_by`, `scanned_by`), saved searches, gift
claims, the role that decides `sees_private`, and the membership re-check of
a library-keyed write.

The third value, `sees_private` (row 14d), says whether the connection may
read an item marked `private`. `open_scope` derives it, in this order:

| context | `sees_private` |
|---|---|
| `current_public` is set (`public_scope()`: a share page; a read with an API token, whose user is the token's owner but who reads as a viewer) | 0 |
| no user in scope (background loops, migrations, CLI tools) | 1 |
| a user whose membership in the scoped household is `owner` or `member` | 1 |
| a user whose role there is `viewer`, or who is not a member | 0 |
| a user in scope and no `household_members` table to ask | 0 |

A write with an API token (a `POST` under `/api/v1`) does not set
`current_public`: its owner is a member, so it reads 1. It has to see a private
item, or a scan would file a second one. `services/private_guard.py` refuses
the write to it, and the route says nothing about it.

Whether a user is in scope asks the scope user; the role lookup asks the
actor when one is set, so an owner reading as a child (a viewer) keeps every
private item.

The role is looked up once per connection, never cached (G13), so a role
change applies on the next connection and not to one already open.

**All the values are fixed when the connection opens.** `get_db()` copies
`current_household`, `current_user`, `current_actor` and `current_public`
into `_scope` once.
A `household_scope()`, `user_scope()`, `acting_scope()` or `public_scope()` entered after that
does not reach a connection already open, so the block must *enclose* the
`get_db()` it means to scope. A loop over households reads `all_household_ids` on one
connection, closes it, and opens a new one per household inside
`household_scope(hid)` (and `user_scope(uid)` when it writes personal state).

`set_scope` is the one named exception, for the unscoped boot connection
only: it rewrites `_scope`'s household inside a transaction that is already
open, leaves the user and the actor NULL and writes `sees_private = 1`.

Nothing here resolves anything at import (G13).
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

current_household: ContextVar[int | None] = ContextVar("current_household", default=None)
# The signed-in user (Households 2b). Set by AuthMiddleware beside the
# household; copied into `_scope.user_id` at open, under the same rule.
current_user: ContextVar[int | None] = ContextVar("current_user", default=None)
# A request that serves someone outside the library's members (row 14d): a
# share page, or a read with an API token. Set by `public_scope()` and by
# `_bearer_dispatch`; reset by AuthMiddleware beside the other two. Copied
# into `_scope.sees_private` at open as 0, whoever the user is.
current_public: ContextVar[bool] = ContextVar("current_public", default=False)
# The signed-in person while they read as a managed reader (current_user is
# then the reader). None otherwise. Reset by AuthMiddleware beside the other
# three, cleared by `user_scope()`, set by `acting_scope()`; copied into
# `_scope.actor_id` at open, under the same rule.
current_actor: ContextVar[int | None] = ContextVar("current_actor", default=None)

# A membership role -> the gate word every `require_role(...)` and template
# branch already uses (Households 2a, design §1). Declared once, here, because
# this module imports nothing of the app: auth, the membership service, the
# account routes and the test fixtures all derive from it. Inside the code
# "admin" therefore means the active library's owner; instance duties are the
# separate `users.is_server_admin` flag.
MEMBER_TO_GATE = {"owner": "admin", "member": "editor", "viewer": "viewer"}
GATE_TO_MEMBER = {v: k for k, v in MEMBER_TO_GATE.items()}

# The browser's active-library hint (design §2). It grants nothing: every
# request re-reads the user's memberships and falls back to the lowest one
# when the cookie names a library the user is not in.
LIBRARY_COOKIE = "shelf_library"
# The managed reader this browser reads as (managed readers, design §3): the
# reader's id, or absent. It grants nothing either: AuthMiddleware checks it
# against the signed-in person's guardian rows in the active library on every
# request, and ignores and clears it when they do not match.
READING_AS_COOKIE = "shelf_reading_as"

# The one scope expression. Every scoped view and every scoped write uses
# exactly this text, so a grep for it finds every place the seam is applied.
SCOPE_SQL = "(SELECT household_id FROM temp._scope)"
# Its user twin: the scope user whose personal state a statement touches.
SCOPE_USER_SQL = "(SELECT user_id FROM temp._scope)"
# The person acting: the signed-in guardian while reading as a reader, the
# scope user otherwise. For what is the person's own, never the reader's:
# audit columns, saved searches, gift claims.
ACTOR_SQL = "(SELECT COALESCE(actor_id, user_id) FROM temp._scope)"
# Its visibility twin (row 14d): 1 when the connection may read a private item.
SEES_PRIVATE_SQL = "(SELECT sees_private FROM temp._scope)"


def visible_sql(alias: str) -> str:
    """The item visibility predicate (row 14d, R9), on the items row `alias`.

    True when the row is not `private`, or when this connection sees private
    items. Every view and every physical read that takes the rule calls this;
    nobody writes the predicate by hand. `alias` is the name the statement
    gives the items row (`i`, or `items` when the statement has no alias).
    """
    return f"({alias}.visibility <> 'private' OR {SEES_PRIVATE_SQL} = 1)"

# The item columns that belong to each reader rather than to the item
# (Households 2b, D2). The one declaration: the view, the write funnel, the
# archive and the tests derive from it. `rating` (reading life) is the scope
# user's own 1-10 half-star rating; `scripts/check_items_live.py` keeps a
# literal copy of this tuple.
PERSONAL_ITEM_COLUMNS = (
    "reading_status", "date_started", "date_finished", "hardcover_user_book_id",
    "rating",
)


class UserScopeMissing(RuntimeError):
    """A write of personal state needed a user and the connection has none.

    Not an `sqlite3.IntegrityError`, for the same reason as
    `HouseholdScopeMissing`.
    """


class HouseholdScopeMissing(RuntimeError):
    """A write needed the current household and the connection has none.

    Deliberately not an `sqlite3.IntegrityError`: the add paths read that as a
    lost duplicate race and would answer "already exists".
    """


@contextmanager
def household_scope(household_id: int | None) -> Iterator[int | None]:
    """Set the household for every connection opened inside the block."""
    token = current_household.set(household_id)
    try:
        yield household_id
    finally:
        current_household.reset(token)


@contextmanager
def user_scope(user_id: int | None) -> Iterator[int | None]:
    """Set the user for every connection opened inside the block.

    An explicit user scope means "this user, as themselves": it clears the
    acting guardian for the block and restores it after. The acting state
    therefore reaches only connections opened directly under the middleware,
    never one a helper opens for a named user (`cross_library.each_library`,
    `abs_finished.open_library`, G263).
    """
    token = current_user.set(user_id)
    actor_token = current_actor.set(None)
    try:
        yield user_id
    finally:
        current_actor.reset(actor_token)
        current_user.reset(token)


@contextmanager
def acting_scope(reader_id: int, actor_id: int) -> Iterator[int]:
    """Read as `reader_id` while `actor_id` acts, for every connection opened
    inside the block. For `finish_together`, which writes for a reader nobody
    is reading as, and for the tests; AuthMiddleware sets the two contextvars
    itself, as it does the others."""
    token = current_user.set(reader_id)
    actor_token = current_actor.set(actor_id)
    try:
        yield reader_id
    finally:
        current_actor.reset(actor_token)
        current_user.reset(token)


@contextmanager
def public_scope() -> Iterator[None]:
    """Mark every connection opened inside the block as serving the public.

    Such a connection reads `sees_private = 0` whoever the user in scope is.
    Like the other two, it must *enclose* the `get_db()` it means to scope.
    """
    token = current_public.set(True)
    try:
        yield
    finally:
        current_public.reset(token)


_SEES_PRIVATE_ROLES = ("owner", "member")
_SCOPE_DDL = (
    "CREATE TEMP TABLE IF NOT EXISTS _scope("
    "household_id INTEGER, user_id INTEGER, sees_private INTEGER NOT NULL, "
    "actor_id INTEGER)"
)


def _sees_private(
    conn: sqlite3.Connection, household_id: int, user_id: int | None,
    actor_id: int | None = None,
) -> int:
    """The module docstring's precedence, one primary-key lookup at most.

    "No user in scope" asks the scope user; the role is the actor's when one
    is set, else the scope user's.

    Fails closed: a missing `household_members` table reads 0. Only that error
    is caught. Anything else propagates, and nothing here logs: the log
    handler writes through `get_db()` and so through this function (G3).
    """
    if current_public.get():
        return 0
    if user_id is None:
        return 1
    try:
        row = conn.execute(
            "SELECT role FROM household_members WHERE household_id = ? AND user_id = ?",
            (household_id, user_id if actor_id is None else actor_id),
        ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return 0
        raise
    return 1 if row is not None and row[0] in _SEES_PRIVATE_ROLES else 0


def open_scope(conn: sqlite3.Connection) -> None:
    """Write the ambient household, user, actor and `sees_private` into `_scope`.

    No household means no row, so the user is dropped with it: a connection
    that reads no library has no personal state to read either.

    Commits at once. Left uncommitted, the insert would hold an implicit
    transaction open: every later `BEGIN IMMEDIATE` and `VACUUM INTO` on the
    connection would raise, and the first `rollback()` would erase the scope.
    """
    conn.execute(_SCOPE_DDL)
    household_id = current_household.get()
    if household_id is not None:
        user_id = current_user.get()
        actor_id = current_actor.get()
        conn.execute(
            "INSERT INTO temp._scope (household_id, user_id, sees_private, actor_id) "
            "VALUES (?, ?, ?, ?)",
            (household_id, user_id, _sees_private(conn, household_id, user_id, actor_id),
             actor_id),
        )
    conn.commit()


def set_scope(conn: sqlite3.Connection, household_id: int | None) -> None:
    """Replace this connection's scope inside the transaction already open.

    For the unscoped boot connection only (`_retire_kids_book`), which must
    read through the scoped views on behalf of one row's household at a time.
    Writes the household only; the user and the actor stay NULL and
    `sees_private` is 1,
    as for any connection with no user. Does not commit.
    """
    conn.execute("DELETE FROM temp._scope")
    if household_id is not None:
        conn.execute(
            "INSERT INTO temp._scope (household_id, sees_private) VALUES (?, 1)", (household_id,)
        )


def scope_id(conn: sqlite3.Connection) -> int:
    """The household this connection is scoped to, or `HouseholdScopeMissing`."""
    row = conn.execute("SELECT household_id FROM temp._scope").fetchone()
    if row is None or row[0] is None:
        raise HouseholdScopeMissing("no household scope on this connection")
    return row[0]


def scope_user(conn: sqlite3.Connection) -> int | None:
    """The user this connection is scoped to, or None when it has none."""
    row = conn.execute("SELECT user_id FROM temp._scope").fetchone()
    return None if row is None else row[0]


def actor(conn: sqlite3.Connection) -> int | None:
    """The person acting on this connection: the guardian while reading as a
    reader, else the scope user. None when the connection has no user."""
    return conn.execute(f"SELECT {ACTOR_SQL}").fetchone()[0]


def all_household_ids(conn: sqlite3.Connection) -> list[int]:
    """Every household, for the background loops. The one physical read of
    `households`; it is instance-wide by nature."""
    return [r[0] for r in conn.execute("SELECT id FROM households ORDER BY id")]
