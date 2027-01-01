"""The versioned JSON API: `/api/v1`.

- `GET /api/v1/stats` (and `HEAD`) — one document for dashboards: item
  counts, loans, collection value and upcoming releases. A section whose
  feature is off is `null`, never absent, so a template reading
  `value_json.loans.overdue` gets None rather than an error.

Readable with a session cookie or a read-only API token (the bearer branch in
`AuthMiddleware`, `app/main.py`). Every route here declares a `response_model`:
the model, not a service's dict, is the contract the recipes depend on, and
`tests/test_api_v1_stats.py` walks the routes to keep it so. Role first, then
the `api` feature — the order the registry lint checks.
"""

import warnings
from datetime import date, datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.row_ids import RowId
from app import browse_filters, numbers
from app import config as app_config
from app.auth import require_role
from app.config import DEFAULT_PAGE_SIZE, MAX_PAGE, MAX_PAGE_SIZE
from app.currency import get_currency
from app.database import get_db
from app.features import feature_enabled, require_feature
from app.routers.checkouts import count_overdue, get_open_loans
from app.services import (browse_query, collection_value, covers, digitization, disc_format, item_copies,
                          publish_year, release_radar, series_list, series_number)
from app.services import tags as tags_svc
from app.services.home_dashboard import dashboard_summary

router = APIRouter(prefix="/api/v1", tags=["v1"])


class MediaTypeCount(BaseModel):
    media_type: str
    total: int
    owned: int
    wishlist: int


class ItemsSection(BaseModel):
    total: int
    owned: int
    wishlist: int
    by_media_type: list[MediaTypeCount]


class LoansSection(BaseModel):
    open: int
    overdue: int


class ValueSection(BaseModel):
    total: float
    currency: str


class UpcomingSection(BaseModel):
    count: int
    next_release_date: str | None


class StatsResponse(BaseModel):
    items: ItemsSection
    loans: LoansSection | None
    value: ValueSection | None
    upcoming: UpcomingSection | None
    generated_at: str


# HEAD is listed so a monitor's HEAD probe gets 200; FastAPI's `get` serves GET only.
@router.api_route("/stats", methods=["GET", "HEAD"], response_model=StatsResponse)
async def stats(
    response: Response,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("api")),
):
    with get_db() as db:
        summary = dashboard_summary(db, recent_limit=0, strip_limit=0)
        items = ItemsSection(
            total=summary["total_count"],
            owned=summary["owned_count"],
            wishlist=summary["wishlist_count"],
            by_media_type=[
                MediaTypeCount(
                    media_type=r["media_type"],
                    total=r["item_count"],
                    owned=r["owned_count"] or 0,
                    wishlist=r["wishlist_count"] or 0,
                )
                for r in summary["media_types"]
            ],
        )
        loans = None
        if feature_enabled("lending"):
            loans = LoansSection(open=summary["lent_out_count"], overdue=count_overdue(db))
        value = None
        if feature_enabled("valuation"):
            # Rounded here, not in the shared sum: a float sum of prices
            # reads 65.47999999999999 in any consumer that shows it raw.
            value = ValueSection(total=round(collection_value.owned_total(db), 2),
                                 currency=get_currency().code)
        upcoming = None
        if feature_enabled("release_radar") and feature_enabled("hardcover"):
            rows = release_radar.visible_rows(db)
            upcoming = UpcomingSection(
                count=len(rows),
                next_release_date=release_radar.next_release_date(rows, date.today()),
            )
    # Live counts with no validators: nothing between Shelf and a dashboard
    # may store and replay them.
    response.headers["Cache-Control"] = "no-store"
    return StatsResponse(
        items=items,
        loans=loans,
        value=value,
        upcoming=upcoming,
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )

# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------


class LocationRef(BaseModel):
    id: int
    name: str


class ItemValue(BaseModel):
    estimated: float | None
    manual: float | None
    effective: float | None
    currency: str
    updated_at: str | None


class Borrowed(BaseModel):
    """What the library has from somebody else. `from` is null when nobody said."""
    from_: str | None = Field(alias="from")
    since: str
    due_date: str | None
    overdue: bool


