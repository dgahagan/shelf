"""Library invites: single-use bearer links, stored hashed (Households 2a, design §4).

The raw token exists only in the return value of ``create``. The table holds
its sha256 (``api_tokens.hash_token``, the same as API tokens), so a copy of
the database or a backup cannot be replayed as a link. The module never logs
a token or a hash, and holds no module-level state (G13).

Every function takes the caller's connection and never opens its own (G112).
``consume`` reads, decides and writes, so it **asserts it is inside a
transaction** (decision D19): the caller's first statement in its
``with get_db()`` block is ``db.execute("BEGIN IMMEDIATE")`` (G18), and the
membership it grants commits in that same transaction (G118). Nothing here
logs (G3).

**One invalid answer.** An unknown, used, expired or revoked token (a revoked
invite is a deleted row, so it *is* unknown) gives the same result: ``peek``
returns ``None`` and ``consume`` raises ``Invalid`` with one fixed message.
Nothing a caller can see tells the four apart, so a prober learns nothing.

**Consumed means ``used_at IS NOT NULL``** (decision D9). ``used_by`` and
``created_by`` are ``ON DELETE SET NULL`` and carry no other meaning (G146).

Bounds (decision D8): expiry 1 to 7 days, default 7, refused outside rather
than clamped; a label of at most 100 characters; at most 25 unused invites
per library; a presented token longer than 64 characters is invalid before
any query.

Every statement on ``household_invites`` that writes names ``household_id``.
"""

from __future__ import annotations

import secrets

from app import live_user
from app.services import membership
from app.services.api_tokens import hash_token

ROLES = membership.ROLES
MIN_DAYS = 1
MAX_DAYS = 7
DEFAULT_DAYS = 7
MAX_LABEL = 100
MAX_UNUSED = 25
MAX_TOKEN_LEN = 64

#: The one message every invalid token raises with. Fixed, so the four
#: failure kinds cannot be told apart by the text either.
INVALID_MESSAGE = "this invite link is no longer valid"


class InviteError(Exception):
    """Base of the typed refusals a route turns into its own message."""


class Invalid(InviteError):
    """The token is unknown, used, expired or revoked — deliberately one answer."""

    def __init__(self):
        super().__init__(INVALID_MESSAGE)


class BadInvite(InviteError, ValueError):
    """A create argument is outside its bounds (role, label or expiry)."""


class TooManyInvites(InviteError):
    """The library already holds ``MAX_UNUSED`` unused invites."""


def generate() -> str:
    return secrets.token_urlsafe(32)


def _presentable(raw) -> bool:
    """True when ``raw`` is worth a query: a non-empty string of bounded length."""
    return isinstance(raw, str) and 0 < len(raw) <= MAX_TOKEN_LEN


def _live_invite(db, token_hash: str):
    """The unused, unexpired invite with this hash, joined to its library; else None.

    Named, not inline, so a test can hand ``consume`` a read taken before a
    rival's commit and prove the consuming ``UPDATE`` holds on its own (G31).
    """
    return db.execute(
        "SELECT i.id, i.household_id, i.role, h.name "
        "FROM household_invites i JOIN households h ON h.id = i.household_id "
        "WHERE i.token_hash = ? AND i.used_at IS NULL AND i.expires_at > datetime('now')",
        (token_hash,),
    ).fetchone()


def create(
    db,
    household_id: int,
    role: str,
    label: str | None = None,
    expiry_days: int = DEFAULT_DAYS,
    created_by: int | None = None,
) -> dict:
    """Mint an invite to ``household_id`` in ``role``. Returns the raw token once.

    Failure contract, per exit:

    - ``role`` not owner/member/viewer, a label over ``MAX_LABEL`` characters
      after stripping, or ``expiry_days`` not an ``int`` in
      ``MIN_DAYS..MAX_DAYS``: ``BadInvite``, before any query.
    - The library already holds ``MAX_UNUSED`` unused invites:
      ``TooManyInvites``. The cap is the ``WHERE`` of one
      ``INSERT … SELECT`` statement, so it has no read-then-write gap and needs
      no caller transaction (G18).
    - A ``household_id`` that does not exist: ``sqlite3.IntegrityError`` from
      the foreign key. Routes pass the active library, which exists.
    - A ``created_by`` whose ``users`` row is gone (deleted after the request
      was authenticated): ``live_user.UserGone``, after validation and before
      the INSERT, so the caller's transaction rolls back whole. A creator-less
      call (``created_by=None``) skips the check.

    A blank label is stored as ``NULL``. The returned dict is the only place
    the raw token appears: ``{"id", "token", "role", "label", "expires_at"}``.
    """
    if role not in ROLES:
        raise BadInvite(f"unknown library role: {role!r}")
    if isinstance(expiry_days, bool) or not isinstance(expiry_days, int) \
            or not MIN_DAYS <= expiry_days <= MAX_DAYS:
        raise BadInvite(f"expiry must be {MIN_DAYS} to {MAX_DAYS} days")
    label = (label or "").strip() or None
    if label is not None and len(label) > MAX_LABEL:
        raise BadInvite(f"a label is at most {MAX_LABEL} characters")
    if created_by is not None:
        live_user.require_live_user(db, created_by)
    raw = generate()
    cur = db.execute(
        "INSERT INTO household_invites "
        "(household_id, token_hash, role, label, created_by, expires_at) "
        "SELECT ?, ?, ?, ?, ?, datetime('now', ?) "
        "WHERE (SELECT COUNT(*) FROM household_invites "
        "       WHERE household_id = ? AND used_at IS NULL) < ?",
        (household_id, hash_token(raw), role, label, created_by,
         f"+{expiry_days} days", household_id, MAX_UNUSED),
    )
    if cur.rowcount == 0:
        raise TooManyInvites(f"a library holds at most {MAX_UNUSED} unused invites")
    expires_at = db.execute(
        "SELECT expires_at FROM household_invites WHERE id = ? AND household_id = ?",
        (cur.lastrowid, household_id),
    ).fetchone()[0]
    return {
        "id": cur.lastrowid,
        "token": raw,
        "role": role,
        "label": label,
        "expires_at": expires_at,
    }


