"""Rapidly place scanned physical copies into a selected Shelf location."""

import logging
import sqlite3

from fastapi import APIRouter, Depends, Form, Request

from app import i18n
from app.auth import require_role
from app.features import require_feature
from app.config import MEDIA_TYPES
from app.database import get_db, get_game_platforms
from app.routers import items, items_common, items_film_scan, items_music_scan, items_scan_modes
from app.services import barcode_resolve, item_copies, locations as location_svc
from app.services import upc as upc_svc
from app.services.item_write import update_item_fields

router = APIRouter()
logger = logging.getLogger(__name__)


def _location(db, location_id: int):
    row = db.execute(
        "SELECT id, name FROM locations_live WHERE id = ?", (location_id,)
    ).fetchone()
    if not row:
        raise ValueError(i18n.gettext("Shelf location no longer exists"))
    return row


def _copy_by_barcode(db, raw: str):
    row = db.execute(
        "SELECT c.id AS copy_id, c.item_id, c.copy_number, c.is_primary, "
        "i.title, i.media_type FROM copies_live c "
        "JOIN items_live i ON i.id = c.item_id WHERE c.copy_barcode = ? LIMIT 1",
        (raw,),
    ).fetchone()
    return dict(row) if row else None


def _has_position_order(db) -> bool:
    """True when the optional physical shelf-ordering follow-up is installed."""
    return any(
        row["name"] == "position_order"
        for row in db.execute("PRAGMA table_info(item_copies)").fetchall()
    )


def _append_copy_position(db, copy_id: int | None, location_id: int) -> int | None:
    """Append one copy to the selected shelf when ordering support exists.

    Shelf Fill remains independently usable on plain 0.36.0: older schemas do
    not have ``position_order`` and simply skip this compatibility hook.
    """
    if copy_id is None or not _has_position_order(db):
        return None
    next_position = db.execute(
        "SELECT COALESCE(MAX(position_order), 0) + 1 AS n FROM copies_live "
        "WHERE location_id = ? AND id != ?",
        (location_id, copy_id),
    ).fetchone()["n"]
    matched = item_copies.update_copy(
        db, copy_id, {"position_order": next_position},
        expect_location_id=location_id,
    )
    if not matched:
        return None
    return next_position


def _place_item(db, item_id: int, location_id: int) -> dict:
    location = _location(db, location_id)
    item = db.execute(
        "SELECT id, title, authors, media_type, cover_path, owned "
        "FROM items_live WHERE id = ?", (item_id,),
    ).fetchone()
    if not item:
        raise ValueError(i18n.gettext("Item no longer exists"))

    fields = {"location_id": location_id}
    if not item["owned"]:
        fields["owned"] = 1
    # The normal write funnel mirrors a non-null item location into the
    # primary item_copies row, creating that primary copy when necessary.
    update_item_fields(db, item_id, fields)
    primary = db.execute(
        "SELECT id, copy_number FROM copies_live "
        "WHERE item_id = ? AND is_primary = 1", (item_id,),
    ).fetchone()
    position_order = _append_copy_position(
        db, primary["id"] if primary else None, location_id
    )
    return {
        "item_id": item["id"],
        "title": item["title"],
        "authors": item["authors"],
        "media_type": item["media_type"],
        "cover_path": item["cover_path"],
        "copy_id": primary["id"] if primary else None,
        "copy_number": primary["copy_number"] if primary else None,
        "position_order": position_order,
        "location_id": location["id"],
        "location_name": location["name"],
        "was_wishlist": not bool(item["owned"]),
    }


def _place_exact_copy(db, copy: dict, location_id: int) -> dict:
    if copy["is_primary"]:
        placed = _place_item(db, copy["item_id"], location_id)
        item_copies.clear_missing(db, copy["copy_id"])
        return placed

    location = _location(db, location_id)
    item_copies.update_copy(db, copy["copy_id"], {"location_id": location_id})
    item_copies.clear_missing(db, copy["copy_id"])
    position_order = _append_copy_position(db, copy["copy_id"], location_id)
    item = db.execute(
        "SELECT id, title, authors, media_type, cover_path, owned "
        "FROM items_live WHERE id = ?", (copy["item_id"],),
    ).fetchone()
    was_wishlist = bool(item and not item["owned"])
    if was_wishlist:
        update_item_fields(db, item["id"], {"owned": 1})
    return {
        "item_id": item["id"],
        "title": item["title"],
        "authors": item["authors"],
        "media_type": item["media_type"],
        "cover_path": item["cover_path"],
        "copy_id": copy["copy_id"],
        "copy_number": copy["copy_number"],
        "position_order": position_order,
        "location_id": location["id"],
        "location_name": location["name"],
        "was_wishlist": was_wishlist,
    }


