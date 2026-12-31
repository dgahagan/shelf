"""Shelf's version, the release notes that ship with it, and the check for a
newer version. For server admins.

The notes of released versions come from this copy of Shelf. Only
`POST /settings/version/check` makes a network call: at most one for each press,
whether the daily check is on or off (`app/services/update_check.py`).
"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response

from app import i18n, next_page
from app import version as shelf_version
from app.auth import require_self, require_server_admin
from app.database import get_db
from app.live_user import require_live_user
from app.services import notices, release_notes, update_check

router = APIRouter(dependencies=[Depends(require_server_admin())])


@router.get("/settings/version")
async def version_page(request: Request):
    build = shelf_version.current()  # may log, so before the connection opens
    wait = request.query_params.get("wait")
    with get_db() as db:
        # One read snapshot (G228): the state and the notice must agree.
        db.execute("BEGIN")
        previous = release_notes.updated_from(db, build)
        updates = update_check.state(db, build)
        update_notice = update_check.newer(db, build)
        # Not while reading as someone: there is no bell then either.
        close_notice = not request.state.reading_as and notices.was_updated(db, request.state.user, build)
    return request.app.state.templates.TemplateResponse(request, "version.html", {
        "build": build,
        "previous": previous,
        "releases": release_notes.releases_to_show(build, previous),
        "releases_url": release_notes.RELEASES_URL,
        "updates": updates,
        "update_notice": update_notice,
        "changelog_url": release_notes.CHANGELOG_URL,
        "close_notice": close_notice,
        # `open`: the press met an unanswered request. Once that is answered, the
        # reload that the page asked for needs no line of its own.
        "pressed_too_early": wait == "1" or (wait == "open" and updates.is_waiting),
    })


@router.post("/settings/version/seen", dependencies=[Depends(require_self)])
async def close_update_notice(request: Request):
    """The open page sends this once, while the bell still lists the update for
    this person. A GET must not write, so the page cannot do it itself. The dot
    was drawn before this, so the answer puts it out if nothing else is new."""
    user = request.state.user
    # Both can log, and `kinds` can open a connection: before the lock (G3).
    allowed = notices.kinds(user)
    build = shelf_version.current()
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        require_live_user(db, user["id"])
        notices.close_update(db, user, build)
        is_quiet = not notices.has_new(db, user, allowed, build)
    return Response(status_code=204, headers={"HX-Trigger": "bell-quiet"} if is_quiet else None)


@router.post("/settings/version/updates")
async def save_update_check(request: Request, updates: str = Form("")):
    with get_db() as db:
        update_check.set_enabled(db, updates == "1")
    return next_page.say(
        request, RedirectResponse("/settings/version#updates", status_code=303), i18n.gettext("Saved"))


@router.post("/settings/version/check")
async def check_now():
    """Ask GitHub once, whether the daily check is on or off. The press is the
    permission, and it does not turn the daily check on."""
    word = await update_check.check(update_check.MINUTE, pressed=True)
    query = ""
    if word == "wait":
        build = shelf_version.current()
        with get_db() as db:
            query = "?wait=open" if update_check.state(db, build).is_waiting else "?wait=1"
    return RedirectResponse(f"/settings/version{query}#updates", status_code=303)


@router.post("/settings/version/dismiss")
async def dismiss_update(request: Request, version: str = Form("")):
    """Take the card off Home for the signed-in person, never for a reader they
    read as (G274)."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        update_check.dismiss(db, request.state.user["id"], version)
    return RedirectResponse("/", status_code=303)
