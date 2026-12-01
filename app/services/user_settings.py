"""Per-user settings (Households 2b, D11): one row per (user, key).

Every function takes the caller's connection and never opens its own (G112).
Nothing here logs directly, but reading an encrypted key (`get`, `present`,
`effective_hardcover_token`) goes through `crypto.decrypt_value`, which warns
when a ciphertext no longer opens. So never read one while the connection
holds a write transaction (G3): commit the write first.

`hardcover_token` and `notify_url` are credentials: they are stored encrypted
with the same key and functions as the sensitive `settings` rows, from their
first save, so they need no migration. `crypto.SENSITIVE_KEYS` is not
extended — it describes `settings` rows, which `migrate_sensitive_settings`
scans. A blank value is a clear, and a clear deletes the row. A stored
credential that no longer decrypts (a replaced `encryption.key`) reads as not
set, so every caller treats it as absent.

The effective Hardcover token (D12): a user's own saved token wins.
Otherwise the instance token stands in for **the lowest-id server admin**
only, while that user has saved none. It never passes to a second admin.
"""

from __future__ import annotations

from app import crypto

ENCRYPTED_KEYS = frozenset({"hardcover_token", "notify_url"})


def get(db, user_id: int, key: str) -> str:
    """The user's value for `key`, decrypted; "" when it is not set."""
    row = db.execute(
        "SELECT value FROM user_settings WHERE user_id = ? AND key = ?", (user_id, key)
    ).fetchone()
    raw = row[0] if row else ""
    if not raw or key not in ENCRYPTED_KEYS:
        return raw
    if not crypto.is_fernet_token(raw):
        return ""  # always written encrypted, so anything else is not a credential
    return crypto.decrypt_value(raw, crypto.get_encryption_key(), key_name=f"user_settings.{key}")


def put(db, user_id: int, key: str, value: str) -> None:
    """Save `value` for the user, encrypting a credential. Blank clears."""
    value = (value or "").strip()
    if not value:
        clear(db, user_id, key)
        return
    if key in ENCRYPTED_KEYS:
        value = crypto.encrypt_value(value, crypto.get_encryption_key())
    db.execute(
        "INSERT INTO user_settings (user_id, key, value) VALUES (?, ?, ?) "
        "ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value",
        (user_id, key, value),
    )


def clear(db, user_id: int, key: str) -> None:
    """Delete the user's row for `key`."""
    db.execute("DELETE FROM user_settings WHERE user_id = ? AND key = ?", (user_id, key))


def present(db, user_id: int, key: str) -> bool:
    """True when the user has a usable value for `key`."""
    return bool(get(db, user_id, key))


def _stand_in_admin(db) -> int | None:
    """The one user the instance Hardcover token stands in for."""
    row = db.execute("SELECT MIN(id) FROM users WHERE is_server_admin = 1").fetchone()
    return row[0] if row else None


def effective_hardcover_token(db, user_id: int | None) -> str:
    """The token per-account Hardcover work uses for this user, or ""."""
    if user_id is None:
        return ""
    own = get(db, user_id, "hardcover_token")
    if own:
        return own
    if user_id != _stand_in_admin(db):
        return ""
    # get_setting, not get_all_settings: HARDCOVER_TOKEN with no row counts (G15).
    from app.database import get_setting
    return get_setting(db, "hardcover_token") or ""


def hardcover_sync_users(db) -> list[tuple[int, str]]:
    """Every user with an effective Hardcover token, in id order."""
    out = []
    for (uid,) in db.execute("SELECT id FROM users ORDER BY id").fetchall():
        token = effective_hardcover_token(db, uid)
        if token:
            out.append((uid, token))
    return out


def user_household_ids(db, user_id: int) -> list[int]:
    """The households the user belongs to, any role, in id order."""
    return [
        r[0]
        for r in db.execute(
            "SELECT household_id FROM household_members WHERE user_id = ? ORDER BY household_id",
            (user_id,),
        )
    ]
