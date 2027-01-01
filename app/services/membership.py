"""Library membership: who belongs to which household, in which role (Households 2a).

Every function takes the caller's connection and never opens its own (G112).
A function that reads a count and then writes **asserts it is inside a
transaction** (decision D19): the caller's first statement in its
`with get_db()` block is `db.execute("BEGIN IMMEDIATE")`, above any read
(G18), so two requests cannot both pass the same guard. Nothing here logs
(G3); callers log after their block closes.

The guards:

- a library's last **owner** cannot be demoted, removed, or deleted;
- the server's last **server admin** cannot lose the flag or be deleted;
- a **managed reader** is never a member to `set_role`, `set_wishlist_access`,
  `set_share_finished` or `remove_member` (they raise `NotAMember`), never a server admin, and is
  added to one library only (`ManagedUser`).

`users.role` is a legacy mirror kept for one release (design §1): every
membership write ends with `sync_legacy_role`, which writes the gate word of
the user's lowest-id membership, so a rolled-back 0.101 image gives each
person the role it would have resolved (decision D6).

Every statement on `household_members` names `household_id`.

Deleting a library (`delete_household`, issue #292) is for an empty one
only: not library 1, no member, and no item row, trashed or live. What it
then sweeps is read from the live schema by `tenant_tables`, not listed here:
every table with a `household_id` column and no foreign key on it. A tenant
table added later is swept with no edit to this module, for the same reason
`item_write.insert_item` validates its fields against the live `items` table
rather than a hand-kept list. `items` is left out of the sweep
(`_NOT_SWEPT`): the `HasItems` refusal has already proved the library holds
no item row, and `tests/test_item_write.py` keeps the hard delete of an
item row to three named functions. The sweep runs with `PRAGMA defer_foreign_keys = ON`,
so the self-reference `locations.parent_id ... ON DELETE RESTRICT` is checked
once, at commit, against the whole sweep, and a parent row deleted before its
child does not fail the statement.
"""

from __future__ import annotations

from app import household, live_user
from app.database import _ident
from app.household import MEMBER_TO_GATE

ROLES = ("owner", "member", "viewer")


class MembershipError(Exception):
    """Base of the typed refusals a route turns into its own message."""


class LastOwner(MembershipError):
    """The change would leave a library with no owner."""

    def __init__(self, household_id: int, household_name: str | None):
        super().__init__(f"library {household_id} would have no owner")
        self.household_id = household_id
        self.household_name = household_name


class LastServerAdmin(MembershipError):
    """The change would leave the server with no server admin."""


class NotAMember(MembershipError):
    """The user is not in that library."""


class ManagedUser(MembershipError):
    """The user is a managed reader (`users.managed = 1`): no sign-in, no
    server-admin flag, and one library only (managed readers, design §1)."""


class AlreadyMember(MembershipError):
    """The user is already in that library."""


class NotAViewer(MembershipError):
    """Only a viewer can be allowed to see gift ideas (gift wishlists)."""


class NoSuchLibrary(MembershipError):
    """No library has that id."""


class FirstLibrary(MembershipError):
    """Library 1 cannot be deleted: it is the default home for new data."""


class HasMembers(MembershipError):
    """The library still has a member, of any role."""

    def __init__(self, household_id: int, household_name: str | None):
        super().__init__(f"library {household_id} has members")
        self.household_id = household_id
        self.household_name = household_name


class HasItems(MembershipError):
    """The library still holds an item row, trashed rows included."""

    def __init__(self, household_id: int, household_name: str | None):
        super().__init__(f"library {household_id} holds items")
        self.household_id = household_id
        self.household_name = household_name


def _need_transaction(db) -> None:
    if not db.in_transaction:
        raise RuntimeError(
            "membership writes must run inside the caller's BEGIN IMMEDIATE (G18, D19)"
        )


