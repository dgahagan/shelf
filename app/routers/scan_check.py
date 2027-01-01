"""Check before adding: the card between "found" and "written" (#340).

`/api/scan` with `check=1` runs the normal lookup. Each function that files a
scan calls `answer` just before its write lock and returns what comes back, so
nothing is written: no item, copy, tag, log row or cover. The card carries a
signed ticket (`services/scan_check.py`), and Add posts it to `/api/scan/add`,
which calls the **same** filing function, now without the switch.

**A new way to file from a scan needs this stop**, and a row in `_filers`.
Without it a scan adds at once although the switch is on, and no error says so.

The switch is one value on the request, set by `items.scan_isbn` alone. A pick
on a choice card, Shelf Fill and the API never set it, so they file at once.

No answer here sets `HX-Trigger`: the card is the toast's only source (G62).
"""

import logging

from fastapi import APIRouter, Depends, Form, Request

from app import i18n
from app.auth import require_role
from app.config import MEDIA_TYPES, STATUS_MEDIA_TYPES, canonical_media_type, status_labels
from app.database import get_db
from app.routers import items_common
from app.services import borrowings, covers, item_add, item_write, lists
from app.services import scan_check as tickets
from app.services import tags as tags_svc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")


def start(request: Request, *, check: str, code: str, mode: str, location_id: int | None,
          tags: str, reading_status: str, media_type: str) -> None:
    """Switch the check on for this request, if the page asked for it.

    Only in the two modes that create items. Compared with "1", never read as
    true or false: a direct call that leaves `check` out must not count.
    """
    if check == "1" and mode in ("add", "wishlist"):
        request.state.scan_check = tickets.Scan(
            code=code.strip(), mode=mode, location_id=location_id, tags=tags,
            reading_status=reading_status, picked=canonical_media_type(media_type))


def active(request: Request) -> tickets.Scan | None:
    """The scan that asks before it adds, or `None`: file as always."""
    return getattr(request.state, "scan_check", None)


def _filers() -> dict:
    """Every function a ticket may name. Deferred: they all import this module."""
    from app.routers import (items_board_games, items_book_scan, items_film_scan,
                             items_game_scan, items_music_scan)
    return {
        "book": items_book_scan.file_book,
        "game": items_game_scan.file_game,
        "film": items_film_scan.file_film,
        "music": items_music_scan.file_scan,
        "board_game": items_board_games._file_game,
        "buy": _buy,
    }


def answer(request: Request, templates, *, filer: str, args: dict, shown: dict, find, slot: dict,
           key: dict, provider: str | None = None, too_large=None):
    """What a scan that asks gets in place of being filed. Reads only.

    `filer` and `args` are the filing function and its arguments, except for the
    location and the mode, which the scan holds. `args` must survive JSON.
    `shown` is the record for the card, with `code` and `media_type`. `find(db)`
    is the filing function's own duplicate read, and `slot` names the identifier
    its insert would claim, so that an item in Trash is found too. `key` is the
    lookup key of the "Also in" line. `provider` is the source `enrich_status` in
    `args` speaks of, for the line that it did not answer. `too_large()` answers for a record that
    does not fit into a ticket.
    """
    with get_db() as db:
        holder = find(db)
        live = _live(db, holder["id"]) if holder else None
        gone = None
        if live is None:
            gone = (item_write.trashed_record(db, holder["id"]) if holder
                    else item_write.trashed_holder(db, slot))
    if live is not None:
        return held(request, templates, code=shown["code"], log_type=shown["media_type"],
                    holder=live, key=key)
    if gone is not None:
        # A restore keeps what is stored, so that is what the card shows.
        shown = {**gone, "code": shown["code"]}
    return _card(request, templates, filer=filer, args=args, shown=shown, key=key,
                 note="trash" if gone is not None else "", provider=provider, too_large=too_large)


def held(request: Request, templates, *, code: str, log_type: str, holder, key: dict,
         extra: dict | None = None):
    """The card for an item the library already holds: the normal duplicate card,
    or, for a wish scanned in Add mode, the question whether it was bought.

    Call it outside every `get_db()` block (G3, G112). `extra` goes to the
    duplicate card alone.
    """
    scan = active(request)
    with get_db() as db:
        live = _live(db, holder["id"])
        borrowed = borrowings.open_loan(db, holder["id"])
    # A borrowed wish is not asked about: Add would change nothing (#368).
    if live is not None and live["wishlisted"] and borrowed is None and scan.mode != "wishlist":
        return _card(request, templates, filer="buy",
                     args={"item_id": live["id"], "code": code, "log_type": log_type, "key": key},
                     shown={**live, "code": code}, key=key, note="wish")
    return items_common._duplicate_card(request, templates, code, log_type, live or holder, False,
                                        scan.mode, extra=extra, **key)