class Item(BaseModel):
    id: int
    title: str
    subtitle: str | None
    authors: str | None
    media_type: str
    isbn: str | None
    isbn10: str | None
    upc: str | None
    asin: str | None
    publisher: str | None
    publish_year: int | None
    language: str | None
    series_name: str | None
    series_position: float | None
    series_label: str | None
    owned: bool
    wishlisted: bool
    borrowed: Borrowed | None
    reading_status: str | None
    rating: int | None
    location: LocationRef | None
    tags: list[str]
    cover_url: str | None
    created_at: str
    updated_at: str
    value: ItemValue | None


class ItemPage(BaseModel):
    items: list[Item]
    total: int
    page: int
    per_page: int
    has_more: bool


# Stored values are not always the type the column suggests: SQLite keeps text
# it cannot convert in an INTEGER column, so a date string ("2025-10-09") can
# still reach `publish_year`. A response model refuses such a row, and one row
# would 500 a whole page, so every numeric field passes through one of these
# first.


def _year(value) -> int | None:
    """The year a stored `publish_year` names: an integer as stored, else the
    leading four digits of a date string ("2025-10-09" -> 2025), else None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return publish_year.leading_year(str(value))


def _int(value) -> int | None:
    """An integer column's value, or None when what is stored does not parse."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        number = float(str(value).strip())
    except ValueError:
        return None
    return int(number) if number.is_integer() else None


def _float(value) -> float | None:
    """A real column's value, or None when what is stored does not parse."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _text(value) -> str | None:
    """A text column's value as text (an ISBN imported as a number is 9780…)."""
    return None if value is None else str(value)


_INT_DETAIL_FIELDS = {"page_count", "duration_mins", "min_players", "max_players", "min_age",
                      "piece_count"}


def _cover_url(row) -> str | None:
    """Where a token reads this item's cover: v1, never `/covers/` (session-only)."""
    if not row["cover_path"]:
        return None
    return f"{app_config.BASE_PATH}/api/v1/items/{row['id']}/cover"


def _borrowed(row) -> Borrowed | None:
    """The open loan, or None; None too with Lending off, as the pages hide it then."""
    if not row["borrowed"] or not feature_enabled("lending"):
        return None
    return Borrowed(**{"from": row["borrowed_from"] or None, "since": row["borrowed_on"],
                       "due_date": row["borrowed_due"], "overdue": bool(row["borrowed_overdue"])})


def _item_fields(row, tags: list[str], valuation_on: bool, currency: str) -> dict:
    location = None
    if row["location_id"] is not None and row["location_name"] is not None:
        location = LocationRef(id=row["location_id"], name=row["location_name"])
    value = None
    if valuation_on:
        manual, estimated = _float(row["manual_value"]), _float(row["estimated_value"])
        value = ItemValue(
            estimated=estimated,
            manual=manual,
            # The Stats page's rule: a manual value overrides the estimate.
            effective=manual if manual is not None else estimated,
            currency=currency,
            updated_at=row["value_updated_at"],
        )
    return {
        "id": row["id"],
        "title": _text(row["title"]) or "",
        "subtitle": _text(row["subtitle"]),
        "authors": _text(row["authors"]),
        "media_type": row["media_type"],
        "isbn": _text(row["isbn"]),
        "isbn10": _text(row["isbn10"]),
        "upc": _text(row["upc"]),
        "asin": _text(row["asin"]),
        "publisher": _text(row["publisher"]),
        "publish_year": _year(row["publish_year"]),
        "language": _text(row["language"]),
        "series_name": _text(row["series_name"]),
        "series_position": _float(row["series_position"]),
        "series_label": _text(row["series_label"]),
        "owned": bool(row["owned"]),
        "wishlisted": bool(row["wishlisted"]),
        "borrowed": _borrowed(row),
        "reading_status": _text(row["reading_status"]),
        "rating": _int(row["rating"]),
        "location": location,
        "tags": list(tags),
        "cover_url": _cover_url(row),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "value": value,
    }


def _item_from_row(row, tags: list[str], valuation_on: bool, currency: str) -> Item:
    return Item(**_item_fields(row, tags, valuation_on, currency))


_CONTROL_PARAMS = ("sort", "page", "per_page")