def role_of(db, household_id: int, user_id: int) -> str | None:
    """The user's membership role in that library (`owner`, `member`,
    `viewer`), or None when they are not in it. Read on `db`, so a caller
    holding `BEGIN IMMEDIATE` reads it under its own lock."""
    row = db.execute(
        "SELECT role FROM household_members WHERE household_id = ? AND user_id = ?",
        (household_id, user_id),
    ).fetchone()
    return row[0] if row else None


def is_current_member_library(db, posted: str) -> bool:
    """Does `posted`, the library id a form was drawn for, name this
    connection's library, and is the actor (the signed-in person, even while
    they read as a managed reader) still a member of it?

    For a write keyed by library and reader, which has no scoped row to miss
    (G226). The request resolved the membership before it waited for the write
    lock, so it is read again here, inside the caller's transaction (G18). The
    ids are compared as text: a blank or odd value is a mismatch, not an
    error. With no user in scope no row matches, so the answer is False.
    """
    _need_transaction(db)
    household_id = household.scope_id(db)
    return (
        posted == str(household_id)
        and role_of(db, household_id, household.actor(db)) is not None
    )


def actor_is_member(db) -> bool:
    """Is the signed-in person still a member of this connection's library?

    For a write that belongs to a person in a library, such as a read, a
    rating or a journal entry. The request resolved the membership before it
    waited for the write lock, so it is read again here, inside the caller's
    transaction (G18). The person is the actor: the guardian while they read
    as a managed reader (G274). With nobody signed in the answer is False.

    Raises `UserGone` for a deleted account, whose membership went with it, so
    it answers as an expired session (G210). Call it before the item is read:
    a lost membership can also hide the item.
    """
    _need_transaction(db)
    actor_id = household.actor(db)
    if actor_id is None:
        return False
    live_user.require_live_user(db, actor_id)
    return role_of(db, household.scope_id(db), actor_id) is not None


def actor_may_edit(db) -> bool:
    """`actor_is_member`, and the person still is an owner or member there, not a viewer.

    For a write behind `require_role("editor")`: the role can be lowered while
    the request waits for the write lock.
    """
    return actor_is_member(db) and role_of(
        db, household.scope_id(db), household.actor(db)) in ("owner", "member")


def _is_managed(db, user_id: int) -> bool:
    """Is the user a managed reader? Read on `db`, so a caller holding
    `BEGIN IMMEDIATE` reads it under its own lock (G18)."""
    row = db.execute("SELECT managed FROM users WHERE id = ?", (user_id,)).fetchone()
    return bool(row and row[0])


def _member_role(db, household_id: int, user_id: int) -> str | None:
    """`role_of` for the member-management writes: a managed reader is never
    listed as a member (design §5), so these answer as for an unknown id."""
    if _is_managed(db, user_id):
        return None
    return role_of(db, household_id, user_id)


def _owner_count(db, household_id: int) -> int:
    return db.execute(
        "SELECT COUNT(*) FROM household_members WHERE household_id = ? AND role = 'owner'",
        (household_id,),
    ).fetchone()[0]


def _household_name(db, household_id: int) -> str | None:
    row = db.execute("SELECT name FROM households WHERE id = ?", (household_id,)).fetchone()
    return row[0] if row else None


def _guard_last_owner(db, household_id: int, user_id: int) -> None:
    if role_of(db, household_id, user_id) == "owner" and _owner_count(db, household_id) <= 1:
        raise LastOwner(household_id, _household_name(db, household_id))


def members(db, household_id: int) -> list[dict]:
    """The library's members, owners first, then by name. A managed reader is
    not a member and is left out (design §5)."""
    rows = db.execute(
        "SELECT u.id, u.username, u.display_name, m.role, m.created_at, m.can_see_wishlist "
        "FROM household_members m JOIN users u ON u.id = m.user_id "
        "WHERE m.household_id = ? AND u.managed = 0 "
        "ORDER BY CASE m.role WHEN 'owner' THEN 0 WHEN 'member' THEN 1 ELSE 2 END, "
        "u.username COLLATE NOCASE",
        (household_id,),
    ).fetchall()
    return [
        {"id": r[0], "username": r[1], "display_name": r[2] or r[1], "role": r[3], "since": r[4],
         # The flag means something only for a viewer (decision 9).
         "can_see_wishlist": bool(r[5]) and r[3] == "viewer"}
        for r in rows
    ]


