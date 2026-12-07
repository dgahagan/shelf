"""Re-check the signed-in user inside the write that names them.

The class (design: gift wishlists, "Writes that name a user deleted
mid-request"): an authenticated route resolves its user, then writes that
user's id into a column with `REFERENCES users(id)` (`share_links.created_by`,
`household_invites.created_by`, `wishlist_claims.claimed_by`, ...). If an
admin deletes the account between the two, the INSERT raises a foreign-key
`IntegrityError` and the route would answer 500.

`require_live_user(db, user_id)` closes that window. Call it **immediately
before** the first write that names `user_id`, inside the same
`with get_db()` block, on the caller's own connection. It raises `UserGone`
when the row is gone; `get_db()` then rolls the whole transaction back, so
nothing is written, and the app's `UserGone` handler (`app/main.py`) answers
as for an expired session (401, `HX-Redirect: /login`, or a 303 to `/login`).

The re-read is always under the write lock (G18). When the caller has not
started a transaction, the helper runs `BEGIN IMMEDIATE` itself and the
caller's write then happens in that locked transaction. A caller that already
holds the lock (it ran `BEGIN IMMEDIATE`, or has written in this transaction)
keeps it, and no second `BEGIN` is issued. The read is on `db`, never a new
connection: a second connection would wait on the caller's lock, or read
around it (G112).

Imports nothing of the app (as `app/household.py`), so `item_write` and the
services can call it without an import cycle. Never logs: it runs inside a
write transaction (G3).
"""

from __future__ import annotations

import sqlite3


class UserGone(Exception):
    """The user a write names no longer has a `users` row."""

    def __init__(self, user_id: int):
        super().__init__(f"user {user_id} no longer exists")
        self.user_id = user_id


def require_live_user(db: sqlite3.Connection, user_id: int) -> None:
    """Raise `UserGone` unless `user_id` still has a `users` row.

    Takes the write lock first when `db` has no open transaction, so the
    answer holds until the caller's write commits.
    """
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if db.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
        raise UserGone(user_id)
