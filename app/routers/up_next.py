"""The Up Next page, the routes that arrange the reader's queue from it, and
the item page's control, which adds an item or removes it.

Every route is open to a viewer: the queue is the reader's own, as a rating
is. Every write goes through `app/services/up_next.py`, the one writer of
`user_up_next`, which re-checks the reader under this module's lock.

**Each action of the page names one item and what to do with it**, never the
whole order. The service applies it to the order it reads under the write
lock, so a tab left open cannot write a stale order over a newer one.

**Both of those actions answer `fragments/up_next_list.html` with status
200**, because htmx swaps no 4xx body (G145). An item that is not in the
visible queue, whatever the reason, gets one answer: the current list and one
sentence. The answer therefore does not say whether such an item exists. `to` and `at` are plain
strings for the same reason: a typed parameter would answer 422.

**A direction also names the place the reader saw** (`at`). An item that has
moved since is left alone and answered with the current list, so a press
repeated after a lost reply moves nothing twice.

**The item page's control** is `#up-next-control`, which stays mounted. Its
GET and POST answer `fragments/up_next_control.html`, the contents alone, and
200 with an empty body when there is nothing to offer: htmx swaps no 204.
`queued` says the state the reader wants, not a toggle, so a double press is
harmless. A refused add answers 200 with the control and a sentence; an unseen
item is a 404, whose error toast is what the reader sees (G145).
"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from app import i18n
from app.auth import require_role
from app.database import get_db
from app.routers import items_common
from app.row_ids import RowId
from app.services import up_next

router = APIRouter()


def _render(request: Request, rows: list[dict], *, gone: bool = False,
            focus_heading: bool = False, focus_remove: int | None = None):
    """The list. Called after the caller's `get_db()` block: the template
    wrapper can log, and a log inside the write transaction would wait on the
    caller's own lock (G3).

    `gone` shows the "no longer in your list" sentence. `focus_heading` and
    `focus_remove` (an item id) say where focus goes when the pressed button
    is not in the answer (G188).
    """
    return request.app.state.templates.TemplateResponse(request, "fragments/up_next_list.html", {
        "rows": rows, "gone": gone, "focus_heading": focus_heading or gone,
        "focus_remove": focus_remove})


@router.get("/up-next")
async def up_next_page(request: Request, _=Depends(require_role("viewer"))):
    """The whole queue, in order."""
    with get_db() as db:
        rows = up_next.listing(db)
    resp = request.app.state.templates.TemplateResponse(request, "up_next.html", {"rows": rows})
    # Back must not show an order that has since changed.
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.post("/api/up-next/{item_id}/move")
async def move_item(request: Request, item_id: RowId, to: str = Form(""),
                    at: str = Form(""), _=Depends(require_role("viewer"))):
    """Move one item `up` or `down` a place, or to the `top`. Any other `to`
    writes nothing and answers the current list, as does an `up` or `down`
    whose `at` is not the item's place now."""
    gone = False
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if to in ("up", "down", "top"):
            gone = not up_next.move(db, item_id, to, at)
        rows = up_next.listing(db)
    return _render(request, rows, gone=gone)


@router.post("/api/up-next/{item_id}/remove")
async def remove_item(request: Request, item_id: RowId, _=Depends(require_role("viewer"))):
    """Take one item off the queue."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        # Read before the delete: the row that follows takes the focus.
        before = [row["id"] for row in up_next.listing(db)]
        removed = up_next.remove(db, item_id)
        rows = up_next.listing(db)
    if not removed:
        return _render(request, rows, gone=True)
    following = before[before.index(item_id) + 1:]
    resp = _render(request, rows, focus_heading=not following,
                   focus_remove=following[0] if following else None)
    resp.headers["HX-Trigger"] = items_common._toast_header(i18n.gettext("Removed from Up Next"))
    return resp


_ITEM_SQL = "SELECT id, media_type, reading_status FROM items_live WHERE id = ?"


def _render_control(request: Request, item, control: dict, *, refusal: str | None = None,
                    removed: bool = False):
    """The control's contents. Called after the caller's `get_db()` block, as
    `_render` is (G3). `refusal` is `up_next.add`'s code; `removed` says this
    answers a Remove, for the item that offers no button afterwards."""
    return request.app.state.templates.TemplateResponse(
        request, "fragments/up_next_control.html",
        {"item": item, "up_next": control, "refusal": refusal, "cap": up_next.CAP,
         "removed": removed})


@router.get("/api/items/{item_id}/up-next")
async def item_control(request: Request, item_id: RowId, _=Depends(require_role("viewer"))):
    """The control, refreshed after a status or a read changed. A plain 404
    for an unseen item: a refresh that cannot swap is harmless."""
    with get_db() as db:
        db.execute("BEGIN")  # one snapshot for the status and the queue (G228)
        item = db.execute(_ITEM_SQL, (item_id,)).fetchone()
        if item is None:
            return HTMLResponse(i18n.gettext("Not found"), status_code=404)
        control = up_next.control(db, item)
    return _render_control(request, item, control)


@router.post("/api/items/{item_id}/up-next")
async def set_queued(request: Request, item_id: RowId, queued: str = Form(""),
                     _=Depends(require_role("viewer"))):
    """Queue the item (`queued` is `1`) or take it off the queue (`0`). Any
    other value writes nothing and answers the control as it is."""
    refusal = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        item = db.execute(_ITEM_SQL, (item_id,)).fetchone()
        if item is not None:
            if queued == "1":
                refusal = up_next.add(db, item)
            elif queued == "0":
                up_next.remove(db, item_id)
            control = up_next.control(db, item)
    if item is None:
        message = i18n.gettext("Not found")
        resp = HTMLResponse(message, status_code=404)
        resp.headers["HX-Trigger"] = items_common._toast_header(message, "error")
        return resp
    return _render_control(request, item, control, refusal=refusal, removed=queued == "0")