#: Parameters whose description is more than the filter's name.
_PARAM_DESCRIPTIONS = {
    "media_types_filter": "Strict comma-separated canonical media IDs; do not combine with media_type_filter.",
    "digitization": "One of todo, done, verified or skipped: owned DVDs, CDs, vinyl and cassettes in that state.",
    "reading_status": "One of want_to_read, reading, paused, dnf or read, or unread: no status or "
                      "want_to_read, on the types that have a status. The token owner's own.",
    "borrowed": "1 for what the library has borrowed from somebody else now. Any other value is ignored.",
    "include_sublocations": "1 also matches the places below location_filter. Any other value is ignored.",
}


def _is_api_param(f: browse_filters.BrowseFilter) -> bool:
    """A filter that narrows the list, or widens one that does. The rest
    (sort, view) are presentation; `sort` is declared here on its own."""
    return f.condition is not None or bool(f.widens)


def _accepted_params() -> set[str]:
    # Read at call time, so a filter added to the registry (or one a test
    # adds) is accepted with no edit here.
    return {f.name for f in browse_filters.FILTERS if _is_api_param(f)} | set(_CONTROL_PARAMS)


def _invalid(name: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": "invalid_parameter", "parameter": name, "ok": False, "message": message},
        status_code=422,
        headers={"Cache-Control": "no-store"},
    )


def _validate(query_params) -> JSONResponse | tuple[int, int]:
    """Refuse what this server cannot honour; return (page, per_page).

    A client written against a later v1 that sends a filter this server lacks
    gets an error, not a silently wider result. A repeated key is refused
    too: Starlette's `.get()` would keep only the last one.
    """
    accepted = _accepted_params()
    seen: set[str] = set()
    for key, _value in query_params.multi_items():
        if key not in accepted:
            return _invalid(key, f"Unknown parameter: {key}")
        if key in seen:
            return _invalid(key, f"Parameter given more than once: {key}")
        seen.add(key)
    sort = query_params.get("sort")
    if sort is not None and sort not in browse_query.SORT_OPTIONS:
        return _invalid("sort", "sort must be one of: " + ", ".join(browse_query.SORT_OPTIONS))
    page = 1
    if "page" in query_params:
        page = numbers.whole(query_params["page"], 1, MAX_PAGE)
        if page is None:
            return _invalid("page", f"page must be an integer from 1 to {MAX_PAGE}")
    per_page = DEFAULT_PAGE_SIZE
    if "per_page" in query_params:
        per_page = numbers.whole(query_params["per_page"], 1, MAX_PAGE_SIZE)
        if per_page is None:
            return _invalid("per_page", f"per_page must be an integer from 1 to {MAX_PAGE_SIZE}")
    type_error = browse_filters.type_selection_error(browse_filters.values_from(query_params))
    if type_error:
        return _invalid("media_types_filter", type_error)
    return page, per_page


def _list_parameters() -> list[dict]:
    """The list route's query parameters for the schema, derived from the registry."""
    params = [
        {
            "name": f.name,
            "in": "query",
            "required": False,
            "schema": {"type": "string"},
            "description": _PARAM_DESCRIPTIONS.get(f.name, f"Browse filter: {f.prefix or f.name}"),
        }
        for f in browse_filters.FILTERS
        if _is_api_param(f)
    ]
    params += [
        {"name": "sort", "in": "query", "required": False,
         "schema": {"type": "string", "enum": list(browse_query.SORT_OPTIONS), "default": "newest"}},
        {"name": "page", "in": "query", "required": False,
         "schema": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE, "default": 1}},
        {"name": "per_page", "in": "query", "required": False,
         "schema": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE,
                    "default": DEFAULT_PAGE_SIZE}},
    ]
    return params


