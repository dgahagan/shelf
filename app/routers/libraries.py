"""The Libraries page and the active-library switcher (Households 2a, design §2, §5).

`GET /libraries` lists the caller's own memberships with **Switch** and
**Leave**. Both are plain POST forms (`static/js/csrf.js` adds the `_csrf`
field, as it does for the logout form).

- **Switch** checks the caller's membership, sets the `shelf_library` hint
  cookie and redirects to the fixed path `/` (no `next=`, G138). The check
  reads `user["households"]`, the memberships `AuthMiddleware` resolved for
  this very request, so there is no second query and no connection whose
  scope could be the wrong one (G174). A library the caller is not in answers
  404 with no cookie, the same as one that does not exist (decision D7).
- **Leave** runs `membership.remove_member` under `BEGIN IMMEDIATE` (G18). The
  last owner is refused with the page re-rendered and an inline error.
  Leaving the active library deletes the hint, so the next request falls back
  to the lowest remaining membership, or to the no-library page.

Two server-admin repairs act on a library by id (issue #292); both are
gated by `require_server_admin()` and answer a refusal the admin can act on
as 200 `{ok: false, message}`, as `create_library` does, and an unknown id
as 404. **New owner link** (`/owner-invite`) replaces the owner invite of a
library that has no owner, in one transaction with the revoke (G118).
**Delete** (`/delete`) calls `membership.delete_household`, which refuses
library 1, a library with any member, and one holding any item, a trashed
one included. The route opens its connection inside
`household_scope(library_id)` (G174), because the sweep deletes by the
connection's scope.

The page and the account menu read `household` and `households` from the
`TemplateResponse` wrapper in `app/main.py`, never from a Jinja global (G92).
"""

import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.row_ids import RowId
from app import household, i18n, next_page
from app.auth import (
    _active_library_hint,
    clear_library_cookie,
    clear_reading_as_cookie,
    require_role,
    require_server_admin,
    set_library_cookie,
)
from app.database import get_db
from app.i18n import N_
from app.services import invites, membership

logger = logging.getLogger(__name__)

MAX_NAME = 100

router = APIRouter(prefix="/api/libraries")
page_router = APIRouter()

#: A membership role -> the label the UI shows. English here; the template
#: translates it (G154).
ROLE_LABELS = {"owner": N_("Owner"), "member": N_("Member"), "viewer": N_("Viewer")}


def _member_of(user: dict, library_id: int) -> bool:
    return any(h["id"] == library_id for h in user.get("households") or ())


def _page(request: Request, *, error: str | None = None):
    return request.app.state.templates.TemplateResponse(request, "libraries.html", {"error": error})


@page_router.get("/libraries")
async def libraries_page(request: Request, user=Depends(require_role("viewer"))):
    return _page(request)


