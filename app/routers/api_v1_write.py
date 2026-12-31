"""What a companion app needs to change on `/api/v1`: scan a barcode, lend and return.

Each write needs a token made with "Allow changes" (or a signed-in editor). The
work is done by the handler the Scan page uses; this module only turns its
answer into JSON, so the two cannot drift apart.

The routes and their JSON are a public contract: fields may be added, never
removed or renamed.
"""

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app import i18n
from app.auth import require_role
from app.config import MEDIA_TYPES
from app.database import get_db
from app.features import require_feature
from app.i18n import N_
from app.routers import items, items_scan_modes
from app.row_ids import RowId
from app.services import barcode_resolve, private_guard

router = APIRouter(prefix="/api/v1", tags=["v1-write"])

SCAN_MODES = ("add", "wishlist", "move", "lookup", "lend", "return")

#: Every status a scan can answer with, and whether it is `ok`: did the scan
#: find or do what was asked? Part of the contract, and listed in docs/API.md.
STATUSES = {
    "added": True,
    "wishlisted": True,
    "restored": True,
    "promoted": True,
    "duplicate": True,
    "found": True,
    "moved": True,
    "not_changed": False,
    "checked_out": True,
    "returned": True,
    "already_checked_out": False,
    "not_checked_out": False,
    "not_found": False,
    "not_owned": False,
    "in_trash": False,
    "copy_left": False,
    "legacy_incomplete": False,
    "needs_choice": False,
    "error": False,
}
# Cards that ask a person to pick, whichever template draws them.
_CHOICES = frozenset({"legacy_ambiguous", "film_choice", "music_choice"})

# What an app says where the scan card has a form, a button or nothing. The
# card's own words point at the page ("add manually below"), so never these.
_MESSAGES = {
    "not_found": N_("Shelf found no record for this barcode. You can add it by hand in Shelf."),
    "in_trash": N_("This is in Trash. Nothing was changed. You can restore it in Shelf."),
    "legacy_incomplete": N_("This is an older book barcode. Scan it together with the 5 digits printed beside it."),
}
_NEEDS_CHOICE = N_("Shelf needs more from you for this barcode. Nothing was changed. "
                   "Scan it on the Scan page in Shelf.")
# A source that refused or failed: the record may exist after all.
_NOT_ASKED = frozenset({"rejected", "quota", "offline", "unavailable"})
_NOT_FOUND_FOR_NOW = N_("Shelf found no record for this barcode, but not every source answered. "
                        "Try again later, or add it by hand in Shelf.")


class ScanResult(BaseModel):
    ok: bool
    status: Literal[tuple(STATUSES)]
    message: str | None
    item_id: int | None
    title: str | None
    authors: str | None
    #: Only `lookup` answers it, for an item it found: a wish is found too.
    owned: bool | None


class Named(BaseModel):
    id: int
    name: str


class BorrowerList(BaseModel):
    borrowers: list[Named]


class LocationList(BaseModel):
    locations: list[Named]


class TokenInfo(BaseModel):
    can_write: bool


class ScanRequest(BaseModel):
    # A misspelt `mode` must not fall back to `add`.
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=64)
    # Checked in the route, which names the field in its refusal. The schema
    # lists the values all the same.
    mode: str = Field(default="add", json_schema_extra={"enum": list(SCAN_MODES)})
    media_type: str = Field(default="auto", description="auto, or a media type such as book or dvd")
    location_id: int | None = Field(default=None, ge=1, le=2**53)
    borrower_id: int | None = Field(default=None, ge=1, le=2**53)


class LendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    borrower_id: int = Field(ge=1, le=2**53)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _invalid(parameter: str) -> JSONResponse:
    return JSONResponse(
        {"error": "invalid_parameter", "parameter": parameter, "ok": False,
         "message": f"Invalid value: {parameter}"}, status_code=422)  # i18n: ok — API error for programs


def _answer(status: str, *, message: str | None = None, item_id: int | None = None,
            title: str | None = None, authors: str | None = None, owned: bool | None = None) -> dict:
    return {"ok": STATUSES[status], "status": status, "message": message, "item_id": item_id,
            "title": title, "authors": authors, "owned": owned}


def _already_in_library(mode: str) -> dict:
    """All a token is told about an item it may not read.

    Adding it is a duplicate; any other change was asked for and did not happen.
    """
    status = "not_changed" if mode in ("move", "lend", "return") else "duplicate"
    return _answer(status, message=i18n.gettext("Already in the library"))


def _is_token(request: Request) -> bool:
    return "token_can_write" in request.state.user


def _names_private_item(code: str) -> bool:
    """Whether the code finds a private item and no other, asked before the
    handler runs.

    `barcode_resolve` is how the handler finds an item, and it also finds one
    in Trash, which no view shows. In the guard's scope it prefers an item that
    is not private, here as in the handler.
    """
    codes = (code, items._get_confirmed_legacy_mapping(code))
    with private_guard.refusing_private_writes():
        found = [match for c in codes if c and (match := barcode_resolve.resolve(c))]
    return bool(found) and all(match["visibility"] == "private" for match in found)


