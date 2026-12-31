"""API bearer tokens: mint, list, revoke, and resolve to a user capped at viewer,
or at editor for a token that may write.

The raw token exists only in the return value of ``create``. The table holds
its sha256 hash and a short display prefix. No module-level state (G13).
"""

import hashlib
import secrets
import sqlite3

from app import live_user
from app.auth import resolve_memberships
from app.database import get_db

TOKEN_PREFIX = "shelf_"
PREFIX_CHARS = 12
MAX_PER_USER = 25
TOUCH_SECONDS = 60
MAX_NAME = 64
MAX_TOKEN_LEN = 128


def generate() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def parse_bearer(header: str | None) -> str | None:
    """Return the credential of an ``Authorization: Bearer`` header, else None.

    Scheme match is case-insensitive and the credential is stripped, so the
    auth middleware and the rate limiter canonicalise identically. Never raises.
    """
    if not header:
        return None
    scheme, _, rest = header.partition(" ")
    if scheme.casefold() != "bearer":
        return None
    credential = rest.strip()
    return credential or None


def create(db, user_id: int, name: str, *, household_id: int,
           can_write: bool = False) -> dict | None:
    """Mint a token for ``user_id``, bound to ``household_id``. None at the cap.

    ``household_id`` is required and has no fallback (Households 2a, D15): a
    call site that forgot it fails loudly rather than binding the token to some
    other library. One INSERT ... SELECT ... WHERE (count) < MAX statement, so
    the cap has no read-then-write gap (G18). The raw token is in the returned
    dict only. A ``user_id`` whose account was deleted since the request
    authenticated raises ``live_user.UserGone`` before the INSERT.
    """
    live_user.require_live_user(db, user_id)
    raw = generate()
    cur = db.execute(
        "INSERT INTO api_tokens (user_id, household_id, name, token_hash, prefix, can_write) "
        "SELECT ?, ?, ?, ?, ?, ? "
        "WHERE (SELECT COUNT(*) FROM api_tokens WHERE user_id = ?) < ?",
        (user_id, household_id, name, hash_token(raw), raw[:PREFIX_CHARS],
         int(can_write), user_id, MAX_PER_USER),
    )
    if cur.rowcount == 0:
        return None
    row = db.execute(
        "SELECT id, name, prefix, created_at, can_write FROM api_tokens WHERE id = ?",
        (cur.lastrowid,),
    ).fetchone()
    return {
        "id": row["id"],
        "name": row["name"],
        "prefix": row["prefix"],
        "created_at": row["created_at"],
        "can_write": bool(row["can_write"]),
        "token": raw,
    }


# What a list says of a token: can it make changes now? Not what it was made
# with: a token whose owner may no longer edit its library can change nothing.
_WRITES_NOW = ("(t.can_write AND EXISTS (SELECT 1 FROM household_members m "
               "WHERE m.household_id = t.household_id AND m.user_id = t.user_id "
               "AND m.role IN ('owner', 'member'))) AS can_write")


def list_for_user(db, user_id: int) -> list[dict]:
    rows = db.execute(
        # LEFT JOIN: a token whose library is NULL (minted before 2a by a user
        # with no membership) still lists, so it can be seen and revoked.
        "SELECT t.id, t.name, t.prefix, t.last_used_at, t.created_at, "
        f"t.household_id, {_WRITES_NOW}, h.name AS household_name "
        "FROM api_tokens t LEFT JOIN households h ON h.id = t.household_id "
        "WHERE t.user_id = ? ORDER BY t.id",
        (user_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def list_all(db) -> list[dict]:
    rows = db.execute(
        "SELECT t.id, t.user_id, t.name, t.prefix, t.last_used_at, t.created_at, "
        f"u.username, u.display_name, t.household_id, {_WRITES_NOW}, h.name AS household_name "
        "FROM api_tokens t JOIN users u ON u.id = t.user_id "
        "LEFT JOIN households h ON h.id = t.household_id "
        "ORDER BY u.username, t.id"
    ).fetchall()
    return [dict(r) for r in rows]


def revoke(db, token_id: int, *, user_id: int | None = None) -> bool:
    if user_id is None:
        cur = db.execute("DELETE FROM api_tokens WHERE id = ?", (token_id,))
    else:
        cur = db.execute(
            "DELETE FROM api_tokens WHERE id = ? AND user_id = ?", (token_id, user_id)
        )
    return cur.rowcount > 0


def resolve(raw: str) -> dict | None:
    """Resolve a raw token to a capped user dict, or None.

    The token reads the library it was minted in, and only that one. It never
    follows the cookie's active library (Households 2a, design §6).

    Failure contract, per exit (G66):
    - empty, over-length, or not ``shelf_``-prefixed input: None, before hashing
      and without touching the database;
    - unknown (or revoked) token: None;
    - token with no library (``household_id`` NULL): None;
    - token whose user is no longer a member of its library: None;
    - database error on the read: raises (the caller answers 500, not 401).
      A lock error on the advisory touch is swallowed.

    The returned role is "viewer", or "editor" for a write token whose owner
    may edit: the cap lives here, in the one place a token becomes a user.
    ``last_used_at`` is touched at most once per TOUCH_SECONDS, and the UPDATE is only issued when due, because even a
    zero-row UPDATE takes SQLite's writer lock (G153).
    """
    if not raw or len(raw) > MAX_TOKEN_LEN or not raw.startswith(TOKEN_PREFIX):
        return None
    window = f"-{TOUCH_SECONDS} seconds"
    with get_db() as db:
        # The inner JOIN on (household_id, user_id) is the membership check:
        # a NULL household_id matches no row, nor does a membership removed.
        row = db.execute(
            "SELECT t.id AS token_id, t.user_id, t.household_id, u.username, "
            "u.display_name, u.token_version, t.can_write, "
            "(t.last_used_at IS NULL OR t.last_used_at < datetime('now', ?)) AS touch_due "
            "FROM api_tokens t JOIN users u ON u.id = t.user_id AND u.managed = 0 "
            "JOIN household_members m "
            "ON m.household_id = t.household_id AND m.user_id = t.user_id "
            "WHERE t.token_hash = ?",
            (window, hash_token(raw)),
        ).fetchone()
        if row is None:
            return None
        memberships = resolve_memberships(db, row["user_id"], row["household_id"])
        if row["touch_due"]:
            # The touch is advisory: the read already succeeded, so a writer
            # holding the lock past the busy timeout (an import, a restore)
            # skips this touch rather than failing the request (G153).
            try:
                db.execute(
                    "UPDATE api_tokens SET last_used_at = datetime('now') "
                    "WHERE id = ? AND (last_used_at IS NULL OR last_used_at < datetime('now', ?))",
                    (row["token_id"], window),
                )
            except sqlite3.OperationalError:
                db.rollback()
    # A write token acts as a member at most, and only while its owner is one.
    can_write = bool(row["can_write"]) and memberships["role"] in ("editor", "admin")
    return {
        "id": row["user_id"],
        "username": row["username"],
        "role": "editor" if can_write else "viewer",
        "household_role": "member" if can_write else "viewer",
        "token_can_write": can_write,
        "is_server_admin": False,
        "display_name": row["display_name"] or row["username"],
        "token_version": row["token_version"],
        "api_token_id": row["token_id"],
        "household_id": row["household_id"],
        "household_name": memberships["household_name"],
        "households": memberships["households"],
    }
