"""Save, rename and delete a Browse search from the Browse panel.

Every route answers `fragments/saved_searches.html`, the contents of
`#saved-searches`. It is open to a viewer: a saved search is the reader's own,
as a rating is. Every write goes through `app/services/saved_searches.py`; its
caller (here) takes the lock and re-checks the reader.

Every refusal answers 200 with the sentence in the panel, because htmx swaps
no 4xx body (G145). The fields are plain strings for the same reason: a typed
parameter would answer bad input with a 422. A refused save or rename keeps
what was typed.

All three requests carry the library the panel was drawn for (G226): hidden
fields on Save and Rename, a query parameter on Delete. Every tab shares one
active library, so a tab left open may be showing another one. Checked
under the lock, before the search: this library, and still a member of it. A
different library, or a reader removed from this one during the request, writes
nothing and gets no form, only a link to reload: a Save form there would store
this tab's filters, which describe the old library, in the new one. Past that
check, a search that is missing, deleted or another reader's gets one answer,
so the answer does not say which.
"""

from fastapi import APIRouter, Depends, Form, Request

from app import browse_filters, household, i18n, live_user
from app.auth import require_role
from app.database import get_db
from app.routers import items_common
from app.row_ids import RowId
from app.services import browse_query, membership, saved_searches

router = APIRouter()

#: The outcome the template words for a conflicting type selection. The
#: service never returns it: the route refuses that before calling `save`.
TYPE_CONFLICT = "type_conflict"


def _render(request: Request, ctx: dict, toast: str | None = None):
    """The panel. Called after the caller's `get_db()` block: the template
    wrapper can log, and a log inside the write transaction would wait on the
    caller's own lock (G3).

    The context is `saved_panel` (`saved_searches.panel`), or `saved_changed`
    for the library-changed answer; `saved_outcome` (a refusal, or `gone`);
    `saved_focus` (`row`, `name`, `rename` or `heading`) with `saved_row` (a
    row id) and `saved_typed` (the refused text). The page passes none of the
    focus keys, so a load never takes focus (G188).
    """
    resp = request.app.state.templates.TemplateResponse(
        request, "fragments/saved_searches.html", ctx)
    if toast:
        resp.headers["HX-Trigger"] = items_common._toast_header(toast)
    return resp


def _on_row(result, ctx: dict, toast: str, typed: str) -> str | None:
    """Fill `ctx` from a save's or rename's result; the toast on success."""
    if result.outcome == saved_searches.SAVED:
        ctx.update(saved_focus="row", saved_row=result.id)
        return toast
    ctx.update(saved_outcome=result.outcome, saved_typed=typed)
    if result.outcome == saved_searches.GONE:
        ctx["saved_focus"] = "heading"
    elif result.id is None:
        ctx["saved_focus"] = "name"
    else:
        ctx.update(saved_focus="rename", saved_row=result.id)
    return None


@router.post("/api/saved-searches")
async def save_search(request: Request, household_id: str = Form(""), name: str = Form(""),
                      _=Depends(require_role("viewer"))):
    """Save the posted filters, which are the page's own controls, under `name`."""
    values = browse_query.read_values(await request.form())
    ctx: dict = {}
    toast = None
    with get_db() as db:
        # The lock first, then the reader re-checked under it (G18, G209).
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, household.scope_user(db))
        if not membership.is_current_member_library(db, household_id):
            ctx["saved_changed"] = True
        else:
            type_error = browse_filters.type_selection_error(values)
            if type_error:
                ctx.update(saved_outcome=TYPE_CONFLICT, saved_typed=name, saved_focus="name",
                           saved_type_error=i18n.gettext(type_error))
            else:
                toast = _on_row(saved_searches.save(db, name, values), ctx,
                                i18n.gettext("Search saved"), name)
            ctx["saved_panel"] = saved_searches.panel(db)
    return _render(request, ctx, toast)


@router.post("/api/saved-searches/{search_id}/rename")
async def rename_search(request: Request, search_id: RowId, household_id: str = Form(""),
                        name: str = Form(""), _=Depends(require_role("viewer"))):
    """Give one search another name."""
    ctx: dict = {}
    toast = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, household.scope_user(db))
        if not membership.is_current_member_library(db, household_id):
            ctx["saved_changed"] = True
        else:
            toast = _on_row(saved_searches.rename(db, search_id, name), ctx,
                            i18n.gettext("Search renamed"), name)
            ctx["saved_panel"] = saved_searches.panel(db)
    return _render(request, ctx, toast)


@router.delete("/api/saved-searches/{search_id}")
async def delete_search(request: Request, search_id: RowId, household_id: str = "",
                        _=Depends(require_role("viewer"))):
    """Delete one search. The page asks first."""
    ctx: dict = {}
    toast = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, household.scope_user(db))
        if not membership.is_current_member_library(db, household_id):
            ctx["saved_changed"] = True
        else:
            result = saved_searches.delete(db, search_id)
            ctx["saved_focus"] = "heading"
            if result.outcome == saved_searches.GONE:
                ctx["saved_outcome"] = saved_searches.GONE
            else:
                toast = i18n.gettext("Search deleted")
            ctx["saved_panel"] = saved_searches.panel(db)
    return _render(request, ctx, toast)
