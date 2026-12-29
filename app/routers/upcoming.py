"""The Upcoming releases page: announced volumes in watched series.

- `GET /upcoming` — every undismissed announcement the release radar has
  recorded, minus any the library now owns or wishlists. Viewer-visible;
  reached from the Series page header, not the nav. `?page=N` steps through
  them `release_radar.VISIBLE_LIMIT` at a time.
- `POST /api/upcoming/{release_id}/dismiss` — hide one announcement. HTMX
  swaps the row out with the empty 200 body; a missing id answers 404 with
  an `HX-Trigger` toast, since htmx never swaps a 4xx body (G145).

Both need `release_radar` and `hardcover` on: the rows come from Hardcover,
and the page's + Wishlist button calls a Hardcover-gated route. Role first,
then features — the order the registry lint checks.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from app import i18n
from app.row_ids import SQLITE_INT_MIN, RowId
from app.auth import require_role
from app.config import MAX_PAGE
from app.database import get_db
from app.features import require_feature
from app.routers import items_common
from app.services import release_radar

page_router = APIRouter()
router = APIRouter(prefix="/api/upcoming")


@page_router.get("/upcoming")
async def upcoming_page(
    request: Request,
    page: Annotated[int, Query(ge=SQLITE_INT_MIN, le=MAX_PAGE)] = 1,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("release_radar")),
    ___=Depends(require_feature("hardcover")),
):
    with get_db() as db:
        rows = release_radar.visible_rows(db)
    size = release_radar.VISIBLE_LIMIT
    # A page past the end is the last one with rows: dismissing its rows and
    # reloading must not show the "nothing announced" text.
    last = max(1, (len(rows) + size - 1) // size)
    page = min(max(page, 1), last)
    return request.app.state.templates.TemplateResponse(
        request, "upcoming.html", {
            "releases": rows[(page - 1) * size:page * size],
            "prev_url": _page_url(page - 1) if page > 1 else None,
            "next_url": _page_url(page + 1) if page < last else None,
        },
    )


def _page_url(page: int) -> str:
    """Without the base path: the template prepends it."""
    return "/upcoming" if page == 1 else f"/upcoming?page={page}"


@router.post("/{release_id}/dismiss")
async def dismiss_release(
    release_id: RowId,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("release_radar")),
    ___=Depends(require_feature("hardcover")),
):
    with get_db() as db:
        cur = db.execute(
            "UPDATE upcoming_releases SET dismissed = 1 WHERE id = ? "
            "AND watch_id IN (SELECT id FROM release_watches_live)",
            (release_id,),
        )
        found = cur.rowcount == 1
    if not found:
        return Response(status_code=404, headers={
            "HX-Trigger": items_common._toast_header(
                i18n.gettext("That announcement is gone"), "error")})
    return Response(status_code=200)
