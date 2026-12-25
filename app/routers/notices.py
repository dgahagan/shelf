"""Open the bell: list the notices and mark them as seen.

One POST does both. A GET must not write, and a GET followed by a POST could
mark a notice that arrived in between and was never shown.
"""

from fastapi import APIRouter, Depends, Form, Request

from app import live_user, version
from app.auth import _raise_insufficient_role, require_role, require_self
from app.database import get_db
from app.services import membership, notices

router = APIRouter()


@router.post("/api/notices/open")
async def open_notices(request: Request, household_id: str = Form(""),
                       _=Depends(require_role("viewer")), __=Depends(require_self)):
    """The list as a fragment.

    The page sends the library it was drawn for. If that is no longer the
    active one, nothing is written and the answer is a 200 that says so, since
    htmx swaps no 4xx body (G145, G226).
    """
    user = request.state.user
    # Both can log, and `kinds` can open a connection: before the lock (G3).
    allowed = notices.kinds(user)
    build = version.current()
    if not allowed:
        _raise_insufficient_role(request)
    entries = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, user["id"])
        if membership.is_current_member_library(db, household_id):
            entries = notices.open_bell(db, user, allowed, build)
    # Rendered after the block: the money filter opens its own connection (G112).
    return request.app.state.templates.TemplateResponse(
        request, "fragments/notices.html", {"entries": entries})
