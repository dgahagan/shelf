"""Rapidly place scanned physical copies into a selected Shelf location."""

import logging
import re
import secrets
import sqlite3

from fastapi import APIRouter, Depends, Form, Request

from app.row_ids import FormInt, QueryInt
from app import i18n
from app.auth import require_role
from app.features import require_feature
from app.config import MEDIA_TYPES
from app.database import get_db, get_game_platforms
from app.routers import items, items_common, items_film_scan, items_music_scan, items_scan_modes, retail_books, scan_copy_left
from app.services import barcode_resolve, fill_sessions, item_copies, locations as location_svc, retail_review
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


def _insert_copy_after(
    db, copy_id: int | None, location_id: int, anchor_position: int,
) -> int | None:
    """Put one copy at ``anchor_position + 1`` on the shelf; the copies behind move up.

    Same transaction as the placement, every write through the copy funnel
    with ``expect_location_id`` (G18). The placed copy is written first, so a
    copy that has left the shelf moves nothing. A copy already on the shelf
    leaves its old slot empty, as `_append_copy_position` does; Arrange
    renumbers.
    """
    if copy_id is None or not _has_position_order(db):
        return None
    position = anchor_position + 1
    if not item_copies.update_copy(
        db, copy_id, {"position_order": position}, expect_location_id=location_id,
    ):
        return None
    behind = db.execute(
        "SELECT id, position_order FROM copies_live "
        "WHERE location_id = ? AND position_order > ? AND id != ?",
        (location_id, anchor_position, copy_id),
    ).fetchall()
    for row in behind:
        item_copies.update_copy(
            db, row["id"], {"position_order": row["position_order"] + 1},
            expect_location_id=location_id,
        )
    return position


def _position_copy(
    db, copy_id: int | None, location_id: int, anchor_position: int | None,
) -> int | None:
    """After the anchor when there is one, else at the end of the shelf."""
    if anchor_position is None:
        return _append_copy_position(db, copy_id, location_id)
    return _insert_copy_after(db, copy_id, location_id, anchor_position)


def _place_item(
    db, item_id: int, location_id: int, anchor_position: int | None = None,
) -> dict:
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
    # primary item_copies row, creating that primary copy when necessary. It
    # creates one for an owned item only, which `fields` makes this item.
    # It must run before the position write: its sync re-enters the copy
    # funnel (G96), and a move clears the position it finds.
    update_item_fields(db, item_id, fields)
    primary = db.execute(
        "SELECT id, copy_number FROM copies_live "
        "WHERE item_id = ? AND is_primary = 1", (item_id,),
    ).fetchone()
    position_order = _position_copy(
        db, primary["id"] if primary else None, location_id, anchor_position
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


def _place_exact_copy(
    db, copy: dict, location_id: int, anchor_position: int | None = None,
) -> dict:
    if copy["is_primary"]:
        placed = _place_item(db, copy["item_id"], location_id, anchor_position)
        item_copies.clear_missing(db, copy["copy_id"])
        return placed

    location = _location(db, location_id)
    item_copies.update_copy(db, copy["copy_id"], {"location_id": location_id})
    item_copies.clear_missing(db, copy["copy_id"])
    position_order = _position_copy(db, copy["copy_id"], location_id, anchor_position)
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
                   stayed_note: str = "", fill: dict | None = None):
    order_note = placed.pop("order_note", "")
    with get_db() as db:
        summary = _shelf_summary(db, placed["location_id"])
    return request.app.state.templates.TemplateResponse(
        request,
        "fragments/shelf_fill_result.html",
        {**placed, "newly_added": newly_added, "summary": summary,
         "render_oob_summary": True, "stayed_note": stayed_note,
         "order_note": order_note,
         "fill_seq": _fill_seq(request), **_session_oob(fill)},
    )


# ── Sessions (plan cataloging-sessions T4) ──────────────────────────────────
# With no X-Shelf-Fill-Session header every path below is today's. With one,
# each placement and its entry commit in one transaction (G118). An item the
# Add funnel or a pick files records its entry in the filing's own transaction
# (`fill_sessions.claiming`), also when the session was finished meanwhile;
# only a deleted session leaves it unrecorded (codex R1). Its position is a
# second transaction (design #255a), which completes that entry.