def _shelf_summary(db, location_id: int) -> dict:
    """What is on this shelf, for the picker and for each scan's OOB refresh.

    `placed` counts copies that carry a position, which is what "filling" this
    shelf has put there in order; `total` counts every copy sitting at the
    location, including ones placed before ordering existed or moved here by
    Scan's Move mode, which have a null `position_order` and sort last on the
    Arrange page. Reporting only one number would misdescribe a shelf that has
    both.
    """
    row = db.execute(
        "SELECT COUNT(*) AS total, "
        "COUNT(position_order) AS placed, "
        "COALESCE(MAX(position_order), 0) AS last_position "
        "FROM copies_live WHERE location_id = ?",
        (location_id,),
    ).fetchone() if _has_position_order(db) else None
    if row is None:
        total = db.execute(
            "SELECT COUNT(*) AS total FROM copies_live WHERE location_id = ?",
            (location_id,),
        ).fetchone()["total"]
        return {"total": total, "placed": 0, "next_position": None}
    return {
        "total": row["total"],
        "placed": row["placed"],
        "next_position": row["last_position"] + 1,
    }


def _fill_seq(request: Request) -> str | None:
    """The page's request sequence number, echoed on the summary it renders (#278).

    shelf-fill.js stamps every Shelf Fill request with ``X-Shelf-Fill-Seq`` and
    refuses a summary older than the one it last applied for that shelf. Only
    ASCII digits, at most 15 of them (inside JavaScript's safe-integer range),
    are echoed; anything else renders no sequence, and the reply applies as it
    did before the header existed.
    """
    raw = request.headers.get("x-shelf-fill-seq", "")
    if raw and len(raw) <= 15 and raw.isascii() and raw.isdigit():
        return raw
    return None


def _render_result(request: Request, placed: dict, *, newly_added: bool = False,
                   stayed_note: str = ""):
    with get_db() as db:
        summary = _shelf_summary(db, placed["location_id"])
    return request.app.state.templates.TemplateResponse(
        request,
        "fragments/shelf_fill_result.html",
        {**placed, "newly_added": newly_added, "summary": summary,
         "render_oob_summary": True, "stayed_note": stayed_note,
         "fill_seq": _fill_seq(request)},
    )


def _render_error(request: Request, raw: str, message: str):
    return request.app.state.templates.TemplateResponse(
        request,
        "fragments/scan_result.html",
        {"status": "error", "isbn": raw, "message": message},
    )


@router.get("/shelf-fill")
async def shelf_fill_page(request: Request, location: str = "",
                          _=Depends(require_role("editor")),
                          __=Depends(require_feature("shelf_fill"))):
    with get_db() as db:
        locations = location_svc.location_tree(db)
        game_platforms = get_game_platforms(db)
    return request.app.state.templates.TemplateResponse(
        request,
        "shelf_fill.html",
        {
            "locations": locations,
            "seed_location": location_svc.seed_location(locations, location),
            "media_types": MEDIA_TYPES,
            "game_platforms": game_platforms,
        },
    )