def _live(db, item_id: int) -> dict | None:
    row = db.execute(
        "SELECT i.id, i.title, i.subtitle, i.authors, i.publisher, i.publish_year, i.cover_path, "
        f"i.media_type, {lists.WISHLISTED_SQL} AS wishlisted FROM items_live i WHERE i.id = ?",
        (item_id,)).fetchone()
    return dict(row) if row else None


def cover_address(*addresses) -> str | None:
    """The first provider picture the card may show. The browser loads it; the
    server stores nothing before Add, whose own cover steps may find another."""
    return next((a for a in addresses if a and covers.is_allowed_cover_url(a)), None)


def _card(request: Request, templates, *, filer: str, args: dict, shown: dict, key: dict,
          note: str = "", provider: str | None = None, too_large=None):
    scan = active(request)
    ticket = tickets.sign(request, scan, filer, args)
    if ticket is None:
        logger.warning("The record found for %s is too large for a check card (%s)", scan.code, filer)
        if too_large is not None:
            return too_large()
        return _error(request, templates, shown["code"], i18n.gettext(
            "This record is too large to check first. Switch off “Check before adding” and scan the item again."))
    media_type = shown["media_type"]
    place = None
    # Wishlist mode hides the location field, so the card names none either. The
    # wish still gets the one the form holds, as from a scan without the check.
    if scan.location_id is not None and note != "trash" and scan.mode != "wishlist":
        with get_db() as db:
            place = db.execute("SELECT name FROM locations_live WHERE id = ?", (scan.location_id,)).fetchone()
    status_word = ""
    if scan.reading_status and not note and media_type in STATUS_MEDIA_TYPES:
        status_word = i18n.gettext(dict(status_labels(media_type).options())[scan.reading_status.strip()])
    # A wish or an item in Trash keeps its own type, whatever was picked.
    picked = MEDIA_TYPES.get(scan.picked) if not note and scan.picked != media_type else None
    return templates.TemplateResponse(
        request, "fragments/scan_check.html",
        {
            "status": "scan_check", "ticket": ticket, "note": note,
            "wishlist": scan.mode == "wishlist",
            "shown": shown,
            "title_only": not note and not any(
                shown.get(k) for k in ("subtitle", "authors", "publisher", "publish_year", "cover_url")),
            # Why there is so little, when a source failed: `search_status_notice.html`
            # has no line for the other states.
            "search_status": args.get("enrich_status") if not note else None,
            "search_provider": provider,
            "media_type_label": i18n.gettext(MEDIA_TYPES.get(media_type, media_type)),
            "picked_label": i18n.gettext(picked) if picked else "",
            "location_name": place["name"] if place else "",
            # A purchase takes the shelf alone, as a scan without the check does.
            "tags": [] if note == "wish" else tags_svc.parse_tag_list(scan.tags),
            "status_word": status_word,
            "also_in": items_common._also_in(request, **key) if key else [],
        },
    )


def _error(request: Request, templates, code: str, message: str):
    return templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": "error", "isbn": code, "message": message})


def _no_longer_valid(request: Request, templates, code: str = ""):
    return _error(request, templates, code,
                  i18n.gettext("This check is no longer valid. Scan the item again."))


async def _buy(request: Request, templates, *, item_id: int, code: str, log_type: str, key: dict,
               location_id: int | None, mode: str):
    """A wish that was bought: owned, on the scan's shelf (`item_add`)."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")  # G18: the item is read again under the lock
        done = item_add.answer_holder(db, item_id, owned=mode != "wishlist", location_id=location_id)
        row = db.execute("SELECT id, title FROM items_live WHERE id = ?", (item_id,)).fetchone()
    if row is None:  # deleted for good since the card was drawn
        return _no_longer_valid(request, templates, code)
    return items_common._duplicate_card(request, templates, code, log_type, row,
                                        done.outcome != "duplicate", mode, **key)


@router.post("/scan/add")
async def add_checked(request: Request, ticket: str = Form(""), _=Depends(require_role("editor"))):
    """Add on a check card: file the record the ticket holds, and nothing else.

    Pressed twice, or sent again after a lost reply, the second answer is the
    duplicate card: the filing function looks before it writes."""
    templates = request.app.state.templates
    held_scan = tickets.read(request, ticket)
    file = _filers().get(held_scan[1]) if held_scan else None
    if file is None:
        return _no_longer_valid(request, templates)
    scan, _name, args = held_scan
    try:
        with tags_svc.default_tags(scan.tags), item_write.default_reading_status(scan.reading_status):
            return await file(request, templates, location_id=scan.location_id, mode=scan.mode, **args)
    except item_write.InvalidReadingStatus as e:
        return _error(request, templates, scan.code, str(e))
