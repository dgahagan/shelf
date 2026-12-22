"""The Sharing page: a library's members, invites and name (Households 2a, design §5).

Owner only (`require_role("admin")` is the active library's owner). Every route
acts on the **active library** and takes no library id (decision D7): a member
or invite id from another library is, to the walk in
`tests/test_household_isolation.py`, an id that does not exist.

- The writes call `membership` and `invites`, each under `BEGIN IMMEDIATE` as
  the block's first statement (G18). Nothing logs inside it (G3).
- Every control names its own swap target (G54). A refusal the owner can
  correct (the last-owner guard, a bad expiry, the invite cap) answers 200
  with the fragment carrying an inline error; a missing row keeps its 404 with
  an `HX-Trigger` toast (G145).
- The router sends **state** and the templates hold the copy (G58): `error`
  is a code, never a sentence.
- The new invite's raw token is in the create response only, as a data
  attribute the page builds the link from (`components-library.js`,
  `inviteLink`). The response is `no-store`, and the token is never logged.
"""

import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response

from app import i18n
from app.auth import clear_library_cookie, require_role
from app.database import get_db
from app.features import require_feature
from app.i18n import N_
from app.routers.auth_routes import _log_name
from app.routers.items_common import _toast_header
from app.routers.libraries import ROLE_LABELS
from app.routers.readers import READERS_CHANGED, card_context
from app.row_ids import RowId
from app.services import invites, membership

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/library")
page_router = APIRouter()

MAX_NAME = 100

#: Role -> what it lets a person do. English here; the template translates (G154).
ROLE_BLURBS = {
    "owner": N_("Everything a member can do, plus managing members, invites and the library's name."),
    "member": N_("Add and edit items. Cannot manage who is in the library."),
    "viewer": N_("Browse only. Cannot change anything."),
}


def _render(request: Request, name: str, context: dict, *, status: int = 200):
    resp = request.app.state.templates.TemplateResponse(request, name, context, status_code=status)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _members_fragment(request: Request, user: dict, *, error: str | None = None,
                      error_name: str | None = None):
    with get_db() as db:
        rows = membership.members(db, user["household_id"])
    return _render(request, "fragments/sharing_members.html", {
        "members": rows, "me": user["id"], "error": error, "error_name": error_name,
        "role_labels": ROLE_LABELS, "role_blurbs": ROLE_BLURBS, "roles": membership.ROLES,
    })


def _invites_fragment(request: Request, user: dict, *, error: str | None = None,
                      created: dict | None = None):
    with get_db() as db:
        rows = invites.outstanding(db, user["household_id"])
    return _render(request, "fragments/sharing_invites.html", {
        "invites": rows, "error": error, "created": created,
        "role_labels": ROLE_LABELS, "roles": membership.ROLES,
        "default_days": invites.DEFAULT_DAYS, "min_days": invites.MIN_DAYS,
        "max_days": invites.MAX_DAYS, "max_label": invites.MAX_LABEL,
        "max_unused": invites.MAX_UNUSED,
    })


def _name_fragment(request: Request, user: dict, *, error: str | None = None, saved: bool = False):
    with get_db() as db:
        name = membership._household_name(db, user["household_id"])
    return _render(request, "fragments/sharing_name.html", {
        "library_name": name, "error": error, "saved": saved, "max_name": MAX_NAME,
    })


def _missing(message: str):
    """A row that is not in this library: a 404 whose toast is the visible channel (G145)."""
    return Response(status_code=404, headers={"HX-Trigger": _toast_header(message, "error")})


def _readers_changed(resp):
    """A role change or a removal can change who may guard a reader, and a
    removed guardian leaves their readers: the Readers section re-fetches on
    this event (managed readers, triage gemini-R7)."""
    resp.headers["HX-Trigger"] = READERS_CHANGED
    return resp


@page_router.get("/library/sharing")
async def sharing_page(request: Request, user=Depends(require_role("admin"))):
    with get_db() as db:
        rows = membership.members(db, user["household_id"])
        pending = invites.outstanding(db, user["household_id"])
        name = membership._household_name(db, user["household_id"])
        # The Readers card (managed readers, T9): names and guardians only.
        readers_ctx = card_context(db, user)
    return _render(request, "sharing.html", {
        **readers_ctx,
        "members": rows, "me": user["id"], "invites": pending, "library_name": name,
        "error": None, "error_name": None, "created": None, "saved": False,
        "role_labels": ROLE_LABELS, "role_blurbs": ROLE_BLURBS, "roles": membership.ROLES,
        "default_days": invites.DEFAULT_DAYS, "min_days": invites.MIN_DAYS,
        "max_days": invites.MAX_DAYS, "max_label": invites.MAX_LABEL,
        "max_unused": invites.MAX_UNUSED, "max_name": MAX_NAME,
    })