@router.get("/api/shelf-fill/summary")
async def shelf_fill_summary(
    request: Request,
    location_id: int = 0,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    """What is already on the shelf you just picked, before you scan anything.

    The position a scan assigns is per-location, so "next: 6" is the answer to
    the question the page could not previously answer: where does the next
    thing I scan actually go.
    """
    if location_id <= 0:
        return request.app.state.templates.TemplateResponse(
            request, "fragments/shelf_fill_summary.html",
            {"summary": None, "fill_seq": _fill_seq(request)},
        )
    with get_db() as db:
        try:
            location = _location(db, location_id)
        except ValueError as exc:
            return request.app.state.templates.TemplateResponse(
                request, "fragments/shelf_fill_summary.html",
                {"summary": None, "error": str(exc), "fill_seq": _fill_seq(request)},
            )
        summary = _shelf_summary(db, location_id)
    return request.app.state.templates.TemplateResponse(
        request, "fragments/shelf_fill_summary.html",
        {"summary": summary, "location_name": location["name"],
         "location_id": location_id, "fill_seq": _fill_seq(request)},
    )


@router.post("/api/shelf-fill/place")
async def shelf_fill_place(
    request: Request,
    item_id: int = Form(...),
    location_id: int = Form(...),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    try:
        with get_db() as db:
            placed = _place_item(db, item_id, location_id)
    except ValueError as exc:
        return _render_error(request, str(item_id), str(exc))
    return _render_result(request, placed)


@router.post("/api/shelf-fill/scan")
async def shelf_fill_scan(
    request: Request,
    isbn: str = Form(...),
    location_id: int = Form(...),
    media_type: str = Form("auto"),
    platform: str = Form(""),
    legacy_confirm_isbn13: str = Form(""),
    legacy_supplement: str = Form(""),
    tags: str = Form(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    """Resolve one barcode and place its physical copy at ``location_id``."""
    raw = isbn.strip()
    if not raw:
        return _render_error(request, raw, i18n.gettext("Enter or scan a barcode"))

    try:
        with get_db() as db:
            _location(db, location_id)
            exact_copy = _copy_by_barcode(db, raw)
            if exact_copy:
                placed = _place_exact_copy(db, exact_copy, location_id)
            else:
                placed = None
    except ValueError as exc:
        return _render_error(request, raw, str(exc))

    if placed:
        items_common._log_scan(raw, placed["media_type"], "moved", placed["item_id"], "move")
        return _render_result(request, placed)

    # #90: a re-post whose `isbn` is still the bare 12-digit legacy UPC lands
    # here and places a row already filed under that bare code, without ever
    # reading the supplement.  That is deliberate — a row misfiled before the
    # fix stays reachable by the barcode printed on it — so do not "fix" it by
    # completing `raw` above this line.
    # An ISBN held only by a digital record answers None here on purpose, so
    # Add files the physical edition.
    existing = barcode_resolve.resolve(raw, shelf_hint=media_type)
    if existing and existing.get("deleted_at"):
        # A trashed copy's label (or a trashed item's ISBN) is reported, never
        # placed: `_copy_by_barcode` reads the live views, so a trashed copy's
        # label lands here, and `_place_item` would move the item's live
        # primary — a different physical book from the one in the user's hand.
        return items_scan_modes._scan_mode_in_trash(
            request, request.app.state.templates, existing, raw, "move")
    if existing:
        try:
            with get_db() as db:
                placed = _place_item(db, existing["id"], location_id)
                # An item barcode moves the primary copy only; say so when
                # others stayed behind. Same connection, after the write.
                note = items_scan_modes._stayed_behind_note(db, placed["item_id"])
        except ValueError as exc:
            return _render_error(request, raw, str(exc))
        items_common._log_scan(raw, placed["media_type"], "moved", placed["item_id"], "move")
        return _render_result(request, placed, stayed_note=note)

    # Unknown barcode: reuse Shelf's normal Add pipeline, including detection,
    # provider pacing, validation and duplicate guards. Passing the precise
    # hierarchical location means a successful add creates/updates its primary
    # physical copy through the normal item-write compatibility hook.
    response = await items.scan_isbn(
        request,
        isbn=raw,
        media_type=media_type,
        location_id=location_id,
        platform=platform,
        mode="add",
        borrower_id=None,
        legacy_confirm_isbn13=legacy_confirm_isbn13,
        legacy_supplement=legacy_supplement,
        tags=tags,
        reading_status="",
        _=_,
    )
    context = getattr(response, "context", None) or {}
    status = context.get("status")

    # An unresolved legacy card asks the user for something, and its form has
    # to come back *here* — posting it to /api/scan would create the item
    # outside this route, so `_place_item` below would never run and the book
    # would land with no shelf position under a "Filed this session" heading.
    if status in {"legacy_incomplete", "legacy_ambiguous"}:
        return request.app.state.templates.TemplateResponse(
            request,
            "fragments/scan_result.html",
            {**context, "scan_action": "/api/shelf-fill/scan"},
        )

    # `restored` joins the set: a re-add of a trashed book is a successful
    # placement, and a status this gate does not list falls straight through
    # the whole post-processing block — the position assignment, the OOB
    # summary refresh and _render_result (G103).  `promoted` is a wishlisted
    # book bought: scan_isbn has already set owned=1, so _place_item reads it
    # as owned and would not say it came from the wishlist.
    if status == "music_choice":
        # Several pressings: the pick must come back here, or the item is
        # filed with no shelf position (G103). Re-rendered from the card's own
        # context, so there is no second lookup.
        return items_music_scan._choice_card(
            request, request.app.state.templates, upc_norm=context["upc"],
            releases=context["releases"], media_types=context["media_types"],
            location_id=location_id, mode="add", pick_action="/api/shelf-fill/music-pick")
    if status == "film_choice":
        # Same reason as above (G103): the pick returns to Shelf Fill's route.
        return items_film_scan._choice_card(
            request, request.app.state.templates, upc_norm=context["upc"],
            choices=context["results"], fallback_title=context["fallback_title"],
            location_id=location_id, mode="add", pick_action="/api/shelf-fill/film-pick")
    return _place_and_render(request, response, raw, location_id)


def _render_unplaced(request, context, reason, location_id):
    """The card for an item that was filed but whose shelf position was not saved.

    The scan funnel already wrote the chosen location to the item and its
    primary copy (G118), so the item is on the shelf; only the position in
    the shelf's order is missing. The shelf's summary rides along when it can
    still be read, after the placement transaction rolled back.
    """
    summary = None
    location_name = ""
    try:
        with get_db() as db:
            location_name = _location(db, location_id)["name"]
            summary = _shelf_summary(db, location_id)
    except (ValueError, sqlite3.Error):
        summary = None
    return request.app.state.templates.TemplateResponse(
        request,
        "fragments/shelf_fill_unplaced.html",
        {**context, "reason": reason, "summary": summary,
         "location_id": location_id, "location_name": location_name,
         "render_oob_summary": summary is not None,
         "fill_seq": _fill_seq(request)},
    )


def _place_and_render(request, response, raw, location_id):
    """Place a filed item and render Shelf Fill's card; else `response` as is."""
    context = getattr(response, "context", None) or {}
    item_id = context.get("item_id")
    status = context.get("status")
    if item_id and status in {"added", "duplicate", "restored", "promoted"}:
        # Placement is a second transaction: the scan funnel committed the item
        # (with its location) before this block runs, so a failure here leaves
        # a filed item whose position is unsaved. A fresh status says so instead
        # of reading as a failure to file. One transaction was rejected (design
        # #255a, G118); revisit if the filing funnel ever takes a caller's
        # connection.
        try:
            with get_db() as db:
                placed = _place_item(db, int(item_id), location_id)
                note = items_scan_modes._stayed_behind_note(db, placed["item_id"])
        except (ValueError, sqlite3.Error) as exc:
            if status == "duplicate":
                if isinstance(exc, ValueError):
                    return _render_error(request, raw, str(exc))
                raise
            logger.warning(
                "Shelf Fill filed item %s but could not place it: %s",
                item_id, type(exc).__name__,
            )
            reason = (
                str(exc) if isinstance(exc, ValueError)
                else i18n.gettext("Shelf could not save its place on the shelf.")
            )
            return _render_unplaced(request, context, reason, location_id)
        if status == "promoted":
            placed["was_wishlist"] = True
        return _render_result(request, placed, newly_added=status == "added",
                              stayed_note=note)
    return response


@router.post("/api/shelf-fill/music-pick")
async def shelf_fill_music_pick(
    request: Request,
    release_id: str = Form(...),
    location_id: int = Form(...),
    upc: str = Form(""),
    media_type: str = Form(""),
    mode: str = Form("add"),
    tags: str = Form(""),
    reading_status: str = Form(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    """The pressing chosen on Shelf Fill's choice card: file it, then place it."""
    response = await items_music_scan.pick_release(
        request, request.app.state.templates, release_id=release_id, upc=upc,
        media_type=media_type, location_id=location_id, mode="add", tags=tags,
        reading_status=reading_status)
    return _place_and_render(request, response, upc.strip(), location_id)


@router.post("/api/shelf-fill/film-pick")
async def shelf_fill_film_pick(
    request: Request,
    location_id: int = Form(...),
    tmdb_id: int = Form(0),
    title: str = Form(""),
    description: str = Form(""),
    publish_year: str = Form(""),
    cover_url: str = Form(""),
    upc: str = Form(""),
    tags: str = Form(""),
    reading_status: str = Form(""),
    kind: str = Form("movie"),
    season_number: str = Form(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    """The film chosen on Shelf Fill's choice card: file it, then place it."""
    try:
        with get_db() as db:
            _location(db, location_id)
    except ValueError as exc:
        return _render_error(request, upc.strip(), str(exc))
    if upc_svc.detect_barcode_type(upc.strip()) != "upc":
        return _render_error(request, upc.strip(), i18n.gettext("Scan the disc's barcode again"))
    response = await items_film_scan.pick_film(
        request, request.app.state.templates, tmdb_id=tmdb_id, title=title,
        description=description, publish_year=publish_year, cover_url=cover_url,
        upc=upc, location_id=location_id, mode="add", tags=tags,
        reading_status=reading_status, kind=kind, season_number=season_number)
    return _place_and_render(request, response, upc.strip(), location_id)
