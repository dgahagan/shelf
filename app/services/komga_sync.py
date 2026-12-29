"""Komga configuration, library selection, sync and cover ingestion.

This is the integration boundary between the provider-normalisation helpers and
Shelf persistence.  It deliberately treats Komga as a digital holding: a sync
never assigns a physical location, and an existing physical Comic/Manga item is
only adopted through the strong ISBN identity rules in ``komga_records``.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlsplit

import httpx

from app import i18n
from app.config import HTTP_TIMEOUT
from app.crypto import decrypt_value, encrypt_value, get_encryption_key
from app.database import get_db
from app.services import cover_fill, covers, komga_books, komga_libraries, komga_records, outbound, stored_credential

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str, str], Awaitable[None]]


def clean_url(value: str | None) -> str:
    """Validate an admin-configured Komga HTTP(S) root and strip a trailing slash."""
    text = str(value or "").strip().rstrip("/")
    if not text:
        return ""
    try:
        parsed = urlsplit(text)
        parsed.port  # raises on a bad port
    except ValueError:
        raise komga_libraries.KomgaError(i18n.gettext("Komga URL is invalid")) from None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise komga_libraries.KomgaError(i18n.gettext("Komga URL must use http:// or https://"))
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise komga_libraries.KomgaError(i18n.gettext("Komga URL is invalid"))
    return text


def _read(db, key: str) -> str:
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return str(row["value"] or "") if row else ""


def _write(db, key: str, value: str) -> None:
    db.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def _read_secret(db, key: str) -> str:
    raw = _read(db, key)
    if not raw:
        return ""
    return decrypt_value(raw, get_encryption_key(), key_name=key)


def _write_secret(db, key: str, value: str, *, clear: bool = False) -> None:
    if clear:
        _write(db, key, "")
    elif value:
        _write(db, key, encrypt_value(value, get_encryption_key()))


def configuration() -> dict[str, Any]:
    with get_db() as db:
        url = _read(db, "komga_url")
        public_url = _read(db, "komga_public_url")
        api_key = _read_secret(db, "komga_api_key")
        kinds = komga_libraries.parse_library_kinds(_read(db, "komga_library_kinds"))
        try:
            excluded_raw = json.loads(_read(db, "komga_excluded_libraries") or "[]")
        except (json.JSONDecodeError, TypeError):
            excluded_raw = []
    excluded = {
        str(value) for value in excluded_raw
        if isinstance(value, (str, int)) and str(value).strip()
    } if isinstance(excluded_raw, list) else set()
    return {
        "url": url,
        "public_url": public_url,
        "api_key": api_key,
        "api_key_saved": bool(api_key),
        "kinds": kinds,
        "excluded": excluded,
    }


def save_configuration(
    *,
    url: str,
    public_url: str = "",
    api_key: str = "",
    clear_api_key: bool = False,
) -> None:
    clean_server = clean_url(url)
    clean_public = clean_url(public_url) if public_url else ""
    typed = api_key.strip()
    with get_db() as db:
        # The check and the writes share one lock, so a rival save cannot put a
        # credential in between them (G18). The raw row answers "is one
        # stored": decrypting here could log under the lock (G3).
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        if stored_credential.save_would_move(
            clean_server, _read(db, "komga_url"),
            stored=bool(_read(db, "komga_api_key")), typed=bool(typed), cleared=clear_api_key,
        ):
            raise komga_libraries.KomgaError(i18n.gettext(
                'Changing the address needs the API key again. Enter it, or tick '
                '"Remove saved API key". Nothing was saved.'
            ))
        _write(db, "komga_url", clean_server)
        _write(db, "komga_public_url", clean_public)
        _write_secret(db, "komga_api_key", typed, clear=clear_api_key)


def save_library_selection(rows: list[dict[str, Any]]) -> None:
    kinds: dict[str, str] = {}
    excluded: list[str] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise komga_libraries.KomgaError(i18n.gettext("Invalid Komga library selection"))
        library_id = str(row.get("id") or "").strip()
        kind = str(row.get("kind") or "").strip().casefold()
        included = row.get("included")
        if not library_id or library_id in seen or kind not in komga_libraries.LIBRARY_KINDS:
            raise komga_libraries.KomgaError(i18n.gettext("Invalid Komga library selection"))
        if not isinstance(included, bool):
            raise komga_libraries.KomgaError(i18n.gettext("Invalid Komga library selection"))
        seen.add(library_id)
        kinds[library_id] = kind
        if not included:
            excluded.append(library_id)
    with get_db() as db:
        _write(db, "komga_library_kinds", komga_libraries.dump_library_kinds(kinds))
        _write(db, "komga_excluded_libraries", json.dumps(sorted(excluded)))


async def discover_libraries(
    *, url: str | None = None, api_key: str | None = None
) -> list[dict[str, Any]]:
    config = configuration()
    sent = clean_url(url)
    typed = str(api_key or "").strip()
    server = sent or clean_url(config["url"])
    key = typed or str(config["api_key"] or "").strip()
    if not server or not key:
        raise komga_libraries.KomgaError(i18n.gettext("Komga URL and API key are required"))
    if not typed:
        if not stored_credential.may_use_stored(sent, config["url"]):
            raise komga_libraries.KomgaError(i18n.gettext(
                "The saved API key is only used with the saved address. "
                "Enter the API key to test a different one."
            ))
        # The stored address itself, not the caller's spelling of it.
        server = clean_url(config["url"])
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        libraries = await komga_libraries.fetch_libraries(
            client, server, key, configured=config["kinds"]
        )
    excluded = config["excluded"]
    return [
        {**row, "included": row["id"] not in excluded}
        for row in libraries
    ]


async def _ingest_cover(
    client: httpx.AsyncClient,
    server: str,
    api_key: str,
    item_id: int,
    komga_id: str,
) -> bool:
    seen = cover_fill.read(item_id)
    if seen is None or seen["cover_path"]:
        return False
    try:
        response, body = await outbound.fetch_capped(
            client,
            f"{server}/api/v1/books/{quote(str(komga_id), safe='')}/thumbnail",
            max_bytes=covers.MAX_COVER_SIZE,
            retries=0,
            headers=komga_libraries._headers(api_key),
        )
    except httpx.HTTPError:
        return False
    if response.status_code != 200 or body is None:
        return False
    return cover_fill.attach(seen, body, same=("media_type",), touch=True,
                             min_size=covers.MIN_COVER_SIZE) is not None


async def sync(on_progress: ProgressCallback | None = None) -> dict[str, int]:
    """Synchronise all included Komga libraries into Shelf."""
    config = configuration()
    server = clean_url(config["url"])
    key = str(config["api_key"] or "").strip()
    if not server or not key:
        raise komga_libraries.KomgaError(i18n.gettext("Komga URL and API key are required"))

    stats = {"created": 0, "adopted": 0, "updated": 0, "skipped": 0,
             "in_trash": 0, "errors": 0}
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        libraries = await komga_libraries.fetch_libraries(
            client, server, key, configured=config["kinds"]
        )
        selected = [row for row in libraries if row["id"] not in config["excluded"]]

        batches: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
        for library in selected:
            try:
                candidates = await komga_books.fetch_library_candidates(
                    client,
                    server,
                    key,
                    library_id=library["id"],
                    kind=library["kind"],
                )
                batches.append((library, candidates))
            except komga_libraries.KomgaError:
                logger.exception("Could not read Komga library %s", library["id"])
                stats["errors"] += 1

        total = sum(len(candidates) for _, candidates in batches)
        current = 0
        for _library, candidates in batches:
            for candidate in candidates:
                current += 1
                title = str(candidate.get("title") or i18n.gettext("Komga item"))
                try:
                    with get_db() as db:
                        result = komga_records.persist_candidate(db, candidate)
                    action = result["action"]
                    if action in stats:
                        stats[action] += 1
                    else:
                        stats["updated"] += 1
                    # A candidate left in Trash gets no cover either: the
                    # skip must land before the item's first write (G85),
                    # and a cover is a write to the row the sync is meant to
                    # leave exactly as the user left it.
                    if action != "in_trash":
                        await _ingest_cover(
                            client, server, key, result["item_id"], candidate["komga_id"]
                        )
                    status = action
                except (komga_records.KomgaPersistenceError, ValueError):
                    logger.warning("Skipping unsafe Komga candidate %r", candidate.get("komga_id"), exc_info=True)
                    stats["skipped"] += 1
                    status = "skipped"
                except Exception:
                    logger.exception("Failed to persist Komga candidate %r", candidate.get("komga_id"))
                    stats["errors"] += 1
                    status = "error"
                if on_progress is not None:
                    await on_progress(current, total, title, status)
    return stats


def item_urls(db, item_ids) -> dict[int, str]:
    """Browser link for each item's first Komga holding, in one read.

    Reads only the saved addresses (no API key). A missing or malformed
    address gives no link; an invalid public address does not fall back to
    the server address.
    """
    try:
        server = clean_url(_read(db, "komga_url"))
        public = clean_url(_read(db, "komga_public_url"))
    except komga_libraries.KomgaError:
        return {}
    if not server:
        return {}
    urls: dict[int, str] = {}
    for item_id, records in komga_records.records_for_items(db, item_ids).items():
        try:
            urls[item_id] = komga_libraries.browser_book_url(
                server, records[0]["komga_id"], public_url=public or None
            )
        except komga_libraries.KomgaError:
            continue
    return urls


def item_action(item_id: int) -> str | None:
    with get_db() as db:
        return item_urls(db, [item_id]).get(item_id)