@router.post("/members/{user_id}/role")
async def change_role(user_id: RowId, request: Request, role: str = Form(""),
                      user=Depends(require_role("admin"))):
    if role not in membership.ROLES:
        return _members_fragment(request, user, error="bad_role")
    outcome, last_name = "ok", None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            membership.set_role(db, user["household_id"], user_id, role)
        except membership.NotAMember:
            outcome = "missing"
        except membership.LastOwner as exc:
            outcome = "last_owner"
            last_name = exc.household_name
    if outcome == "missing":
        return _missing(i18n.gettext("That person is not in this library."))
    if outcome == "last_owner":
        return _members_fragment(request, user, error="last_owner", error_name=last_name)
    logger.info("Library %s: %s set user %s to %s", user["household_id"],
                _log_name(user["username"]), user_id, role)
    if user_id == user["id"] and role != "owner":
        # The caller just gave up this page: leave it.
        return Response(status_code=200, headers={"HX-Redirect": "/"})
    return _readers_changed(_members_fragment(request, user))


@router.post("/members/{user_id}/wishlist")
async def set_wishlist_access(user_id: RowId, request: Request, on: str = Form(""),
                              user=Depends(require_role("admin")),
                              __=Depends(require_feature("gifts"))):
    """Allow (`on=1`) or stop (no `on`: an unticked box posts nothing) a viewer
    seeing the library's gift ideas. Only a viewer can hold it: a member or
    owner is refused inline (G145). No user id lands in an FK column, so this
    is outside the `created_by` class and needs no live-user re-read."""
    outcome = "ok"
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            membership.set_wishlist_access(db, user["household_id"], user_id, on == "1")
        except membership.NotAMember:
            outcome = "missing"
        except membership.NotAViewer:
            outcome = "not_viewer"
    if outcome == "missing":
        return _missing(i18n.gettext("That person is not in this library."))
    if outcome == "not_viewer":
        return _members_fragment(request, user, error="not_viewer")
    logger.info("Library %s: %s turned gift ideas %s for user %s", user["household_id"],
                _log_name(user["username"]), "on" if on == "1" else "off", user_id)
    return _members_fragment(request, user)


@router.post("/members/{user_id}/remove")
async def remove_member(user_id: RowId, request: Request, user=Depends(require_role("admin"))):
    outcome, last_name = "ok", None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            membership.remove_member(db, user["household_id"], user_id)
        except membership.NotAMember:
            outcome = "missing"
        except membership.LastOwner as exc:
            outcome = "last_owner"
            last_name = exc.household_name
    if outcome == "missing":
        return _missing(i18n.gettext("That person is not in this library."))
    if outcome == "last_owner":
        return _members_fragment(request, user, error="last_owner", error_name=last_name)
    logger.info("Library %s: %s removed user %s", user["household_id"],
                _log_name(user["username"]), user_id)
    if user_id == user["id"]:
        resp = Response(status_code=200, headers={"HX-Redirect": "/libraries"})
        clear_library_cookie(request, resp)
        return resp
    return _readers_changed(_members_fragment(request, user))


@router.post("/invites")
async def create_invite(request: Request, role: str = Form(""), label: str = Form(""),
                        expiry_days: str = Form(""), user=Depends(require_role("admin"))):
    if role not in invites.ROLES:
        return _invites_fragment(request, user, error="bad_role")
    try:
        days = int(expiry_days.strip()) if expiry_days.strip() else invites.DEFAULT_DAYS
    except ValueError:
        return _invites_fragment(request, user, error="bad_expiry")
    if not invites.MIN_DAYS <= days <= invites.MAX_DAYS:
        return _invites_fragment(request, user, error="bad_expiry")
    if len(label.strip()) > invites.MAX_LABEL:
        return _invites_fragment(request, user, error="bad_label")
    created, error = None, None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            created = invites.create(db, user["household_id"], role, label, days, user["id"])
        except invites.TooManyInvites:
            error = "too_many"
        except invites.BadInvite:
            error = "bad_invite"
    if error:
        return _invites_fragment(request, user, error=error)
    logger.info("Library %s: %s created a %s invite", user["household_id"],
                _log_name(user["username"]), role)
    return _invites_fragment(request, user, created=created)


@router.post("/invites/{invite_id}/revoke")
async def revoke_invite(invite_id: RowId, request: Request, user=Depends(require_role("admin"))):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        gone = invites.revoke(db, user["household_id"], invite_id)
    if not gone:
        return _missing(i18n.gettext("That invite no longer exists."))
    logger.info("Library %s: %s revoked invite %s", user["household_id"],
                _log_name(user["username"]), invite_id)
    return _invites_fragment(request, user)


@router.post("/name")
async def rename_library(request: Request, name: str = Form(""), user=Depends(require_role("admin"))):
    name = name.strip()
    if not name:
        return _name_fragment(request, user, error="empty")
    if len(name) > MAX_NAME:
        return _name_fragment(request, user, error="long")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        membership.rename_household(db, user["household_id"], name)
    logger.info("Library %s renamed by %s", user["household_id"], _log_name(user["username"]))
    return _name_fragment(request, user, saved=True)

