"""The trip list: suggest unread books, tick some, pack them.

The list is shared by the library, so every route takes an editor (an owner or
member), then the feature. The rules live in `app/services/trip.py`.

Every write but `packed` answers `fragments/trip_list.html`, the contents of
`#trip`, with status 200 (htmx swaps no 4xx body, G145). `packed` answers only
the progress line: the pressed box already shows its state, and a swapped list
would undo a second box ticked before the first answer arrived.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app import i18n, row_ids
from app.auth import require_role
from app.database import get_db
from app.features import require_feature
from app.routers import items_common
from app.row_ids import RowId
from app.services import trip

router = APIRouter(dependencies=[Depends(require_role("editor")), Depends(require_feature("trip"))])


def _render(request: Request, template: str, rows: list[dict], message: str = "",
            level: str = "success", **context):
    resp = request.app.state.templates.TemplateResponse(request, template, {
        "rows": rows, "packed": sum(1 for r in rows if r["trip"] == trip.PACKED), **context})
    resp.headers["Cache-Control"] = "no-store"
    if message:
        resp.headers["HX-Trigger"] = items_common._toast_header(message, level)
    return resp


@router.get("/trip")
async def trip_page(request: Request, plan: str = "", q: str = ""):
    """The packing list, or with `plan` the suggestions to choose from."""
    q = q.strip()[:200]
    with get_db() as db:
        rows = trip.listing(db)
        sections = trip.suggestions(db, q) if plan else None
    return _render(request, "trip.html", rows, sections=sections, q=q)


@router.post("/api/trip/add")
async def add_books(request: Request):
    """Put the ticked books (`item_ids`, repeated) on the list."""
    raw = (await request.form()).getlist("item_ids")
    ids = row_ids.id_list(
        [int(i) if isinstance(i, str) and i.isascii() and i.isdigit() else None for i in raw],
        trip.ADD_MAX)
    added = 0
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if ids:
            added = trip.add(db, ids)
        rows = trip.listing(db)
    if added:
        message = i18n.ngettext("%(num)s book added", "%(num)s books added", added) % {"num": added}
    else:
        message = i18n.gettext("No book was added")
    return _render(request, "fragments/trip_list.html", rows, message,
                   "success" if added else "error")


@router.post("/api/trip/clear")
async def clear_list(request: Request):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        trip.clear(db)
        rows = trip.listing(db)
    return _render(request, "fragments/trip_list.html", rows)


@router.post("/api/trip/{item_id}/packed")
async def set_packed(request: Request, item_id: RowId):
    """`packed=1` packs the book; an unticked box posts nothing and unpacks it."""
    form = await request.form()
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        found = trip.put(db, item_id, trip.PACKED if form.get("packed") == "1" else trip.LISTED)
        rows = trip.listing(db)
    if not found:
        message = i18n.gettext("That book is no longer on the list")
        return HTMLResponse(message, status_code=404,
                            headers={"HX-Trigger": items_common._toast_header(message, "error")})
    return _render(request, "fragments/trip_progress.html", rows)


@router.post("/api/trip/{item_id}/remove")
async def remove_book(request: Request, item_id: RowId):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        trip.put(db, item_id, None)
        rows = trip.listing(db)
    return _render(request, "fragments/trip_list.html", rows)