@router.api_route(
    "/items",
    methods=["GET", "HEAD"],
    response_model=ItemPage,
    responses={422: {"description": "An unknown, repeated or invalid query parameter"}},
    openapi_extra={"parameters": _list_parameters()},
)
async def list_items(
    request: Request,
    response: Response,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("api")),
):
    """A page of live items. Every Browse filter is a query parameter.

    Filters are read from the query string through the registry, never
    declared here, so a filter added to `app/browse_filters.py` reaches this
    route with no edit. The wishlist is `?owned=0`.
    """
    checked = _validate(request.query_params)
    if isinstance(checked, JSONResponse):
        return checked
    page, per_page = checked
    values = browse_query.read_values(request.query_params)
    valuation_on = feature_enabled("valuation")
    currency = get_currency().code
    with get_db() as db:
        # One snapshot for the count and the rows (G228).
        db.execute("BEGIN")
        # Without the articles of an issue: this answer could not say which one fits.
        result = browse_query.page(db, values, page=page, per_page=per_page, contents=False)
    response.headers["Cache-Control"] = "no-store"
    return ItemPage(
        items=[
            _item_from_row(row, result.tags_by_item.get(row["id"], []), valuation_on, currency)
            for row in result.rows
        ],
        total=result.total,
        page=page,
        per_page=per_page,
        has_more=(page - 1) * per_page + len(result.rows) < result.total,
    )


class Copy(BaseModel):
    id: int
    copy_number: int
    location: LocationRef | None
    condition: str | None
    is_primary: bool


class ItemDetail(Item):
    description: str | None
    page_count: int | None
    narrator: str | None
    duration_mins: int | None
    platform: str | None
    original_title: str | None
    min_players: int | None
    max_players: int | None
    min_age: int | None
    piece_count: int | None
    date_started: str | None
    date_finished: str | None
    # Null unless the feature is on and this is an owned disc or tape.
    digitization: str | None
    digitization_note: str | None
    # Keys in stored order; empty unless the item is a film with a format.
    disc_formats: list[str]
    copies: list[Copy]


_DETAIL_FIELDS = ("description", "page_count", "narrator", "duration_mins", "platform",
                  "original_title", "min_players", "max_players", "min_age", "piece_count",
                  "date_started", "date_finished")


def _not_found() -> JSONResponse:
    return JSONResponse(
        {"error": "not_found", "ok": False, "message": "No such item"},
        status_code=404,
        headers={"Cache-Control": "no-store"},
    )


@router.api_route(
    "/items/{item_id}",
    methods=["GET", "HEAD"],
    response_model=ItemDetail,
    responses={404: {"description": "No live item has this id"}},
)
async def get_item(
    item_id: RowId,
    response: Response,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("api")),
):
    """One live item, with its physical copies. A trashed item is 404."""
    valuation_on = feature_enabled("valuation")
    shows_digitization = feature_enabled("digitization")
    currency = get_currency().code
    with get_db() as db:
        row = browse_query.row_by_id(db, item_id)
        if row is None:
            return _not_found()
        tags = [t["name"] for t in tags_svc.get_item_tags(db, item_id)]
        copies = item_copies.copies_for_item(db, item_id)
    response.headers["Cache-Control"] = "no-store"
    return ItemDetail(
        **_item_fields(row, tags, valuation_on, currency),
        **{name: (_int(row[name]) if name in _INT_DETAIL_FIELDS else _text(row[name]))
           for name in _DETAIL_FIELDS},
        digitization=(_text(row["digitization"])
                      if shows_digitization and digitization.takes(row) else None),
        digitization_note=(_text(row["digitization_note"])
                           if shows_digitization and digitization.takes(row) else None),
        disc_formats=(disc_format.keys(row["disc_format"])
                      if row["media_type"] == "dvd" else []),
        copies=[
            Copy(
                id=c["id"],
                copy_number=c["copy_number"],
                location=(LocationRef(id=c["location_id"], name=c["location_name"])
                          if c["location_id"] is not None and c["location_name"] is not None
                          else None),
                condition=c["condition"],
                is_primary=bool(c["is_primary"]),
            )
            for c in copies
        ],
    )


