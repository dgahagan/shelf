"""What a companion app needs to change on `/api/v1`: scan a barcode.

Each write needs a token made with "Allow changes" (or a signed-in editor). The
work is done by the handler the Scan page uses; this module only turns its
answer into JSON, so the two cannot drift apart.

The routes and their JSON are a public contract: fields may be added, never
removed or renamed.
"""

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import household, i18n
from app.auth import require_role
from app.config import MEDIA_TYPES
from app.database import get_db
from app.features import require_feature
from app.routers import items
from app.services import barcode_resolve

router = APIRouter(prefix="/api/v1", tags=["v1-write"])

SCAN_MODES = ("add", "wishlist", "move", "lookup")


class ScanResult(BaseModel):
    ok: bool
    status: str
    message: str | None
    item_id: int | None
    title: str | None
    authors: str | None


class Named(BaseModel):
    id: int
    name: str


class LocationList(BaseModel):
    locations: list[Named]


class TokenInfo(BaseModel):
    can_write: bool


class ScanRequest(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    mode: str = "add"
    media_type: str = "book"
    location_id: int | None = Field(default=None, ge=1, le=2**53)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _invalid(parameter: str) -> JSONResponse:
    return JSONResponse(
        {"error": "invalid_parameter", "parameter": parameter, "ok": False,
         "message": f"Invalid value: {parameter}"}, status_code=422)  # i18n: ok — API error for programs


def _answer(status: str, *, ok: bool, message: str | None = None, item_id: int | None = None,
            title: str | None = None, authors: str | None = None) -> dict:
    return {"ok": ok, "status": status, "message": message, "item_id": item_id,
            "title": title, "authors": authors}


def _already_in_library() -> dict:
    """All a token is told about an item it may not read."""
    return _answer("duplicate", ok=True, message=i18n.gettext("Already in the library"))


def _is_token(request: Request) -> bool:
    return "token_can_write" in request.state.user


def _is_private(item_id: int) -> bool:
    """True when the item exists for members and not for a token."""
    query = "SELECT 1 FROM items_live WHERE id = ?"
    with get_db() as db:
        if db.execute(query, (item_id,)).fetchone() is None:
            return False
    with household.public_scope():
        with get_db() as db:
            return db.execute(query, (item_id,)).fetchone() is None


def _names_private_item(code: str) -> bool:
    """Whether the handler would act on a private item, asked before it does.

    `barcode_resolve` is how the handler finds an item, and it also finds one
    in Trash, which no view shows.
    """
    for candidate in (code, items._get_confirmed_legacy_mapping(code)):
        match = barcode_resolve.resolve(candidate) if candidate else None
        if match and match.get("visibility") == "private":
            return True
    return False


def _from_card(response) -> dict:
    """The scan card's context as JSON.

    A card from another template is a choice the web page has to make (several
    releases for one barcode, say): nothing was filed.
    """
    context = getattr(response, "context", None) or {}
    status = context.get("status")
    if response.template.name != "fragments/scan_result.html" or not status:
        return _answer("needs_choice", ok=False)
    message = context.get("message")
    return _answer(
        status, ok=status not in ("error", "not_found", "offline", "unavailable"),
        message=str(message) if message else None, item_id=context.get("item_id"),
        title=context.get("title"), authors=context.get("authors"))


@router.post("/scan", response_model=ScanResult, dependencies=[Depends(_no_store)])
async def scan(
    request: Request, body: ScanRequest,
    user=Depends(require_role("editor")),
    __=Depends(require_feature("api")),
):
    """Do what a scan on the Scan page does, and say what happened."""
    if body.mode not in SCAN_MODES:
        return _invalid("mode")
    if body.media_type not in MEDIA_TYPES:
        return _invalid("media_type")
    token = _is_token(request)
    code = body.code.strip()
    if token and _names_private_item(code):
        return _already_in_library()
    result = _from_card(await items.scan_isbn(
        request, isbn=code, media_type=body.media_type,
        location_id=body.location_id, platform="", mode=body.mode,
        borrower_id=None, legacy_confirm_isbn13="",
        legacy_supplement="", tags="", reading_status="", audit_id="", _=user))
    # The handler can reach an item by more than its barcode (a title match).
    if token and result["item_id"] and _is_private(result["item_id"]):
        return _already_in_library()
    return result


@router.api_route("/locations", methods=["GET", "HEAD"], response_model=LocationList,
                  dependencies=[Depends(_no_store)])
async def locations(
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("api")),
):
    with get_db() as db:
        rows = db.execute("SELECT id, name FROM locations_live ORDER BY name").fetchall()
    return {"locations": [dict(r) for r in rows]}


@router.api_route("/token", methods=["GET", "HEAD"], response_model=TokenInfo,
                  dependencies=[Depends(_no_store)])
async def token_info(
    request: Request,
    _=Depends(require_role("viewer")),
    __=Depends(require_feature("api")),
):
    """Whether this credential may make changes, so an app can say so at sign-in."""
    return {"can_write": request.state.user["role"] != "viewer"}
