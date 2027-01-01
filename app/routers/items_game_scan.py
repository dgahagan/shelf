"""Video games: file the record a scanned barcode found.

The tail of `items_common._scan_upc_game`, once IGDB has answered: the
duplicate check under the write lock, the insert, the cover and the filed card.
It left `items_common.py`, which was at its size cap, so that a second caller can
file the same record: with **Check before adding** on, `scan_check` keeps the
arguments in a signed ticket and Add calls this function with them. So every
argument is a plain JSON value.

Like every item router, this module calls `items_common` through the module
object so tests can patch it. It declares no router.
"""

import sqlite3

import httpx
from fastapi import Request

from app import i18n
from app.config import HTTP_TIMEOUT
from app.database import get_db
from app.routers import items_common, scan_check
from app.services import covers, item_write, restore_report
from app.services import upc as upc_svc
from app.services.item_write import ItemValueError, insert_item


async def file_game(request: Request, templates, *, metadata: dict | None, fallback_title: str,
                    upc_norm: str, location_id: int | None, platform: str | None, mode: str,
                    enrich_status: str | None, detect_reason: str = "",
                    detect_overrode: bool = False):
    """Insert one video game under the write lock and render the scan card. A
    scan that asks first gets the check card instead, and nothing is written."""
    # Save item — IGDB metadata if found, else title-only under the barcode's
    # title field (F1: `upcitemdb.game_queries` puts it first)
    source = "igdb" if metadata else "upc"
    game_title = metadata["title"] if metadata else fallback_title

    upc_key = upc_svc.normalize_upc(upc_norm)
    if scan_check.active(request):
        found = metadata or {}
        return scan_check.answer(
            request, templates, filer="game",
            args={"metadata": metadata, "fallback_title": fallback_title, "upc_norm": upc_norm,
                  "platform": platform, "enrich_status": enrich_status,
                  "detect_reason": detect_reason, "detect_overrode": detect_overrode},
            shown={"title": game_title, "authors": found.get("developer"),
                   "publisher": found.get("publisher"), "publish_year": found.get("publish_year"),
                   "cover_url": scan_check.cover_address(found.get("cover_url")),
                   "media_type": "video_game", "code": upc_norm},
            find=lambda db: items_common._find_upc_row(db, upc_key, "video_game"),
            slot={"upc": upc_key, "media_type": "video_game"}, key={"upc": upc_key}, provider="IGDB")

    # `G18` — guard-then-write, exactly as on the film branch above: take the
    # write lock before the duplicate query so the check and the insert see one
    # state, and turn a lost race into the duplicate card rather than a 500.
    existing = None
    item_id = None
    value_error = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = items_common._find_upc_row(db, upc_key, "video_game")
        if existing is None:
            try:
                item_id = insert_item(
                    db,
                    title=game_title,
                    description=metadata.get("description") if metadata else None,
                    media_type="video_game",
                    publisher=metadata.get("publisher") if metadata else None,
                    publish_year=metadata.get("publish_year") if metadata else None,
                    series_name=metadata.get("series_name") if metadata else None,
                    platform=platform,
                    location_id=location_id,
                    upc=upc_key,
                    source=source,
                    owned=0 if mode == "wishlist" else 1,
                    wishlisted=(mode == "wishlist"),
                )
            except ItemValueError as e:  # unknown platform or stale location (#54)
                value_error = str(e)
            except sqlite3.IntegrityError:
                existing = items_common._find_upc_row(db, upc_key, "video_game")
                if existing is None:
                    raise
        promoted = bool(existing) and mode != "wishlist" and item_write.promote_wishlisted(db, existing["id"], location_id=location_id)

    # Outside the write transaction — _log_scan opens its own connection.
    if value_error:
        items_common._log_scan(upc_norm, "video_game", "error", None, mode)
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": upc_norm, "message": value_error},
        )
    if existing:
        return items_common._duplicate_card(request, templates, upc_norm, "video_game", existing, promoted, mode, upc=upc_key)

    # Download cover — skipped on a restored row that already has one, the
    # same rule as the film branch above.
    cover_path = None
    cover_url = metadata.get("cover_url") if metadata else None
    if cover_url and not restore_report.keeps_stored_cover(item_id):
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            cover_path = await covers._download_to_item(item_id, cover_url, client)
        if cover_path:
            with get_db() as db:
                covers.set_item_cover(db, item_id, cover_path, touch=False)

    status = restore_report.restored_status(item_id, "wishlisted" if mode == "wishlist" else "added")
    items_common._log_scan(upc_norm, "video_game", status, item_id, mode)

    resp = templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {
            "status": status, "isbn": upc_norm,
            **({"title": game_title,
                "authors": metadata.get("developer") if metadata else None,
                "cover_path": cover_path}
               if status != "restored" else restore_report.restored_card(item_id, mode)),
            "item_id": item_id,
            "source": source, "media_type_label": i18n.gettext("Video Game"), "media_type": "video_game",
            # T5 renders these; T4 only has to carry them.
            "detect_reason": detect_reason, "detect_overrode": detect_overrode,
            "enrich_status": enrich_status, "enrich_provider": "IGDB",
            "also_in": items_common._also_in(request, upc=upc_key),
        },
    )
    return resp
