import re

from fastapi import APIRouter, Depends, Form
from fastapi.responses import RedirectResponse

from app.row_ids import RowId
from app.auth import require_server_admin
from app.database import get_db

router = APIRouter(prefix="/api/platforms", dependencies=[Depends(require_server_admin())])


def _slugify(name: str) -> str:
    """Generate a slug from a platform name: lowercase, keep alphanumeric only."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


@router.post("")
async def create_platform(name: str = Form(...)):
    name = name.strip()
    slug = _slugify(name)
    if not slug:
        return RedirectResponse(url="/settings", status_code=303)
    with get_db() as db:
        # By name too: the slug of a built-in platform can differ from its name
        # ("Nintendo Switch" is `switch`), so the slug alone lets a second one in.
        names = db.execute("SELECT name FROM game_platforms").fetchall()
        if any(_slugify(row["name"]) == slug for row in names):
            return RedirectResponse(url="/settings", status_code=303)
        db.execute(
            "INSERT OR IGNORE INTO game_platforms (slug, name) VALUES (?, ?)",
            (slug, name),
        )
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/{platform_id}/delete")
async def delete_platform(platform_id: RowId):
    with get_db() as db:
        row = db.execute("SELECT slug FROM game_platforms WHERE id = ?", (platform_id,)).fetchone()
        if row:
            db.execute("UPDATE items SET platform = NULL WHERE platform = ?", (row["slug"],))
            db.execute("DELETE FROM game_platforms WHERE id = ?", (platform_id,))
    return RedirectResponse(url="/settings", status_code=303)
