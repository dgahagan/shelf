"""Store mode: offline-capable PWA for "do I own this?" checks in shops.

See .devdocs/archive/completed/PWA_STORE_MODE.md. The /store page and its assets are
precached by the service worker (static/sw.js); library data is fetched from
/api/store/data and kept in localStorage on the device; barcodes scanned
offline for unknown books queue locally and are flushed to /api/store/queue
when the device is back online. The barcode of any other unknown product (a
disc, a game) is only checked, never queued: `joinsQueue` in static/js/store.js.
"""
import logging
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse

from app import i18n
from app.auth import require_role
from app.i18n import NC_
from app.features import require_feature
from app.config import HTTP_TIMEOUT, MEDIA_TYPES
from app.database import get_db, get_game_platforms, get_setting
from app.json_body import json_object
from app.services import barcode_resolve
from app.services import covers
from app.services import cross_library
from app.services import disc_format
from app.services import isbn as isbn_svc
from app.services import isbn_holder
from app.services import lists
from app.services import price_links
from app.services import restore_report
from app.services import trash
from app.services import upc as upc_svc
from app.services.item_write import insert_item, update_item_fields

logger = logging.getLogger(__name__)

router = APIRouter()

_STATIC_DIR = Path(__file__).parent.parent.parent / "static"

QUEUE_BATCH_LIMIT = 50

# A queued code that fails validation is echoed into an item title, so it is
# bounded here rather than trusting the client's string length.
_RAW_CODE_MAX = 32

#: Title of a queued scan that is no usable ISBN (library language, G58).
UNREADABLE = NC_("item", "Unreadable barcode")

#: Codes of no book beside the 12 and 13 digits of `detect_barcode_type`: the
#: eight digits on small goods, and a magazine with its 2 or 5 extra digits.
_SHORT_OR_MAGAZINE = re.compile(r"\d{8}|977\d{12}|977\d{15}")


@router.get("/store")
async def store_page(request: Request, _=Depends(require_role("viewer")),
                     __=Depends(require_feature("store"))):
    templates = request.app.state.templates
    return templates.TemplateResponse(request, "store.html", {})


@router.get("/sw.js")
async def service_worker():
    """Serve the service worker from the root — SW scope rules limit its
    control to the script URL's directory, and it must control /store."""
    return FileResponse(_STATIC_DIR / "sw.js", media_type="application/javascript")


def _kind(row, platforms: dict[str, str]) -> str | None:
    """What an item is, as the device shows it beside the title: a film's disc
    format when it is recorded, a game's type and platform, else the type. None
    for a plain book. In the viewer's language, and fixed until the next fetch."""
    media_type = row["media_type"]
    if media_type == "book":
        return None
    label = (disc_format.label(row["disc_format"]) if media_type == "dvd" else "") \
        or i18n.gettext(MEDIA_TYPES.get(media_type, media_type))
    if media_type == "video_game" and row["platform"]:
        label += " · " + platforms.get(row["platform"], row["platform"])
    return label


@router.get("/api/store/data")
async def store_data(request: Request, _=Depends(require_role("viewer")),
                     __=Depends(require_feature("store"))):
    """Compact offline dataset: every owned or wishlisted item, plus all barcode
    forms it can be matched by (stored ISBN/ISBN-10 and their conversions, and
    the UPC/EAN in 13 and 12 digits). An item with no code has `codes: []` and
    is there for the title search. A row that is neither owned nor wishlisted
    is not in the library on this device either — scanning such a book in a
    shop means "I want this", which the flush below turns into wishlist
    membership.

    `kind` (`_kind`) is left out for a plain book. `barcodes` tells the page
    that this list holds more than ISBNs: one stored on the device by an older
    release does not have it, and must not answer "not in library" for a disc.
    `price_links` are the shops' addresses the page fills in (`price_links.for_store`).

    `trashed`: barcodes of discs, games and other products that only an item in
    Trash holds, so a scan says that and not "not in library". For those who may
    add, who see the Trash; a viewer gets an empty list.

    `elsewhere` lists the user's other libraries that own a coded item, each as
    `{"name", "codes"}` from `cross_library.owned_codes` (no titles), so an
    offline miss can say "Also in <library>"; a failed read of one leaves it out."""
    with get_db() as db:
        rows = db.execute(
            "SELECT i.title, i.authors, i.owned, i.isbn, i.isbn10, i.upc, "
            "i.media_type, i.disc_format, i.platform FROM items_live i "
            f"WHERE i.owned = 1 OR {lists.WISHLISTED_SQL}"
        ).fetchall()
        platforms = get_game_platforms(db)
        shops = price_links.for_store(db)
        in_trash = trash.lone_barcodes(db) if request.state.user["role"] in ("admin", "editor") else []

    items = []
    for r in rows:
        item = {
            "title": r["title"],
            "authors": r["authors"],
            "owned": bool(r["owned"]),
            "codes": sorted({*isbn_svc.match_codes(r["isbn"], r["isbn10"]),
                             *upc_svc.match_codes(r["upc"])}),
        }
        kind = _kind(r, platforms)
        if kind:
            item["kind"] = kind
        items.append(item)

    user = request.state.user
    # Opens its own scoped connections, so only after the block above closed (G112).
    elsewhere = cross_library.owned_codes(user)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "household_id": user["household_id"],
        "user_id": user["id"],
        "barcodes": True,
        "price_links": shops,
        "count": len(items),
        "items": items,
        "trashed": sorted({code for upc in in_trash for code in upc_svc.match_codes(upc)}),
        "elsewhere": elsewhere,
    }


