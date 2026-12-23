"""Whether a read that was shared counts for its reader.

A shared read (`user_reads.shared = 1`) is one finish that several people
recorded together. It counts only for a reader who counts shared reads. That
choice is the `user_settings` row `count_shared_reads`, `1` or `0`, one per
person and not per library. With no row the default applies: yes for a managed
reader, no for anyone else.

`_counts_for` is the only place that spells the rule. `finishes` puts it in
every count through `counts_sql`, and `counts` asks the same expression, so
the switch and the numbers cannot disagree.

Every function takes the caller's open connection. Nothing here logs or
decrypts, so a caller may hold a write transaction (G3).
"""
from __future__ import annotations

from app import household
from app.services import user_settings

KEY = "count_shared_reads"


def _counts_for(user_sql: str) -> str:
    """SQL: does the user whose id is `user_sql` count shared reads?

    The CAST is needed: the setting is text and `managed` is an integer, and
    a COALESCE has no affinity, so without it a stored '1' never equals 1.
    """
    return (
        "(CAST(COALESCE("
        f"(SELECT cs.value FROM user_settings cs WHERE cs.user_id = {user_sql} "
        f"AND cs.key = '{KEY}'), "
        f"(SELECT cu.managed FROM users cu WHERE cu.id = {user_sql}), "
        "0) AS INTEGER) = 1)"
    )


def counts_sql(alias: str) -> str:
    """SQL: the read `alias` is not shared, or its reader counts shared reads."""
    return f"({alias}.shared = 0 OR {_counts_for(f'{alias}.user_id')})"


def counts(db) -> bool:
    """Does the reader in scope count shared reads? No reader answers False."""
    return bool(db.execute(f"SELECT {_counts_for(household.SCOPE_USER_SQL)}").fetchone()[0])


def set_counts(db, on: bool) -> None:
    """Store the choice of the reader in scope."""
    user_settings.put(db, household.scope_user(db), KEY, "1" if on else "0")


def any_shared(db) -> bool:
    """Has the reader in scope a shared read on a live item of this library?"""
    return db.execute(
        "SELECT EXISTS (SELECT 1 FROM user_reads_live r WHERE r.shared = 1)"
    ).fetchone()[0] == 1


def keep_counting(db, user_id: int) -> None:
    """Store "yes" for a user who has made no choice.

    For a managed reader who becomes an account: the default changes with
    `managed`, and their counts must not.
    """
    if not user_settings.raw(db, user_id, KEY):
        user_settings.put(db, user_id, KEY, "1")
