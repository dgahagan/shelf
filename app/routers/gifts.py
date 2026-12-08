"""Gift ideas: the page a gifter sees, and (from T6) claim and release.

**The gate.** Every route here declares three dependencies, in this order:
`require_role("viewer")`, then `require_gifter`, then `require_feature("gifts")`.
The role check comes first, as the registry lint requires. `require_gifter`
answers 404 unless the signed-in person is a viewer of the active library whose
owner allowed them to see gift ideas (`membership.can_see_wishlist`). It runs
before the feature gate, so with `gifts` turned off an owner, a member or an
unflagged viewer still gets the 404 and never the feature's disabled page.

**404 means "no such page", byte for byte.** The refusal is a bare
`HTTPException(404)`, so its status and body (`{"detail":"Not Found"}`) equal
an unknown path's. There is no toast and no detail: an owner who probes
`/gifts` learns nothing about whether claims exist (decision 11).

**Why claims never reach an owner.** The routes read claims only through
`app/services/gifts.py`, which reads only the `wishlist_claims_live` view. The
view shows a claim only to a flagged viewer of the claim's library, so even a
read that slipped past this gate would show an owner or member no claim.

**Claim and release** (`POST /api/gifts/{id}/claim`, `/release`) take the
write lock as their first statement (G18), then re-check under it that the
user still exists (`live_user.require_live_user`: a deleted user gets the
expired-session answer) and is still a gifter (else the same 404). A refusal
the gifter can act on answers 200 with the row and an inline message (G145,
decision 12). An item that is no longer on the visible wishlist answers a
title-free row, never one filled from the physical table (codex-R8). Nothing
here logs a claim or a release (decision 13), and nothing logs inside the
lock (G3).

The router sends state; the templates hold the copy (G58).
"""

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from app.row_ids import RowId
from app import i18n, live_user
from app.auth import require_role
from app.database import get_db
from app.features import require_feature
from app.routers import items_common
from app.services import gifts, membership

router = APIRouter(prefix="/api/gifts")

# The page itself, unprefixed, so app/main.py registers it beside `router`.
page_router = APIRouter()


async def require_gifter(request: Request) -> dict:
    """A route dependency: 404 unless the request's user may see gift ideas.

    Declare it after `require_role("viewer")` and before
    `require_feature("gifts")`. It reads the membership row, not the session's
    copy of the flag, so the answer is this request's truth.
    """
    user = getattr(request.state, "user", None)
    if not user or user.get("household_id") is None:
        raise HTTPException(status_code=404)
    with get_db() as db:
        allowed = membership.can_see_wishlist(db, user["household_id"], user["id"])
        gone = not allowed and db.execute(
            "SELECT 1 FROM users WHERE id = ?", (user["id"],)).fetchone() is None
    if gone:
        # Deleted after the session resolved: the expired-session answer,
        # as the routes' own in-lock re-check gives, not a 404.
        raise live_user.UserGone(user["id"])
    if not allowed:
        raise HTTPException(status_code=404)
    return user


@page_router.get("/gifts")
async def gifts_page(
    request: Request,
    user=Depends(require_role("viewer")),
    _=Depends(require_gifter),
    __=Depends(require_feature("gifts")),
):
    """The active library's wishlist, each item with its claim state."""
    with get_db() as db:
        items, gone = _both_lists(db)
    resp = request.app.state.templates.TemplateResponse(request, "gifts.html", {
        "items": items,
        "gone": gone,
        "me": user["id"],
        "library": user["household_name"],
    })
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _both_lists(db):
    """The wishlist and the gone claims from one read snapshot (codex-B2): as
    two autocommit reads, an item taken off the wishlist between them shows in
    both, and the page carries `#gift-<id>` twice. A deferred BEGIN takes no
    write lock. Call it on a connection with no transaction open."""
    db.execute("BEGIN")
    return gifts.wishlist(db), gifts.gone(db)


def _sections_response(request: Request, db, me: int, refusal: str | None = None):
    """Both gift sections, out-of-band, for a release from the gone list. A
    refusal rides along as an error toast (G145)."""
    items, gone = _both_lists(db)
    resp = request.app.state.templates.TemplateResponse(
        request, "fragments/gift_sections.html",
        {"items": items, "gone": gone, "me": me, "gift_oob": True})
    if refusal:
        resp.headers["HX-Trigger"] = items_common._toast_header(refusal, "error")
    return resp


def _row_response(request: Request, db, item_id: int, me: int, error: str | None):
    """The re-rendered row, on the caller's connection and scope.

    `error` is an outcome code the template turns into copy. When the item is
    not on the visible wishlist, the row is title-free (`item` None).
    """
    return request.app.state.templates.TemplateResponse(
        request, "fragments/gift_row.html",
        {"item": gifts.row(db, item_id), "item_id": item_id, "me": me, "error": error},
    )


def _locked_gifter(db, user: dict) -> None:
    """Under the write lock: the user still exists (else `UserGone`) and is
    still a gifter of the active library (else 404, after a rollback)."""
    db.execute("BEGIN IMMEDIATE")
    live_user.require_live_user(db, user["id"])
    if not membership.can_see_wishlist(db, user["household_id"], user["id"]):
        db.rollback()
        raise HTTPException(status_code=404)


@router.post("/{item_id}/claim")
async def claim_gift(
    request: Request,
    item_id: RowId,
    user=Depends(require_role("viewer")),
    _=Depends(require_gifter),
    __=Depends(require_feature("gifts")),
):
    """Claim a wishlisted item. 200 with the row: *Claimed by you*, or the
    winner's name with "Someone else claimed this first.", or the title-free
    row with "This item is no longer on the wishlist."."""
    with get_db() as db:
        _locked_gifter(db, user)
        outcome = gifts.claim(db, user["id"], item_id)
        db.commit()
        return _row_response(request, db, item_id, user["id"],
                             None if outcome == gifts.CLAIMED else outcome)


@router.post("/{item_id}/release")
async def release_gift(
    request: Request,
    item_id: RowId,
    source: str = Form(""),
    user=Depends(require_role("viewer")),
    _=Depends(require_gifter),
    __=Depends(require_feature("gifts")),
):
    """Release one's own claim. 200 with the row (*Unclaimed*), or with "You
    can only release your own claim." when it is not theirs. Releasing a
    claim whose item left the visible wishlist answers an empty 200, so the
    swap removes the row. With `source=gone` (the gone list's button) the
    answer is both sections, out-of-band, so a row that came back to the
    wishlist lands in the live list."""
    with get_db() as db:
        _locked_gifter(db, user)
        outcome = gifts.release(db, user["id"], item_id)
        db.commit()
        if source == "gone":
            return _sections_response(
                request, db, user["id"],
                None if outcome == gifts.RELEASED
                else i18n.gettext("You can only release your own claim."))
        if outcome == gifts.RELEASED and gifts.row(db, item_id) is None:
            return HTMLResponse("")
        return _row_response(request, db, item_id, user["id"],
                             None if outcome == gifts.RELEASED else outcome)
