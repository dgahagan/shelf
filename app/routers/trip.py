"""The trip list: suggest books that are at home, tick some, pack them.

The list is shared by the library, so every route takes an editor (an owner or
member), then the feature. The rules live in `app/services/trip.py`.

**A press says the state it wants** (`packed`, `listed`, `removed` or `back`),
never "the other one", so a press repeated after a lost reply is harmless, and
two people who pack at once lose nothing. The answer is that one row as it is
stored, and the count out of band (G212). `packed` and `listed` change a row
that is there: a book that somebody else took off the list is not put back
unasked, and the row says so.

**Clear names the library its page was drawn for.** It carries no item id for
the scoped view to miss, so after a switch in another tab it would empty the
wrong list (G226).

A refusal keeps its 4xx, and a toast says it (G145): htmx swaps no 4xx body, so
the page and its ticks stay. The switches are read before the connection is
opened, and the answer is rendered after it is closed (G112, G3).
"""

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, Response

from app import i18n, row_ids
from app.auth import require_role
from app.database import get_db
from app.features import feature_enabled, require_feature
from app.routers import items_common
from app.row_ids import RowId
from app.services import membership, trip

router = APIRouter(dependencies=[Depends(require_role("editor")), Depends(require_feature("trip"))])

#: The longest run of digits that can be a row id, and the longest search.
_ID_DIGITS = 19
_QUERY_MAX = 200


def _render(request: Request, template: str, **context):
    resp = request.app.state.templates.TemplateResponse(request, template, context)
    # Back must not show a box that has since changed.
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _refuse(message: str, status: int) -> HTMLResponse:
    return HTMLResponse(message, status_code=status,
                        headers={"HX-Trigger": items_common._toast_header(message, "error")})


def _to_the_list(left_out: list[int] = ()) -> Response:
    # Ids and no names: the page looks the names up itself.
    query = "?left_out=" + ",".join(map(str, left_out)) if left_out else ""
    return Response(headers={"HX-Redirect": "/trip" + query})


@router.get("/trip")
async def trip_page(request: Request, plan: str = "", q: str = "", show_all: str = Query("", alias="all"),
                    left_out: str = ""):
    """The packing list, or with `plan` the suggestions to choose from. The search
    is the form of the boxes, so it sends the ticked books (`item_ids`), and the
    page shows them first, still ticked. Nothing about them is stored. A ticked book
    that cannot be added any more is named. `all` (Show all suggestions) sends the
    same form and drops the search words.

    `left_out` is what an add could not put on the list (`_to_the_list`). The page
    names those above the list, except one that is listed or can be packed by now:
    the address stays, and a reload must not repeat what is no longer true."""
    q = "" if show_all else q.strip()[:_QUERY_MAX]
    lending, series = feature_enabled("lending"), feature_enabled("series")
    ticked = [i for i in map(_id, request.query_params.getlist("item_ids")) if i]
    context: dict = {"q": q, "sections": None}
    with get_db() as db:
        db.execute("BEGIN")  # one snapshot for the whole page (G228)
        if plan:
            context["chosen"] = trip.chosen(db, ticked, lending=lending) if ticked else []
            kept = [r["id"] for r in context["chosen"]]
            context["dropped"], context["gone"] = trip.dropped(db, [i for i in ticked if i not in kept])
            context["sections"] = trip.suggestions(db, q, lending=lending, series=series, skip=kept)
        else:
            rows = trip.listing(db, lending=lending)
            listed = {r["id"] for r in rows}
            left = [i for i in map(_id, left_out.split(",")) if i and i not in listed]
            packable = {r["id"] for r in trip.chosen(db, left, lending=lending)}
            left = [i for i in left if i not in packable]
            context["dropped"], context["gone"] = trip.dropped(db, left)
            context.update(rows=rows, counts=trip.counts(db), in_trash=0 if rows else trip.in_trash(db))
    return _render(request, "trip.html", **context)


def _id(raw) -> int | None:
    """One ticked id, or None. The length is checked before `int`, which refuses a
    run of some thousand digits with an exception."""
    if isinstance(raw, str) and raw.isascii() and raw.isdigit() and len(raw) <= _ID_DIGITS:
        return int(raw)
    return None


@router.post("/api/trip/add")
async def add_books(request: Request):
    """Put the ticked books (`item_ids`, repeated) on the list. The page that opens
    then names the ones that were left out."""
    raw = (await request.form()).getlist("item_ids")
    if len(raw) > trip.ADD_MAX:  # ticks add up from search to search
        return _refuse(i18n.gettext("Choose at most %(n)s books at a time") % {"n": trip.ADD_MAX}, 400)
    ids = row_ids.id_list([_id(i) for i in raw], trip.ADD_MAX)
    listed, left_out = 0, []
    if ids:
        lending = feature_enabled("lending")
        with get_db() as db:
            # The lock first: what can go in the bag is checked again under it (G18).
            db.execute("BEGIN IMMEDIATE")
            listed = trip.add(db, ids, lending=lending)
            left_out = trip.not_listed(db, ids)
    if not listed:
        return _refuse(i18n.gettext("No book was added"), 400)
    return _to_the_list(left_out)


@router.post("/api/trip/clear")
async def clear_list(household_id: str = Form("")):
    """Empty the list of the library the page was drawn for (`household_id`)."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        current = membership.is_current_member_library(db, household_id)
        if current:
            trip.clear(db)
    if not current:
        return _refuse(i18n.gettext(
            "The active library has changed. Reload the page before you clear the list."), 409)
    return _to_the_list()


@router.post("/api/trip/{item_id}")
async def set_row(request: Request, item_id: RowId, state: str = Form("")):
    """Bring one book to `state`. Any other `state` writes nothing and answers
    the row as it is. An item in Trash, in another library or gone is one 404."""
    lending = feature_enabled("lending")
    row = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        item = db.execute(
            "SELECT id, title, series_name, series_position, series_label FROM items_live WHERE id = ?", (item_id,)).fetchone()
        if item is not None:
            if state in ("packed", "listed"):
                trip.set_packed(db, item_id, state == "packed")
            elif state == "removed":
                trip.remove(db, item_id)
            elif state == "back":
                trip.put_back(db, item_id)
            row = next(iter(trip.listing(db, lending=lending, item_id=item_id)), None)
            counts = trip.counts(db)
    if item is None:
        return _refuse(i18n.gettext("That item no longer exists"), 404)
    return _render(request, "fragments/trip_row.html", counts=counts, oob=True,
                   row=row or {"id": item["id"], "name": trip.name(item), "off": True},
                   # The pressed box is not in this answer, so its place takes the focus (G188).
                   take_focus=row is None and state in ("packed", "listed"))