_FILL_KEY = re.compile(r"[A-Za-z0-9-]{16,64}")


def _fill_context(request: Request) -> dict | None:
    """The session this request scans into, and its request key; None without one.

    The session id is ASCII digits, at most 15 (decision 5); anything else is
    no session. A missing or malformed key gets a server-made one, which
    means no dedup for that request (decision 4).
    """
    raw = request.headers.get("x-shelf-fill-session", "")
    if not (raw and len(raw) <= 15 and raw.isascii() and raw.isdigit()):
        return None
    key = request.headers.get("x-shelf-fill-key", "")
    if not (key.isascii() and _FILL_KEY.fullmatch(key)):
        key = "server-" + secrets.token_hex(16)
    return {"session_id": int(raw), "key": key}


class _Recorded(Exception):
    """The request key is already in the session: answer from that entry."""

    def __init__(self, entry: dict | None):
        super().__init__("recorded")
        self.entry = entry


class _AlreadyDecided(Exception):
    """The put-aside entry is gone or no longer deferred: nothing was placed."""


def _fill_entry_id(fill: dict | None, raw: str) -> int | None:
    """The put-aside entry this request resolves (T5); None without one.

    ASCII digits, at most 15. Ignored without a session: with no session
    header every path is today's.
    """
    raw = (raw or "").strip()
    if fill is None or not (raw and len(raw) <= 15 and raw.isascii() and raw.isdigit()):
        return None
    return int(raw)


def _session_oob(fill: dict | None) -> dict:
    """The counts and the panel's first page, to ride out of band (decision 6).

    Read after the write committed, on a fresh connection, in one snapshot
    (G228). Nothing without a session, or once the session is gone.
    """
    if fill is None:
        return {}
    with get_db() as db:
        db.execute("BEGIN")
        session = fill_sessions.get_session(db, fill["session_id"])
        if session is None:
            return {}
        panel = fill_sessions.panel(db, session)
    return {"fill_session": session, "fill_panel": panel, "fill_oob": True}


def _entry_for(fill: dict) -> dict | None:
    with get_db() as db:
        return fill_sessions.find_by_key(db, fill["session_id"], fill["key"])


def _render_refusal(request: Request, fill: dict, raw: str, *, closed: bool, toast: bool = False):
    """A scan into a finished or missing session: nothing filed (G145: 200, inline).

    ``toast`` is for an add by hand. The page words a scan's card itself (G62)."""
    message = (
        i18n.gettext("This session is finished, so nothing was filed.") if closed
        else i18n.gettext("This session no longer exists, so nothing was filed.")
    )
    resp = request.app.state.templates.TemplateResponse(
        request,
        "fragments/fill_session_refusal.html",
        {"isbn": raw, "message": message, "closed": closed,
         "session_id": fill["session_id"]},
    )
    if toast:
        resp.headers["HX-Trigger"] = items_common._toast_header(message, "error")
    return resp


def _render_recorded(request: Request, fill: dict, entry: dict | None):
    """Answer a repeated request key from what its first request recorded.

    The item is read through `items_live`: one that is trashed or that the
    reader may not see is "Item not available", with no title or barcode.
    A copy with no position on the entry's shelf is not called shelved: its
    placement failed, or the first request is still placing it.
    """
    item = copy = summary = None
    with get_db() as db:
        db.execute("BEGIN")
        if entry and entry["item_id"]:
            item = db.execute(
                "SELECT id, title, authors, media_type, cover_path FROM items_live "
                "WHERE id = ?", (entry["item_id"],),
            ).fetchone()
        if item and entry["copy_id"]:
            copy = db.execute(
                "SELECT copy_number, location_id, position_order FROM copies_live "
                "WHERE id = ? AND item_id = ?", (entry["copy_id"], item["id"]),
            ).fetchone()
        if item and entry["location_id"]:
            summary = _shelf_summary(db, entry["location_id"])
    unplaced = (copy is None or copy["position_order"] is None
                or copy["location_id"] != entry["location_id"])
    if item is None:
        context = {"item_unavailable": True}
    else:
        context = {
            "item_id": item["id"], "title": item["title"], "authors": item["authors"],
            "media_type": item["media_type"], "cover_path": item["cover_path"],
            "copy_number": copy["copy_number"] if copy else None,
            "position_order": None if unplaced else copy["position_order"],
            "fill_unplaced": unplaced,
            "location_id": entry["location_id"], "location_name": entry["location_name"],
            "newly_added": entry["result"] == "added", "was_wishlist": False,
            "stayed_note": "", "summary": summary, "render_oob_summary": True,
            "fill_no_summary": summary is None,
        }
    return request.app.state.templates.TemplateResponse(
        request,
        "fragments/shelf_fill_result.html",
        {**context, "fill_seq": _fill_seq(request), **_session_oob(fill)},
    )


