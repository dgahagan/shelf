"""A reader's finished Audiobookshelf listens, on the Account page.

`POST /api/account/audiobookshelf/finished` reads the caller's own account,
says what an import would do, and writes nothing. It is a POST so that nothing
prefetches it. `POST /api/account/audiobookshelf/import` reads the account
again and writes the rows the reader ticked. The key and its rules are `account.py`'s, the matching and the
rules for a finish `app/services/abs_finished.py`'s.

Every refusal answers 200 with the sentence in the fragment: htmx does not
swap a 4xx (G145). The role comes before the feature, as on every gated route.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import i18n
from app.auth import require_role
from app.database import get_db
from app.features import feature_enabled, require_feature
from app.routers import account
from app.services import abs_finished, audiobookshelf, user_settings

router = APIRouter()


async def _read_account(
    user_id: int,
) -> tuple[audiobookshelf.FinishedListens | None, abs_finished.Account | None, str]:
    """`(listens, account, "")` for the caller, or `(None, None, sentence)` that
    says why not. `account` is read with the key, before the call: read after
    it, a key replaced during the call would look unchanged."""
    with get_db() as db:  # closed before the call
        db.execute("BEGIN")
        state, url, key = user_settings.abs_key_for(db, user_id)
        stored_key = user_settings.raw(db, user_id, "abs_token")
    if state == "no_server":
        return None, None, account.abs_no_server()
    if state == "address_changed":
        return None, None, account.abs_address_changed()
    if state != "ready":
        return None, None, i18n.gettext("Save your Audiobookshelf key first")
    if url_err := audiobookshelf.validate_url(url):
        return None, None, url_err
    result = await audiobookshelf.finished_listens(url, key)
    if isinstance(result, audiobookshelf.AbsFailure):
        return None, None, account.abs_failure_message(result.kind)
    return result, abs_finished.Account(url, stored_key), ""


def _hardcover_may_undo(user_id: int) -> bool:
    """Whether a Hardcover sync runs for the caller, and so can set a status back."""
    if not feature_enabled("hardcover"):
        return False
    with get_db() as db:
        return bool(user_settings.effective_hardcover_token(db, user_id))


@router.post("/api/account/audiobookshelf/finished", response_class=HTMLResponse)
async def preview_finished(request: Request, user=Depends(require_role("viewer")),
                           _=Depends(require_feature("abs_sync"))):
    """List the caller's finished books and what importing each would do."""
    listens, _account, error = await _read_account(user["id"])
    context = {"error": error}
    if listens is not None:
        context.update(
            listens=listens,
            preview=abs_finished.preview(user, listens),
            active_library=user["household_id"],
            several_libraries=len(user["households"]) > 1,
            hardcover_may_undo=_hardcover_may_undo(user["id"]),
        )
    return request.app.state.templates.TemplateResponse(
        request, "fragments/abs_finished_preview.html", context)


def _refuse(request: Request, error: str, *, target: str = "") -> HTMLResponse:
    """The sentence alone, over the preview or, with `target`, inside it."""
    return request.app.state.templates.TemplateResponse(
        request, "fragments/abs_finished_preview.html", {"error": error},
        headers={"HX-Retarget": target} if target else None)


@router.post("/api/account/audiobookshelf/import", response_class=HTMLResponse)
async def import_finished(request: Request, user=Depends(require_role("viewer")),
                          _=Depends(require_feature("abs_sync"))):
    """Import the ticked rows of a preview.

    The form is read here, not through `Form()`, which would refuse a long one
    with a 400 nobody sees (G184). The slack over the cap is the form's two
    other fields, and lets a form just over it reach the count below.
    """
    cap = abs_finished.ABS_FINISHED_MAX
    over_cap = i18n.gettext("Select at most %(num)s books to import at once.") % {"num": cap}
    unreadable = i18n.gettext("That selection could not be read. Check for finished books again.")
    try:
        form = await request.form(max_fields=cap + 5)
    except StarletteHTTPException as exc:
        too_many = str(exc.detail).startswith("Too many fields")
        return _refuse(request, over_cap if too_many else unreadable)
    posted, account_id = form.getlist("pick"), form.get("account_id")
    if len(posted) > cap:
        return _refuse(request, over_cap)
    picks = [abs_finished.parse_pick(value) for value in posted]
    if None in picks or not isinstance(account_id, str) or not account_id:
        return _refuse(request, unreadable)
    if not picks:
        # Inside the preview, which stays, so the reader can tick one.
        return _refuse(request, i18n.gettext("No book is selected."),
                       target="#abs-finished-refusal")

    listens, read_with, error = await _read_account(user["id"])
    if listens is None:
        return _refuse(request, error)
    if listens.account_id != account_id:
        return _refuse(request, i18n.gettext(
            "Your key now opens another Audiobookshelf account. Nothing was imported. "
            "Check for finished books again."))
    # In a thread: hundreds of transactions would hold up every other request.
    result = await run_in_threadpool(abs_finished.run_import, user, listens, picks, read_with)
    return request.app.state.templates.TemplateResponse(
        request, "fragments/abs_finished_result.html",
        {"result": result, "more": form.get("more") == "1"})
