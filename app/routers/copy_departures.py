"""Record, correct and undo that a copy left, from the item page.

The rules are `app.services.copy_departures`; these routes carry them to the
form and back. Every route is `editor`. The form replaces the copies block, as
the Edit panel does, and a saved form answers with the block again.

**Each POST opens its block with `BEGIN IMMEDIATE`** (G18): the live-copy
count, the loan and the ownership decide the write. The row is looked up before
any field is judged, so another household's id answers as a missing one.
Nothing here logs under that lock (G3).

**How a refusal reaches the person** (G145). htmx swaps no 4xx body, so one
they can correct answers 200 with the form, their values and the message. The
form is built again from a read made after the rollback: if the other copy left
since it was opened, it now asks about ownership. A form that no longer applies
answers 404 or 409, with a toast.

**When `owned` changed, the page reloads.** The Wishlist badge, the price, the
buy links and the series line all follow ownership and are outside the block.
"""

import json
from datetime import date

from fastapi import APIRouter, Depends, Form, Request

from app import i18n, row_ids
from app.auth import require_role
from app.database import get_db
from app.routers import item_copies as copies_router
from app.routers import items_common
from app.services import copy_departures as rules
from app.services import item_copies

router = APIRouter(prefix="/api")

#: Refusals that mean the form itself no longer applies.
_FORM_IS_STALE = ("has_copy", "no_copy")


def _no_item():
    return copies_router._refusal(i18n.gettext("Item not found"), 404)


def _no_copy():
    return copies_router._refusal(i18n.gettext("Copy not found"), 404)


def _typed(left_on: str | None = Form(None), reason: str | None = Form(None),
           note: str | None = Form(None), ownership: str | None = Form(None)) -> dict:
    """The submitted form. A blank field arrives as `None` (G87), which every
    rule reads as blank."""
    return {"on": left_on, "reason": reason, "note": note, "ownership": ownership}


def _form(request: Request, db, item_id: int, copy_id: int | None, *,
          typed: dict | None = None, error: rules.DepartureRefused | None = None):
    """The form as the rows are now, or the refusal when none applies.

    `copy_id` is `None` for an item with no copy row. A live copy gets the form
    to record, one that has left the form to correct. `typed` and `error` are a
    refused submission's values and its reason.
    """
    item = copies_router._item_with_location(db, item_id)
    if item is None:
        return _no_item()
    copy = departed = None
    if copy_id is None:
        try:
            rules.check_without_copy(db, item)
        except rules.DepartureRefused as exc:
            return copies_router._refusal(str(exc), 409)
    else:
        copy = next((c for c in item_copies.copies_for_item(db, item_id)
                     if c["id"] == copy_id), None)
        if copy is None:
            copy = departed = item_copies.departed_copy(db, item_id, copy_id)
        if copy is None:
            return _no_copy()
    today = date.today().isoformat()
    if typed is None:
        typed = ({"on": departed["left_on"], "reason": departed["left_reason"],
                  "note": departed["left_note"]} if departed else {"on": today})
    return request.app.state.templates.TemplateResponse(
        request, "fragments/item_copy_departure.html",
        {
            "item_id": item_id,
            "copy": copy,
            "correcting": departed is not None,
            "reasons": [(key, rules.reason_label(key)) for key in rules.REASONS],
            "ask_ownership": departed is None and rules.asks_ownership(db, item, copy_id),
            "today": today,
            "typed": typed,
            "error": {"code": error.code, "message": str(error)} if error else None,
        },
    )


def _refused(request: Request, db, item_id: int, copy_id: int | None,
             typed: dict, error: rules.DepartureRefused):
    """Answer a refusal: release the lock, then the toast or the form."""
    db.rollback()
    if error.code in _FORM_IS_STALE:
        return copies_router._refusal(str(error), 409)
    db.execute("BEGIN")  # one snapshot for the form's own reads (G228)
    return _form(request, db, item_id, copy_id, typed=typed, error=error)


def _saved(request: Request, db, item_id: int, copy_id: int, message: str, *,
           places_changed: bool = True, reload: bool = False):
    """The block again, with the toast, and the focus on the Edit of the copy it
    was about: the control that was pressed is gone by then. `reload`, when the
    item's ownership changed, loads the page again, and that event carries the
    toast and the focus itself."""
    focus = f"copy-edit-{copy_id}"
    resp = copies_router._render_block(request, db, item_id, places_changed=places_changed,
                                       focus=None if reload else focus)
    if reload:
        # On `body`: a swap that removed the control would swallow the event,
        # and the page would keep saying what the item was before.
        resp.headers["HX-Trigger"] = json.dumps({"shelfReloadWithToast": {
            "target": "body", "message": message, "type": "success",
            "focus": focus}})
    else:
        resp.headers["HX-Trigger"] = items_common._toast_header(message)
    return resp


