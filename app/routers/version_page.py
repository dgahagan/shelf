"""Shelf's version and the release notes that ship with it. For server admins.

Everything comes from this copy of Shelf and its database: no network call.
"""

from fastapi import APIRouter, Depends, Request

from app import version
from app.auth import require_server_admin
from app.database import get_db
from app.services import release_notes

router = APIRouter(dependencies=[Depends(require_server_admin())])


@router.get("/settings/version")
async def version_page(request: Request):
    build = version.current()
    with get_db() as db:
        previous = release_notes.updated_from(db, build)
    return request.app.state.templates.TemplateResponse(request, "version.html", {
        "build": build,
        "previous": previous,
        "releases": release_notes.releases_to_show(build, previous),
        "releases_url": release_notes.RELEASES_URL,
    })
