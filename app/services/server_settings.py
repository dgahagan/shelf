"""Read and write the settings rows of a server the user runs (Komga, RomM, Kavita).

The reads and writes work on the caller's connection and in its transaction.
"""

from urllib.parse import urlsplit

from app.crypto import decrypt_value, encrypt_value, get_encryption_key


def read(db, key: str) -> str:
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return str(row["value"] or "") if row else ""


def write(db, key: str, value: str) -> None:
    db.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def read_secret(db, key: str) -> str:
    raw = read(db, key)
    if not raw:
        return ""
    return decrypt_value(raw, get_encryption_key(), key_name=key)


def write_secret(db, key: str, value: str, *, clear: bool = False) -> None:
    if clear:
        write(db, key, "")
    elif value:
        write(db, key, encrypt_value(value, get_encryption_key()))


def clean_url(value: str | None, error: type[Exception], *, invalid: str, scheme: str) -> str:
    """The address of such a server without a slash at the end, "" for a blank one.
    Raises `error` with one of the two texts. It blocks no address (G12)."""
    text = str(value or "").strip().rstrip("/")
    if not text:
        return ""
    try:
        parsed = urlsplit(text)
        parsed.port  # raises on a bad port
    except ValueError:
        raise error(invalid) from None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise error(scheme)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise error(invalid)
    return text
