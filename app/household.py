"""The household scope — Households 1a, the tenancy seam.

Every connection `get_db()` opens carries a TEMP table, `_scope`, with
columns `(household_id, user_id)`. It holds one row when a household is set
and none otherwise. The scoped `*_live` views filter on its household, so a
connection opened with no household reads nothing: the seam fails closed.
The user rides in the same row (Households 2b): the signed-in user whose
personal state the connection reads and writes, or NULL when there is none
(a share page, a background loop outside `user_scope`, a migration).

**Both values are fixed when the connection opens.** `get_db()` copies
`current_household` and `current_user` into `_scope` once. A
`household_scope()` or `user_scope()` entered after that does not reach a
connection already open, so the block must *enclose* the `get_db()` it means
to scope. A loop over households reads `all_household_ids` on one
connection, closes it, and opens a new one per household inside
`household_scope(hid)` (and `user_scope(uid)` when it writes personal state).

`set_scope` is the one named exception, for the unscoped boot connection
only: it rewrites `_scope`'s household inside a transaction that is already
open, and leaves the user NULL.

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

# The one scope expression. Every scoped view and every scoped write uses
# exactly this text, so a grep for it finds every place the seam is applied.
SCOPE_SQL = "(SELECT household_id FROM temp._scope)"
# Its user twin: the scope user whose personal state a statement touches.
SCOPE_USER_SQL = "(SELECT user_id FROM temp._scope)"

# The item columns that belong to each reader rather than to the item
# (Households 2b, D2). The one declaration: the view, the write funnel, the
# archive and the tests derive from it.
PERSONAL_ITEM_COLUMNS = ("reading_status", "date_started", "date_finished", "hardcover_user_book_id")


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
    """Set the user for every connection opened inside the block."""
    token = current_user.set(user_id)
    try:
        yield user_id
    finally:
        current_user.reset(token)


def open_scope(conn: sqlite3.Connection) -> None:
    """Write the ambient household and user into a new connection's `_scope`.

    No household means no row, so the user is dropped with it: a connection
    that reads no library has no personal state to read either.

    Commits at once. Left uncommitted, the insert would hold an implicit
    transaction open: every later `BEGIN IMMEDIATE` and `VACUUM INTO` on the
    connection would raise, and the first `rollback()` would erase the scope.
    """
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS _scope(household_id INTEGER, user_id INTEGER)")
    household_id = current_household.get()
    if household_id is not None:
        conn.execute(
            "INSERT INTO temp._scope (household_id, user_id) VALUES (?, ?)",
            (household_id, current_user.get()),
        )
    conn.commit()


def set_scope(conn: sqlite3.Connection, household_id: int | None) -> None:
    """Replace this connection's scope inside the transaction already open.

    For the unscoped boot connection only (`_retire_kids_book`), which must
    read through the scoped views on behalf of one row's household at a time.
    Writes the household only; the user stays NULL. Does not commit.
    """
    conn.execute("DELETE FROM temp._scope")
    if household_id is not None:
        conn.execute("INSERT INTO temp._scope (household_id) VALUES (?)", (household_id,))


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


def all_household_ids(conn: sqlite3.Connection) -> list[int]:
    """Every household, for the background loops. The one physical read of
    `households`; it is instance-wide by nature."""
    return [r[0] for r in conn.execute("SELECT id FROM households ORDER BY id")]
