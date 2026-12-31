"""The scan-mode handlers, split out of items.py under its size cap.

Each mode is what a scan *does* to an item that already exists — lend it,
return it, move it, count it in an inventory sweep, look it up, rate it.
They are pure request handlers: everything they need arrives as an argument
except the database and the scan log.

Split from app/routers/items.py on 2026-09-07, when #86 and #112 landed
independently and together pushed that module past its 1600-line cap. The
guard's own advice is "split by feature area, as items_covers/csv/catalog
were"; this is that split.
"""

from app import i18n
from app import features
from app import household, live_user
from app.config import status_labels
from app.database import get_db
from app.routers import items_common, scan_copy_left
from app.services import audits
from app.services import barcode_resolve
from app.services import item_copies, item_write
from app.services import reading
from app.services import upc as upc_svc
from app.services.item_write import ItemValueError, update_item_fields


def _find_item_by_barcode(raw: str) -> dict | None:
    """Find an existing item by copy barcode, ISBN or UPC — `barcode_resolve.resolve`."""
    return barcode_resolve.resolve(raw)


#: How many copy locations a scan card names before it says "and N more".
#: A scan card is two lines on a phone; three names plus a remainder is as
#: much as it holds and still reads. Chosen here rather than left to the
#: caller so Inventory and Lookup cannot drift apart.
_PLACE_CAP = 3


def _format_copy_places(copies) -> str:
    """Name the distinct locations a set of copies occupies, in row order.

    `copies` is `item_copies.copies_for_item` output. Duplicate location
    names collapse — two copies on one shelf is one place — and a copy with
    no location contributes the literal "no location", because "where is it?"
    has an answer there and it is not silence. A location of another library
    has no name here, and counts as none. Returns "" for no copies.
    """
    places: list[str] = []
    for copy in copies:
        name = copy["location_name"] or i18n.gettext("no location")
        if name not in places:
            places.append(name)
    if not places:
        return ""
    if len(places) > _PLACE_CAP:
        named, rest = places[:_PLACE_CAP], len(places) - _PLACE_CAP
        return i18n.ngettext("%(places)s and %(count)s more", "%(places)s and %(count)s more", rest) % {
            "places": ", ".join(named), "count": rest}
    if len(places) == 1:
        return places[0]
    return i18n.gettext("%(places)s and %(place)s") % {"places": ", ".join(places[:-1]), "place": places[-1]}


def _stayed_behind_note(db, item_id: int) -> str:
    """Say how many other copies an item-level move left where they were.

    Call on the caller's connection after the location write: the write
    guarantees a live primary, so any non-primary live copy stayed behind.
    Returns "" when none did. Counts through `copies_live` (G105).
    """
    n = db.execute(
        "SELECT COUNT(*) AS n FROM copies_live WHERE item_id = ? AND is_primary = 0",
        (item_id,),
    ).fetchone()["n"]
    if not n:
        return ""
    return i18n.ngettext(
        "Primary copy only — %(num)s other copy stayed where it is. Scan a copy's own label to move it.",
        "Primary copy only — %(num)s other copies stayed where they are. Scan a copy's own label to move it.",
        n,
    ) % {"num": n}


