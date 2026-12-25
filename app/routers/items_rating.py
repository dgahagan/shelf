"""A reader's own star rating, set from the item page's star control.

Split out of `app/routers/items.py` (R4: that module sits at its size cap).
The rating is personal state (`user_item_state.rating`), so a viewer rates
their own copy of it, exactly as `/reading-status` lets them set a status.
Shared helpers live in `items_common`; import the module and call through it
so tests can patch.
"""

import re

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from app.row_ids import RowId
from app import i18n
from app.auth import require_role
from app.database import get_db
from app.routers import items_common
from app.services import membership
from app.services import rating as rating_svc
from app.services.item_write import ItemValueError, update_item_fields

router = APIRouter(prefix="/api")

_ID_PREFIX = re.compile(r"[a-z][a-z0-9-]{0,31}")


def _refusal(message: str, status_code: int) -> HTMLResponse:
    """A 4xx htmx will not swap, so the error toast is the visible channel (G145)."""
    resp = HTMLResponse(message, status_code=status_code)
    resp.headers["HX-Trigger"] = items_common._toast_header(message, "error")
    return resp


@router.post("/items/{item_id}/rating")
async def set_rating(request: Request, item_id: RowId, rating: str = Form(""),
                     id_prefix: str = Form(""), _=Depends(require_role("viewer"))):
    """Set or clear the signed-in reader's rating; `""` clears.

    Answers the rating control fragment alone: every star button targets
    its own `closest [data-rating-control]` (R9). No status change, no
    read (a rating-only write skips `reading.reconcile`). A linked book
    schedules a Hardcover push with `rating_changed=True`, so a cleared
    rating goes out as a clear.
    """
    templates = request.app.state.templates
    with get_db() as db:
        # The write lock first (G18): a bare SELECT holds no lock, so without
        # it an owner could hide or trash the item between the gate and the
        # write, and the funnel would commit a rating the gate refused.
        db.execute("BEGIN IMMEDIATE")
        # The visibility gate: the funnel writes physical rows, so a private
        # item a viewer cannot see, a trashed item or another library's item
        # must be refused here, before the write. So must a person removed from
        # the library since the request was admitted.
        if not membership.actor_is_member(db) or not db.execute(
                "SELECT id FROM items_live WHERE id = ?", (item_id,)).fetchone():
            db.rollback()
            return _refusal(i18n.gettext("Not found"), 404)
        try:
            update_item_fields(db, item_id, {"rating": rating})
        except ItemValueError:
            # The funnel's message is developer text (`Invalid rating: '0'`);
            # the reader gets a sentence they can act on.
            db.rollback()
            return _refusal(i18n.gettext("Choose from half a star to five stars"), 400)
        item = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
        if item is None:
            # Unreachable under the lock, but a vanished row is a 404 toast
            # with nothing written, never a 500 after a commit.
            db.rollback()
            return _refusal(i18n.gettext("Not found"), 404)

    items_common.schedule_hardcover_push(item, rating_changed=True)

    value = item["rating"]
    if value is None:
        message = i18n.gettext("Rating cleared")
    else:
        message = i18n.gettext("Rated %(stars)s") % {"stars": rating_svc.stars_text(value)}
    # Only a prefix this app mints (scan cards) is echoed into markup.
    if not _ID_PREFIX.fullmatch(id_prefix):
        id_prefix = ""
    resp = templates.TemplateResponse(request, "fragments/rating_control.html", {"item": item, "id_prefix": id_prefix})
    resp.headers["HX-Trigger"] = items_common._toast_header(message)
    return resp
