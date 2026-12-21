"""The scan card for a label whose copy has left the household.

Not a router: `items.scan_isbn`, the copy-label duplicate check in
`items_scan_modes` and Shelf Fill each call `report` right after they have
ruled out an item in Trash, so an item in Trash still reports Trash. It split
out of `items_scan_modes` because that module is near its size cap.

A scan of a departed copy's label only says so. No mode's own action runs: no
loan, no move, no count, no rating, and Shelf Fill places nothing, which would
move the item's other copy. The one write is the scan log, plus an audit entry
when an Inventory scan is inside an open audit.
"""

from app.routers import items_common
from app.services import audits, copy_departures


def report(request, templates, item: dict, raw: str, mode: str, *,
           location_id: int | None = None, audit_id: int | None = None):
    """The `copy_left` card for a match whose copy has left.

    Call it outside any `with get_db()` block: `record_standalone` opens its
    own connection and waits for the write lock (G112).
    """
    if mode == "inventory" and audit_id:
        refusal = audits.record_standalone(
            audit_id, item_id=item["id"], copy_id=item.get("copy_id"),
            location_id=location_id, raw_code=raw, result="copy_left")
        if refusal:
            items_common._log_scan(raw, item.get("media_type", ""), "error", item["id"], mode)
            return templates.TemplateResponse(
                request, "fragments/scan_result.html",
                {"status": "error", "isbn": raw, "message": refusal})
    items_common._log_scan(raw, item.get("media_type", ""), "copy_left", item["id"], mode)
    return templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": "copy_left", "isbn": raw, "mode": mode, "title": item["title"],
         "item_id": item["id"], "cover_path": item.get("cover_path"),
         "media_type": item.get("media_type"), "authors": item.get("authors"),
         "message": copy_departures.sentence(
             item["copy_left_reason"], item["copy_number"], item["copy_left_on"])},
    )