def _scan_mode_lend(request, templates, item: dict, borrower_id: int | None, raw: str):
    """Handle lend mode: check out an item to a borrower."""
    if not features.feature_enabled("lending"):
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": raw, "message": i18n.gettext("Lending is turned off on this Shelf.")},
        )
    if not borrower_id:
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": raw, "message": i18n.gettext("No borrower selected")},
        )

    already = None
    borrower = None
    with get_db() as db:
        # Lock first, then guard and insert in one transaction (G18). A loan
        # has no household column, so the item and the borrower are both
        # confirmed through this household's views before it is written.
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM items_live WHERE id = ?", (item["id"],)).fetchone() is None:
            return templates.TemplateResponse(
                request, "fragments/scan_result.html",
                {"status": "error", "isbn": raw, "message": i18n.gettext("Item not found")},
            )
        already = db.execute(
            "SELECT c.id, b.name FROM checkouts_live c JOIN borrowers_live b ON c.borrower_id = b.id "
            "WHERE c.item_id = ? AND c.checked_in IS NULL", (item["id"],)
        ).fetchone()
        if not already:
            borrower = db.execute(
                "SELECT name FROM borrowers_live WHERE id = ?", (borrower_id,)
            ).fetchone()
            if borrower:
                # Read here, not above: only a loan needs the lender (D19).
                lent_by = request.state.user["id"]
                # An account deleted since auth answers as an expired
                # session, not a foreign-key 500.
                live_user.require_live_user(db, lent_by)
                db.execute(
                    "INSERT INTO checkouts (item_id, borrower_id, checked_out, lent_by) "
                    "VALUES (?, ?, datetime('now'), ?)",
                    (item["id"], borrower_id, lent_by),
                )

    # Logged after the block: _log_scan opens its own connection, which would
    # hit "database is locked" while this one holds the write lock (G3).
    if already:
        items_common._log_scan(raw, item.get("media_type", ""), "already_checked_out", item["id"], "lend")
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "already_checked_out", "isbn": raw, "title": item["title"],
             "item_id": item["id"], "cover_path": item.get("cover_path"),
             "media_type": item.get("media_type"),
             "message": i18n.gettext("Already lent to %(name)s") % {"name": already["name"]}},
        )
    if not borrower:
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": raw, "message": i18n.gettext("Borrower not found")},
        )

    items_common._log_scan(raw, item.get("media_type", ""), "checked_out", item["id"], "lend")
    resp = templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": "checked_out", "isbn": raw, "title": item["title"],
         "item_id": item["id"], "cover_path": item.get("cover_path"),
         "media_type": item.get("media_type"),
         "authors": item.get("authors"), "message": i18n.gettext("Lent to %(name)s") % {"name": borrower["name"]}},
    )
    return resp


def _scan_mode_return(request, templates, item: dict, raw: str):
    """Handle return mode: check in an item."""
    if not features.feature_enabled("lending"):
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": raw, "message": i18n.gettext("Lending is turned off on this Shelf.")},
        )
    with get_db() as db:
        active = db.execute(
            "SELECT c.id, b.name, c.checked_out FROM checkouts_live c JOIN borrowers_live b ON c.borrower_id = b.id "
            "WHERE c.item_id = ? AND c.checked_in IS NULL", (item["id"],)
        ).fetchone()
        if not active:
            items_common._log_scan(raw, item.get("media_type", ""), "not_checked_out", item["id"], "return")
            return templates.TemplateResponse(
                request, "fragments/scan_result.html",
                {"status": "not_checked_out", "isbn": raw, "title": item["title"],
                 "item_id": item["id"], "cover_path": item.get("cover_path"),
                 "media_type": item.get("media_type"),
                 "message": i18n.gettext("Not currently checked out")},
            )

        db.execute(
            "UPDATE checkouts SET checked_in = datetime('now') "
            "WHERE id = ? AND id IN (SELECT id FROM checkouts_live)", (active["id"],)
        )

    items_common._log_scan(raw, item.get("media_type", ""), "returned", item["id"], "return")
    resp = templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": "returned", "isbn": raw, "title": item["title"],
         "item_id": item["id"], "cover_path": item.get("cover_path"),
         "media_type": item.get("media_type"),
         "authors": item.get("authors"), "message": i18n.gettext("Returned from %(name)s") % {"name": active["name"]}},
    )
    return resp


