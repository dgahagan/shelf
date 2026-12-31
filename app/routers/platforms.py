import re

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from app import i18n, next_page
from app.row_ids import RowId
from app.auth import require_server_admin
from app.database import get_db

router = APIRouter(prefix="/api/platforms", dependencies=[Depends(require_server_admin())])


def _slugify(name: str) -> str:
    """Generate a slug from a platform name: lowercase, keep alphanumeric only."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


@router.post("")
async def create_platform(request: Request, name: str = Form(...)):
    name = name.strip()
    slug = _slugify(name)
    if not slug:
        return next_page.say(
            request, RedirectResponse(url="/settings", status_code=303),
            i18n.gettext("A platform name needs at least one letter from A to Z or a digit."), refused=True)
    with get_db() as db:
        # By name too: the slug of a built-in platform can differ from its name
        # ("Nintendo Switch" is `switch`), so the slug alone lets a second one in.
        names = db.execute("SELECT name FROM game_platforms").fetchall()
        if any(_slugify(row["name"]) == slug for row in names):
            return next_page.say(
                request, RedirectResponse(url="/settings", status_code=303),
                i18n.gettext("That platform is already in the list."), refused=True)
        db.execute(
            "INSERT OR IGNORE INTO game_platforms (slug, name) VALUES (?, ?)",
            (slug, name),
        )
    return next_page.say(request, RedirectResponse(url="/settings", status_code=303), i18n.gettext("Platform added"))


@router.post("/{platform_id}/delete")
async def delete_platform(request: Request, platform_id: RowId):
    with get_db() as db:
        row = db.execute("SELECT slug FROM game_platforms WHERE id = ?", (platform_id,)).fetchone()
        if row:
            db.execute("UPDATE items SET platform = NULL WHERE platform = ?", (row["slug"],))
            db.execute("DELETE FROM game_platforms WHERE id = ?", (platform_id,))
    return next_page.say(request, RedirectResponse(url="/settings", status_code=303), i18n.gettext("Platform removed"))