def sync_legacy_role(db, user_id: int) -> None:
    """Mirror the lowest membership's gate word into `users.role` (D6)."""
    row = db.execute(
        "SELECT role FROM household_members WHERE user_id = ? ORDER BY household_id LIMIT 1",
        (user_id,),
    ).fetchone()
    gate = MEMBER_TO_GATE[row[0]] if row else "viewer"
    db.execute(
        "UPDATE users SET role = ?, updated_at = datetime('now') WHERE id = ? AND role != ?",
        (gate, user_id, gate),
    )


def add_member(db, household_id: int, user_id: int, role: str) -> None:
    _need_transaction(db)
    if role not in ROLES:
        raise ValueError(f"unknown library role: {role!r}")
    if role_of(db, household_id, user_id) is not None:
        raise AlreadyMember(f"user {user_id} is already in library {household_id}")
    # A managed reader belongs to one library only.
    if _is_managed(db, user_id) and db.execute(
        "SELECT 1 FROM household_members WHERE user_id = ? LIMIT 1", (user_id,)
    ).fetchone() is not None:
        raise ManagedUser(f"user {user_id} is a managed reader already in a library")
    db.execute(
        "INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, ?)",
        (household_id, user_id, role),
    )
    sync_legacy_role(db, user_id)


def set_role(db, household_id: int, user_id: int, role: str) -> None:
    _need_transaction(db)
    if role not in ROLES:
        raise ValueError(f"unknown library role: {role!r}")
    current = _member_role(db, household_id, user_id)
    if current is None:
        raise NotAMember(f"user {user_id} is not in library {household_id}")
    if current == role:
        return
    if current == "owner":
        _guard_last_owner(db, household_id, user_id)
    # A change away from viewer clears the gift-ideas flag, so a person made a
    # viewer again later does not silently regain it (gift wishlists design,
    # § Schema). The unchanged-role return above keeps a viewer's flag.
    db.execute(
        "UPDATE household_members SET role = ?, "
        "can_see_wishlist = CASE WHEN ? = 'viewer' THEN can_see_wishlist ELSE 0 END "
        "WHERE household_id = ? AND user_id = ?",
        (role, role, household_id, user_id),
    )
    sync_legacy_role(db, user_id)


def set_wishlist_access(db, household_id: int, user_id: int, on: bool) -> None:
    """Allow or stop a viewer seeing the library's gift ideas.

    Only a viewer can hold the flag. Revoking it never touches their claims:
    they stay, hidden from everyone until the flag returns (design § Granting).
    """
    _need_transaction(db)
    current = _member_role(db, household_id, user_id)
    if current is None:
        raise NotAMember(f"user {user_id} is not in library {household_id}")
    if current != "viewer":
        raise NotAViewer(f"user {user_id} is a {current} of library {household_id}")
    db.execute(
        "UPDATE household_members SET can_see_wishlist = ? "
        "WHERE household_id = ? AND user_id = ? AND role = 'viewer'",
        (int(bool(on)), household_id, user_id),
    )


def can_see_wishlist(db, household_id: int, user_id: int) -> bool:
    """Is the user a viewer of that library who may see its gift ideas?"""
    return db.execute(
        "SELECT 1 FROM household_members WHERE household_id = ? AND user_id = ? "
        "AND role = 'viewer' AND can_see_wishlist = 1",
        (household_id, user_id),
    ).fetchone() is not None


