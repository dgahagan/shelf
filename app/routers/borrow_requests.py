"""Borrow-request routes: ask, approve, decline, cancel, and the library's page.

Each route calls one write in `app/services/borrow_requests.py` and maps its
`Result.code` to a response. A refusal the person can act on is a 303 back to
the page they came from with the code in the query (`?borrow=` on the item
page, `?notice=` on the Borrow requests and Borrowing pages); the template
holds the copy (G58). An id this library cannot see answers 404 with the lend
route's JSON shape, exactly as a missing id does.

Redirect targets are fixed paths built from ids the handler holds, never from
the request path (G138). Every control posting here is a plain form with a
full navigation, not htmx (G145).

The forms carry only `Form(...)` fields, so no body-ceiling row is needed
(`tests/test_body_limit_table.py`).
"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.background import BackgroundTask

from app import i18n
from app.auth import require_role
from app.database import get_db
from app.features import require_feature
from app.services import borrow_notify
from app.services import borrow_requests as br

router = APIRouter(prefix="/api")

# The Borrow requests *page* — unprefixed, so app/main.py registers it
# separately, beside `router` (only app/main.py wires a router in).
page_router = APIRouter()

#: Every `?notice=` value the Borrow requests page renders: the two successes
#: and every refusal approve and decline redirect with. The template holds the
#: copy for each (G58); any other value renders nothing and is never echoed.
PAGE_NOTICES = (
    br.APPROVED, br.DECLINED, br.NOT_PENDING, br.OWN_REQUEST, br.ITEM_GONE,
    br.PRIVATE, br.NOT_OWNED, br.ON_LOAN, br.NOT_MEMBER, br.BAD_DUE_DATE,
)


def _not_found(message: str) -> JSONResponse:
    return JSONResponse({"ok": False, "message": message}, status_code=404)


def _storable(row_id: int) -> bool:
    """Whether `row_id` fits SQLite's signed 64-bit INTEGER. A path id outside
    it can name no row, and binding it raises `OverflowError` (a 500), so each
    route answers it as the missing id it is (claude-m3)."""
    return -(2 ** 63) <= row_id < 2 ** 63


def _notification(result: br.Result):
    """The notification seam: what to send once the response has gone.

    Called only after the service's transaction has closed and the route's
    connection is released, so a send never holds the write lock (G3). Returns
    a Starlette `BackgroundTask` for the redirect, or None for a cancel. The task
    reads its targets on a new connection (`borrow_notify.plan`), so a duplicate
    request, which plans nothing, sends nothing.
    """
    if result.code == br.CANCELLED:
        return None
    return BackgroundTask(borrow_notify.send, result)


def _redirect(url: str, result: br.Result) -> RedirectResponse:
    return RedirectResponse(url=url, status_code=303, background=_notification(result))


@router.post("/items/{item_id}/borrow-request")
async def request_item(
    item_id: int,
    note: str = Form(""),
    user=Depends(require_role("viewer")),
    _=Depends(require_feature("lending")),
):
    """Ask the active library to lend `item_id`. Viewers only.

    `require_role` is a minimum, so the viewer-only rule is the service's: it
    looks the item up before the role, so an owner or member gets 403 only
    for an item that exists here (decision 2).
    """
    if not _storable(item_id):
        return _not_found(i18n.gettext("Item not found"))
    with get_db() as db:
        result = br.create(db, user, item_id, note)
    if result.code == br.NOT_FOUND:
        return _not_found(i18n.gettext("Item not found"))
    if result.code == br.FORBIDDEN:
        # The same answer `require_role` gives an /api/ path.
        return HTMLResponse("Forbidden", status_code=403)
    if result.code == br.UNAVAILABLE:
        return RedirectResponse(url=f"/item/{item_id}?borrow=unavailable", status_code=303)
    return _redirect(f"/item/{item_id}?borrow=requested", result)


@router.post("/borrow-requests/{request_id}/approve")
async def approve_request(
    request_id: int,
    due_days: int = Form(14),
    user=Depends(require_role("editor")),
    _=Depends(require_feature("lending")),
):
    """Approve a pending request; the loan is recorded in the same transaction."""
    if not _storable(request_id):
        return _not_found(i18n.gettext("Borrow request not found"))
    with get_db() as db:
        result = br.approve(db, user, request_id, due_days)
    if result.code == br.NOT_FOUND:
        return _not_found(i18n.gettext("Borrow request not found"))
    if not result.ok:
        return RedirectResponse(url=f"/borrow-requests?notice={result.code}", status_code=303)
    return _redirect("/borrow-requests?notice=approved", result)


@router.post("/borrow-requests/{request_id}/decline")
async def decline_request(
    request_id: int,
    reply: str = Form(""),
    user=Depends(require_role("editor")),
    _=Depends(require_feature("lending")),
):
    """Decline a pending request, with an optional reply to the requester."""
    if not _storable(request_id):
        return _not_found(i18n.gettext("Borrow request not found"))
    with get_db() as db:
        result = br.decline(db, user, request_id, reply)
    if result.code == br.NOT_FOUND:
        return _not_found(i18n.gettext("Borrow request not found"))
    if not result.ok:
        return RedirectResponse(url=f"/borrow-requests?notice={result.code}", status_code=303)
    return _redirect("/borrow-requests?notice=declined", result)


@router.post("/borrow-requests/{request_id}/cancel")
async def cancel_request(
    request_id: int,
    user=Depends(require_role("viewer")),
    _=Depends(require_feature("lending")),
):
    """Cancel the user's own pending request, in whichever library holds it.

    The service opens its own connections (G112), so none is open here. A
    request that is not the user's answers as a missing one.
    """
    if not _storable(request_id):
        return _not_found(i18n.gettext("Borrow request not found"))
    result = br.cancel(user, request_id)
    if result.code == br.NOT_FOUND:
        return _not_found(i18n.gettext("Borrow request not found"))
    if not result.ok:
        return RedirectResponse(url=f"/borrowing?notice={result.code}", status_code=303)
    return _redirect("/borrowing?notice=cancelled", result)


@page_router.get("/borrow-requests")
async def borrow_requests_page(
    request: Request,
    notice: str = "",
    _=Depends(require_role("editor")),
    __=Depends(require_feature("lending")),
):
    """The active library's pending requests, each with Approve and Decline,
    then the most recently decided ones. Owners and members only: a viewer is
    redirected by `require_role` (303 to /browse)."""
    with get_db() as db:
        pending = br.pending_for_library(db)
        decided = br.decided_for_library(db)
    return request.app.state.templates.TemplateResponse(
        request, "borrow_requests.html", {
            "pending": pending,
            "decided": decided,
            "notice": notice if notice in PAGE_NOTICES else "",
        },
    )


#: Every `?notice=` value the Borrowing page renders: the cancel's success and
#: its one refusal. The template holds the copy (G58).
BORROWING_NOTICES = (br.CANCELLED, br.NOT_PENDING)


@page_router.get("/borrowing")
async def borrowing_page(
    request: Request,
    notice: str = "",
    user=Depends(require_role("viewer")),
    _=Depends(require_feature("lending")),
):
    """The person's own requests and loans, in every library they belong to.

    `br.borrowing` opens one connection per library itself (G112, G174), so
    this route holds none. It reads no query parameter but `notice`: which
    libraries appear comes from the person's memberships alone.
    """
    groups = br.borrowing(user)
    return request.app.state.templates.TemplateResponse(
        request, "borrowing.html", {
            "groups": groups,
            "notice": notice if notice in BORROWING_NOTICES else "",
        },
    )
