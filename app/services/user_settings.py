"""Per-user settings (Households 2b, D11): one row per (user, key).

Every function takes the caller's connection and never opens its own (G112).
Nothing here logs directly, but reading an encrypted key (`get`, `present`,
`effective_hardcover_token`, `abs_key_for`) goes through `crypto.decrypt_value`, which warns
when a ciphertext no longer opens. So never read one while the connection
holds a write transaction (G3): commit the write first. `raw` decrypts nothing,
so it is safe there.

`hardcover_token`, `notify_url` and `abs_token` are credentials: they are stored encrypted
with the same key and functions as the sensitive `settings` rows, from their
first save, so they need no migration. `crypto.SENSITIVE_KEYS` is not
extended — it describes `settings` rows, which `migrate_sensitive_settings`
scans. A blank value is a clear, and a clear deletes the row. A stored
credential that no longer decrypts (a replaced `encryption.key`) reads as not
set, so every caller treats it as absent.

The effective Hardcover token (D12): a user's own saved token wins.
Otherwise the instance token stands in for **the lowest-id server admin**
only, while that user has saved none. It never passes to a second admin.

`abs_token` is the reader's own Audiobookshelf key, and `abs_token_url` the
server address it was saved for, stored plain. The two are written and cleared
together. `abs_key_for` is the one place that decides whether the key may be
used; the server's own `abs_token` setting never stands in for it.
"""

from __future__ import annotations

from app import crypto
from app.services import stored_credential

ENCRYPTED_KEYS = frozenset({"hardcover_token", "notify_url", "abs_token"})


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


def raw(db, user_id: int, key: str) -> str:
    """The stored text as it is, never decrypted; "" when there is no row.

    For asking "is this still the same saved value?" inside a write
    transaction, where a decrypt could log (G3).
    """
    row = db.execute(
        "SELECT value FROM user_settings WHERE user_id = ? AND key = ?", (user_id, key)
    ).fetchone()
    return row[0] if row else ""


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


def abs_key_for(db, user_id: int) -> tuple[str, str, str]:
    """Whether the user's own Audiobookshelf key may be used now: `(state, url, key)`.

    `no_server`: no Audiobookshelf address is saved. `no_key`: the user has no
    usable key. `address_changed`: the key was saved for another address, so it
    must not be sent to this one. `ready`: send `key` to `url`. The key is ""
    in every other state, so a caller cannot send one it should not.

    Three rows are read, so call it inside a read transaction
    (`db.execute("BEGIN")`): a save between two reads would pair one save's key
    with another's address. Never call it in a write transaction: it decrypts.
    """
    # get_setting, not get_all_settings: ABS_URL with no row counts (G15).
    from app.database import get_setting
    url = (get_setting(db, "abs_url") or "").strip()
    if not url:
        # Asked first: to `may_use_stored`, a blank address means "the stored one".
        return "no_server", "", ""
    key = get(db, user_id, "abs_token")
    if not key:
        return "no_key", url, ""
    if not stored_credential.may_use_stored(url, get(db, user_id, "abs_token_url")):
        return "address_changed", url, ""
    return "ready", url, key


def hardcover_sync_users(db) -> list[tuple[int, str]]:
    """Every user with an effective Hardcover token, in id order. A managed
    reader holds no connection, so the loop skips it."""
    out = []
    for (uid,) in db.execute("SELECT id FROM users WHERE managed = 0 ORDER BY id").fetchall():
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
