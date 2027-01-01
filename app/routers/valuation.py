import asyncio
import json
import logging

import httpx
from fastapi import APIRouter, Depends, Request
from starlette.responses import StreamingResponse

from app.row_ids import RowId
from app import household, i18n
from app.auth import require_role, require_server_admin
from app.features import require_feature
from app.config import HTTP_TIMEOUT, MEDIA_TYPES
from app.currency import format_money
from app.database import get_db, get_setting
from app.services import isbndb, sendable, tmdb

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")


async def _optional_test_key(request: Request) -> tuple[str | None, dict | None]:
    """Read an optional string key from a credential-test JSON body.

    Missing, null, or empty values preserve the masked-field fallback to the
    configured credential. A supplied value with the wrong JSON shape is a
    malformed request and must not silently test a different saved key.
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    if body is None:
        body = {}
    if not isinstance(body, dict):
        return None, {"ok": False, "message": i18n.gettext("Invalid request body")}

    raw_key = body.get("key")
    if raw_key is not None and not isinstance(raw_key, str):
        return None, {"ok": False, "message": i18n.gettext("Invalid request body")}
    return (raw_key or "").strip(), None


@router.post("/valuate/test-key")
async def test_isbndb_key(request: Request, _=Depends(require_server_admin())):
    """Test whether an ISBNdb API key is valid. Accepts key from POST body or falls back to DB."""
    api_key, request_error = await _optional_test_key(request)
    if request_error:
        return request_error

    if not api_key:
        with get_db() as db:
            api_key = get_setting(db, "isbndb_api_key") or ""

    if not api_key:
        return {"ok": False, "message": i18n.gettext("No key configured")}
    if why := sendable.problem(api_key):
        return {"ok": False, "message": why}

    # Use a well-known ISBN (The Odyssey, Penguin Classics) as the test probe
    test_isbn = "9780140449136"
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"https://api2.isbndb.com/book/{test_isbn}",
                headers={"Authorization": api_key},
                timeout=10,
            )
        if resp.status_code == 200:
            return {"ok": True, "message": i18n.gettext("Key is valid")}
        elif resp.status_code == 403:
            return {"ok": False, "message": i18n.gettext("Invalid or expired key")}
        else:
            return {"ok": False, "message": i18n.gettext("Unexpected response: HTTP %(code)s") % {"code": resp.status_code}}
    except Exception:
        return {"ok": False, "message": i18n.gettext("Connection failed — check network")}


@router.post("/tmdb/test-key")
async def test_tmdb_key(request: Request, _=Depends(require_server_admin())):
    """Test whether a TMDb API key is valid. Accepts key from POST body or falls back to DB."""
    api_key, request_error = await _optional_test_key(request)
    if request_error:
        return request_error

    if not api_key:
        # get_setting, not get_all_settings: the latter returns only keys that
        # have a settings row, so an install configured purely by TMDB_API_KEY
        # would report "No key configured" while real scans authenticate fine
        # (G15). Every credential read in this file now uses get_setting for
        # the same reason — the ISBNdb ones were reachable env-only from #39
        # onward, once the UI stopped gating them on a stored row.
        with get_db() as db:
            api_key = get_setting(db, "tmdb_api_key") or ""

    if not api_key:
        return {"ok": False, "message": i18n.gettext("No key configured")}

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        return await tmdb.test_key(api_key, client)


@router.post("/valuate/{item_id:int}")
async def valuate_item(item_id: RowId, _=Depends(require_role("admin")),
                       __=Depends(require_feature("valuation"))):
    """Look up price for a single item."""
    with get_db() as db:
        item = db.execute("SELECT isbn FROM items_live WHERE id = ?", (item_id,)).fetchone()
        api_key = get_setting(db, "isbndb_api_key")

    if not item or not item["isbn"]:
        return {"ok": False, "message": i18n.gettext("No ISBN")}

    if not api_key:
        return {"ok": False, "message": i18n.gettext("ISBNdb API key not configured")}
    if why := sendable.problem(api_key):
        return {"ok": False, "message": why}

    cache = isbndb._load_cache()
    async with httpx.AsyncClient() as client:
        data = await isbndb.lookup_price(item["isbn"], api_key, client, cache)
    isbndb._save_cache(cache)

    price = isbndb.parse_price(data)
    if price:
        with get_db() as db:
            db.execute(
                "UPDATE items SET estimated_value = ?, value_updated_at = datetime('now') WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)",
                (price, item_id),
            )
        return {"ok": True, "value": price}
    return {"ok": False, "message": i18n.gettext("No price found")}




def _snapshot_valuation() -> None:
    """Append a valuation_history row after a batch run (feeds the stats chart).

    The valuation concerns what you own (#125): the total, the report and
    both sweeps are scoped to `owned = 1`. Pricing one named item
    (`valuate_item`) is not.
    """
    with get_db() as db:
        row = db.execute(
            "SELECT COALESCE(SUM(estimated_value), 0) as total, COUNT(*) as c "
            "FROM items_live WHERE estimated_value IS NOT NULL AND owned = 1"
        ).fetchone()
        if row["c"] > 0:
            db.execute(
                "INSERT INTO valuation_history (total_value, priced_count, household_id) "
                "VALUES (?, ?, ?)",
                (row["total"], row["c"], household.scope_id(db)),
            )


@router.post("/valuate/all")
async def valuate_all(_=Depends(require_role("admin")),
                      __=Depends(require_feature("valuation"))):
    """Batch valuate all items with ISBNs."""
    with get_db() as db:
        items = db.execute(
            "SELECT id, isbn FROM items_live WHERE isbn IS NOT NULL AND owned = 1"
        ).fetchall()
        api_key = get_setting(db, "isbndb_api_key")

    if not api_key:
        return {"ok": False, "message": i18n.gettext("ISBNdb API key not configured")}
    if why := sendable.problem(api_key):
        return {"ok": False, "message": why}

    cache = isbndb._load_cache()
    results = {"priced": 0, "not_found": 0, "total": len(items), "total_value": 0.0}

    async with httpx.AsyncClient() as client:
        for item in items:
            data = await isbndb.lookup_price(item["isbn"], api_key, client, cache)
            price = isbndb.parse_price(data)
            if price:
                with get_db() as db:
                    db.execute(
                        "UPDATE items SET estimated_value = ?, value_updated_at = datetime('now') WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)",
                        (price, item["id"]),
                    )
                results["priced"] += 1
                results["total_value"] += price
            else:
                results["not_found"] += 1

            # Save cache periodically
            if (results["priced"] + results["not_found"]) % 20 == 0:
                isbndb._save_cache(cache)

    isbndb._save_cache(cache)
    _snapshot_valuation()
    return results


@router.get("/valuate/stream")
async def valuate_all_stream(request: Request, _=Depends(require_role("admin")),
                             __=Depends(require_feature("valuation"))):
    """SSE endpoint for batch valuation with progress updates."""
    with get_db() as db:
        items = db.execute(
            "SELECT id, isbn, title FROM items_live WHERE isbn IS NOT NULL AND owned = 1"
        ).fetchall()
        api_key = get_setting(db, "isbndb_api_key")

    refusal = sendable.problem(api_key) if api_key else i18n.gettext("ISBNdb API key not configured")
    if refusal:
        async def error_stream():
            yield f"data: {json.dumps({'type': 'error', 'message': refusal})}\n\n"
        return StreamingResponse(error_stream(), media_type="text/event-stream")

    queue: asyncio.Queue = asyncio.Queue()

    async def run_valuate():
        cache = isbndb._load_cache()
        results = {"priced": 0, "not_found": 0, "total": len(items), "total_value": 0.0}
        try:
            async with httpx.AsyncClient() as client:
                for i, item in enumerate(items, 1):
                    data = await isbndb.lookup_price(item["isbn"], api_key, client, cache)
                    price = isbndb.parse_price(data)
                    if price:
                        with get_db() as db:
                            db.execute(
                                "UPDATE items SET estimated_value = ?, value_updated_at = datetime('now') WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)",
                                (price, item["id"]),
                            )
                        results["priced"] += 1
                        results["total_value"] += price
                        status = format_money(price)
                    else:
                        results["not_found"] += 1
                        status = "no price"

                    await queue.put({
                        "type": "progress", "current": i, "total": len(items),
                        "title": item["title"] or item["isbn"], "status": status,
                        "priced": bool(price),
                    })
                    if i % 20 == 0:
                        isbndb._save_cache(cache)

            isbndb._save_cache(cache)
            _snapshot_valuation()
            await queue.put({
                "type": "done", **results,
                "total_display": format_money(results["total_value"]),
            })
        except Exception:
            logger.exception("Valuation failed")
            isbndb._save_cache(cache)
            await queue.put({"type": "error", "message": i18n.gettext("Valuation failed — check server logs")})

    async def event_stream():
        task = asyncio.create_task(run_valuate())
        try:
            while True:
                msg = await queue.get()
                yield f"data: {json.dumps(msg)}\n\n"
                if msg["type"] in ("done", "error"):
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/valuation/report")
async def valuation_report(request: Request, _=Depends(require_role("viewer")),
                           __=Depends(require_feature("valuation"))):
    """Insurance valuation report: every item grouped by location with
    per-location subtotals, so the printout documents what exists and
    where it is — not just what has a price."""
    templates = request.app.state.templates

    with get_db() as db:
        items = db.execute(
            "SELECT i.*, l.name as location_name, "
            # A text in the column (an older import) is no value, as in `format_money`.
            "CASE WHEN typeof(COALESCE(i.manual_value, i.estimated_value)) IN ('integer', 'real') "
            "THEN COALESCE(i.manual_value, i.estimated_value) END AS effective_value "
            "FROM items_live i "
            "LEFT JOIN locations_live l ON i.location_id = l.id "
            "WHERE i.owned = 1 "
            "ORDER BY (l.name IS NULL), l.name COLLATE NOCASE, "
            "(COALESCE(i.manual_value, i.estimated_value) IS NULL), "
            "COALESCE(i.manual_value, i.estimated_value) DESC, i.title COLLATE NOCASE"
        ).fetchall()
        total_with_isbn = db.execute(
            "SELECT COUNT(*) as c FROM items_live WHERE isbn IS NOT NULL AND owned = 1"
        ).fetchone()["c"]

    total_items = len(items)
    priced = [i for i in items if i["effective_value"] is not None]
    total_value = sum(i["effective_value"] for i in priced)
    avg_price = total_value / len(priced) if priced else 0
    unpriced = total_items - len(priced)
    estimated_missing = avg_price * unpriced
    grand_total = total_value + estimated_missing

    # Group by location (query is already ordered by location)
    location_groups = []
    for item in items:
        name = item["location_name"]  # None: no location, which the page words
        if not location_groups or location_groups[-1]["name"] != name:
            location_groups.append({"name": name, "items": [], "subtotal": 0.0, "priced_count": 0})
        group = location_groups[-1]
        group["items"].append(item)
        if item["effective_value"] is not None:
            group["subtotal"] += item["effective_value"]
            group["priced_count"] += 1

    from datetime import date
    return templates.TemplateResponse(
        request, "valuation_report.html",
        {
            "location_groups": location_groups,
            "total_items": total_items,
            "total_with_isbn": total_with_isbn,
            "priced_count": len(priced),
            "total_value": total_value,
            "avg_price": avg_price,
            "unpriced_count": unpriced,
            "estimated_missing": estimated_missing,
            "grand_total": grand_total,
            "report_date": date.today().isoformat(),
            "media_types": MEDIA_TYPES,
        },
    )
