"""Browse reads beside the results list: the random pick ("Surprise me").

Split out of `app/routers/items.py`, which sits at its size cap
(`tests/test_module_sizes.py`). The type-selection refusal lives here so
`/api/search` and `/api/browse/random` answer a bad selection identically;
`items.py` calls it through the module. Shared helpers live in
`items_common`; import the module and call through it so tests can patch.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response

from app import browse_filters, i18n
from app.auth import require_role
from app.database import get_db
from app.routers import items_common
from app.services import browse_query

router = APIRouter(prefix="/api")


def type_selection_refusal(values: dict) -> HTMLResponse | None:
    """The 422 for a bad type selection, or None when the selection is fine.

    The body is the translated message; htmx never swaps a 4xx body, so the
    `HX-Trigger` toast is the channel the user actually sees (G145).
    """
    type_error = browse_filters.type_selection_error(values)
    if not type_error:
        return None
    message = i18n.gettext(type_error)
    return HTMLResponse(message, status_code=422, headers={
        "HX-Trigger": items_common._toast_header(message, "error"),
    })


@router.get("/browse/random")
async def random_item(request: Request, _=Depends(require_role("viewer"))):
    """Open one item picked at random from the whole filtered Browse result.

    Reads the same filter values as `/api/search` through the registry, so the
    pick honours every Browse filter. `all_libraries` is deliberately ignored:
    the pick stays inside the connection's library, whose views already drop
    trashed rows and the private rows this reader may not see.

    Both answers are an empty 204, never cached: a hit sends `HX-Redirect` to
    the item page (root-relative; `BasePathHeadersMiddleware` prefixes it), a
    miss sends an info toast and no redirect.
    """
    values = browse_query.read_values(request.query_params)
    refusal = type_selection_refusal(values)
    if refusal is not None:
        return refusal
    with get_db() as db:
        item_id = browse_query.random_id(db, values)
    if item_id is None:
        message = i18n.gettext("No item matches these filters.")
        return Response(status_code=204, headers={
            "HX-Trigger": items_common._toast_header(message, "info"),
            "Cache-Control": "no-store",
        })
    return Response(status_code=204, headers={
        "HX-Redirect": f"/item/{item_id}",
        "Cache-Control": "no-store",
    })
