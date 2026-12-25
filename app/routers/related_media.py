"""Manual-first Related Media UI over Shelf's existing item-links graph."""

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse

from app.row_ids import FormInt, RowId
from app import i18n, nav
from app.auth import require_role
from app.config import MEDIA_TYPES
from app.database import get_db
from app.services import editions, media_groups

router = APIRouter()


def related_items(db, item_id: int) -> list[dict]:
    """The rows of the panel: the item's whole group, each with its own link if it
    has one. The item page reads them too, in its own snapshot."""
    direct = {row["item_id"]: row for row in media_groups.direct_links(db, item_id)}
    related = []
    for row in media_groups.related_items(db, item_id):
        value = dict(row)
        edge = direct.get(row["id"])
        value["direct"] = edge is not None
        value["link_type"] = edge["link_type"] if edge else None
        related.append(value)
    return related


def _panel_context(db, item_id: int) -> dict | None:
    item = db.execute(
        "SELECT id, title, media_type FROM items_live WHERE id = ?", (item_id,)
    ).fetchone()
    if not item:
        return None
    return {"item": item, "related_items": related_items(db, item_id)}


def _render_panel(request: Request, item_id: int, *, refresh_also_available: bool = False):
    with get_db() as db:
        # One read snapshot (G228): the panel and the editions block describe
        # the same links in one reply.
        db.execute("BEGIN")
        context = _panel_context(db, item_id)
        if context is not None and refresh_also_available:
            context.update(editions.block(db, item_id))
    if context is None:
        return HTMLResponse(i18n.gettext("Item not found"), status_code=404)
    context.update({
        "media_types": MEDIA_TYPES,
        "back": nav.back_target(request.query_params.get("from")),
        "also_available_oob": refresh_also_available,
    })
    return request.app.state.templates.TemplateResponse(
        request, "fragments/related_media_panel.html", context
    )


def _both_items_exist(db, item_id: int, other_item_id: int) -> bool:
    rows = db.execute(
        "SELECT id FROM items_live WHERE id IN (?, ?)", (item_id, other_item_id)
    ).fetchall()
    return {row["id"] for row in rows} == {item_id, other_item_id}


@router.get("/api/related-media/items/{item_id}/panel")
async def related_media_panel(
    request: Request,
    item_id: RowId,
    _=Depends(require_role("viewer")),
):
    """The panel alone. The item page draws it itself now; a page that was open
    before that upgrade still asks here."""
    return _render_panel(request, item_id)


@router.get("/api/related-media/items/{item_id}/search")
async def related_media_search(
    request: Request,
    item_id: RowId,
    q: str = Query("", max_length=120),
    _=Depends(require_role("editor")),
):
    with get_db() as db:
        if not db.execute("SELECT 1 FROM items_live WHERE id = ?", (item_id,)).fetchone():
            return HTMLResponse(i18n.gettext("Item not found"), status_code=404)
        candidates = media_groups.search_candidates(db, item_id, q, limit=20)
    return request.app.state.templates.TemplateResponse(
        request,
        "fragments/related_media_search.html",
        {"item_id": item_id, "candidates": candidates, "query": q.strip(),
         "media_types": MEDIA_TYPES,
         "back": nav.back_target(request.query_params.get("from"))},
    )


@router.post("/api/related-media/items/{item_id}/links")
async def related_media_link(
    request: Request,
    item_id: RowId,
    other_item_id: FormInt,
    link_type: str = Form("related"),
    _=Depends(require_role("editor")),
):
    if item_id == other_item_id:
        return HTMLResponse(i18n.gettext("An item cannot be related to itself"), status_code=400)

    with get_db() as db:
        if not _both_items_exist(db, item_id, other_item_id):
            return HTMLResponse(i18n.gettext("Item not found"), status_code=404)
        try:
            media_groups.link_items(db, item_id, other_item_id, link_type=link_type)
        except ValueError as exc:
            return HTMLResponse(str(exc), status_code=400)
    return _render_panel(request, item_id, refresh_also_available=True)


@router.delete("/api/related-media/items/{item_id}/links/{other_item_id}")
async def related_media_unlink(
    request: Request,
    item_id: RowId,
    other_item_id: RowId,
    _=Depends(require_role("editor")),
):
    with get_db() as db:
        if not _both_items_exist(db, item_id, other_item_id):
            return HTMLResponse(i18n.gettext("Item not found"), status_code=404)
        if not media_groups.unlink_items(db, item_id, other_item_id):
            return HTMLResponse(i18n.gettext("Related-media link not found"), status_code=404)
    return _render_panel(request, item_id, refresh_also_available=True)