def _scan_mode_move(request, templates, item: dict, location_id: int | None, raw: str):
    """Handle move mode: update item location."""
    if not location_id or location_id <= 0:
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": raw, "message": i18n.gettext("No target location selected")},
        )

    copy_id = item.get("copy_id")
    if copy_id:
        old_location = item.get("copy_location_name") or i18n.gettext("no location")
    else:
        old_location = item.get("location_name") or i18n.gettext("No location")

    # A deleted location used to be a foreign-key 500 here (#54).
    value_error = None
    note = ""
    with get_db() as db:
        if copy_id:
            # A copy label names the copy in hand: move that one, under one
            # write lock with the read that decides it (G18).
            db.execute("BEGIN IMMEDIATE")
            copy = db.execute(
                "SELECT id, item_id, copy_number, is_primary FROM copies_live WHERE id = ?",
                (copy_id,),
            ).fetchone()
            if copy is not None:
                # A merge since the resolver's read moved the copy to another
                # item: report and log against the item that owns it now.
                item = barcode_resolve.current_item(db, item, copy)
        try:
            if not copy_id:
                update_item_fields(db, item["id"], {"location_id": location_id})
                note = _stayed_behind_note(db, item["id"])
            elif copy is None:
                value_error = i18n.gettext("Copy %(n)s is no longer in the collection") % {"n": item["copy_number"]}
            else:
                item_copies.relocate_copy(db, copy, location_id)
                # The label proves this exact copy is in hand.
                item_copies.clear_missing(db, copy["id"])
        except ItemValueError as e:
            value_error = str(e)
        new_loc = db.execute("SELECT name FROM locations_live WHERE id = ?", (location_id,)).fetchone()
    if value_error:
        items_common._log_scan(raw, item.get("media_type", ""), "error", item["id"], "move")
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": raw, "message": value_error},
        )

    new_name = new_loc["name"] if new_loc else i18n.gettext("Unknown")
    message = f"{old_location} → {new_name}"
    if copy_id:
        message = i18n.gettext("Copy %(n)s: %(detail)s") % {"n": item["copy_number"], "detail": message}
    elif note:
        message = f"{message} · {note}"
    items_common._log_scan(raw, item.get("media_type", ""), "moved", item["id"], "move")
    resp = templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": "moved", "isbn": raw, "title": item["title"],
         "item_id": item["id"], "cover_path": item.get("cover_path"),
         "media_type": item.get("media_type"),
         "authors": item.get("authors"), "message": message},
    )
    return resp


def _scan_mode_lookup(request, templates, item: dict | None, raw: str):
    """Handle lookup mode: check if item exists in collection."""
    if not item:
        items_common._log_scan(raw, "", "not_owned", None, "lookup")
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "not_owned", "isbn": raw, "message": i18n.gettext("Not in your collection")},
        )

    # Lookup is the fourth reader (#116). It is display only, so unlike Scan
    # Move — which is deliberately left on the seam and owned by its own plan
    # — making it copy-aware costs one formatter call. A two-copy item that
    # reports two rooms on its page must not report one when scanned.
    # An upgraded database holds located items with no copy rows (G86), so the
    # seam is the fallback before the empty label — otherwise Lookup reports
    # "No location set" for an item whose page shows a location. B5.
    if item.get("copy_id"):
        # A copy label answers for its own copy, not the item's spread.
        place = item.get("copy_location_name") or i18n.gettext("no location")
        message = i18n.gettext("Copy %(n)s · %(place)s") % {"n": item["copy_number"], "place": place}
    else:
        with get_db() as db:
            copies = item_copies.copies_for_item(db, item["id"])
        location_str = (
            _format_copy_places(copies) or item.get("location_name") or i18n.gettext("No location set")
        )
        message = i18n.gettext("Location: %(place)s") % {"place": location_str}
    items_common._log_scan(raw, item.get("media_type", ""), "found", item["id"], "lookup")
    return templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": "found", "isbn": raw, "title": item["title"],
         "item_id": item["id"], "cover_path": item.get("cover_path"),
         "media_type": item.get("media_type"), "owned": item.get("owned"),
         "authors": item.get("authors"), "message": message},
    )


