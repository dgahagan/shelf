"""RomM configuration, platform selection, sync and cover ingestion.

RomM is a digital availability provider.  A synced game therefore remains a
service-backed catalogue row and is never inferred to be the same object as a
physical cartridge/disc by title/platform similarity.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Awaitable, Callable
from urllib.parse import urljoin, urlsplit

import httpx

from app import i18n
from app.config import HTTP_TIMEOUT
from app.crypto import decrypt_value, encrypt_value, get_encryption_key
from app.database import get_db
from app.services import cover_fill, covers, outbound, romm_client, romm_records, stored_credential, url_origin

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str, str], Awaitable[None]]


def clean_url(value: str | None) -> str:
    text = str(value or "").strip().rstrip("/")
    if not text:
        return ""
    try:
        parsed = urlsplit(text)
        parsed.port  # raises on a bad port
    except ValueError:
        raise romm_client.RomMError(i18n.gettext("RomM URL is invalid")) from None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise romm_client.RomMError(i18n.gettext("RomM URL must use http:// or https://"))
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise romm_client.RomMError(i18n.gettext("RomM URL is invalid"))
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
        url = _read(db, "romm_url")
        public_url = _read(db, "romm_public_url")
        token = _read_secret(db, "romm_token")
        try:
            excluded_raw = json.loads(_read(db, "romm_excluded_platforms") or "[]")
        except (json.JSONDecodeError, TypeError):
            excluded_raw = []
    excluded = {
        str(value) for value in excluded_raw
        if isinstance(value, (str, int)) and str(value).strip()
    } if isinstance(excluded_raw, list) else set()
    return {
        "url": url,
        "public_url": public_url,
        "token": token,
        "token_saved": bool(token),
        "excluded": excluded,
    }


def save_configuration(
    *,
    url: str,
    public_url: str = "",
    token: str = "",
    clear_token: bool = False,
) -> None:
    clean_server = clean_url(url)
    clean_public = clean_url(public_url) if public_url else ""
    typed = token.strip()
    with get_db() as db:
        # The check and the writes share one lock, so a rival save cannot put a
        # credential in between them (G18). The raw row answers "is one
        # stored": decrypting here could log under the lock (G3).
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        if stored_credential.save_would_move(
            clean_server, _read(db, "romm_url"),
            stored=bool(_read(db, "romm_token")), typed=bool(typed), cleared=clear_token,
        ):
            raise romm_client.RomMError(i18n.gettext(
                'Changing the address needs the token again. Enter it, or tick '
                '"Remove saved token". Nothing was saved.'
            ))
        _write(db, "romm_url", clean_server)
        _write(db, "romm_public_url", clean_public)
        _write_secret(db, "romm_token", typed, clear=clear_token)


def save_platform_selection(rows: list[dict[str, Any]]) -> None:
    excluded: list[str] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise romm_client.RomMError(i18n.gettext("Invalid RomM platform selection"))
        platform_id = str(row.get("id") or "").strip()
        included = row.get("included")
        if not platform_id or platform_id in seen or not isinstance(included, bool):
            raise romm_client.RomMError(i18n.gettext("Invalid RomM platform selection"))
        seen.add(platform_id)
        if not included:
            excluded.append(platform_id)
    with get_db() as db:
        _write(db, "romm_excluded_platforms", json.dumps(sorted(excluded)))


async def discover_platforms(
    *, url: str | None = None, token: str | None = None
) -> list[dict[str, Any]]:
    config = configuration()
    sent = clean_url(url)
    typed = str(token or "").strip()
    server = sent or clean_url(config["url"])
    auth = typed or str(config["token"] or "").strip()
    if not server or not auth:
        raise romm_client.RomMError(i18n.gettext("RomM URL and API token are required"))
    if not typed:
        if not stored_credential.may_use_stored(sent, config["url"]):
            raise romm_client.RomMError(i18n.gettext(
                "The saved token is only used with the saved address. "
                "Enter the token to test a different one."
            ))
        # The stored address itself, not the caller's spelling of it.
        server = clean_url(config["url"])
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        platforms = await romm_client.fetch_platforms(client, server, auth)
    return [
        {**row, "included": row["id"] not in config["excluded"]}
        for row in platforms
    ]


def _cover_target(server: str, cover_url: str | None) -> str | None:
    raw = str(cover_url or "").strip()
    if not raw:
        return None
    try:
        target = urljoin(server + "/", raw)
    except ValueError:
        return None
    # RomM may return either an absolute cached-resource URL or a relative
    # asset path.  Never let provider metadata turn the sync into an arbitrary
    # URL fetch.  The token goes with this request, so the target must have
    # the server's own origin: scheme and port count as well as host.
    target_origin = url_origin.origin(target)
    if target_origin is None or target_origin != url_origin.origin(server):
        return None
    return target


async def _ingest_cover(
    client: httpx.AsyncClient,
    server: str,
    token: str,
    item_id: int,
    cover_url: str | None,
) -> bool:
    seen = cover_fill.read(item_id)
    if seen is None or seen["cover_path"]:
        return False
    target = _cover_target(server, cover_url)
    if not target:
        return False
    try:
        response, body = await outbound.fetch_capped(
            client,
            target,
            max_bytes=covers.MAX_COVER_SIZE,
            retries=0,
            headers={"Authorization": f"Bearer {token}"},
        )
    except httpx.HTTPError:
        return False
    if response.status_code != 200 or body is None:
        return False
    return cover_fill.attach(seen, body, same=("media_type",), touch=True,
                             min_size=covers.MIN_COVER_SIZE) is not None


async def sync(on_progress: ProgressCallback | None = None) -> dict[str, int]:
    config = configuration()
    server = clean_url(config["url"])
    token = str(config["token"] or "").strip()
    if not server or not token:
        raise romm_client.RomMError(i18n.gettext("RomM URL and API token are required"))

    stats = {"created": 0, "updated": 0, "skipped": 0, "in_trash": 0, "errors": 0}
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        platforms = await romm_client.fetch_platforms(client, server, token)
        selected = [row for row in platforms if row["id"] not in config["excluded"]]
        total = sum(
            row["rom_count"] for row in selected
            if isinstance(row.get("rom_count"), int) and row["rom_count"] >= 0
        )
        current = 0
        for platform in selected:
            try:
                async for candidate in romm_client.iter_rom_candidates(
                    client, server, token, platform
                ):
                    current += 1
                    title = str(candidate.get("title") or i18n.gettext("RomM game"))
                    try:
                        with get_db() as db:
                            result = romm_records.persist_candidate(db, candidate)
                        action = result["action"]
                        stats[action if action in stats else "updated"] += 1
                        # No cover for a candidate left in Trash (G85) —
                        # same reasoning as komga_sync.
                        if action != "in_trash":
                            await _ingest_cover(
                                client, server, token, result["item_id"], candidate.get("cover_url")
                            )
                        status = action
                    except (romm_records.RomMPersistenceError, ValueError):
                        logger.warning("Skipping unsafe RomM candidate %r", candidate.get("romm_id"), exc_info=True)
                        stats["skipped"] += 1
                        status = "skipped"
                    except Exception:
                        logger.exception("Failed to persist RomM candidate %r", candidate.get("romm_id"))
                        stats["errors"] += 1
                        status = "error"
                    if on_progress is not None:
                        await on_progress(current, total, title, status)
            except romm_client.RomMError:
                logger.exception("Could not read RomM platform %s", platform["id"])
                stats["errors"] += 1
    return stats


def item_urls(db, item_ids) -> dict[int, str]:
    """Browser link for each item's first RomM holding, in one read.

    Reads only the saved addresses (no token). A missing or malformed
    address gives no link; an invalid public address does not fall back to
    the server address.
    """
    try:
        server = clean_url(_read(db, "romm_url"))
        public = clean_url(_read(db, "romm_public_url"))
    except romm_client.RomMError:
        return {}
    if not server:
        return {}
    urls: dict[int, str] = {}
    for item_id, records in romm_records.records_for_items(db, item_ids).items():
        try:
            urls[item_id] = romm_client.browser_rom_url(
                server, records[0]["romm_id"], public_url=public or None
            )
        except romm_client.RomMError:
            continue
    return urls


def item_action(item_id: int) -> str | None:
    with get_db() as db:
        return item_urls(db, [item_id]).get(item_id)
