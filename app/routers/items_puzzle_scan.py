"""A barcode scanned with the media type set to Jigsaw Puzzle (#339).

Entered from `items_common._scan_upc` after its barcode-only duplicate check.
A puzzle has no metadata source. The one thing asked is the UPC Item DB name
every other product scan asks for, which often carries the brand and the piece
count too. A name files the puzzle through `items_film_scan.file_film`, which
holds the duplicate check, the check card (#340) and the insert; no name gives
the add-by-hand card with the barcode in it.

The pick is never second-guessed, as for a board game: "Super Mario 500 Piece
Puzzle, Nintendo" names a platform, and detection would call it a video game.
Auto never comes here, because no barcode says "puzzle".
"""

import httpx
from fastapi import Request

from app import i18n
from app.config import HTTP_TIMEOUT
from app.routers import items_common, items_film_scan, items_scan_modes
from app.services import puzzles, scan_outcome, upcitemdb
from app.services import upc as upc_svc

MEDIA_TYPE = "puzzle"


async def route_scan(request: Request, templates, upc_norm: str, media_type: str | None,
                     location_id: int | None, mode: str):
    """The card for a picked Jigsaw Puzzle, or `None` for any other pick."""
    if media_type != MEDIA_TYPE:
        return None
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await upcitemdb.lookup(upc_norm, client)
    if scan_outcome.enrich_status(result) == "offline":
        return items_common._upc_lookup_error(request, templates, upc_norm, MEDIA_TYPE, mode, result)
    product = result.payload or {}
    title = " ".join((product.get("title") or "").split())
    if not title:
        in_trash = items_scan_modes.unnamed_in_trash(request, templates, upc_norm, MEDIA_TYPE, mode)
        if in_trash is not None:
            return in_trash
        state = scan_outcome.not_found_status(result)
        items_common._log_scan(upc_norm, MEDIA_TYPE, "error" if state == "unavailable" else "not_found", mode=mode)
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "not_found", "isbn": upc_norm, "media_type": MEDIA_TYPE,
             "message": i18n.gettext("Not found — add manually below"), "preview_cover": None,
             "enrich_status": state, "enrich_provider": scan_outcome.provider_label(result),
             "locations": items_common._manual_form_locations()},
        )
    metadata = {"title": title, "publisher": (product.get("brand") or "").strip() or None,
                "piece_count": puzzles.from_title(title)}
    return await items_film_scan.file_film(
        request, templates, metadata=metadata, source="upc", media_type=MEDIA_TYPE,
        upc_norm=upc_norm, upc_key=upc_svc.normalize_upc(upc_norm), location_id=location_id,
        mode=mode, enrich_status=None, enrich_provider=None)
