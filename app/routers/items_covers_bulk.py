"""The bulk cover retry — the two sweeps over every book without a cover.

Split out of `items_covers.py`. Shared helpers live in `items_common`; import the
module and call through it so tests can patch.
"""

import asyncio
import json
import logging

import httpx

from fastapi import APIRouter, Depends, Request
from starlette.responses import StreamingResponse

from app import i18n
from app.auth import require_role
from app.config import HTTP_TIMEOUT
from app.database import get_db
from app.routers import items_common
from app.services import cover_queue

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

# These two sweeps are deliberately NOT filtered on `cover_review_dismissed`.
# Both are admin-only and media-type-gated, so G29's defect cannot fire and no
# wrong data is written; the worst case is an admin who asked for a sweep
# getting one on a row they earlier dismissed. The deciding factor is the other
# direction: there is no un-dismiss path in the UI (the Remove control renders
# only when a cover exists, and a dismissed item is cover-less), so this sweep
# is the only way an accidental dismissal comes back on its own. Adding the
# clause would make "Not available" permanent short of a database edit.
# Pinned by test_cover_review.py::TestRetryMissingCoversStaysDismissalBlind.
# Revisit when un-dismissing from the UI ships.
#
# Bulk cover retry is restricted to book media types for the same reason the
# startup requeue is (GOTCHAS G29): items_common.resolve_missing_cover's fallback is a
# book-catalogue title search that accepts the first Open Library hit when the
# item has no authors, then writes that book's ISBN onto the row. Sweeping a
# cover-less DVD or video game through it attaches a novel's cover and ISBN to
# the disc. Non-book cover misses are re-fetched from the item page instead.
# The type is checked again at the item's turn (`expected`): one retyped while the
# sweep runs may keep its book's ISBN, which is tried before any type check.
_COVER_RETRY_PLACEHOLDERS = ", ".join(
    "?" for _ in cover_queue.COVER_REQUEUE_MEDIA_TYPES
)

@router.post("/covers/bulk-retry")
async def bulk_retry_covers(request: Request, _=Depends(require_role("admin"))):
    """Retry downloading covers for all book items missing them."""
    with get_db() as db:
        items = db.execute(
            f"SELECT id, media_type FROM items_live WHERE cover_path IS NULL "
            f"AND media_type IN ({_COVER_RETRY_PLACEHOLDERS})",
            cover_queue.COVER_REQUEUE_MEDIA_TYPES,
        ).fetchall()

    results = {"success": 0, "failed": 0, "total": len(items)}

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for item in items:
            try:
                if await items_common.resolve_missing_cover(
                        item["id"], client, expected={"media_type": item["media_type"]}):
                    results["success"] += 1
                else:
                    results["failed"] += 1
            except Exception:
                # One slow or broken item must not abort the sweep and throw
                # away the covers already fetched in this run. Open Library's
                # search endpoint is slow and is not routed through
                # outbound.fetch, so a ReadTimeout here is routine.
                logger.exception("Cover retry failed for item %d", item["id"])
                results["failed"] += 1

    return results

@router.get("/covers/bulk-retry/stream")
async def bulk_retry_covers_stream(request: Request, _=Depends(require_role("admin"))):
    """SSE endpoint for bulk cover retry with progress updates."""
    with get_db() as db:
        items = db.execute(
            f"SELECT id, isbn, title, media_type FROM items_live WHERE cover_path IS NULL "
            f"AND media_type IN ({_COVER_RETRY_PLACEHOLDERS})",
            cover_queue.COVER_REQUEUE_MEDIA_TYPES,
        ).fetchall()

    if not items:
        async def empty_stream():
            yield f"data: {json.dumps({'type': 'done', 'success': 0, 'failed': 0, 'total': 0})}\n\n"
        return StreamingResponse(empty_stream(), media_type="text/event-stream")

    queue: asyncio.Queue = asyncio.Queue()

    async def run_retry():
        results = {"success": 0, "failed": 0, "total": len(items)}
        try:
            # The idle connection keeps the WAL open between the items (G264).
            with get_db():
                async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                    for i, item in enumerate(items, 1):
                        dropped: list = []  # filled when the find could not be stored
                        try:
                            if await items_common.resolve_missing_cover(
                                    item["id"], client, dropped=dropped,
                                    expected={"media_type": item["media_type"]}):
                                results["success"] += 1
                                status = "found"
                            else:
                                results["failed"] += 1
                                status = "skipped" if dropped else "not found"
                        except Exception:
                            # Per-item guard: without it one Open Library search
                            # timeout ends the whole run at "error" and the user
                            # loses the progress already made.
                            logger.exception(
                                "Cover retry failed for item %d", item["id"])
                            results["failed"] += 1
                            status = "not found"

                        await queue.put({
                            "type": "progress", "current": i, "total": len(items),
                            "title": item["title"] or item["isbn"], "status": status,
                        })

            await queue.put({"type": "done", **results})
        except Exception:
            logger.exception("Bulk cover retry failed")
            await queue.put({"type": "error", "message": i18n.gettext("Cover retry failed — check server logs")})

    async def event_stream():
        task = asyncio.create_task(run_retry())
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
