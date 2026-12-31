"""Shelf's version, the release notes that ship with it, and the check for a
newer version. For server admins.

The notes of released versions come from this copy of Shelf. Only
`POST /settings/version/check` makes a network call: at most one for each press,
whether the daily check is on or off (`app/services/update_check.py`).
"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from app import i18n, next_page
from app import version as shelf_version
from app.auth import require_server_admin
from app.database import get_db
from app.services import release_notes, update_check

router = APIRouter(dependencies=[Depends(require_server_admin())])


@router.get("/settings/version")
async def version_page(request: Request):
    build = shelf_version.current()  # may log, so before the connection opens
    with get_db() as db:
        # One read snapshot (G228): the state and the notice must agree.
        db.execute("BEGIN")
        previous = release_notes.updated_from(db, build)
        updates = update_check.state(db, build)
        update_notice = update_check.newer(db, build)
    return request.app.state.templates.TemplateResponse(request, "version.html", {
        "build": build,
        "previous": previous,
        "releases": release_notes.releases_to_show(build, previous),
        "releases_url": release_notes.RELEASES_URL,
        "updates": updates,
        "update_notice": update_notice,
        "pressed_too_early": request.query_params.get("wait") == "1",
    })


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
    query = "?wait=1" if word == "wait" else ""
    return RedirectResponse(f"/settings/version{query}#updates", status_code=303)


@router.post("/settings/version/dismiss")
async def dismiss_update(request: Request, version: str = Form("")):
    """Take the card off Home for the signed-in person, never for a reader they
    read as (G274)."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        update_check.dismiss(db, request.state.user["id"], version)
    return RedirectResponse("/", status_code=303)