def _render_decided(request: Request, fill: dict, raw: str):
    """A put-aside entry someone already resolved or removed: nothing filed."""
    return request.app.state.templates.TemplateResponse(
        request,
        "fragments/shelf_fill_result.html",
        {"fill_decided": True, "isbn": raw, "fill_seq": _fill_seq(request),
         **_session_oob(fill)},
    )


def _preflight(request: Request, fill: dict | None, raw: str, entry_id: int | None = None,
               *, toast: bool = False):
    """Before any work: the recorded answer, a refusal, or None to go on."""
    if fill is None:
        return None
    with get_db() as db:
        db.execute("BEGIN")
        session = fill_sessions.get_session(db, fill["session_id"])
        entry = (fill_sessions.find_by_key(db, session["id"], fill["key"])
                 if session else None)
        pending = (fill_sessions.get_entry(db, session["id"], entry_id)
                   if session and entry_id is not None else None)
    if session is None:
        return _render_refusal(request, fill, raw, closed=False, toast=toast)
    if entry is not None:
        return _render_recorded(request, fill, entry)
    if not session["is_open"]:
        return _render_refusal(request, fill, raw, closed=True, toast=toast)
    if entry_id is not None and (pending is None or pending["result"] != "deferred"):
        return _render_decided(request, fill, raw)
    return None


async def _claimed_filing(request: Request, fill: dict | None, raw: str, filing, *,
                          location_id: int, entry_id: int | None, defaults: dict):
    """Await ``filing`` under this request's claim: ``(response, claimed, refusal)``.

    ``claimed`` is the entry the filing recorded or resolved, in the filing's
    own transaction; None when it filed nothing new, has no session, or the
    session was deleted meanwhile. ``refusal`` is the card to answer with when
    another request made this decision during the lookup: the filing rolled
    back, so there is nothing to place.
    """
    try:
        with fill_sessions.claiming(fill, barcode=raw, location_id=location_id,
                                    entry_id=entry_id, defaults=defaults) as claim:
            response = await filing
    except fill_sessions.KeyTaken:
        return None, None, _render_recorded(request, fill, _entry_for(fill))
    except fill_sessions.AlreadyResolved:
        return None, None, _render_decided(request, fill, raw)
    return response, claim.entry, None


class _PlacementChanged(Exception):
    """The book was filed but this request must not place it now."""