def set_share_finished(db, household_id: int, user_id: int, on: bool) -> None:
    """Let one library's owners and members see what `user_id` has finished,
    or stop. The person's own choice: the only caller passes the signed-in
    user, and no route sets it for someone else. Any role may share. A managed
    reader has no sign-in to choose with, so they are refused as a stranger is.
    """
    _need_transaction(db)
    if _member_role(db, household_id, user_id) is None:
        raise NotAMember(f"user {user_id} is not in library {household_id}")
    db.execute(
        "UPDATE household_members SET share_finished = ? "
        "WHERE household_id = ? AND user_id = ?",
        (int(bool(on)), household_id, user_id),
    )


def share_finished_in(db, user_id: int) -> set[int]:
    """The libraries where the user shares what they have finished."""
    return {r[0] for r in db.execute(
        "SELECT household_id FROM household_members WHERE user_id = ? AND share_finished = 1",
        (user_id,),
    )}


def finished_by(db, item_id: int) -> list[str]:
    """Names of the people who finished an item and chose to share that.

    `finished_by_live` holds the whole rule. Nothing here may say who is
    missing: a name left out can mean "not finished" or "not shared"."""
    return [r[0] for r in db.execute(
        "SELECT COALESCE(NULLIF(u.display_name, ''), u.username) AS name "
        "FROM finished_by_live f JOIN users u ON u.id = f.user_id "
        "WHERE f.item_id = ? ORDER BY name COLLATE NOCASE, u.id",
        (item_id,),
    )]


def remove_member(db, household_id: int, user_id: int) -> None:
    """Remove (or, for oneself, leave) a library. The last owner cannot go.

    The person's guardian rows for that library go with the membership
    (managed readers, design §2): a reader whose last guardian leaves is
    left with none, for an owner to adopt or delete. `household_id` is the
    parameter, not the scope: leaving runs for a library other than the
    active one (`libraries.leave_library`).
    """
    _need_transaction(db)
    if _member_role(db, household_id, user_id) is None:
        raise NotAMember(f"user {user_id} is not in library {household_id}")
    _guard_last_owner(db, household_id, user_id)
    db.execute(
        "DELETE FROM household_members WHERE household_id = ? AND user_id = ?",
        (household_id, user_id),
    )
    db.execute(
        "DELETE FROM reader_guardians WHERE guardian_id = ? AND household_id = ?",
        (user_id, household_id),
    )
    sync_legacy_role(db, user_id)


def create_household(db, name: str) -> int:
    _need_transaction(db)
    return db.execute(
        "INSERT INTO households (name) VALUES (?) RETURNING id", (name,)
    ).fetchone()[0]


def rename_household(db, household_id: int, name: str) -> None:
    db.execute(
        "UPDATE households SET name = ?, updated_at = datetime('now') WHERE id = ?",
        (name, household_id),
    )


# Tenant tables `delete_household` does not sweep. `items` only: the HasItems
# refusal proves the library holds no item row, so a sweep of it would delete
# nothing, and a computed `DELETE FROM items` would be a fourth item delete
# that tests/test_item_write.py's regex could not see.
_NOT_SWEPT = frozenset({"items"})


def tenant_tables(db) -> list[str]:
    """Every table `delete_household` sweeps, read from the live schema.

    A table qualifies when it has a `household_id` column and no foreign key
    from that column (the tables with one, such as `household_members`, go by
    `ON DELETE CASCADE` with the `households` row). Less `_NOT_SWEPT`; sorted.
    """
    names = [r[0] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND substr(name, 1, 7) != 'sqlite_' "
        "ORDER BY name"
    ).fetchall()]
    swept = []
    for name in names:
        if name in _NOT_SWEPT:
            continue
        has_column = db.execute(
            "SELECT 1 FROM pragma_table_info(?) WHERE name = 'household_id'", (name,)
        ).fetchone()
        has_key = db.execute(
            "SELECT 1 FROM pragma_foreign_key_list(?) WHERE \"from\" = 'household_id'", (name,)
        ).fetchone()
        if has_column and not has_key:
            swept.append(name)
    return swept


