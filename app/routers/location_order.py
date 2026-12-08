"""Browse and arrange physical copies stored at one location."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from app.row_ids import RowId
from app import i18n
from app.auth import require_role
from app.database import get_db
from app.services import location_order as order_svc
from app.services import copy_locator

router = APIRouter()


@router.get("/item/{item_id}/copies/{copy_id}/locate")
async def locate_copy(request: Request, item_id: RowId, copy_id: RowId,
                      _=Depends(require_role("viewer"))):
    with get_db() as db:
        db.execute("BEGIN")
        context = copy_locator.context(db, item_id, copy_id)
    if context is None:
        return HTMLResponse(i18n.gettext("Copy not found"), status_code=404)
    return request.app.state.templates.TemplateResponse(
        request, "copy_locator.html", context,
    )


@router.get("/locations/{location_id}/arrange")
async def arrange_location(
    request: Request,
    location_id: RowId,
    user=Depends(require_role("viewer")),
):
    with get_db() as db:
        location = db.execute(
            "SELECT id, name, label, parent_id FROM locations_live WHERE id = ?",
            (location_id,),
        ).fetchone()
        if not location:
            return RedirectResponse(url="/settings?location_error=missing", status_code=303)
        children = db.execute(
            "SELECT id, name, label FROM locations_live WHERE parent_id = ? "
            "ORDER BY sort_order, lower(COALESCE(label, name)), id",
            (location_id,),
        ).fetchall()
        copies = order_svc.direct_copies(db, location_id)

    return request.app.state.templates.TemplateResponse(
        request,
        "location_order.html",
        {
            "location": dict(location),
            "children": [dict(row) for row in children],
            "copies": copies,
            "can_edit": user["role"] in {"admin", "editor"},
        },
    )


def _integer_ids(value) -> list[int] | None:
    if not isinstance(value, list):
        return None
    if any(isinstance(item, bool) or not isinstance(item, int) for item in value):
        return None
    return value


@router.post("/api/locations/{location_id}/order")
async def save_location_order(
    request: Request,
    location_id: RowId,
    _=Depends(require_role("editor")),
):
    try:
        body = await request.json()
    except Exception:
        body = {}
    copy_ids = _integer_ids(body.get("copy_ids") if isinstance(body, dict) else None)
    if copy_ids is None:
        return JSONResponse({"ok": False, "message": i18n.gettext("Invalid copy order")}, status_code=400)
    with get_db() as db:
        if not db.execute("SELECT 1 FROM locations_live WHERE id = ?", (location_id,)).fetchone():
            return JSONResponse({"ok": False, "message": i18n.gettext("Location not found")}, status_code=404)
        try:
            order_svc.apply_copy_order(db, location_id, copy_ids)
        except ValueError as exc:
            return JSONResponse({"ok": False, "message": str(exc)}, status_code=409)
    return {"ok": True, "copy_ids": copy_ids}


@router.post("/api/locations/{location_id}/auto-order")
async def auto_location_order(
    request: Request,
    location_id: RowId,
    _=Depends(require_role("editor")),
):
    try:
        body = await request.json()
    except Exception:
        body = {}
    sort_key = body.get("sort_key") if isinstance(body, dict) else None
    if not isinstance(sort_key, str):
        return JSONResponse({"ok": False, "message": i18n.gettext("Invalid sort order")}, status_code=400)
    with get_db() as db:
        if not db.execute("SELECT 1 FROM locations_live WHERE id = ?", (location_id,)).fetchone():
            return JSONResponse({"ok": False, "message": i18n.gettext("Location not found")}, status_code=404)
        try:
            ids = order_svc.auto_order_copies(db, location_id, sort_key)
        except ValueError as exc:
            return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return {"ok": True, "copy_ids": ids}