def _place_recording(fill, place, *, barcode, result, claimed=None, defaults=None,
                     entry_id=None, location_id=None, may_place=None):
    """Run ``place(db, anchor)`` and record its entry in one transaction; return ``placed``.

    Without a session this is the plain placement block. With one, the write
    lock is the first statement (G18), then the session and the key are read
    again. ``result(placed)`` names the entry's result. Raises `_Recorded`
    (rolled back), `SessionMissing` or `SessionClosed` (nothing placed).
    ``place`` may return None: nothing placed, nothing recorded.

    ``claimed`` is the entry this request's own filing already recorded or
    resolved (`_claimed_filing`). The item is filed, so a finished session
    still takes the placement, which names its copy on that entry and records
    no second one.

    With ``entry_id`` the scan resolves that put-aside entry (T5): the anchor
    is read under the same lock, and only when the form's shelf is the entry's
    own; no anchor appends and sets ``order_note``. An entry no longer
    deferred, unless this request claimed it, raises `_AlreadyDecided`, rolled
    back.
    """
    try:
        with get_db() as db:
            session = entry = anchor = None
            if fill is not None or may_place is not None:
                db.execute("BEGIN IMMEDIATE")
            if fill is not None:
                session = fill_sessions.open_session_for_write(
                    db, fill["session_id"], allow_finished=claimed is not None)
                prior = fill_sessions.find_by_key(db, session["id"], fill["key"])
                if prior is not None and prior["id"] != claimed:
                    raise _Recorded(prior)
                if entry_id is not None:
                    entry = fill_sessions.get_entry(db, session["id"], entry_id)
                    if entry is None or (entry["result"] != "deferred" and entry_id != claimed):
                        raise _AlreadyDecided()
                    if entry["location_id"] == location_id:
                        anchor = fill_sessions.anchor_for(db, entry)
            if may_place is not None and not may_place(db):
                raise _PlacementChanged()
            placed = place(db, anchor)
            if session is not None and placed is not None:
                if claimed is not None:
                    fill_sessions.complete_claim(
                        db, session, claimed, item_id=placed["item_id"],
                        copy_id=placed["copy_id"])
                elif entry is not None:
                    fill_sessions.resolve(
                        db, entry["id"], session, result=result(placed),
                        item_id=placed["item_id"], copy_id=placed["copy_id"])
                else:
                    defaults = defaults or {}
                    fill_sessions.record(
                        db, session, key=fill["key"], barcode=barcode,
                        location_id=placed["location_id"], result=result(placed),
                        item_id=placed["item_id"], copy_id=placed["copy_id"],
                        media_type=defaults.get("media_type", session["media_type"]),
                        platform=defaults.get("platform", session["platform"]),
                        tags=defaults.get("tags", session["tags"]),
                    )
                if entry is not None and anchor is None:
                    placed["order_note"] = i18n.gettext("Placed at the end of the shelf")
    except fill_sessions.KeyTaken:
        raise _Recorded(_entry_for(fill)) from None
    except fill_sessions.AlreadyResolved:
        raise _AlreadyDecided() from None
    return placed


def _moved_or_added(placed: dict) -> str:
    """Decision 1 for a barcode already in the library: a wishlisted one is an add."""
    return "added" if placed["was_wishlist"] else "moved"


def _render_error(request: Request, raw: str, message: str):
    return request.app.state.templates.TemplateResponse(
        request,
        "fragments/scan_result.html",
        {"status": "error", "isbn": raw, "message": message},
    )


@router.get("/shelf-fill")
async def shelf_fill_page(request: Request, location: str = "", session: str = "",
                          _=Depends(require_role("editor")),
                          __=Depends(require_feature("shelf_fill"))):
    session_id = (int(session) if session.isascii() and session.isdigit()
                  and len(session) <= 15 else None)
    with get_db() as db:
        locations = location_svc.location_tree(db)
        game_platforms = get_game_platforms(db)
        db.execute("BEGIN")
        fill_session = fill_sessions.get_session(db, session_id)
        sessions = fill_sessions.list_sessions(db)
    seed = location_svc.seed_location(locations, location)
    session_open = bool(fill_session and fill_session["is_open"])
    if session_open and not seed and fill_session["location_id"]:
        seed = location_svc.seed_location(locations, str(fill_session["location_id"]))
    shelf_names = {str(row["id"]): row["name"] for row in locations}
    return request.app.state.templates.TemplateResponse(
        request,
        "shelf_fill.html",
        {
            "locations": locations,
            "seed_location": seed,
            "media_types": MEDIA_TYPES,
            "game_platforms": game_platforms,
            "fill_session": fill_session,
            "fill_session_open": session_open,
            "fill_session_unknown": bool(session) and fill_session is None,
            "fill_sessions": sessions,
            "start_name": (fill_sessions.default_name(shelf_names[seed])
                           if seed in shelf_names else ""),
        },
    )