def _from_card(response) -> dict:
    """The scan card's context as JSON.

    A card from another template is a choice the web page has to make (several
    releases for one barcode, say): nothing was filed.
    """
    context = getattr(response, "context", None) or {}
    status = context.get("status")
    if status in _CHOICES or response.template.name != "fragments/scan_result.html":
        return _answer("needs_choice", message=i18n.gettext(_NEEDS_CHOICE))
    message = context.get("message")
    if status == "not_found" and context.get("enrich_status") in _NOT_ASKED:
        message = i18n.gettext(_NOT_FOUND_FOR_NOW)
    elif status in _MESSAGES:
        own = _MESSAGES[status]  # a local, never a subscript (G154)
        message = i18n.gettext(own)
    return _answer(
        status if status in STATUSES else "error",
        message=str(message) if message else None, item_id=context.get("item_id"),
        title=context.get("title"), authors=context.get("authors"),
        owned=bool(context.get("owned")) if status == "found" else None)


def _with_authors(result: dict) -> dict:
    """Fill in the authors: some cards name only the title. Called for an item
    this credential may read."""
    if result["item_id"] and result["authors"] is None:
        with get_db() as db:
            row = db.execute("SELECT authors FROM items_live WHERE id = ?", (result["item_id"],)).fetchone()
        result["authors"] = row["authors"] if row else None
    return result


async def _run(request: Request, mode: str, handler) -> dict:
    """Call a Scan page handler and answer as this credential may hear it.

    For a token the database refuses every write to a private item while the
    handler runs, and an answer about one is replaced.
    """
    if not _is_token(request):
        return _with_authors(_from_card(await handler()))
    with private_guard.refusing_private_writes() as refused:
        try:
            response = await handler()
        except sqlite3.Error:
            if not refused:
                raise
            return _already_in_library(mode)
    if refused:
        return _already_in_library(mode)
    result = _from_card(response)
    if result["item_id"] and private_guard.is_private(result["item_id"]):
        return _already_in_library(mode)
    return _with_authors(result)


@router.post("/scan", response_model=ScanResult, dependencies=[Depends(_no_store)])
async def scan(
    request: Request, body: ScanRequest,
    user=Depends(require_role("editor")),
    __=Depends(require_feature("api")),
):
    """Do what a scan on the Scan page does, and say what happened."""
    if body.mode not in SCAN_MODES:
        return _invalid("mode")
    if body.media_type != "auto" and body.media_type not in MEDIA_TYPES:
        return _invalid("media_type")
    code = body.code.strip()
    # Not asked for add and wishlist: the handler may file this one beside a
    # private item of another type, and the database refuses what it may not do.
    if _is_token(request) and body.mode not in ("add", "wishlist") and _names_private_item(code):
        return _already_in_library(body.mode)
    return await _run(request, body.mode, lambda: items.scan_isbn(
        request, isbn=code, media_type=body.media_type,
        location_id=body.location_id, platform="", mode=body.mode,
        borrower_id=body.borrower_id, legacy_confirm_isbn13="",
        legacy_supplement="", tags="", reading_status="", audit_id="", _=user))


def _item_for(request: Request, item_id: int) -> dict | None:
    """The live item this credential may act on: a token never a private one."""
    if _is_token(request) and private_guard.is_private(item_id):
        return None
    with get_db() as db:
        row = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
    return dict(row) if row else None


def _code(item: dict) -> str:
    """What the scan log shows for a loan by id: the barcode a scan would have read."""
    return item.get("isbn") or item.get("upc") or ""


def _not_found() -> JSONResponse:
    return JSONResponse(
        {"error": "not_found", "ok": False, "message": "Item not found"}, status_code=404)  # i18n: ok — API error for programs


@router.post("/items/{item_id}/lend", response_model=ScanResult, dependencies=[Depends(_no_store)])
async def lend(
    request: Request, item_id: RowId, body: LendRequest,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("api")),
    ___=Depends(require_feature("lending")),
):
    item = _item_for(request, item_id)
    if not item:
        return _not_found()
    async def handler():
        return items_scan_modes._scan_mode_lend(
            request, request.app.state.templates, item, body.borrower_id, _code(item))

    return await _run(request, "lend", handler)


@router.post("/items/{item_id}/return", response_model=ScanResult, dependencies=[Depends(_no_store)])
async def give_back(
    request: Request, item_id: RowId,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("api")),
    ___=Depends(require_feature("lending")),
):
    item = _item_for(request, item_id)
    if not item:
        return _not_found()
    async def handler():
        return items_scan_modes._scan_mode_return(
            request, request.app.state.templates, item, _code(item))

    return await _run(request, "return", handler)


@router.api_route("/borrowers", methods=["GET", "HEAD"], response_model=BorrowerList,
                  dependencies=[Depends(_no_store)])
async def borrowers(
    _=Depends(require_role("editor")),
    __=Depends(require_feature("api")),
    ___=Depends(require_feature("lending")),
):
    """Who an item can be lent to; only for a credential that can lend."""
    with get_db() as db:
        rows = db.execute("SELECT id, name FROM borrowers_live ORDER BY name").fetchall()
    return {"borrowers": [dict(r) for r in rows]}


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