# The one v1 route without a JSON body, so the response-model walk in
# tests/test_api_v1_stats.py exempts it by path.
@router.api_route(
    "/items/{item_id}/cover",
    methods=["GET", "HEAD"],
    response_model=None,
    response_class=FileResponse,
    responses={200: {"content": {"image/jpeg": {}}, "description": "The cover image"},
               404: {"description": "No live item has this id, or it has no cover"}},
)
async def get_item_cover(
    item_id: RowId,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("api")),
):
    """The item's stored cover. `/covers/` is session-only; a token reads it here.

    The path comes from `covers.cover_file`, the SR-covers validated reader,
    so a stored `cover_path` can never name a file outside the covers
    directory.
    """
    with get_db() as db:
        row = db.execute(
            "SELECT cover_path FROM items_live i WHERE i.id = ?", (item_id,)
        ).fetchone()
    path = covers.cover_file(row["cover_path"]) if row and row["cover_path"] else None
    if path is None:
        return _not_found()
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


class LoanEntry(BaseModel):
    id: int
    item_id: int
    item_title: str
    borrower: str
    checked_out: str
    due_date: str | None
    overdue: bool


class LoansResponse(BaseModel):
    loans: list[LoanEntry]
    total: int


@router.api_route("/loans", methods=["GET", "HEAD"], response_model=LoansResponse)
async def list_loans(
    response: Response,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("api")),
    ___=Depends(require_feature("lending")),
):
    """Every open loan, oldest first, with the same overdue flag the dashboard counts."""
    with get_db() as db:
        rows = get_open_loans(db)
    response.headers["Cache-Control"] = "no-store"
    loans = [
        LoanEntry(
            id=r["id"], item_id=r["item_id"], item_title=r["title"],
            borrower=r["borrower_name"], checked_out=r["checked_out"],
            due_date=r["due_date"], overdue=r["overdue"],
        )
        for r in rows
    ]
    return LoansResponse(loans=loans, total=len(loans))


class SeriesItem(BaseModel):
    id: int
    title: str
    position: float | None
    label: str | None
    owned: bool
    wishlisted: bool


class SeriesEntry(BaseModel):
    name: str
    media_types: list[str]
    item_count: int
    owned_count: int
    wishlist_count: int
    owned_positions: list[float]
    gaps: list[int]
    complete: bool | None
    items: list[SeriesItem]


class SeriesResponse(BaseModel):
    series: list[SeriesEntry]
    total: int


def _series_entry(s: dict) -> SeriesEntry:
    items = s["items"]
    return SeriesEntry(
        name=s["name"],
        media_types=sorted({i["media_type"] for i in items if i["media_type"]}),
        item_count=len(items),
        owned_count=s["owned_count"],
        wishlist_count=s["wishlist_count"],
        owned_positions=[
            number for _, number in sorted(
                place for i in items if i["owned"]
                for place in series_number.places(i["series_position"], i["series_label"]))
        ],
        gaps=s["gaps"],
        complete=None if s["complete"] is None else bool(s["complete"]),
        items=[
            SeriesItem(
                id=i["id"], title=i["title"],
                position=_float(i["series_position"]), label=i["series_label"],
                owned=bool(i["owned"]), wishlisted=bool(i["wishlisted"]),
            )
            for i in items
        ],
    )


@router.api_route("/series", methods=["GET", "HEAD"], response_model=SeriesResponse)
async def list_series(
    response: Response,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("api")),
    ___=Depends(require_feature("series")),
):
    """Every series, largest first, with its items and the positions missing from it."""
    with get_db() as db:
        entries = [_series_entry(s) for s in series_list.series_list(db)]
    response.headers["Cache-Control"] = "no-store"
    return SeriesResponse(series=entries, total=len(entries))


class UpcomingEntry(BaseModel):
    id: int
    title: str
    authors: str | None
    series_name: str
    series_position: float | None
    release_date: str | None
    cover_url: str | None


class UpcomingResponse(BaseModel):
    upcoming: list[UpcomingEntry]
    total: int


@router.api_route("/upcoming", methods=["GET", "HEAD"], response_model=UpcomingResponse)
async def list_upcoming(
    response: Response,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("api")),
    ___=Depends(require_feature("release_radar")),
    ____=Depends(require_feature("hardcover")),
):
    """The first 500 rows of the /upcoming page, in its order; `total` counts all of them."""
    with get_db() as db:
        rows = release_radar.visible_rows(db)
    response.headers["Cache-Control"] = "no-store"
    entries = [
        UpcomingEntry(
            id=r["id"], title=r["title"], authors=r["authors"],
            series_name=r["series_name"], series_position=_float(r["series_position"]),
            release_date=r["release_date"], cover_url=r["cover_url"],
        )
        for r in rows[:release_radar.VISIBLE_LIMIT]
    ]
    return UpcomingResponse(upcoming=entries, total=len(rows))