@router.get("/api/shelf-fill/summary")
async def shelf_fill_summary(
    request: Request,
    location_id: QueryInt = 0,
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
    item_id: FormInt,
    location_id: FormInt,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    fill = _fill_context(request)
    early = _preflight(request, fill, "")
    if early is not None:
        return early
    try:
        placed = _place_recording(
            fill, lambda db, anchor: _place_item(db, item_id, location_id),
            barcode="", result=_moved_or_added)
    except _Recorded as rec:
        return _render_recorded(request, fill, rec.entry)
    except (fill_sessions.SessionMissing, fill_sessions.SessionClosed) as exc:
        return _render_refusal(request, fill, "",
                               closed=isinstance(exc, fill_sessions.SessionClosed))
    except ValueError as exc:
        return _render_error(request, str(item_id), str(exc))
    return _render_result(request, placed, fill=fill)


@router.post("/api/shelf-fill/scan")
async def shelf_fill_scan(
    request: Request,
    location_id: FormInt,
    isbn: str = Form(...),
    media_type: str = Form("auto"),
    platform: str = Form(""),
    legacy_confirm_isbn13: str = Form(""),
    legacy_supplement: str = Form(""),
    tags: str = Form(""),
    fill_entry: str = Form(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    """Resolve one barcode and place its physical copy at ``location_id``.

    ``fill_entry`` names a put-aside entry this scan resolves (Look up again):
    the card that comes back carries it, and the filing turns the entry into
    its result in its place on the shelf.
    """
    raw = isbn.strip()
    if not raw:
        return _render_error(request, raw, i18n.gettext("Enter or scan a barcode"))
    fill = _fill_context(request)
    entry_id = _fill_entry_id(fill, fill_entry)
    early = _preflight(request, fill, raw, entry_id)
    if early is not None:
        return early
    defaults = {"media_type": media_type, "platform": platform, "tags": tags}
    resolving = {"entry_id": entry_id, "location_id": location_id}

    def place_exact(db, anchor):
        _location(db, location_id)
        exact_copy = _copy_by_barcode(db, raw)
        if exact_copy:
            return _place_exact_copy(db, exact_copy, location_id, anchor)
        return None

    try:
        placed = _place_recording(fill, place_exact, barcode=raw,
                                  result=_moved_or_added, defaults=defaults, **resolving)
    except _Recorded as rec:
        return _render_recorded(request, fill, rec.entry)
    except _AlreadyDecided:
        return _render_decided(request, fill, raw)
    except (fill_sessions.SessionMissing, fill_sessions.SessionClosed) as exc:
        return _render_refusal(request, fill, raw,
                               closed=isinstance(exc, fill_sessions.SessionClosed))
    except ValueError as exc:
        return _render_error(request, raw, str(exc))

    if placed:
        items_common._log_scan(raw, placed["media_type"], "moved", placed["item_id"], "move")
        return _render_result(request, placed, fill=fill)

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
    if existing and existing.get("copy_left_on"):
        # A departed copy's label is reported, never placed: placing it would
        # move the item's other copy, a different book from the one in hand.
        return scan_copy_left.report(
            request, request.app.state.templates, existing, raw, "move")
    if existing:
        try:
            placed = _place_recording(
                fill,
                lambda db, anchor: _place_with_note(db, existing["id"], location_id, anchor),
                barcode=raw, result=_moved_or_added, defaults=defaults, **resolving)
        except _Recorded as rec:
            return _render_recorded(request, fill, rec.entry)
        except _AlreadyDecided:
            return _render_decided(request, fill, raw)
        except (fill_sessions.SessionMissing, fill_sessions.SessionClosed) as exc:
            return _render_refusal(request, fill, raw,
                                   closed=isinstance(exc, fill_sessions.SessionClosed))
        except ValueError as exc:
            return _render_error(request, raw, str(exc))
        note = placed.pop("stayed_note")
        items_common._log_scan(raw, placed["media_type"], "moved", placed["item_id"], "move")
        return _render_result(request, placed, stayed_note=note, fill=fill)

    # Unknown barcode: reuse Shelf's normal Add pipeline, including detection,
    # provider pacing, validation and duplicate guards. Passing the precise
    # hierarchical location means a successful add creates/updates its primary
    # physical copy through the normal item-write compatibility hook.
    # Issue a warning receipt only once, with the full shelf binding below.
    request.state.defer_retail_warning = True
    response, claimed, refusal = await _claimed_filing(
        request, fill, raw,
        items.scan_isbn(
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
        ),
        defaults=defaults, **resolving)
    if refusal is not None:
        return refusal
    context = getattr(response, "context", None) or {}
    status = context.get("status")

    # An unresolved legacy card asks the user for something, and its form has
    # to come back *here* — posting it to /api/scan would create the item
    # outside this route, so `_place_item` below would never run and the book
    # would land with no shelf position under a "Filed this session" heading.
    card = _fill_card(fill, entry_id, raw, location_id, defaults)
    if context.get("retail_ticket") or context.get("retail_warning_status"):
        # Even without an open session, a confirmed book needs a shelf position.
        offered = retail_books.offer(
            request, response, raw, "add", location_id, tags, "", card=card,
            shelf=dict(shelf_fill=True, picker=media_type, platform=platform,
                       session_id=fill["session_id"] if fill else None, entry=entry_id))
        if offered is not response:
            return offered
        # Invalid or oversized: still give a session its ordinary manual card.
    if status in {"legacy_incomplete", "legacy_ambiguous"}:
        return request.app.state.templates.TemplateResponse(
            request,
            "fragments/scan_result.html",
            {**context, "scan_action": "/api/shelf-fill/scan", **card},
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
            location_id=location_id, mode="add", pick_action="/api/shelf-fill/music-pick",
            **card)
    if status == "film_choice":
        # Same reason as above (G103): the pick returns to Shelf Fill's route.
        return items_film_scan._choice_card(
            request, request.app.state.templates, upc_norm=context["upc"],
            choices=context["results"], fallback_title=context["fallback_title"],
            location_id=location_id, mode="add", pick_action="/api/shelf-fill/film-pick",
            disc_format=context["disc_format"], **card)
    if card and _asks(response, context):
        # Passed through untouched without a session; with one, the same card
        # again with Decide later and the entry it resolves (T9).
        return request.app.state.templates.TemplateResponse(
            request, response.template.name, {**context, **card})
    return _place_and_render(request, response, raw, location_id, fill, defaults, entry_id,
                             claimed)


def _fill_card(fill: dict | None, entry_id: int | None, raw: str, location_id: int,
               defaults: dict) -> dict:
    """What a card that asks needs for a session (T9); empty without one.

    ``fill_snapshot`` is the scan's own barcode, shelf, type, platform and
    tags: Decide later posts it rather than the live pickers, and a resolving
    pick posts its tags rather than the page's (codex R8).
    """
    if fill is None:
        return {}
    return {
        "fill_session_id": fill["session_id"],
        "fill_entry": entry_id or "",
        "fill_snapshot": {"isbn": raw, "location_id": str(location_id), **defaults},
    }


def _asks(response, context: dict) -> bool:
    """The not-found card or the board-game list: a card that asks, filing nothing."""
    name = getattr(getattr(response, "template", None), "name", "")
    if name == "fragments/scan_result.html":
        return context.get("status") == "not_found"
    return name == "fragments/board_game_search_results.html" and bool(
        context.get("from_scan") and context.get("results"))


def _place_with_note(db, item_id: int, location_id: int, anchor_position=None) -> dict:
    """`_place_item`, plus the note for copies that stayed behind.

    An item barcode moves the primary copy only; the note says so when others
    stayed behind. Same connection, after the write.
    """
    # Without an anchor the call keeps its three-argument shape, which the
    # placement-failure tests stub.
    placed = (_place_item(db, item_id, location_id) if anchor_position is None
              else _place_item(db, item_id, location_id, anchor_position))
    placed["stayed_note"] = items_scan_modes._stayed_behind_note(db, placed["item_id"])
    return placed


def _render_unplaced(request, context, reason, location_id, fill=None):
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
         "fill_seq": _fill_seq(request), **_session_oob(fill)},
    )


def _place_and_render(request, response, raw, location_id, fill=None, defaults=None,
                      entry_id=None, claimed=None, *, may_place=None):
    """Place a filed item and render Shelf Fill's card; else `response` as is."""
    context = getattr(response, "context", None) or {}
    item_id = context.get("item_id")
    status = context.get("status")
    if item_id and status in {"added", "duplicate", "restored", "promoted"}:
        # Placement is a second transaction: the scan funnel committed the item,
        # its location and its session entry (`claimed`) before this block runs,
        # so a failure here leaves a filed, recorded item whose position is
        # unsaved. A fresh status says so instead of reading as a failure to
        # file. One transaction was rejected (design #255a, G118); revisit if
        # the filing funnel ever takes a caller's connection.
        filed = status != "duplicate"
        try:
            placed = _place_recording(
                fill, lambda db, anchor: _place_with_note(db, int(item_id), location_id, anchor),
                barcode=raw, result=_moved_or_added, claimed=claimed, defaults=defaults,
                entry_id=entry_id, location_id=location_id, may_place=may_place)
        except _PlacementChanged:
            # Access may have changed. No fresh session, book or shelf details.
            return _render_error(request, "", i18n.gettext("Filed, but Shelf Fill could not finish shelving it in order"))
        except _Recorded as rec:
            return _render_recorded(request, fill, rec.entry)
        except _AlreadyDecided:
            # Only a scan that filed nothing new gets here (a duplicate).
            return _render_decided(request, fill, raw)
        except (fill_sessions.SessionMissing, fill_sessions.SessionClosed) as exc:
            if not filed:
                return _render_refusal(
                    request, fill, raw,
                    closed=isinstance(exc, fill_sessions.SessionClosed))
            # The item is filed; a deleted session cannot record it.
            return _render_unplaced(
                request, context,
                i18n.gettext("The session was deleted, so this scan is not in it."),
                location_id)
        except (ValueError, sqlite3.Error) as exc:
            if may_place is not None and isinstance(exc, sqlite3.Error):
                # Even the lock or permission read can fail; no summary then.
                return _render_error(request, "", i18n.gettext("Filed, but Shelf Fill could not finish shelving it in order"))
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
            return _render_unplaced(request, context, reason, location_id, fill)
        note = placed.pop("stayed_note")
        if status == "promoted":
            placed["was_wishlist"] = True
        if status == "added":
            # What the scan recorded by itself is said where it was recorded.
            placed["disc_format_label"] = context.get("disc_format_label", "")
        return _render_result(request, placed, newly_added=status == "added",
                              stayed_note=note, fill=fill)
    return response


def _pick_defaults(tags: str, picker_type: str, picker_platform: str) -> dict:
    """A pick's scan defaults: its tags, and the picker's type and platform
    the card carried from its scan (`fill_snapshot`), never the pressing's
    or the film's own medium (codex B10). Without them, the session's."""
    defaults = {"tags": tags}
    if picker_type.strip():
        defaults.update(media_type=picker_type.strip()[:32], platform=picker_platform[:100])
    return defaults


@router.post("/api/shelf-fill/book-pick")
async def shelf_fill_book_pick(
    request: Request, ticket: str = Form(""), confirm_book: str = Form(""),
    _=Depends(require_role("editor")), __=Depends(require_feature("shelf_fill")),
):
    """Only a new filing can place a book. A match must never move a copy."""
    receipt = await retail_books.confirmation(request, ticket, confirm_book, shelf_fill=True)
    if receipt is None:
        return retail_books.refused(request)
    scan, edition, expires = receipt
    fill = _fill_context(request)
    if not scan.location_id or scan.session_id != (fill["session_id"] if fill else None):
        return retail_books.refused(request)

    def decision_card(answer, *, filed=False):
        # A replay or a rival's decision can include the book and the whole
        # session panel. Recheck access after rendering, without requiring the
        # decision we are reporting to be open again.
        try:
            with get_db() as db:
                db.execute("BEGIN")
                allowed = retail_review.authorised(db, request, scan)
        except sqlite3.Error:
            allowed = False
        if not allowed or retail_review.expired(expires):
            if filed:
                # The insert already committed. Even the position may now be
                # saved. Never suggest another scan or return the session panel.
                return _render_error(request, "", i18n.gettext("Filed. Check the library for the shelf position."))
            return retail_books.refused(request)
        return answer

    early = _preflight(request, fill, scan.raw, scan.entry)
    if early is not None:
        return decision_card(early)
    defaults = _pick_defaults(scan.tags, scan.picker, scan.platform)
    response, claimed, refusal = await _claimed_filing(
        request, fill, scan.raw, retail_books.file_book(request, scan, edition, expires),
        location_id=scan.location_id, entry_id=scan.entry, defaults=defaults)
    if refusal is not None:
        return decision_card(refusal)
    if response.context.get("status") != "added" or not response.context.get("item_id"):
        return response

    def may_place(db):
        # Filing consumed the claim. Recheck access and the exact unpositioned
        # primary, not the now-resolved decision or a possibly finished session.
        copy_id = response.context["retail_copy"]
        return (copy_id is not None and retail_review.authorised(db, request, scan)
                and retail_review.unplaced_copy(db, scan, response.context["item_id"]) == copy_id
                and not retail_review.expired(expires))

    answer = _place_and_render(request, response, scan.raw, scan.location_id, fill, defaults, scan.entry,
                               claimed, may_place=may_place)
    if answer.context.get("status") == "error" and answer.context.get("isbn") == "":
        return answer  # Already a barcode-free notice that placement failed.
    return decision_card(answer, filed=True)


@router.post("/api/shelf-fill/music-pick")
async def shelf_fill_music_pick(
    request: Request,
    location_id: FormInt,
    release_id: str = Form(...),
    upc: str = Form(""),
    media_type: str = Form(""),
    mode: str = Form("add"),
    tags: str = Form(""),
    reading_status: str = Form(""),
    fill_entry: str = Form(""),
    fill_media_type: str = Form(""),
    fill_platform: str = Form(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    """The pressing chosen on Shelf Fill's choice card: file it, then place it."""
    fill = _fill_context(request)
    entry_id = _fill_entry_id(fill, fill_entry)
    early = _preflight(request, fill, upc.strip(), entry_id)
    if early is not None:
        return early
    # The session keeps the picker's type and platform; the pressing's own
    # type is not what the next scan should use.
    defaults = _pick_defaults(tags, fill_media_type, fill_platform)
    response, claimed, refusal = await _claimed_filing(
        request, fill, upc.strip(),
        items_music_scan.pick_release(
            request, request.app.state.templates, release_id=release_id, upc=upc,
            media_type=media_type, location_id=location_id, mode="add", tags=tags,
            reading_status=reading_status),
        location_id=location_id, entry_id=entry_id, defaults=defaults)
    if refusal is not None:
        return refusal
    return _place_and_render(request, response, upc.strip(), location_id, fill, defaults,
                             entry_id, claimed)


@router.post("/api/shelf-fill/film-pick")
async def shelf_fill_film_pick(
    request: Request,
    location_id: FormInt,
    tmdb_id: FormInt = 0,
    title: str = Form(""),
    description: str = Form(""),
    publish_year: str = Form(""),
    cover_url: str = Form(""),
    upc: str = Form(""),
    tags: str = Form(""),
    reading_status: str = Form(""),
    kind: str = Form("movie"),
    season_number: str = Form(""),
    disc_format: str = Form(""),
    fill_entry: str = Form(""),
    fill_media_type: str = Form(""),
    fill_platform: str = Form(""),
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
    fill = _fill_context(request)
    entry_id = _fill_entry_id(fill, fill_entry)
    early = _preflight(request, fill, upc.strip(), entry_id)
    if early is not None:
        return early
    defaults = _pick_defaults(tags, fill_media_type, fill_platform)
    response, claimed, refusal = await _claimed_filing(
        request, fill, upc.strip(),
        items_film_scan.pick_film(
            request, request.app.state.templates, tmdb_id=tmdb_id, title=title,
            description=description, publish_year=publish_year, cover_url=cover_url,
            upc=upc, location_id=location_id, mode="add", tags=tags,
            reading_status=reading_status, kind=kind, season_number=season_number,
            disc_format=disc_format),
        location_id=location_id, entry_id=entry_id, defaults=defaults)
    if refusal is not None:
        return refusal
    return _place_and_render(request, response, upc.strip(), location_id, fill, defaults,
                             entry_id, claimed)