def _scan_mode_quick_rate(request, templates, item: dict, raw: str):
    """Handle quick rate mode: mark item as read/completed.

    `item` is the barcode match, used for its id only: `barcode_resolve`
    reads physical `items`, whose `reading_status` is frozen (codex-R1). The
    dates rest on the scope user's summary, read under the lock (G18), so a
    rescan of a `read` item keeps its finish date.
    """
    from datetime import date
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT reading_status, date_started FROM items_live WHERE id = ?",
                         (item["id"],)).fetchone()
        status, started = (old["reading_status"], old["date_started"]) if old else (None, None)
        open_read = reading.has_open_read(db, household.scope_user(db), item["id"])
        update_item_fields(db, item["id"], {"reading_status": "read", **reading.stamped_dates(
            status, open_read, "read", date.today().isoformat(), started=started)})
        # Re-read so the control shows the reader's current rating.
        rating_item = db.execute("SELECT * FROM items_live WHERE id = ?", (item["id"],)).fetchone()

    # `rating_item`, never `item`: the barcode match carries the physical row's
    # Hardcover link, not the reader's (codex-R7).
    items_common.schedule_hardcover_push(rating_item)
    items_common._log_scan(raw, item.get("media_type", ""), "marked_read", item["id"], "quick_rate")
    labels = status_labels(item.get("media_type"))
    resp = templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": "marked_read", "isbn": raw, "title": item["title"],
         "item_id": item["id"], "cover_path": item.get("cover_path"),
         "media_type": item.get("media_type"), "rating_item": rating_item,
         "authors": item.get("authors"), "message": i18n.gettext("Marked as %(status)s") % {"status": i18n.gettext(labels.done_lower)}},
    )
    return resp


def _scan_mode_in_trash(request, templates, item: dict, raw: str, mode: str, *,
                        location_id: int | None = None, audit_id: int | None = None):
    """Any existing-item mode, when the barcode names an item in Trash.

    Reports it and offers Restore; the mode's own action does **not** run —
    no loan, no move, no count, no rating. A lookup never changes the
    collection, and neither does a lend of something the user deleted.
    Restoring is a separate, explicit click (`POST /api/trash/items/{id}/
    restore` with `render=scan`), which answers with the `restored` card.
    An Inventory scan in an open audit records it as `in_trash` first.
    """
    if mode == "inventory" and audit_id:
        refusal = audits.record_standalone(
            audit_id, item_id=item["id"], copy_id=item.get("copy_id"),
            location_id=location_id, raw_code=raw, result="in_trash")
        if refusal:
            items_common._log_scan(raw, item.get("media_type", ""), "error", item["id"], mode)
            return templates.TemplateResponse(
                request, "fragments/scan_result.html",
                {"status": "error", "isbn": raw, "message": refusal})
    items_common._log_scan(raw, item.get("media_type", ""), "in_trash", item["id"], mode)
    return templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": "in_trash", "isbn": raw, "mode": mode, "title": item["title"],
         "item_id": item["id"], "cover_path": item.get("cover_path"),
         "media_type": item.get("media_type"),
         "authors": item.get("authors"), "deleted_at": item.get("deleted_at"), "owned": item.get("owned"),
         "copy_in_trash": item.get("copy_in_trash"), "copy_number": item.get("copy_number")},
    )


def unnamed_in_trash(request, templates, raw: str, media_type: str | None, mode: str):
    """Add/Wishlist, for a barcode no source knows: the in-Trash card if an item
    holds it in Trash, else `None`. A barcode a source can name is filed.

    `media_type` is set for a picked puzzle or board game. An item of that type goes on
    to the add-by-hand form, whose insert restores it, makes it owned and tags it. The
    film path passes `None`, any type: its pick is often Auto, so the form could miss it.
    """
    with get_db() as db:
        if media_type and item_write.trashed_holder(db, {"upc": upc_svc.normalize_upc(raw), "media_type": media_type}):
            return None
    match = barcode_resolve.resolve(raw)
    if not match or not match.get("deleted_at"):
        return None
    return _scan_mode_in_trash(request, templates, match, raw, mode)


def _copy_label_duplicate(request, templates, raw: str, mode: str):
    """Add/Wishlist: a scanned copy label names a copy already owned.

    Runs before the Add path's provider lookups (decision 9 of the copy-labels
    plan): an exact label match is the more specific claim, so the scan
    reports the existing item instead of spending a lookup on a code that is
    not a product barcode. Returns `None` when `raw` is not a copy label, and
    the caller carries on with the ordinary Add path.
    """
    match = barcode_resolve.resolve(raw)
    if not match or not match.get("copy_id"):
        return None
    if match.get("deleted_at"):
        return _scan_mode_in_trash(request, templates, match, raw, mode)
    if match.get("copy_left_on"):
        return scan_copy_left.report(request, templates, match, raw, mode)
    return items_common._duplicate_card(
        request, templates, raw, match.get("media_type", ""), match, False, mode)
