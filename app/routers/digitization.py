"""Recording whether a disc or tape has been copied to a server.

The state and its note are shared library facts, so writing them takes an
editor. The rules for both values live in `app/services/digitization.py`.
Shared helpers live in `items_common`; import the module and call through it
so tests can patch.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse

from app import i18n, row_ids
from app.auth import require_role
from app.config import BULK_VISIBILITY_MAX
from app.database import get_db
from app.features import require_feature
from app.routers import items_common
from app.row_ids import RowId
from app.services import digitization
from app.services.item_write import DigitizationNoteTooLong, update_item_fields, update_items_fields

router = APIRouter(prefix="/api/digitization")

_ITEM_SQL = "SELECT * FROM items_live WHERE id = ?"


def _refusal(message: str, status_code: int) -> HTMLResponse:
    """A 4xx htmx will not swap, so the error toast is the visible channel (G145)."""
    resp = HTMLResponse(message, status_code=status_code)
    resp.headers["HX-Trigger"] = items_common._toast_header(message, "error")
    return resp


@router.post("/items/{item_id}")
async def set_item_digitization(request: Request, item_id: RowId,
                                _=Depends(require_role("editor")),
                                _f=Depends(require_feature("digitization"))):
    """Set one item's state, and its note when the request sends one.

    `state` is required. A request without `note` leaves the note alone, and
    an empty `note` clears it. The form is read here and not through `Form()`
    parameters: FastAPI hands a blank field over as a missing one, and a note
    could then never be cleared (G87).

    Answers the contents of `#digitization-control`. A note that is too long
    answers 200 as well, with the form open and the typed text in it: htmx
    swaps no 4xx body, and the text must not be lost.
    """
    form = await request.form()
    state, note = form.get("state"), form.get("note")
    typed = None
    with get_db() as db:
        # The write lock first (G18): an owner could otherwise hide, sell or
        # trash the item between these checks and the write.
        db.execute("BEGIN IMMEDIATE")
        # The visibility gate: the funnel writes physical rows. It comes before
        # the fields are judged, so a bad field cannot tell an item of another
        # library from a missing one.
        item = db.execute(_ITEM_SQL, (item_id,)).fetchone()
        if item is None:
            db.rollback()
            return _refusal(i18n.gettext("Not found"), 404)
        if not digitization.takes(item):
            db.rollback()
            return _refusal(i18n.gettext(
                "Only owned DVDs, CDs, vinyl and cassettes can be marked as digitized."), 400)
        try:
            fields = {"digitization": digitization.from_choice(state)}
            if "note" in form:
                # A file part is not text; the page never sends one.
                if not isinstance(note, str):
                    raise ValueError("note is not text")
                fields["digitization_note"] = note
        except ValueError:
            db.rollback()
            return _refusal(i18n.gettext("Choose one of the listed states."), 400)
        try:
            update_item_fields(db, item_id, fields)
        except DigitizationNoteTooLong:
            db.rollback()
            typed = {"state": state, "note": note}
        else:
            item = db.execute(_ITEM_SQL, (item_id,)).fetchone()

    resp = request.app.state.templates.TemplateResponse(
        request, "fragments/digitization_control.html",
        {"item": item, "typed": typed, "saved": typed is None})
    if typed is None:
        one_tap = fields == {"digitization": "done"}
        resp.headers["HX-Trigger"] = items_common._toast_header(
            i18n.gettext("Marked as digitized") if one_tap
            else i18n.gettext("Digitization saved"))
    return resp


def _bulk_refusal(message: str) -> JSONResponse:
    return JSONResponse({"ok": False, "message": message}, status_code=400)


@router.post("/bulk")
async def set_bulk_digitization(request: Request,
                                _=Depends(require_role("editor")),
                                _f=Depends(require_feature("digitization"))):
    """Set the state of every selected item that takes one; leave the rest.

    Body: `{item_ids, state}`. Only the state is written, never a note, so
    any other key is ignored. Items that take no state are counted in `left`
    and not touched; trashed items and other libraries' ids are in neither
    number.
    """
    try:
        data = await request.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return _bulk_refusal(i18n.gettext("Invalid item IDs"))
    ids = row_ids.id_list(data.get("item_ids"), BULK_VISIBILITY_MAX)
    if ids is None:
        return _bulk_refusal(i18n.gettext("Invalid item IDs"))
    if not ids:
        return _bulk_refusal(i18n.gettext("No items selected"))
    try:
        state = digitization.from_choice(data.get("state"))
    except ValueError:
        return _bulk_refusal(i18n.gettext("Choose one of the listed states."))
    with get_db() as db:
        # Liveness and the write share the lock, so a stale selection never
        # writes to a row trashed or sold meanwhile (G18). items_live also
        # drops another library's ids.
        db.execute("BEGIN IMMEDIATE")
        marks = ",".join("?" for _ in ids)
        rows = db.execute(
            f"SELECT id, owned, media_type FROM items_live WHERE id IN ({marks})",
            ids).fetchall()
        fits = [r["id"] for r in rows if digitization.takes(r)]
        left = len(rows) - len(fits)
        if not fits:
            db.rollback()
            return JSONResponse({
                "ok": False, "updated": 0, "left": left,
                "message": i18n.gettext(
                    "Only owned DVDs, CDs, vinyl and cassettes take this, "
                    "so nothing was changed.")})
        updated = update_items_fields(db, fits, {"digitization": state})
    message = i18n.ngettext("Updated %(num)s item.", "Updated %(num)s items.",
                            updated) % {"num": updated}
    if left:
        message += " " + i18n.ngettext(
            "%(num)s was left alone: only owned DVDs, CDs, vinyl and cassettes take this.",
            "%(num)s were left alone: only owned DVDs, CDs, vinyl and cassettes take this.",
            left) % {"num": left}
    return {"ok": True, "updated": updated, "left": left, "message": message}
