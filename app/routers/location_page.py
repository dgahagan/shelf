"""The page of one location, and the sheet that prints its QR labels.

Neither is part of Collector tools: a box label is for every library.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool

from app import config, i18n
from app.auth import require_role
from app.database import get_db
from app.routers import labels_common
from app.row_ids import RowId
from app.services import copy_labels, location_labels, location_page, locations, public_address

router = APIRouter()


def _not_found() -> HTMLResponse:
    """One answer for an unknown, a deleted and another library's id: it must
    not say which of them it was."""
    return HTMLResponse(i18n.gettext("Location not found"), status_code=404)


@router.get("/location/{location_id}")
async def show_location(request: Request, location_id: RowId,
                        _=Depends(require_role("viewer"))):
    with get_db() as db:
        db.execute("BEGIN")
        context = location_page.overview(db, location_id)
    if context is None:
        return _not_found()
    return request.app.state.templates.TemplateResponse(request, "location.html", context)


@router.get("/location/{location_id}/labels")
async def location_labels_sheet(
    request: Request,
    location_id: RowId,
    below: str = "",
    preset: str = "",
    start: str = "",
    offset: str = "",
    _=Depends(require_role("editor")),
):
    """The label of one location, or with `below=1` of everything under it too."""
    stock, first, skip = labels_common.resolve_layout(preset, start, offset)
    selector = {"below": "1"} if below == "1" else {}
    with get_db() as db:
        db.execute("BEGIN")  # the address and the places from one moment (G228)
        places = locations.subtree(db, location_id)
        address = public_address.get(db)
    if not places:
        return _not_found()
    location = places[0]
    if not selector:
        places = places[:1]

    # Without a saved address nothing is drawn: a printed code cannot be corrected.
    rows = places[skip:skip + copy_labels.SHEET_CAP + 1] if address else []
    has_next = len(rows) > copy_labels.SHEET_CAP
    rows = rows[:copy_labels.SHEET_CAP]
    cells = await run_in_threadpool(location_labels.cells, address, rows)
    path = f"/location/{location['id']}/labels"
    laid = labels_common.lay_out(cells, stock=stock, first=first, skip=skip, has_next=has_next,
                                 path=path, selector=selector)
    return request.app.state.templates.TemplateResponse(
        request, "location_labels.html",
        {"stock": stock, "count": len(cells), "offset": skip, **laid,
         "form_action": path, "presets": copy_labels.PRESETS.values(),
         "selector": selector, "start": first, "padding": copy_labels.LABEL_PADDING_MM,
         "location": location, "total": len(places), "qr_mm": location_labels.QR_MM,
         "address": address, "carried": address + config.BASE_PATH,
         "this_device_only": bool(address) and public_address.is_this_device_only(address)},
    )
