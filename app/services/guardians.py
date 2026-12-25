"""Managed readers and their guardians (managed readers, design §2 and §4).

A managed reader is a `users` row with `managed = 1`: it cannot sign in, it
belongs to exactly one library as a `viewer`, and the adults who look after it
are its guardians, one `reader_guardians` row each. Every rule about who may
create, rename, promote or delete a reader, and who may add or remove a
guardian, lives here.

Conventions, shared with `membership`:

- Every function takes the caller's connection and never opens one (G112).
- "The library" is always the connection's scope library
  (`household.scope_id(db)`). A reader of another library answers exactly as
  an id that does not exist (`NoSuchReader`), so library separation holds by
  construction.
- Every writer requires the caller's transaction (the caller's first
  statement is `BEGIN IMMEDIATE`, G18) and re-reads the reader, the actor's
  role and the guardian rows under that lock before it acts.
- Every read of the guardian rows goes through `reader_guardians_live`;
  every write names `household_id`.
- A write that names a user calls `live_user.require_live_user` for that id
  first (G209). The actor is checked before any permission read, so an actor
  deleted mid-request answers `UserGone`, as an expired session, rather than
  as a refusal (G210).
- Nothing here logs (G3); callers log after their block closes.

`readers()` and `guarded_by()` return names only: no key of either result
carries reading history.
"""

from __future__ import annotations

import secrets
import sqlite3
import unicodedata

from app import household
from app.auth import TOKEN_VERSION_HIGH_WATER
from app.live_user import require_live_user
from app.row_ids import fits_sqlite_int
from app.services import membership, shared_reads

NAME_MAX = 40
USERNAME_MIN = 2
USERNAME_MAX = 64
READER_USERNAME_PREFIX = "~reader-"

# Roles that may create a reader, or be added as a guardian.
_ADULT_ROLES = ("owner", "member")


class GuardianError(Exception):
    """Base of the typed refusals a route turns into its own message."""


class NoSuchReader(GuardianError):
    """No managed reader has that id in this library."""


class NotAllowed(GuardianError):
    """The actor may not do that to this reader."""


class NotEligible(GuardianError):
    """The person named as a new guardian is not an owner or member of this
    library, or is a managed reader."""


class NoSuchGuardian(GuardianError):
    """The person named is not a guardian of this reader."""


class LastGuardian(GuardianError):
    """Removing this guardian would leave the reader with none."""


class UsernameTaken(GuardianError):
    """Promotion asked for a username another account already has."""


class BadName(GuardianError):
    """A nickname must be 1 to 40 characters after stripping."""


class BadUsername(GuardianError):
    """A promoted reader's username must be 2 to 64 characters."""


def _need_transaction(db) -> None:
    if not db.in_transaction:
        raise RuntimeError(
            "guardian writes must run inside the caller's BEGIN IMMEDIATE (G18)"
        )


def parse_id(raw) -> int | None:
    """`raw`, the text of a cookie or a form field, as a user id, or None.

    Only ASCII digits, above zero and inside SQLite's signed 64-bit range
    (`row_ids.fits_sqlite_int`). Anything else, including None, a sign,
    whitespace and a non-string, is None: the caller treats it as a stale
    cookie or an unknown id. The length cap keeps `int()` away from its
    digit limit.
    """
    if not isinstance(raw, str) or not raw or len(raw) > 32:
        return None
    if not (raw.isascii() and raw.isdigit()):
        return None
    n = int(raw)
    return n if n > 0 and fits_sqlite_int(n) else None


def clean_name(name) -> str:
    """The nickname as stored, or `BadName`."""
    name = (name or "").strip()
    if not 1 <= len(name) <= NAME_MAX:
        raise BadName(f"a reader's name must be 1 to {NAME_MAX} characters")
    # strip() keeps zero-width and other format characters: a name of only
    # those would draw as nothing. Require a letter, number, punctuation or symbol.
    if not any(unicodedata.category(c)[0] in "LNPS" for c in name):
        raise BadName("a reader's name needs a visible character")
    return name


def _role(db, user_id: int) -> str | None:
    """The user's role in the scope library, never a managed reader's."""
    return membership._member_role(db, household.scope_id(db), user_id)


def _reader(db, reader_id: int) -> dict:
    """The managed reader `reader_id` of the scope library, or `NoSuchReader`.

    This is the `managed = 1` assertion every function makes first: a full
    account, a promoted reader and another library's reader are all
    `NoSuchReader`, so no path here can act on an account.
    """
    row = db.execute(
        "SELECT u.id, COALESCE(NULLIF(u.display_name, ''), u.username) "
        "FROM users u JOIN household_members m ON m.user_id = u.id "
        "WHERE u.id = ? AND u.managed = 1 AND m.household_id = ?",
        (reader_id, household.scope_id(db)),
    ).fetchone()
    if row is None:
        raise NoSuchReader(f"no reader {reader_id} in this library")
    return {"id": row[0], "name": row[1]}