@router.get("")
async def list_libraries(request: Request, _=Depends(require_server_admin())):
    """Every library with its member and owner counts (server admin)."""
    with get_db() as db:
        rows = db.execute(
            "SELECT h.id, h.name, "
            "(SELECT COUNT(*) FROM household_members m JOIN users u ON u.id = m.user_id "
            " WHERE m.household_id = h.id AND u.managed = 0) AS members, "
            "(SELECT COUNT(*) FROM household_members m WHERE m.household_id = h.id "
            " AND m.role = 'owner') AS owners "
            "FROM households h ORDER BY h.id"
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("")
async def create_library(request: Request, name: str = Form(""),
                         user=Depends(require_server_admin())):
    """Create a library and its one owner invite, or neither (G118).

    The creator is not made a member. The raw invite token is in this answer
    only; nothing here logs it (G3).
    """
    name = name.strip()
    if not name or len(name) > MAX_NAME:
        return {"ok": False, "message": i18n.gettext(
            "A library name is 1 to %(max)s characters.") % {"max": MAX_NAME}}
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")  # G18: first statement
        library_id = membership.create_household(db, name)
        invite = invites.create(db, library_id, "owner", label=None, created_by=user["id"])
    logger.info("Library %s created by user %s", library_id, user["id"])
    resp = JSONResponse({
        "ok": True,
        "library": {"id": library_id, "name": name, "members": 0, "owners": 0},
        "invite": {"id": invite["id"], "token": invite["token"],
                   "expires_at": invite["expires_at"]},
    })
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.post("/{library_id}/owner-invite")
async def reissue_owner_invite(library_id: RowId, request: Request,
                               user=Depends(require_server_admin())):
    """Replace a library's owner invite while the library has no owner.

    A library whose owner link was lost (the creator closed the tab) is
    otherwise unreachable. Under one ``BEGIN IMMEDIATE`` (G18) the owner
    count is read; a library with an owner is refused and nothing is
    written. Otherwise every unused owner invite is revoked and one new one
    is made, in the same transaction (G118). Member and viewer invites are
    left alone. The raw token is in this answer only; nothing logs it (G3).
    """
    name, refused, invite = None, False, None
    try:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")  # G18: first statement
            row = db.execute("SELECT name FROM households WHERE id = ?", (library_id,)).fetchone()
            if row is not None:
                name = row[0]
                if membership._owner_count(db, library_id) > 0:
                    refused = True
                else:
                    invites.revoke_role(db, library_id, "owner")
                    invite = invites.create(db, library_id, "owner", label=None,
                                            created_by=user["id"])
    except invites.TooManyInvites:
        # Caught outside the block, so get_db() rolls the revoke back too: the
        # cap is full of other-role invites, and the old owner link stands.
        return {"ok": False, "message": i18n.gettext(
            "This library already holds %(max)s unused invites. Revoke some before "
            "making a new owner link.") % {"max": invites.MAX_UNUSED}}
    if name is None:
        raise HTTPException(status_code=404, detail=i18n.gettext("Library not found"))
    if refused:
        return {"ok": False, "message": i18n.gettext(
            "This library has an owner. Its owners invite people from the library's own settings.")}
    logger.info("Library %s owner invite reissued by user %s", library_id, user["id"])
    resp = JSONResponse({
        "ok": True,
        "library": {"id": library_id, "name": name},
        "invite": {"id": invite["id"], "token": invite["token"],
                   "expires_at": invite["expires_at"]},
    })
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.post("/{library_id}/delete")
async def delete_library(library_id: RowId, request: Request,
                         user=Depends(require_server_admin())):
    """Delete a library that has no members and no items (issue #292).

    The scope encloses the connection (G174): `delete_household` sweeps by
    the connection's scope and refuses one scoped to another library. Every
    guard reads under ``BEGIN IMMEDIATE`` (G18). A refusal writes nothing.
    """
    missing, message = False, None
    with household.household_scope(library_id), get_db() as db:
        db.execute("BEGIN IMMEDIATE")  # G18: first statement
        try:
            membership.delete_household(db, library_id)
        except membership.NoSuchLibrary:
            missing = True
        except membership.FirstLibrary:
            message = i18n.gettext(
                "The first library cannot be deleted. "
                "Shelf keeps it as the default home for new data.")
        except membership.HasMembers as exc:
            message = i18n.gettext(
                "%(name)s has members. Only a library with no members can be deleted."
            ) % {"name": exc.household_name or str(library_id)}
        except membership.HasItems as exc:
            message = i18n.gettext(
                "%(name)s holds items, counting its Trash. "
                "Only a library with no items can be deleted."
            ) % {"name": exc.household_name or str(library_id)}
    if missing:
        raise HTTPException(status_code=404, detail=i18n.gettext("Library not found"))
    if message is not None:
        return {"ok": False, "message": message}
    logger.info("Library %s deleted by user %s", library_id, user["id"])
    return {"ok": True}


@router.post("/{library_id}/switch")
async def switch_library(library_id: RowId, request: Request, user=Depends(require_role("viewer"))):
    if not _member_of(user, library_id):
        raise HTTPException(status_code=404, detail=i18n.gettext("Library not found"))
    response = RedirectResponse(url="/", status_code=303)
    set_library_cookie(request, response, library_id)
    # A reader belongs to one library: a switch reads as yourself again.
    clear_reading_as_cookie(request, response)
    next_page.forget(request, response)
    return response


@router.post("/{library_id}/leave")
async def leave_library(library_id: RowId, request: Request, user=Depends(require_role("viewer"))):
    missing, last_owner_of = False, None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            membership.remove_member(db, library_id, user["id"])
        except membership.NotAMember:
            missing = True
        except membership.LastOwner as exc:
            last_owner_of = exc.household_name or str(library_id)
    if missing:
        raise HTTPException(status_code=404, detail=i18n.gettext("Library not found"))
    if last_owner_of is not None:
        return _page(request, error=i18n.gettext(
            "You are the last owner of %(name)s. Make someone else an owner before you leave."
        ) % {"name": last_owner_of})
    response = RedirectResponse(url="/libraries", status_code=303)
    if library_id in (user.get("household_id"), _active_library_hint(request)):
        clear_library_cookie(request, response)
    return response