def _recorded(request: Request, db, item_id: int, result: dict):
    message = (
        i18n.gettext("Copy #%(n)s recorded as gone. The item is no longer marked as owned.")
        if result["became_unowned"] else i18n.gettext("Copy #%(n)s recorded as gone")
    ) % {"n": result["copy_number"]}
    return _saved(request, db, item_id, result["copy_id"], message,
                  reload=result["became_unowned"])


@router.get("/items/{item_id}/departure")
async def item_form(request: Request, item_id: row_ids.RowId,
                    _=Depends(require_role("editor"))):
    """The form for an owned item with no copy row."""
    with get_db() as db:
        db.execute("BEGIN")
        return _form(request, db, item_id, None)


# Not `/items/{item_id}/copies/departure`: `item_copies.update_copy` would
# match that first and answer that "departure" is no copy id (G119).
@router.post("/items/{item_id}/departure")
async def record_item(request: Request, item_id: row_ids.RowId,
                      typed: dict = Depends(_typed), _=Depends(require_role("editor"))):
    """Record that an owned item left, though it never had a copy row."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        item = copies_router._item_with_location(db, item_id)
        if item is None:
            db.rollback()
            return _no_item()
        try:
            result = rules.record_without_copy(db, item, **typed)
        except rules.DepartureRefused as exc:
            return _refused(request, db, item_id, None, typed, exc)
        return _recorded(request, db, item_id, result)


@router.get("/items/{item_id}/copies/{copy_id}/departure")
async def copy_form(request: Request, item_id: row_ids.RowId, copy_id: row_ids.RowId,
                    _=Depends(require_role("editor"))):
    """The form to record a departure, or to correct one already recorded."""
    with get_db() as db:
        db.execute("BEGIN")
        return _form(request, db, item_id, copy_id)


@router.post("/items/{item_id}/copies/{copy_id}/departure")
async def record_copy(request: Request, item_id: row_ids.RowId, copy_id: row_ids.RowId,
                      typed: dict = Depends(_typed), _=Depends(require_role("editor"))):
    """Record that a live copy left. One that has already left answers 404, so
    an old tab cannot overwrite a departure."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        item = copies_router._item_with_location(db, item_id)
        if item is None:
            db.rollback()
            return _no_item()
        try:
            result = rules.record(db, item, copy_id, **typed)
        except rules.DepartureRefused as exc:
            return _refused(request, db, item_id, copy_id, typed, exc)
        if result is None:
            db.rollback()
            return _no_copy()
        return _recorded(request, db, item_id, result)


@router.post("/items/{item_id}/copies/{copy_id}/departure/edit")
async def correct_copy(request: Request, item_id: row_ids.RowId, copy_id: row_ids.RowId,
                       typed: dict = Depends(_typed), _=Depends(require_role("editor"))):
    """Correct the date, reason and note of a copy that has left."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            corrected = rules.correct(db, item_id, copy_id, on=typed["on"],
                                      reason=typed["reason"], note=typed["note"])
        except rules.DepartureRefused as exc:
            return _refused(request, db, item_id, copy_id, typed, exc)
        if not corrected:
            db.rollback()
            return _no_copy()
        return _saved(request, db, item_id, copy_id, i18n.gettext("Departure saved"),
                      places_changed=False)


@router.post("/items/{item_id}/copies/{copy_id}/departure/return")
async def return_copy(request: Request, item_id: row_ids.RowId, copy_id: row_ids.RowId,
                      _=Depends(require_role("editor"))):
    """Put a copy that left back into the collection."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        result = rules.put_back(db, item_id, copy_id)
        if result is None:
            db.rollback()
            return _no_copy()
        message = (
            i18n.gettext("Copy #%(n)s is back, and the item is marked as owned again.")
            if result["became_owned"] else i18n.gettext("Copy #%(n)s is back")
        ) % {"n": result["copy_number"]}
        return _saved(request, db, item_id, copy_id, message, reload=result["became_owned"])