def delete_household(db, household_id: int) -> None:
    """Delete an empty library and every row it owns.

    The caller encloses `get_db()` in `household_scope(household_id)` (G174)
    and opens with `BEGIN IMMEDIATE` (G18), so every guard reads under the
    write lock. Refusals, in order: `NoSuchLibrary`, `FirstLibrary`,
    `HasMembers`, `HasItems` (a trashed item counts; Trash is restorable).
    Each raises before any write.
    """
    _need_transaction(db)
    if household.scope_id(db) != household_id:
        raise RuntimeError(
            f"delete_household({household_id}) needs a connection scoped to that "
            "library: enclose get_db() in household_scope(id) (G174)"
        )
    row = db.execute("SELECT name FROM households WHERE id = ?", (household_id,)).fetchone()
    if row is None:
        raise NoSuchLibrary(f"no library {household_id}")
    name = row[0]
    if household_id == 1:
        raise FirstLibrary("library 1 cannot be deleted")
    if db.execute(
        "SELECT 1 FROM household_members WHERE household_id = ? LIMIT 1", (household_id,)
    ).fetchone() is not None:
        raise HasMembers(household_id, name)
    # Physical `items`, not `items_live`: a trashed item is still this
    # library's data, and the view hides it.
    if db.execute(
        "SELECT 1 FROM items WHERE household_id = (SELECT household_id FROM temp._scope) LIMIT 1"
    ).fetchone() is not None:
        raise HasItems(household_id, name)
    # Checked once, at commit: lets the set delete of `locations` remove a
    # parent before its child. Resets itself when the transaction ends.
    db.execute("PRAGMA defer_foreign_keys = ON")
    for table in tenant_tables(db):
        db.execute(
            f"DELETE FROM {_ident(table)} "
            "WHERE household_id = (SELECT household_id FROM temp._scope)"
        )
    db.execute("DELETE FROM households WHERE id = (SELECT household_id FROM temp._scope)")


def _server_admin_count(db) -> int:
    return db.execute("SELECT COUNT(*) FROM users WHERE is_server_admin = 1").fetchone()[0]


def set_server_admin(db, user_id: int, flag: bool) -> bool:
    """Set the server-admin flag. Returns whether the row changed.

    A request that matches the stored flag writes nothing and returns False,
    so the caller can skip ending the account's sessions for a no-op.
    """
    _need_transaction(db)
    row = db.execute(
        "SELECT is_server_admin, managed FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if row is None:
        raise NotAMember(f"no user {user_id}")
    if row[1]:
        raise ManagedUser(f"user {user_id} is a managed reader")
    if bool(row[0]) == bool(flag):
        return False
    if not flag and _server_admin_count(db) <= 1:
        raise LastServerAdmin("the server would have no server admin")
    db.execute(
        "UPDATE users SET is_server_admin = ?, updated_at = datetime('now') WHERE id = ?",
        (int(bool(flag)), user_id),
    )
    return True


def delete_user(db, user_id: int, *, high_water_key: str) -> None:
    """Delete an account: a removal from every library it is in (D20).

    The server-admin guard is checked first, so the refusal for the last
    admin keeps its existing message. The token-version high-water mark is
    written in the same transaction, so a restore still outranks this user's
    sessions after the row is gone.
    """
    _need_transaction(db)
    row = db.execute(
        "SELECT is_server_admin, token_version FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if row is None:
        raise NotAMember(f"no user {user_id}")
    if row[0] and _server_admin_count(db) <= 1:
        raise LastServerAdmin("the server would have no server admin")
    for (household_id,) in db.execute(
        "SELECT household_id FROM household_members WHERE user_id = ? AND role = 'owner' "
        "ORDER BY household_id",
        (user_id,),
    ).fetchall():
        if _owner_count(db, household_id) <= 1:
            raise LastOwner(household_id, _household_name(db, household_id))
    db.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
        "value = MAX(CAST(value AS INTEGER), CAST(excluded.value AS INTEGER))",
        (high_water_key, str(row[1])),
    )
    db.execute("DELETE FROM users WHERE id = ?", (user_id,))