def _result(raw, isbn, status, owned, **extra):
    """One flush result. `code` is the batch element exactly as received, so
    the client can drop precisely what it sent; `owned` is always a bool."""
    return {"isbn": isbn, "code": raw, "status": status,
            "owned": bool(owned), **extra}


def _existing_row_result(raw, isbn13):
    """Answer a code whose book is already in the collection, or None."""
    def find(db):
        forms = isbn_holder.stored_forms(db, isbn13)
        return db.execute(
            f"SELECT i.id, i.title, i.owned, i.media_type, {lists.WISHLISTED_SQL} AS wishlisted "
            "FROM items_live i WHERE i.media_type = 'book' "
            f"AND i.isbn IN ({', '.join('?' for _ in forms)}) "
            "ORDER BY i.isbn IS NOT ?, i.id LIMIT 1",
            (*forms, isbn13),
        ).fetchone()

    return _held_result(raw, isbn13, find)


def _is_no_book(raw) -> bool:
    """Whether a queued code is no book's by its digits alone, misread or not.
    `barcodeClass` in static/js/store.js queues none of these."""
    return (upc_svc.detect_barcode_type(raw) == "upc"
            or _SHORT_OR_MAGAZINE.fullmatch(upc_svc.normalize_barcode(raw)) is not None)


def _existing_product_result(raw):
    """Answer a product barcode (a disc, a game) that an item here holds, of any
    type, or None. The owned item wins, as it does on the device."""
    codes = upc_svc.match_codes(raw)
    if not codes:
        return None

    def find(db):
        return db.execute(
            f"SELECT i.id, i.title, i.owned, i.media_type, {lists.WISHLISTED_SQL} AS wishlisted "
            f"FROM items_live i WHERE i.upc IN ({', '.join('?' for _ in codes)}) "
            "ORDER BY i.owned DESC, wishlisted DESC, i.id LIMIT 1",
            codes,
        ).fetchone()

    return _held_result(raw, upc_svc.normalize_upc(raw), find)


def _in_trash(raw) -> bool:
    """Whether an item in Trash holds a product barcode that no live item holds. Only
    for the queue route: its editor sees every item of the library in Trash."""
    match = barcode_resolve.resolve(raw) if upc_svc.match_codes(raw) else None
    return bool(match and match["deleted_at"])


def _held_result(raw, code, find):
    """The answer for the row `find(db)` reads, or None when it reads none.

    A row that is neither owned nor wishlisted gains wishlist membership; the
    scan means "I want this".
    """
    from app.routers import items_common

    newly_wishlisted = False
    # G18 — the guard read and the wishlist write it may trigger share one
    # connection and one write lock, BEGIN IMMEDIATE first, above the guard
    # SELECT: a row inserted between an unlocked read and a later write would
    # be acted on blind.
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = find(db)
        if existing and not existing["owned"] and not existing["wishlisted"]:
            # No `logger.*`/`_log_scan` in here — G3.
            update_item_fields(db, existing["id"], {"wishlisted": True})
            newly_wishlisted = True
    if not existing:
        return None
    if newly_wishlisted:
        items_common._log_scan(code, existing["media_type"], "wishlisted",
                               existing["id"], "wishlist")
        status = "wishlisted"
    else:
        status = "duplicate"
    return _result(raw, code, status, existing["owned"],
                   title=existing["title"], item_id=existing["id"])


