"""Managed readers: reading as one, and the Readers card (managed readers,
design §2 to §5; impl plan T7 and T9).

`POST /reading-as` sets or clears the `shelf_reading_as` cookie. The cookie
grants nothing by itself: `AuthMiddleware` re-checks it against the signed-in
person's guardian rows in the active library on every request. This route
checks the same thing before setting it, so a person can only choose a reader
they guard; an unknown id and another person's (or another library's) reader
get the same 404.

The Readers card (`fragments/sharing_readers.html`, inside
`<section id="sharing-readers">`) renders on the owner's Sharing page and on
`GET /library/readers` for owners and members. Its six write routes sit under
`/api/library/readers` (impl plan finding 5), each behind
`require_role("editor")`, each under `BEGIN IMMEDIATE` as the block's first
statement, where `guardians` re-reads the reader, the actor's role and the
guardian rows (G18). Rules:

- Every route that names a reader resolves it first, and a reader that is not
  in this library (an unknown id, another library's, a full account) answers
  404 with an `HX-Trigger` toast before any other field is looked at.
- A refusal the person can correct (a bad name, a taken username, a short
  password, the last guardian, "only a guardian") is a 200 carrying the card
  with an inline error (G145). The router sends a code, the template words it
  (G58).
- The actor's row is re-read under the lock before anything else, so an
  actor deleted mid-request answers as an expired session (`UserGone`), not
  as a refusal (G209, G210).
- A success that changes what the account menu, the reading-as banner or
  Members show answers `HX-Refresh: true`, and clears `shelf_reading_as` when
  the reader it acted on is the one this browser reads as and the guardian
  link is gone (promote, delete, removing yourself) (triage codex-R2).
- Nothing logs inside a write transaction (G3); the card is rendered after
  the block closes, on its own connection (G112).
"""

import logging
import secrets

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from app import household, i18n, live_user, next_page
from app.auth import (
    PASSWORD_MIN, clear_reading_as_cookie, hash_password, require_role, set_reading_as_cookie)
from app.database import get_db
from app.routers.auth_routes import _log_name
from app.routers.items_common import _toast_header
from app.row_ids import RowId
from app.services import guardians, membership

logger = logging.getLogger(__name__)

router = APIRouter()

#: The management gate, one object so a test can override it (G210).
EDITOR = require_role("editor")

#: The event a Members change sends; the Readers section re-fetches on it.
READERS_CHANGED = "readers-changed"


def _render(request: Request, name: str, context: dict, *, status: int = 200):
    resp = request.app.state.templates.TemplateResponse(request, name, context, status_code=status)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def card_context(db, user: dict) -> dict:
    """What `fragments/sharing_readers.html` needs, read on the caller's
    connection: names and guardians only, never a reader's history.

    `candidates` are the library's owners and members (`membership.members`
    already leaves readers out); the template takes away each reader's
    current guardians.
    """
    hid = user["household_id"]
    return {
        "readers": guardians.readers(db),
        "candidates": [{"id": m["id"], "name": m["display_name"]}
                       for m in membership.members(db, hid) if m["role"] != "viewer"],
        "me": user["id"],
        "is_owner": user["role"] == "admin",
        "drawn_for": hid,
        "name_max": guardians.NAME_MAX,
        "username_min": guardians.USERNAME_MIN,
        "username_max": guardians.USERNAME_MAX,
        "password_min": PASSWORD_MIN,
        "readers_error": None, "readers_error_for": None, "readers_typed": None,
        "readers_stale": False,
    }


def _card(request: Request, user: dict, *, error: str | None = None,
          error_for: int | None = None, typed: str | None = None, stale: bool = False):
    """The card, read on a fresh connection after the caller's block closed."""
    if stale:
        # The library changed under an open tab: no form, only a reload link (G226).
        ctx = {"readers_stale": True}
    else:
        with get_db() as db:
            ctx = card_context(db, user)
        ctx.update(readers_error=error, readers_error_for=error_for, readers_typed=typed)
    return _render(request, "fragments/sharing_readers.html", ctx)


def _missing(message: str):
    """A row that is not in this library: a 404 whose toast is the visible channel (G145)."""
    return Response(status_code=404, headers={"HX-Trigger": _toast_header(message, "error")})


def _no_reader():
    return _missing(i18n.gettext("That reader is not in this library."))


