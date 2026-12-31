"""The tags and the default location of a series, on its own page (#342).

Four routes, and each answers with the fragment drawn again. The rules live in
`app/services/series_defaults.py`; what a book gets when it joins a series
happens in the item write funnels, not here.

`{name:path}`, as on the other series routes, because a name can hold a slash.
A refusal keeps its 4xx, and a toast says it (G145).
"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from app import i18n, numbers
from app.auth import require_role
from app.database import get_db
from app.features import require_feature
from app.routers import items_common
from app.routers.series import store_default_location
from app.routers.tags import added_toast
from app.row_ids import RowId
from app.services import series_defaults, tags as tags_svc
from app.services.locations import LocationNotFound

router = APIRouter()


def _refuse(message: str, status: int) -> HTMLResponse:
    return HTMLResponse(message, status_code=status,
                        headers={"HX-Trigger": items_common._toast_header(message, "error")})


def _change(request: Request, name: str, write):
    """Run `write(db, name)` on a series that has a live book, and draw the
    fragment from what is stored then. The check and the write share the lock
    (G18). Returns the response and what `write` answered."""
    name = name.strip()
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not name or not series_defaults.has_books(db, name):
            db.rollback()
            return _refuse(i18n.gettext("Series not found"), 404), None
        answer = write(db, name)
        context = series_defaults.for_page(db, name)
    return request.app.state.templates.TemplateResponse(
        request, "fragments/series_tags.html",
        {"series_name": name, "series_tags": context}), answer


@router.post("/api/series/{name:path}/tags/apply")
async def give_to_all(request: Request, name: str, _=Depends(require_role("editor")),
                      __=Depends(require_feature("series"))):
    """Add the tags of the series to every book in it now."""
    resp, changed = _change(request, name, series_defaults.give_to_all)
    if changed is not None:
        resp.headers["HX-Trigger"] = items_common._toast_header(
            i18n.ngettext("Added the tags to %(count)s book", "Added the tags to %(count)s books",
                          changed) % {"count": changed})
    return resp


@router.post("/api/series/{name:path}/tags")
async def add_tag(request: Request, name: str, tag: str = Form("", alias="name"),
                  _=Depends(require_role("editor")), __=Depends(require_feature("series"))):
    """Give the series one tag. No book changes."""
    tag = tags_svc.normalize_tag(tag)
    if not tag:
        return _refuse(i18n.gettext("Tag name required"), 400)

    def write(db, series):
        before = series_defaults.tags_of(db, series)
        series_defaults.add_tag(db, series, tag)
        return before, series_defaults.tags_of(db, series)

    resp, answer = _change(request, name, write)
    if answer is not None:
        resp.headers["HX-Trigger"] = added_toast(*answer, tag)
    return resp


@router.delete("/api/series/{name:path}/tags/{tag_id}")
async def remove_tag(request: Request, name: str, tag_id: RowId,
                     _=Depends(require_role("editor")), __=Depends(require_feature("series"))):
    """Take one tag off the series. No book changes. A tag that somebody took
    off meanwhile is no error: the fragment shows what is stored."""

    def write(db, series):
        before = {t["id"]: t["name"] for t in series_defaults.tags_of(db, series)}
        return before, series_defaults.remove_tag(db, series, tag_id)

    resp, answer = _change(request, name, write)
    if answer is None:
        return resp
    before, removed = answer
    if removed:
        resp.headers["HX-Trigger"] = items_common._toast_header(
            i18n.gettext("Tag removed: %(tag)s") % {"tag": before[tag_id]})
    beside = items_common.neighbour(list(before), tag_id)
    return items_common.with_focus(
        resp, f"series-tag-remove-{beside}" if beside else "series-tag-name")


@router.post("/api/series/{name:path}/default-location")
async def set_default_location(request: Request, name: str, location_id: str = Form(""),
                               _=Depends(require_role("editor")),
                               __=Depends(require_feature("series"))):
    """Set the location of a book that joins the series, or clear it. No book
    moves."""
    chosen = numbers.whole(location_id, 1) if location_id else None

    def write(db, series):
        if location_id and not (chosen and db.execute(
                "SELECT 1 FROM locations_live WHERE id = ?", (chosen,)).fetchone()):
            raise LocationNotFound
        store_default_location(db, series, chosen)
        return True

    try:
        resp, saved = _change(request, name, write)
    except LocationNotFound:
        return _refuse(i18n.gettext("Location not found"), 404)
    if saved:
        resp.headers["HX-Trigger"] = items_common._toast_header(
            i18n.gettext("Default location saved") if chosen
            else i18n.gettext("Default location cleared"))
    return resp