def peek(db, raw) -> dict | None:
    """What a valid token grants: ``{"household_id", "household_name", "role"}``.

    Failure contract: ``None`` for every invalid token — unknown, used,
    expired, revoked, and anything that is not a non-empty string of at most
    ``MAX_TOKEN_LEN`` characters (refused before any query). Never raises for
    a bad token. It writes nothing, so it needs no transaction; a caller that
    acts on the answer must ``consume``, which re-reads under the lock.
    """
    if not _presentable(raw):
        return None
    row = _live_invite(db, hash_token(raw))
    if row is None:
        return None
    return {"household_id": row[1], "household_name": row[3], "role": row[2]}


def consume(db, raw, user_id: int) -> dict:
    """Spend the invite: mark it used by ``user_id`` and add the membership.

    Runs inside the caller's ``BEGIN IMMEDIATE``; the consumption and the
    membership commit together or not at all (G118). Returns what
    ``peek`` returns for the invite.

    Failure contract, per exit:

    - Not inside a transaction: ``RuntimeError``, before anything else (D19).
    - An over-length or non-string token: ``Invalid``, before any query.
    - No unused, unexpired invite with that hash: ``Invalid``.
    - ``user_id`` already in the invite's library: ``membership.AlreadyMember``,
      and the invite is **not** consumed.
    - The consuming ``UPDATE … WHERE id AND household_id AND used_at IS NULL
      AND expires_at > now`` changes a row count other than 1 — a rival
      consumed or the invite expired between the read and the write:
      ``Invalid``. Nothing was written.
    - ``user_id`` has no ``users`` row (deleted after the request was
      authenticated): ``live_user.UserGone``, just before the consuming
      ``UPDATE``. Nothing was written by this call.

    On ``Invalid`` or ``AlreadyMember`` nothing has been written by this call,
    but the caller still rolls back its own transaction if it wrote earlier
    (an anonymous join's new account, design §4).
    """
    membership._need_transaction(db)
    if not _presentable(raw):
        raise Invalid()
    row = _live_invite(db, hash_token(raw))
    if row is None:
        raise Invalid()
    invite_id, household_id, role, name = row[0], row[1], row[2], row[3]
    if membership.role_of(db, household_id, user_id) is not None:
        raise membership.AlreadyMember(f"user {user_id} is already in library {household_id}")
    live_user.require_live_user(db, user_id)
    cur = db.execute(
        "UPDATE household_invites SET used_at = datetime('now'), used_by = ? "
        "WHERE id = ? AND household_id = ? AND used_at IS NULL "
        "AND expires_at > datetime('now')",
        (user_id, invite_id, household_id),
    )
    if cur.rowcount != 1:
        raise Invalid()
    membership.add_member(db, household_id, user_id, role)
    return {"household_id": household_id, "household_name": name, "role": role}


def revoke(db, household_id: int, invite_id: int) -> bool:
    """Delete an unused invite of ``household_id``. True when a row went.

    False — and nothing changes — for an invite that does not exist, belongs
    to another library, or is already used. One statement, so no caller
    transaction is needed. A revoked token is then indistinguishable from an
    unknown one.
    """
    cur = db.execute(
        "DELETE FROM household_invites "
        "WHERE id = ? AND household_id = ? AND used_at IS NULL",
        (invite_id, household_id),
    )
    return cur.rowcount == 1


def revoke_role(db, household_id: int, role: str) -> int:
    """Delete every unused ``role`` invite of ``household_id``; the count that went.

    Used and other-role invites, and every other library's, are untouched.
    An unknown role raises ``BadInvite``, as ``create`` does. One statement,
    so no caller transaction is needed. A revoked token is then
    indistinguishable from an unknown one.
    """
    if role not in ROLES:
        raise BadInvite(f"unknown library role: {role!r}")
    cur = db.execute(
        "DELETE FROM household_invites "
        "WHERE household_id = ? AND role = ? AND used_at IS NULL",
        (household_id, role),
    )
    return cur.rowcount


def outstanding(db, household_id: int) -> list[dict]:
    """The library's unused invites, oldest first, each flagged ``expired``.

    Never carries the token or its hash: the link was shown once, at create.
    """
    rows = db.execute(
        "SELECT id, role, label, created_at, expires_at, "
        "expires_at <= datetime('now') AS expired "
        "FROM household_invites WHERE household_id = ? AND used_at IS NULL "
        "ORDER BY id",
        (household_id,),
    ).fetchall()
    return [
        {"id": r[0], "role": r[1], "label": r[2], "created_at": r[3],
         "expires_at": r[4], "expired": bool(r[5])}
        for r in rows
    ]