def _guardian_count(db, reader_id: int) -> int:
    return db.execute(
        "SELECT COUNT(*) FROM reader_guardians_live WHERE reader_id = ?", (reader_id,)
    ).fetchone()[0]


def is_guardian(db, reader_id: int, user_id: int) -> bool:
    """Is `user_id` a guardian of the managed reader `reader_id` in this library?"""
    return db.execute(
        "SELECT 1 FROM reader_guardians_live g "
        "JOIN users u ON u.id = g.reader_id AND u.managed = 1 "
        "WHERE g.reader_id = ? AND g.guardian_id = ?",
        (reader_id, user_id),
    ).fetchone() is not None


def require_guardian(db, reader_id: int, user_id: int) -> dict:
    """The reader, when `user_id` guards it; else `NoSuchReader` or `NotAllowed`."""
    reader = _reader(db, reader_id)
    if not is_guardian(db, reader_id, user_id):
        raise NotAllowed(f"user {user_id} is not a guardian of reader {reader_id}")
    return reader


def acting_reader(db, guardian_id: int, raw) -> dict | None:
    """The reader a "reading as" cookie names, or None when it names none.

    `{"id", "name"}` only when `raw` parses (`parse_id`), the row is managed,
    and a guardian row joins it to `guardian_id` in this library. Any other
    value is stale: the caller ignores and clears it.
    """
    reader_id = parse_id(raw)
    if reader_id is None:
        return None
    row = db.execute(
        "SELECT u.id, COALESCE(NULLIF(u.display_name, ''), u.username) "
        "FROM reader_guardians_live g JOIN users u ON u.id = g.reader_id "
        "WHERE g.reader_id = ? AND g.guardian_id = ? AND u.managed = 1",
        (reader_id, guardian_id),
    ).fetchone()
    return {"id": row[0], "name": row[1]} if row else None


def readers(db) -> list[dict]:
    """Every reader of this library, by name: `{"id", "name", "guardians",
    "orphan"}`, where `guardians` is a list of `{"id", "name"}`. Names only."""
    hid = household.scope_id(db)
    rows = db.execute(
        "SELECT u.id, COALESCE(NULLIF(u.display_name, ''), u.username) AS name "
        "FROM users u JOIN household_members m ON m.user_id = u.id "
        "WHERE u.managed = 1 AND m.household_id = ? "
        "ORDER BY name COLLATE NOCASE, u.id",
        (hid,),
    ).fetchall()
    guardians: dict[int, list[dict]] = {}
    for reader_id, gid, gname in db.execute(
        "SELECT g.reader_id, u.id, COALESCE(NULLIF(u.display_name, ''), u.username) AS name "
        "FROM reader_guardians_live g JOIN users u ON u.id = g.guardian_id "
        "ORDER BY name COLLATE NOCASE, u.id"
    ).fetchall():
        guardians.setdefault(reader_id, []).append({"id": gid, "name": gname})
    return [
        {"id": r[0], "name": r[1], "guardians": guardians.get(r[0], []),
         "orphan": not guardians.get(r[0])}
        for r in rows
    ]


def guarded_by(db, guardian_id: int) -> list[dict]:
    """The readers `guardian_id` guards in this library, `{"id", "name"}`, by name."""
    return [
        {"id": r[0], "name": r[1]}
        for r in db.execute(
            "SELECT u.id, COALESCE(NULLIF(u.display_name, ''), u.username) AS name "
            "FROM reader_guardians_live g JOIN users u ON u.id = g.reader_id "
            "WHERE g.guardian_id = ? AND u.managed = 1 "
            "ORDER BY name COLLATE NOCASE, u.id",
            (guardian_id,),
        ).fetchall()
    ]


def _insert_guardian(db, reader_id: int, guardian_id: int) -> None:
    require_live_user(db, reader_id)
    require_live_user(db, guardian_id)
    db.execute(
        "INSERT INTO reader_guardians (reader_id, guardian_id, household_id) VALUES (?, ?, ?)",
        (reader_id, guardian_id, household.scope_id(db)),
    )


