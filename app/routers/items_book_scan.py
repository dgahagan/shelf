"""Books: file the record a scanned ISBN found.

The tail of `items._scan_isbn_inner`, once the lookup has found the book: the
insert, the cover job and the filed card. It left `items.py`, which was at its
size cap, so that a second caller can file the same record: with **Check before
adding** on, `scan_check` keeps the arguments in a signed ticket and Add calls
this function with them. So every argument is a plain JSON value.
`unnamed_in_trash` is the answer when the lookup found nothing.

Like every item router, this module calls `items_common` through the module
object so tests can patch it. It declares no router.
"""

import sqlite3

from fastapi import Request

from app import i18n
from app.config import MEDIA_TYPES
from app.database import get_db
from app.routers import items_common, items_scan_modes, scan_check
from app.services import barcode_resolve, cover_queue, isbn_holder, item_write, private_guard, restore_report


def unnamed_in_trash(request, templates, isbn13: str, media_type: str, mode: str):
    """Add/Wishlist, for an ISBN no source knows: the in-Trash card if an item in
    Trash holds it, as Lookup answers, else `None`.

    Only an item that a scan as `media_type` would shelve counts. An e-book in
    Trash must not hide the form for adding the printed book.

    For an API token, a private item of another type than `media_type` counts as
    absent: it does not stop the token's owner from adding theirs (docs/API.md).
    """
    match = barcode_resolve.resolve(isbn13, shelf_hint=media_type)
    if not match or not match.get("deleted_at"):
        return None
    if match["media_type"] != media_type and private_guard.passes_over(match):
        return None
    return items_scan_modes._scan_mode_in_trash(request, templates, match, isbn13, mode)


async def file_book(request: Request, templates, *, metadata: dict, source: str, hc_ids: dict,
                    isbn13: str, media_type: str, location_id: int | None, mode: str,
                    detect_reason: str = "", detect_overrode: bool = False):
    """Insert one book, queue its cover and render the scan card. A scan that
    asks first gets the check card instead, and nothing is written."""
    # Hardcover's own picture, as the main source or beside another one.
    hc_cover = metadata.get("cover_url") if source == "hardcover" else hc_ids.get("cover_url")
    if scan_check.active(request):
        cover_id = metadata.get("cover_id")
        return scan_check.answer(
            request, templates, filer="book",
            args={"metadata": metadata, "source": source, "hc_ids": hc_ids, "isbn13": isbn13,
                  "media_type": media_type, "detect_reason": detect_reason,
                  "detect_overrode": detect_overrode},
            shown={"title": metadata["title"], "subtitle": metadata.get("subtitle"),
                   "authors": metadata.get("authors"), "publisher": metadata.get("publisher"),
                   "publish_year": metadata.get("publish_year"), "media_type": media_type, "code": isbn13,
                   "cover_url": scan_check.cover_address(
                       f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg" if cover_id else None,
                       metadata.get("cover_url"), hc_cover)},
            find=lambda db: isbn_holder.live_item(db, isbn13, media_type),
            slot={"isbn": isbn13, "media_type": media_type},
            key={"isbn": isbn13, "media_type": media_type})

    try:
        item_id = items_common._save_item(metadata, isbn13, media_type, location_id,
                                          source, hc_ids, owned=mode != "wishlist")
    except item_write.ItemValueError as e:  # a stale location (#54): deleted during the lookup
        return templates.TemplateResponse(request, "fragments/scan_result.html", {"status": "error", "isbn": isbn13, "message": str(e)})
    except sqlite3.IntegrityError:
        # A second scan of the same ISBN — a double submit, or two
        # devices — can win the insert during this request's own
        # metadata lookup: the same race the duplicate check above
        # defends against under its write lock, just a wider window.
        # Re-run that exact check rather than let the UNIQUE violation
        # reach the caller as a 500 (F-BUG-1).
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = isbn_holder.live_item(db, isbn13, media_type)
            promoted = bool(existing) and mode != "wishlist" and item_write.promote_wishlisted(db, existing["id"], location_id=location_id)
        if existing is None:
            raise
        return items_common._duplicate_card(request, templates, isbn13, media_type, existing, promoted, mode, isbn=isbn13, media_type=media_type)

    # Queue the cover instead of downloading it in-request. The
    # hints are the exact three inputs the download used to take, so
    # the worker runs the same chain this request would have.
    cover_queue.enqueue(item_id, hints={
        "cover_url": metadata.get("cover_url") if source != "hardcover" else None,
        "cover_id": metadata.get("cover_id"),
        "hardcover_cover_url": hc_cover,
    })

    # Read the restore flag before the id is used for anything else.
    status = restore_report.restored_status(
        item_id, "wishlisted" if mode == "wishlist" else "added")
    items_common._log_scan(isbn13, media_type, status, item_id, mode)

    card = ({"title": metadata["title"], "authors": metadata.get("authors"),
             "cover_path": None, "cover_pending": True}
            if status != "restored" else restore_report.restored_card(item_id, mode))
    resp = templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {
            "status": status,
            "isbn": isbn13,
            **card,
            "item_id": item_id,
            "source": source,
            "media_type_label": i18n.gettext(MEDIA_TYPES.get(media_type, media_type)), "media_type": media_type,
            # T5 renders these; T4 only has to carry them.
            "detect_reason": detect_reason,
            "detect_overrode": detect_overrode,
            "also_in": items_common._also_in(request, isbn=isbn13, media_type=media_type),
        },
    )
    return resp
