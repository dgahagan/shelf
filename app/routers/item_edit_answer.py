"""The answer of a save of the edit form.

Not a router: `items.update_item` calls `answer` with what `_save_edit` returned,
after the write block has closed, because this module opens its own connection
and draws a template (G3, G112). A refusal is a code; its words are in
`fragments/item_edit_refusal.html`, which the edit page includes too (G58).
"""

from dataclasses import dataclass

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app import i18n, nav, next_page
from app.database import get_db
from app.services import item_write


@dataclass(frozen=True)
class Refusal:
    """Why nothing was saved. `trashed` is the id of the item in Trash that
    holds the identifier, never its title."""
    code: str
    trashed: int | None = None


#: The item is gone or in Trash: a 404 in both forms, because no form is left to correct.
NOT_FOUND = Refusal("not_found")

#: Saved, but not the loan: the one that the form showed has ended since (`borrowings.form_change`).
LOAN_ENDED = Refusal("loan_ended")


def answer(request: Request, item_id: int, from_, refusal: Refusal | None) -> Response:
    """`from_` is the form's own `from`, and no `refusal` means saved. So does `LOAN_ENDED`, with a message.

    htmx swaps no 4xx and follows a 303 by itself, so it gets a refusal as a
    fragment with a 200 (G145) and a save as `HX-Redirect`, which
    `BasePathHeadersMiddleware` prefixes. The plain form gets redirects."""
    if refusal == NOT_FOUND:
        return HTMLResponse(i18n.gettext("Not found"), status_code=404)
    htmx = request.headers.get("HX-Request") == "true"
    back_key = nav.back_target(from_)["key"]
    query = [f"from={back_key}"] if back_key else []
    if refusal is None or refusal == LOAN_ENDED:
        url = _address(f"/item/{item_id}", query)
        if htmx:
            resp = Response(headers={"HX-Redirect": url})
        else:
            resp = RedirectResponse(url=url, status_code=303)
        if refusal:
            return next_page.say(request, resp, i18n.gettext(
                "Saved, but not as borrowed: the loan that this page showed has ended in the meantime. "
                "If you borrowed the item again, tick Borrowed once more."), refused=True)
        return next_page.say(request, resp, i18n.gettext("Saved"))
    if htmx:
        return request.app.state.templates.TemplateResponse(
            request, "fragments/item_edit_refusal.html",
            {"error": refusal.code, "trashed_title": _trashed_title(refusal.trashed)})
    query.append(f"error={refusal.code}")
    # The id only: the page looks the title up itself, so no user text is ever
    # echoed back through the query string (G58).
    if refusal.trashed is not None:
        query.append(f"trashed={refusal.trashed}")
    return RedirectResponse(url=_address(f"/item/{item_id}/edit", query), status_code=303)


def _address(path: str, query: list[str]) -> str:
    return path + ("?" + "&".join(query) if query else "")


def _trashed_title(item_id: int | None) -> str | None:
    if item_id is None:
        return None
    with get_db() as db:
        return item_write.trashed_title(db, item_id)