def _known(db, reader_id: int) -> bool:
    """Is `reader_id` a managed reader of this library? Asked first by every
    route that names one, so a foreign or unknown id is a 404 before any other
    field is judged (triage codex-R7)."""
    try:
        guardians._reader(db, reader_id)
    except guardians.NoSuchReader:
        return False
    return True


def _reading_as_id(request: Request) -> int | None:
    reading_as = getattr(request.state, "reading_as", None)
    return reading_as["id"] if reading_as else None


def _changed(resp, request: Request, *, reader_id: int, gone: bool = False):
    """A success the menu, banner or Members show: reload the page; and when
    this browser reads as `reader_id` and that link is gone, end reading as."""
    resp.headers["HX-Refresh"] = "true"
    if gone and _reading_as_id(request) == reader_id:
        clear_reading_as_cookie(request, resp)
    return resp


@router.post("/reading-as")
async def reading_as(request: Request, reader_id: str = Form(""),
                     user=Depends(require_role("viewer"))):
    """Read as the guarded reader `reader_id`, or as yourself when it is empty.

    Both outcomes answer 303 to the fixed `/`: nothing from the request is
    echoed into a header (G138).
    """
    response = RedirectResponse(url="/", status_code=303)
    next_page.forget(request, response)
    if reader_id == "":
        clear_reading_as_cookie(request, response)
        return response
    rid = guardians.parse_id(reader_id)
    if rid is None:
        raise HTTPException(status_code=404, detail=i18n.gettext("Reader not found"))
    # The signed-in person's own scope, never the reader the request may
    # already be reading as: the guardian rows are the library's, and the
    # check is on `user["id"]` (G174: the scope encloses the connection).
    with household.household_scope(user["household_id"]), household.user_scope(user["id"]), \
            get_db() as db:
        allowed = guardians.is_guardian(db, rid, user["id"])
    if not allowed:
        raise HTTPException(status_code=404, detail=i18n.gettext("Reader not found"))
    set_reading_as_cookie(request, response, rid)
    return response


# --- the Readers card -----------------------------------------------------------


@router.get("/library/readers")
async def readers_page(request: Request, user=Depends(EDITOR)):
    """The Readers card on a page of its own, for owners and members (impl
    plan finding 3: the Sharing page stays owner-only)."""
    with get_db() as db:
        ctx = card_context(db, user)
    return _render(request, "readers.html", ctx)


@router.get("/api/library/readers")
async def readers_card(request: Request, user=Depends(EDITOR)):
    """The card alone: what the section re-fetches on `readers-changed`."""
    return _card(request, user)


@router.post("/api/library/readers")
async def create_reader(request: Request, name: str = Form(""), household_id: str = Form(""),
                        user=Depends(EDITOR)):
    """Create a reader in the library the form was drawn for; the creator is
    its first guardian."""
    # A random password nobody keeps, hashed outside the write lock.
    password_hash = await run_in_threadpool(hash_password, secrets.token_urlsafe(32))
    outcome, reader_id = "ok", None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        # Before the library check, which reads the actor's membership: a
        # deleted actor is an expired session, not a stale form (G210).
        live_user.require_live_user(db, user["id"])
        if not membership.is_current_member_library(db, household_id):
            outcome = "stale"
        else:
            try:
                reader_id = guardians.create_reader(db, user["id"], name, password_hash)
            except guardians.BadName:
                outcome = "bad_name"
            except guardians.NotAllowed:
                outcome = "not_allowed_create"
    if outcome == "stale":
        return _card(request, user, stale=True)
    if outcome != "ok":
        return _card(request, user, error=outcome, typed=name)
    logger.info("Library %s: %s created reader %s", user["household_id"],
                _log_name(user["username"]), reader_id)
    return _changed(_card(request, user), request, reader_id=reader_id)


@router.post("/api/library/readers/{reader_id}/name")
async def rename_reader(reader_id: RowId, request: Request, name: str = Form(""),
                        user=Depends(EDITOR)):
    outcome = "ok"
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, user["id"])
        if not _known(db, reader_id):
            outcome = "missing"
        else:
            try:
                guardians.rename(db, reader_id, user["id"], name)
            except guardians.BadName:
                outcome = "bad_name"
            except guardians.NotAllowed:
                outcome = "not_guardian"
    if outcome == "missing":
        return _no_reader()
    if outcome != "ok":
        return _card(request, user, error=outcome, error_for=reader_id, typed=name)
    logger.info("Library %s: %s renamed reader %s", user["household_id"],
                _log_name(user["username"]), reader_id)
    return _changed(_card(request, user), request, reader_id=reader_id)