def create_reader(db, creator_id: int, name: str, password_hash: str) -> int:
    """Create a managed reader in this library; the creator is its first guardian.

    `password_hash` is a bcrypt hash of random bytes the caller threw away,
    hashed outside the write lock. The internal username is
    `~reader-<16 hex>`, drawn again once on a clash.
    """
    _need_transaction(db)
    name = clean_name(name)
    require_live_user(db, creator_id)
    if _role(db, creator_id) not in _ADULT_ROLES:
        raise NotAllowed(f"user {creator_id} may not create a reader here")
    reader_id = None
    for attempt in range(2):
        try:
            reader_id = db.execute(
                "INSERT INTO users (username, password, display_name, role, managed) "
                "VALUES (?, ?, ?, 'viewer', 1) RETURNING id",
                (READER_USERNAME_PREFIX + secrets.token_hex(8), password_hash, name),
            ).fetchone()[0]
            break
        except sqlite3.IntegrityError as exc:
            if attempt or "users.username" not in str(exc):
                raise
    membership.add_member(db, household.scope_id(db), reader_id, "viewer")
    _insert_guardian(db, reader_id, creator_id)
    return reader_id


def add_guardian(db, reader_id: int, actor_id: int, guardian_id: int) -> bool:
    """Make `guardian_id` a guardian. Returns False when they already are one.

    Allowed to a guardian, or to an owner of this library (who may adopt a
    reader, in the open). The new guardian must be an owner or member here,
    and not managed.
    """
    _need_transaction(db)
    require_live_user(db, actor_id)
    _reader(db, reader_id)
    if not (is_guardian(db, reader_id, actor_id) or _role(db, actor_id) == "owner"):
        raise NotAllowed(f"user {actor_id} may not add a guardian to reader {reader_id}")
    if _role(db, guardian_id) not in _ADULT_ROLES:
        raise NotEligible(f"user {guardian_id} cannot be a guardian here")
    if is_guardian(db, reader_id, guardian_id):
        return False
    _insert_guardian(db, reader_id, guardian_id)
    return True


def remove_guardian(db, reader_id: int, actor_id: int, guardian_id: int) -> None:
    """Remove a guardian. A guardian only; never the last one (`LastGuardian`)."""
    _need_transaction(db)
    require_live_user(db, actor_id)
    require_guardian(db, reader_id, actor_id)
    if not is_guardian(db, reader_id, guardian_id):
        raise NoSuchGuardian(f"user {guardian_id} is not a guardian of reader {reader_id}")
    if _guardian_count(db, reader_id) <= 1:
        raise LastGuardian(f"reader {reader_id} would have no guardian")
    db.execute(
        "DELETE FROM reader_guardians WHERE reader_id = ? AND guardian_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (reader_id, guardian_id),
    )


def rename(db, reader_id: int, actor_id: int, name: str) -> str:
    """Rename a reader. A guardian only. Returns the stored name."""
    _need_transaction(db)
    name = clean_name(name)
    require_live_user(db, actor_id)
    require_guardian(db, reader_id, actor_id)
    db.execute(
        "UPDATE users SET display_name = ?, updated_at = datetime('now') "
        "WHERE id = ? AND managed = 1",
        (name, reader_id),
    )
    return name


def promote(db, reader_id: int, actor_id: int, username: str, password_hash: str) -> None:
    """Make a reader a full account, keeping its id and all its history.

    A guardian only. The UPDATE comes first, so a username another account
    holds is `UsernameTaken` before anything else is written; then the
    reader's guardian rows go. The membership stays `viewer`. A reader who
    never chose whether shared reads count keeps counting them.
    """
    _need_transaction(db)
    username = (username or "").strip()
    if not USERNAME_MIN <= len(username) <= USERNAME_MAX:
        raise BadUsername(f"a username must be {USERNAME_MIN} to {USERNAME_MAX} characters")
    require_live_user(db, actor_id)
    require_guardian(db, reader_id, actor_id)
    try:
        db.execute(
            "UPDATE users SET username = ?, password = ?, managed = 0, "
            "token_version = token_version + 1, updated_at = datetime('now') "
            "WHERE id = ? AND managed = 1",
            (username, password_hash, reader_id),
        )
    except sqlite3.IntegrityError as exc:
        if "users.username" in str(exc):
            raise UsernameTaken(f"username {username!r} is taken") from None
        raise
    shared_reads.keep_counting(db, reader_id)
    db.execute(
        "DELETE FROM reader_guardians WHERE reader_id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (reader_id,),
    )


def delete_reader(db, reader_id: int, actor_id: int) -> None:
    """Delete a reader and, by the foreign-key cascade, all its history.

    Allowed to a guardian, or to an owner when the reader has no guardian.
    `_reader` asserts `managed = 1` first, so this path can never delete an
    account; then `membership.delete_user` does the delete.
    """
    _need_transaction(db)
    require_live_user(db, actor_id)
    _reader(db, reader_id)
    if not is_guardian(db, reader_id, actor_id) and not (
        _guardian_count(db, reader_id) == 0 and _role(db, actor_id) == "owner"
    ):
        raise NotAllowed(f"user {actor_id} may not delete reader {reader_id}")
    membership.delete_user(db, reader_id, high_water_key=TOKEN_VERSION_HIGH_WATER)
