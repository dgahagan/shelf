"""What a person does with a loan that the library borrowed (#368): give it back,
change the date, or say that it was never one. Recording one is part of the edit
form (`items._save_edit`).

Each control is a plain form. The answer goes back to the page it stands on: the
form names it as `back`, and only the two words below are known (G138).

`/borrowings/bulk` is the one JSON route: Browse's bulk bar.
"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app import i18n, next_page
from app.auth import require_role
from app.config import BULK_VISIBILITY_MAX
from app.database import get_db
from app.features import require_feature
from app.json_body import json_object
from app.row_ids import RowId, id_list
from app.services import borrowings, borrowings_bulk

router = APIRouter(prefix="/api")


def _answer(request: Request, loan_id: int, back: str, write) -> JSONResponse | RedirectResponse:
    """Run `write(db)`, which answers the words for the person, or None when the loan
    is not open any more."""
    refused = False
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        loan = borrowings.loan(db, loan_id)
        if loan is None:
            return JSONResponse({"ok": False, "message": i18n.gettext("Loan not found")}, status_code=404)
        try:
            message = write(db)
        except borrowings.Refused:
            message, refused = i18n.gettext("Enter a valid date."), True
    if message is None:
        message, refused = i18n.gettext("That loan has already ended."), True
    url = "/borrowing" if back == "borrowing" else f"/item/{loan['item_id']}"
    return next_page.say(request, RedirectResponse(url=url, status_code=303), message, refused=refused)


@router.post("/borrowings/{loan_id}/return")
async def return_borrowed(request: Request, loan_id: RowId, back: str = Form(""),
                          _=Depends(require_role("editor")), __=Depends(require_feature("lending"))):
    """The item went back to its owner."""
    return _answer(request, loan_id, back, lambda db:
                   i18n.gettext("Returned") if borrowings.give_back(db, loan_id) else None)


@router.post("/borrowings/{loan_id}/due")
async def change_borrowed_due(request: Request, loan_id: RowId, due_date: str = Form(""), back: str = Form(""),
                              _=Depends(require_role("editor")), __=Depends(require_feature("lending"))):
    """A new date to bring it back, or none."""
    def write(db):
        due = borrowings.parse_due(due_date)
        if not borrowings.change(db, loan_id, due_date=due):
            return None
        return i18n.gettext("Due back: %(date)s") % {"date": due} if due else i18n.gettext("No due date")
    return _answer(request, loan_id, back, write)


@router.post("/borrowings/{loan_id}/delete")
async def forget_borrowed(request: Request, loan_id: RowId, back: str = Form(""),
                          _=Depends(require_role("editor")), __=Depends(require_feature("lending"))):
    """The box was ticked by mistake. "I own this item" stays off: Shelf does not
    know if it was on before."""
    return _answer(request, loan_id, back, lambda db: i18n.gettext(
        "The loan is deleted. If the item is yours, edit it and tick “I own this item”.")
        if borrowings.forget(db, loan_id) else None)


def _bulk_refusal(message: str) -> JSONResponse:
    return JSONResponse({"ok": False, "message": message}, status_code=400)


@router.post("/borrowings/bulk")
async def bulk_borrowed(request: Request, _=Depends(require_role("editor")),
                        __=Depends(require_feature("lending"))):
    """Borrowed from and Due back for a Browse selection (`services/borrowings_bulk`).

    Body: `{item_ids, lender, due_date, not_owned}`. `skipped_ids` in the answer are
    the items that were left alone, and `message` says why.
    """
    data = await json_object(request) or {}
    ids = id_list(data.get("item_ids"), BULK_VISIBILITY_MAX)
    lender, due_date = (data.get(name) or "" for name in ("lender", "due_date"))
    if ids is None:
        return _bulk_refusal(i18n.gettext("Invalid item IDs"))
    if not ids:
        return _bulk_refusal(i18n.gettext("No items selected"))
    if not isinstance(lender, str) or not isinstance(due_date, str):
        return _bulk_refusal(i18n.gettext("Invalid request"))
    try:
        lender = borrowings.clean_lender(lender)
        due_date = borrowings.parse_due(due_date)
    except borrowings.Refused as e:
        return _bulk_refusal(
            i18n.gettext("Borrowed from can have at most 100 characters. Nothing was saved.")
            if e.code == "lender_too_long" else i18n.gettext("Enter a valid date."))
    if not lender and not due_date:
        return _bulk_refusal(i18n.gettext("Fill in Borrowed from or Due back."))
    with get_db() as db:
        # What is owned, borrowed or in Trash is read under the lock that writes (G18).
        db.execute("BEGIN IMMEDIATE")
        result = borrowings_bulk.record(
            db, ids, lender=lender, due_date=due_date, not_owned=data.get("not_owned") is True)
    return JSONResponse({"ok": bool(result.changed or result.same), "updated": result.changed,
                         "skipped_ids": result.skipped_ids, "message": borrowings_bulk.sentence(result)})
