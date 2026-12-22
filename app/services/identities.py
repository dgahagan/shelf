"""External sign-in identities: the link between a provider account and a Shelf user.

A row in `user_identities` says "the account `subject` at provider `issuer`
is this Shelf user". OIDC sign-in (#89) is what will call this module; no
route calls it yet. Five rules hold here, and a caller may not bend them:

- **The match is `(issuer, subject)` exactly, and nothing else.** No case
  folding, no trailing-slash normalisation, and never a match by email,
  username or display name. A value is stored exactly as passed, or refused.
- **No provisioning.** `link` never creates a `users` row. A sign-in whose
  provider account has no link is refused by the caller.
- **No claims or tokens are stored.** The table holds the pair and two
  timestamps; an email, a name, an id token or a refresh token has no column.
- **`find_user` is the only lookup the sign-in path may use.**
- **A managed reader is never found.** It has no sign-in of its own, so
  `find_user` answers a link to one exactly as no link at all.

Every function takes the caller's connection, inside its `with get_db()`
block, as `item_write.insert_item` does. None opens a connection, none
commits, and none writes a log record (G3): the caller owns the transaction.

`link` makes no guard read before its insert (G18, G107). The table's two
`UNIQUE` keys decide, and the failure is mapped afterwards by reading the
physical row; there is no `_live` view for this server-wide table.
"""

import sqlite3
from urllib.parse import urlsplit

MAX_LEN = 255


class IdentityConflict(Exception):
    """A link refused by one of the table's unique keys.

    Not a `ValueError`, so a caller can tell a conflict from bad input.
    `code` is stable, as on `write_targets.ItemValueError`.
    """

    code: str = "identity_conflict"


class IdentityTaken(IdentityConflict):
    """The `(issuer, subject)` pair already belongs to another Shelf user."""

    code = "identity_taken"


class IssuerAlreadyLinked(IdentityConflict):
    """The user already holds an identity at this issuer (this pair or another)."""

    code = "issuer_already_linked"


def _has_control(value: str) -> bool:
    # C0, DEL and C1: the proxy-header control set, widened to C1.
    return any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in value)


def _check(issuer, subject) -> None:
    """Refuse a value `link` must not store. Nothing is normalised."""
    for name, value in (("issuer", issuer), ("subject", subject)):
        if not isinstance(value, str):
            raise ValueError(f"{name} must be a string")
        if not value:
            raise ValueError(f"{name} is empty")
        if len(value) > MAX_LEN:
            raise ValueError(f"{name} is longer than {MAX_LEN} characters")
        if _has_control(value):
            raise ValueError(f"{name} holds a control character")
    if not issuer.startswith("https://"):
        raise ValueError("issuer must be an https:// URL")
    if any(ch.isspace() for ch in issuer):
        raise ValueError("issuer holds whitespace")
    parts = urlsplit(issuer)
    try:
        host = parts.hostname
        parts.port  # a non-numeric or out-of-range port raises here
    except ValueError as exc:
        raise ValueError("issuer is not a valid https:// URL") from exc
    if not host:
        raise ValueError("issuer has no host")
    if "@" in parts.netloc:
        raise ValueError("issuer must not contain userinfo")
    if parts.query or parts.fragment or "?" in issuer or "#" in issuer:
        raise ValueError("issuer must not contain a query or fragment")


def find_user(db, issuer, subject) -> int | None:
    """The Shelf user linked to `(issuer, subject)`, or None.

    An exact, case-sensitive match on both columns. It validates nothing: a
    value `link` would refuse simply matches no row, a non-string argument
    returns None, and a link to a managed reader returns None.
    """
    if not isinstance(issuer, str) or not isinstance(subject, str):
        return None
    row = db.execute(
        "SELECT i.user_id FROM user_identities i "
        "JOIN users u ON u.id = i.user_id AND u.managed = 0 "
        "WHERE i.issuer = ? AND i.subject = ?",
        (issuer, subject),
    ).fetchone()
    return row["user_id"] if row else None


def link(db, user_id, issuer, subject) -> int:
    """Link `(issuer, subject)` to `user_id`, and return the new link's id.

    Raises `ValueError` for a refused value or an unknown user,
    `IdentityTaken` when the pair belongs to another user, and
    `IssuerAlreadyLinked` when this user already holds an identity at the
    issuer, the same pair included. It never touches `users`.

    A conflict leaves the caller's transaction open: roll back before any
    log line (G3).
    """
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        raise ValueError("user_id must be an int")
    _check(issuer, subject)
    try:
        cur = db.execute(
            "INSERT INTO user_identities (user_id, issuer, subject) VALUES (?, ?, ?)",
            (user_id, issuer, subject),
        )
    except sqlite3.IntegrityError as exc:
        message = str(exc)
        if "FOREIGN KEY" in message:
            raise ValueError("no such user") from exc
        if "UNIQUE" not in message:
            raise
        # A failed statement rolls back only itself, so this read sits safely
        # inside the caller's transaction. Physical by necessity: it explains
        # the constraint that just fired (G107).
        holder = db.execute(
            "SELECT user_id FROM user_identities WHERE issuer = ? AND subject = ?",
            (issuer, subject),
        ).fetchone()
        if holder is not None and holder["user_id"] != user_id:
            raise IdentityTaken("this provider account is linked to another user") from exc
        raise IssuerAlreadyLinked("this user already has a link at this issuer") from exc
    return cur.lastrowid


def unlink(db, user_id, identity_id) -> bool:
    """Delete the link `identity_id` if `user_id` owns it. True if a row went."""
    cur = db.execute(
        "DELETE FROM user_identities WHERE id = ? AND user_id = ?",
        (identity_id, user_id),
    )
    return cur.rowcount == 1


def list_for_user(db, user_id) -> list[dict]:
    """The user's links, oldest first. The subject is never returned."""
    rows = db.execute(
        "SELECT id, issuer, created_at, last_used_at FROM user_identities "
        "WHERE user_id = ? ORDER BY created_at, id",
        (user_id,),
    ).fetchall()
    return [
        {
            "id": r["id"],
            "issuer": r["issuer"],
            "created_at": r["created_at"],
            "last_used_at": r["last_used_at"],
        }
        for r in rows
    ]


def touch(db, identity_id) -> None:
    """Stamp `last_used_at` on one link."""
    db.execute(
        "UPDATE user_identities SET last_used_at = datetime('now') WHERE id = ?",
        (identity_id,),
    )