# ---------------------------------------------------------------------------
# The schema document
# ---------------------------------------------------------------------------

# Built once per process from this router's routes only. FastAPI's own
# /openapi.json (every internal /api route, unversioned) is turned off in
# app/main.py: only /api/v1 is a contract.
_SCHEMA: dict | None = None

_SCHEMA_DESCRIPTION = (
    "Shelf's versioned JSON API. Authenticate with an API token "
    "(`Authorization: Bearer <token>`) or a session cookie. Within v1, changes "
    "are additive only. See docs/API.md."
)


_ERROR_SCHEMA = {
    "type": "object",
    "required": ["ok", "error", "message"],
    "properties": {
        "ok": {"type": "boolean", "enum": [False]},
        "error": {"type": "string", "enum": [
            "bad_request", "unauthorized", "forbidden", "feature_disabled", "not_found",
            "method_not_allowed", "invalid_parameter"]},
        "message": {"type": "string", "description": "For people to read"},
        "parameter": {"type": "string", "description": "With invalid_parameter: the parameter or field"},
        "feature": {"type": "string", "description": "With feature_disabled: the feature"},
        "detail": {"type": "string", "description": "With 400, 404 and 405 from the server itself"},
    },
}


def _describe_errors(path: str, operation: dict) -> None:
    """The refusals this operation really sends, in place of FastAPI's own 422."""
    said = {
        401: "No credential, or a token that is wrong or revoked",
        403: "Not allowed, or the feature is turned off",
    }
    if "{item_id}" in path:
        said[404] = "No such item"
    if "requestBody" in operation:
        said[400] = "The body could not be read"
    if operation.get("parameters") or "requestBody" in operation:
        said[422] = "A parameter or a field is unknown or has a wrong value"
    responses = operation["responses"]
    for status, description in sorted(said.items()):
        responses[str(status)] = {"description": description, "content": {
            "application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}
    responses["429"] = {
        "description": "Too many requests",
        "headers": {"Retry-After": {"description": "Seconds to wait", "schema": {"type": "integer"}}},
        "content": {"text/plain": {"schema": {"type": "string"}}}}


def _schema() -> dict:
    global _SCHEMA
    if _SCHEMA is None:
        from fastapi.openapi.utils import get_openapi

        # Every v1 route also answers HEAD, and FastAPI gives the HEAD
        # operation the GET's operationId — a duplicate that breaks client
        # code generators. HEAD is implicit for any GET, so the document
        # leaves it out; the warning about the duplicate is expected here.
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Duplicate Operation ID")
            from app.routers import api_v1_write  # deferred: not needed to serve reads

            schema = get_openapi(
                title="Shelf API",
                version="1",
                description=_SCHEMA_DESCRIPTION,
                routes=[r for r in [*router.routes, *api_v1_write.router.routes]
                        if getattr(r, "include_in_schema", False)],
            )
        for path, operations in schema.get("paths", {}).items():
            operations.pop("head", None)
            for operation in operations.values():
                _describe_errors(path, operation)
        schemas = schema.setdefault("components", {}).setdefault("schemas", {})
        for unused in ("HTTPValidationError", "ValidationError"):
            schemas.pop(unused, None)
        schemas["Error"] = _ERROR_SCHEMA
        schema["components"]["securitySchemes"] = {
            "bearer": {"type": "http", "scheme": "bearer"}
        }
        schema["security"] = [{"bearer": []}]
        if app_config.BASE_PATH:
            schema["servers"] = [{"url": app_config.BASE_PATH}]
        _SCHEMA = schema
    return _SCHEMA


@router.api_route(
    "/openapi.json",
    methods=["GET", "HEAD"],
    response_model=dict[str, Any],
    include_in_schema=False,
)
async def openapi_schema(
    response: Response,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("api")),
):
    """The OpenAPI 3 document for /api/v1 and nothing else."""
    response.headers["Cache-Control"] = "no-store"
    return _schema()