@router.post("/api/library/readers/{reader_id}/guardians")
async def add_guardian(reader_id: RowId, request: Request, user_id: str = Form(""),
                       user=Depends(EDITOR)):
    """Add a guardian: a guardian may, and so may an owner (adopting, in the
    open). An id that does not parse is answered as one that names no owner
    or member here (triage codex-R6)."""
    outcome, guardian_id = "ok", guardians.parse_id(user_id)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, user["id"])
        if not _known(db, reader_id):
            outcome = "missing"
        elif guardian_id is None:
            outcome = "not_eligible"
        else:
            try:
                guardians.add_guardian(db, reader_id, user["id"], guardian_id)
            except guardians.NotAllowed:
                outcome = "not_guardian_or_owner"
            except guardians.NotEligible:
                outcome = "not_eligible"
    if outcome == "missing":
        return _no_reader()
    if outcome != "ok":
        return _card(request, user, error=outcome, error_for=reader_id)
    logger.info("Library %s: %s made user %s a guardian of reader %s", user["household_id"],
                _log_name(user["username"]), guardian_id, reader_id)
    resp = _card(request, user)
    # Only your own menu changes when you add yourself.
    return _changed(resp, request, reader_id=reader_id) if guardian_id == user["id"] else resp


@router.post("/api/library/readers/{reader_id}/guardians/{user_id}/remove")
async def remove_guardian(reader_id: RowId, user_id: RowId, request: Request,
                          user=Depends(EDITOR)):
    outcome = "ok"
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, user["id"])
        if not _known(db, reader_id):
            outcome = "missing"
        else:
            try:
                guardians.remove_guardian(db, reader_id, user["id"], user_id)
            except guardians.NotAllowed:
                outcome = "not_guardian"
            except guardians.NoSuchGuardian:
                outcome = "no_guardian"
            except guardians.LastGuardian:
                outcome = "last_guardian"
    if outcome == "missing":
        return _no_reader()
    if outcome == "no_guardian":
        return _missing(i18n.gettext("That person is not a guardian of this reader."))
    if outcome != "ok":
        return _card(request, user, error=outcome, error_for=reader_id)
    logger.info("Library %s: %s removed user %s as a guardian of reader %s", user["household_id"],
                _log_name(user["username"]), user_id, reader_id)
    resp = _card(request, user)
    if user_id != user["id"]:
        return resp
    return _changed(resp, request, reader_id=reader_id, gone=True)


@router.post("/api/library/readers/{reader_id}/promote")
async def promote_reader(reader_id: RowId, request: Request, username: str = Form(""),
                         password: str = Form(""), user=Depends(EDITOR)):
    """Make a reader a full account with the username and password given.
    The password is never echoed; the hash is made before the lock."""
    password_hash = (await run_in_threadpool(hash_password, password)
                     if len(password) >= PASSWORD_MIN else None)
    outcome = "ok"
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, user["id"])
        if not _known(db, reader_id):
            outcome = "missing"
        elif password_hash is None:
            outcome = "short_password"
        else:
            try:
                guardians.promote(db, reader_id, user["id"], username, password_hash)
            except guardians.BadUsername:
                outcome = "bad_username"
            except guardians.UsernameTaken:
                outcome = "username_taken"
            except guardians.NotAllowed:
                outcome = "not_guardian"
    if outcome == "missing":
        return _no_reader()
    if outcome != "ok":
        return _card(request, user, error=outcome, error_for=reader_id, typed=username)
    logger.info("Library %s: %s promoted reader %s to an account", user["household_id"],
                _log_name(user["username"]), reader_id)
    return _changed(_card(request, user), request, reader_id=reader_id, gone=True)


@router.post("/api/library/readers/{reader_id}/delete")
async def delete_reader(reader_id: RowId, request: Request, user=Depends(EDITOR)):
    """Delete a reader and its history: a guardian, or an owner for a reader
    with no guardian."""
    outcome = "ok"
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, user["id"])
        if not _known(db, reader_id):
            outcome = "missing"
        else:
            try:
                guardians.delete_reader(db, reader_id, user["id"])
            except guardians.NotAllowed:
                outcome = "not_allowed_delete"
    if outcome == "missing":
        return _no_reader()
    if outcome != "ok":
        return _card(request, user, error=outcome, error_for=reader_id)
    logger.info("Library %s: %s deleted reader %s", user["household_id"],
                _log_name(user["username"]), reader_id)
    return _changed(_card(request, user), request, reader_id=reader_id, gone=True)