@router.post("/api/store/queue")
async def store_queue(request: Request, _=Depends(require_role("editor")),
                      __=Depends(require_feature("store"))):
    """Flush queued store scans: add each ISBN as a wishlist item.

    A queued scan is never lost — if metadata lookup fails for any reason
    (not found, timeout, offline server), a bare wishlist item is created
    with the ISBN as its title so it can be enriched later. A code that
    fails the #54 value funnel (a misread check digit, say) is saved the
    same way, without an ISBN, rather than dropped: the client removes a
    flushed code from its queue, so returning a bare refusal would lose the
    scan outright.

    A barcode that is no book's (a disc, a game) is only answered, never filed.
    The page no longer queues those, but one from an older release did, and an
    old copy of it still can (G239). One that an item here holds is answered as
    that item. The others are in `unknown`, as received, and not in `results`:
    the page takes them off its queue and names them on screen, while an older
    page, which would call every result a wish, does not know the key and keeps
    them in its queue (G73). `trashed` repeats those of them that an item in Trash holds.
    """
    from app.routers import items_common

    body = await json_object(request)
    if body is None:
        return JSONResponse({"error": i18n.gettext("Invalid JSON body")}, status_code=400)
    # A queued scan belongs to the library it was made in (D16). The check
    # comes before the settings read and every provider call, so a refused
    # batch writes nothing. Absent is the active library: an old cached
    # store.js predates the field. This is no `_result` status — the client
    # keeps its queue on a 409 (G73) and the status set is pinned. Only a
    # JSON integer names a library: `true == 1` and `1.0 == 1` in Python, so
    # an exact type check keeps a boolean or float from passing as library 1.
    if "household_id" in body \
            and (type(body["household_id"]) is not int
                 or body["household_id"] != request.state.user["household_id"]):
        return JSONResponse({"error": "library_mismatch"}, status_code=409)
    isbns = body.get("isbns")
    if not isinstance(isbns, list) or not all(isinstance(x, str) for x in isbns):
        return JSONResponse({"error": "isbns must be a list of strings"}, status_code=400)  # i18n: ok — store.js sends the list
    # De-dupe within the batch, preserve order, cap the batch size
    isbns = list(dict.fromkeys(isbns))[:QUEUE_BATCH_LIMIT]

    with get_db() as db:
        hc_token = get_setting(db, "hardcover_token") or None
        google_api_key = get_setting(db, "google_books_api_key") or None

    results, unknown, trashed = [], [], []
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for raw in isbns:
            pair = isbn_svc.canonical_isbn_pair(raw)
            if pair is None:
                if _is_no_book(raw):
                    existing_result = _existing_product_result(raw)
                    if existing_result is not None:
                        results.append(existing_result)
                    else:
                        unknown.append(raw)
                        if _in_trash(raw):
                            trashed.append(raw)
                    continue
                # #54's funnel refuses this code, but this route's promise is
                # that a queued scan is never lost: the user scanned it in a
                # shop and has no other record of it. Keep it as a bare
                # wishlist row with no ISBN — the raw code rides in the title
                # so it can be corrected from the item page — rather than
                # reporting a status the client silently drops off the queue.
                # Before #54 a bad check digit passed the permissive
                # `to_isbn13` and landed here as a normal add.
                label = raw.strip()[:_RAW_CODE_MAX] or "(empty)"
                # The title is stored data, so it is in the library's language.
                heading = i18n.library_pgettext("item", UNREADABLE)
                with get_db() as db:
                    item_id = insert_item(
                        db,
                        title=f"{heading} — {label}",
                        media_type="book",
                        owned=0,
                        wishlisted=True,
                        source="store_queue",
                    )
                items_common._log_scan(label, "book", "unreadable", item_id, "wishlist")
                results.append(_result(
                    raw, raw, "unreadable", False,
                    title=f"{heading} — {label}", item_id=item_id,
                ))
                continue
            isbn13 = pair[0]

            existing_result = _existing_row_result(raw, isbn13)
            if existing_result is not None:
                results.append(existing_result)
                continue

            metadata, source, hc_ids = None, None, {}
            try:
                # `_` = the rate-limited flag. Store Mode's queue flush has no
                # scan card to render it on; inventing a surface for it is a
                # later plan's scope, not an oversight.
                metadata, source, hc_ids, _ = await items_common._lookup_metadata(
                    isbn13, hc_token, client, google_api_key=google_api_key
                )
            except Exception:
                logger.warning("Store queue: metadata lookup failed for %s", isbn13)

            item_id = None
            if metadata:
                try:
                    # The Store queue is always wishlist mode; the intent
                    # rides the insert so a restoring funnel is told it.
                    item_id = items_common._save_item(metadata, isbn13, "book", None,
                                                      source, hc_ids, owned=False)
                    try:
                        # A restored row keeps its stored cover — the download
                        # writes `<item_id>.jpg`, so it would overwrite the
                        # user's file on disk as well as the column.
                        if not restore_report.keeps_stored_cover(item_id):
                            hc_cover = metadata.get("cover_url") if source == "hardcover" else hc_ids.get("cover_url")
                            cover_path = await covers.download_cover(
                                item_id, isbn13,
                                metadata.get("cover_url") if source != "hardcover" else None,
                                metadata.get("cover_id"), client,
                                hardcover_cover_url=hc_cover,
                            )
                            if cover_path:
                                with get_db() as db:
                                    covers.set_item_cover(db, item_id, cover_path, touch=False)
                    except Exception:
                        logger.warning("Store queue: cover download failed for %s", isbn13)
                    status = restore_report.restored_status(item_id, "wishlisted")
                    items_common._log_scan(isbn13, "book", status, item_id, "wishlist")
                    entry = _result(raw, isbn13, status, False,
                                    title=metadata["title"], item_id=item_id)
                    if status == "restored":
                        # The stored row, and its real ownership — store.js
                        # must not infer `owned` from the status, because a
                        # restored row can be either (G73: it indexes what
                        # it is told, and a wrong value here makes the next
                        # scan of the same book answer wrongly).
                        card = restore_report.restored_card(item_id)
                        with get_db() as db:
                            owned = db.execute(
                                "SELECT owned FROM items_live WHERE id = ?",
                                (item_id,),
                            ).fetchone()["owned"]
                        entry.update(title=card["title"], owned=bool(owned))
                    results.append(entry)
                    continue
                except sqlite3.IntegrityError:
                    # Lost the insert race: another flush (a second device, a
                    # retry after a dropped connection) saved this book while
                    # the lookup was out. Answer as the row it saved, through
                    # the guard's own locked read-and-promote block (G100). A
                    # rival already trashed again leaves no row either.
                    # A rival already trashed again leaves no row: re-raise, so
                    # the client keeps the code queued and retries (G73).
                    lost = _existing_row_result(raw, isbn13)
                    if lost is None:
                        raise
                    results.append(lost)
                    continue
                except Exception:
                    logger.exception("Store queue: save failed for %s, falling back to bare add", isbn13)

            # Bare fallback — never lose a scan
            try:
                with get_db() as db:
                    item_id = insert_item(
                        db,
                        title=f"Unknown — ISBN {isbn13}",
                        isbn=isbn13,
                        media_type="book",
                        owned=0,
                        wishlisted=True,
                        source="store_queue",
                    )
            except sqlite3.IntegrityError:
                lost = _existing_row_result(raw, isbn13)  # lost race, as above
                if lost is None:
                    raise
                results.append(lost)
                continue
            status = restore_report.restored_status(item_id, "wishlisted")
            items_common._log_scan(isbn13, "book", status, item_id, "wishlist")
            if status == "restored":
                card = restore_report.restored_card(item_id)
                with get_db() as db:
                    owned = db.execute(
                        "SELECT owned FROM items_live WHERE id = ?", (item_id,)
                    ).fetchone()["owned"]
                results.append(_result(raw, isbn13, "restored", owned,
                                       title=card["title"], item_id=item_id))
            else:
                results.append(_result(raw, isbn13, "added_bare", False,
                                       item_id=item_id))

    return {"results": results, "unknown": unknown, "trashed": trashed}
