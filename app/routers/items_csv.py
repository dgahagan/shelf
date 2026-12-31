"""CSV export and import.

Split out of `app/routers/items.py` (Lever 5). Shared helpers live in
`items_common`; import the module and call through it so tests can patch.
"""

import csv
import io
import logging
import os

from fastapi import APIRouter, Depends, Request

from app import background, household, i18n, live_user
from app.auth import require_role
from app.database import get_db
from app.routers import items_common
from app.services import audiobookshelf, cover_queue, csv_import, csv_pairs
from app.services import csv_cells, lists, series_number
from app.services import tags as tags_svc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

# 50 MB, chosen deliberately: there is no MAX_COVER_SIZE equivalent to reuse
# for a text upload. Read this many bytes + 1 (never the whole body
# unbounded) so the existing `> MAX_CSV_UPLOAD_SIZE` branch below still
# fires on an oversized file (G55).
MAX_CSV_UPLOAD_SIZE = 50 * 1024 * 1024

# Both Audible tools export the same library, so they share one source label.
_FORMAT_SOURCE = {"audible_cli": "audible_import", "libation": "audible_import"}

@router.get("/export/csv")
async def export_csv(user=Depends(require_role("viewer"))):
    from fastapi.responses import StreamingResponse

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["title", "authors", "isbn", "media_type", "platform", "disc_format", "digitization", "digitization_note", "publisher", "publish_year", "page_count", "piece_count", "language", "series_name", "series_position", "location", "source", "estimated_value", "manual_value", "owned", "wishlisted", "deleted", "tags"])

    # editor/admin exports carry Trash; the Trash page itself is editor+, so
    # a viewer export must not become the one place a viewer sees a trashed
    # row (design plan-soft-delete-export, Decision 1). Both branches write
    # the same `deleted` cell shape below — a viewer's is just always 0.
    with get_db() as db:
        if user["role"] in ("editor", "admin"):
            rows = db.execute(
                f"SELECT i.*, l.name as location_name, {lists.WISHLISTED_SQL} AS wishlisted "
                "FROM items i "
                "LEFT JOIN locations_live l ON i.location_id = l.id "
                "WHERE i.household_id = (SELECT household_id FROM temp._scope) "
                "ORDER BY i.title"
            ).fetchall()
        else:
            rows = db.execute(
                f"SELECT i.*, l.name as location_name, {lists.WISHLISTED_SQL} AS wishlisted "
                "FROM items_live i "
                "LEFT JOIN locations_live l ON i.location_id = l.id "
                "ORDER BY i.title"
            ).fetchall()
        # One grouped query for the whole result set — never a per-row query.
        tags_by_item = tags_svc.tags_for_items(db, [row["id"] for row in rows])

    for row in rows:
        writer.writerow(csv_cells.escape(cell) for cell in [
            row["title"], row["authors"], row["isbn"], row["media_type"],
            row["platform"], row["disc_format"], row["digitization"],
            row["digitization_note"], row["publisher"], row["publish_year"],
            row["page_count"], row["piece_count"], row["language"], row["series_name"],
            series_number.display(row["series_position"], row["series_label"]),
            row["location_name"], row["source"],
            row["estimated_value"], row["manual_value"],
            row["owned"], 1 if row["wishlisted"] else 0,
            1 if row["deleted_at"] else 0,
            "; ".join(tags_by_item.get(row["id"], [])),
        ])

    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=shelf_export.csv"},
    )

def _unreadable_csv() -> dict:
    """A whole-file refusal in the UTF-8 refusal's shape, for a `csv.Error`."""
    return {
        "error": i18n.gettext("This file could not be read as CSV, so nothing was imported. "
                              "The usual cause is a quotation mark that is never closed. "
                              "Export the file again and upload it."),
        "imported": 0,
        "skipped": 0,
        "errors": [],
    }


@router.post("/import/csv")
async def import_csv(request: Request, _=Depends(require_role("admin"))):
    """Import items from a CSV file upload.

    Accepts Shelf's own CSV format plus Goodreads and StoryGraph exports —
    the source is auto-detected from the header row (see
    services/reading_imports.py for the column mappings).
    """
    from app.services import reading_imports

    form = await request.form()
    mode = form.get("mode", "skip")  # skip or update; anything else is rejected below
    if mode not in ("skip", "update"):
        return {
            "error": i18n.gettext("Unknown import mode '%(mode)s' (use skip or update)") % {"mode": mode},
            "imported": 0,
            "skipped": 0,
            "errors": [],
        }
    to_read_wishlist = form.get("to_read_wishlist") in ("1", "true", "on")
    enrich_covers = form.get("enrich_covers") in ("1", "true", "on")
    csv_file = form.get("file")
    if not csv_file or not hasattr(csv_file, "read"):
        return {"error": i18n.gettext("No file uploaded"), "imported": 0, "skipped": 0, "errors": []}

    raw = await csv_file.read(MAX_CSV_UPLOAD_SIZE + 1)
    if len(raw) > MAX_CSV_UPLOAD_SIZE:  # 50 MB cap
        return {"error": i18n.gettext("File too large (max 50 MB)"), "imported": 0, "skipped": 0, "errors": []}
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # A whole-file error, in the same shape as "No file uploaded" above.
        # Guessing the encoding instead would import mojibake titles
        # silently, which is worse than refusing (design plan-imports-lt-libib
        # §"Reading the file").
        return {
            "error": i18n.gettext("The file is not UTF-8 text. Re-export it as UTF-8 "
                                  "(in a spreadsheet app: Save As → CSV UTF-8) and "
                                  "upload it again."),
            "imported": 0,
            "skipped": 0,
            "errors": [],
        }
    delimiter = reading_imports.choose_delimiter(content.split("\n", 1)[0])
    reader = csv.DictReader(io.StringIO(content), delimiter=delimiter)

    # Normalize headers (lowercase, strip)
    try:
        if reader.fieldnames:
            reader.fieldnames = [f.strip().lower().replace(" ", "_") for f in reader.fieldnames]
    except csv.Error:  # the first read of the file is the header's
        return _unreadable_csv()

    fmt = reading_imports.detect_format(reader.fieldnames)
    normalize = reading_imports.NORMALIZERS[fmt]
    source = _FORMAT_SOURCE.get(fmt) or (
        "csv_import" if fmt == reading_imports.GENERIC else f"{fmt}_import")

    # Each row's count, under exactly one of csv_import.RESULTS.
    counts = dict.fromkeys(csv_import.RESULTS, 0)
    # Ids of existing audiobooks an Audible row matched by title and stamped
    # with its ASIN — the response's `matched`.
    matched_ids: list[int] = []
    # By item id, the subtitle an Audible row gave for an existing item.
    file_subtitles: dict[int, str] = {}
    errors = []
    new_item_ids: list[int] = []
    cover_hints: list[tuple[int, str]] = []  # (id, audible-cli cover URL)
    # Audible-format rows with an ASIN and no cover URL (Libation): the
    # resolver's Audnexus leg fetches their cover by ASIN.
    asin_rows: list[int] = []
    # Rows an Audible-format import created — keyed on the format, not the
    # ASIN, so a row whose ASIN failed validation is still linked.
    audible_created: list[int] = []
    # Keyed ('asin', asin, media), ('isbn', isbn, media) or ('upc', upc, media).
    # The pairing below knows which rows without one are the same item.
    seen_in_file: set[tuple] = set()
    # For the `dropped` report: every column that held data in some row, and
    # the (column, reason) pairs rows reported themselves.
    nonblank: set[str] = set()
    row_drops: set[tuple[str, str]] = set()
    # (row number, title, text) of each refused ISBN that was lost.
    refused_isbns: list[tuple[int, str, str]] = []
    # (row number, title, reason) of each finish date that was left out.
    lost_dates: list[tuple[int, str, str]] = []
    # (row number, title, reason) of each row left out because of another.
    set_aside: list[tuple[int, str, str]] = []

    # The `except` sits outside the `with` so get_db() rolls back: rows before
    # the unreadable one are not kept.
    try:
        with get_db() as db:
            # Personal fields (rating, reading status) land on the scope user: the
            # importing user, or the reader they are reading as (never the actor). A
            # user deleted since auth answers as an expired session here, once,
            # before any row: inside the loop the per-row `except Exception`
            # would record it as a row error and commit the rows before it.
            # This also takes the write lock for the whole import.
            scope_person = household.scope_user(db)
            if scope_person is not None:
                live_user.require_live_user(db, scope_person)
            # Each row's savepoint needs an open transaction (G16).
            # require_live_user has usually begun one; a second BEGIN raises.
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            locs = csv_import.RowLocations(db)
            rows = list(csv_import.rows_deleted_last(
                reader, generic=fmt == reading_imports.GENERIC))
            # Rows that share a title are paired with the library's items
            # together, before the first write, so file order decides nothing
            # that the rows themselves can.
            pairs = csv_pairs.pair_file(
                db, rows, fmt=fmt, fieldnames=reader.fieldnames, normalize=normalize,
                mode=mode, to_read_wishlist=to_read_wishlist, source=source, locs=locs)
            for place, (i, row) in enumerate(rows):
                try:
                    # DictReader files overflow fields under the key None.
                    nonblank.update(
                        k for k, v in row.items()
                        if k is not None and isinstance(v, str) and v.strip()
                    )
                    # The row runs whole or not at all (G85): a raise rolls back
                    # its savepoint and rewinds the location cache, and nothing
                    # it staged is published below.
                    with csv_import.row_savepoint(db, locs):
                        outcome = csv_import.import_row(
                            db, row, normalize=normalize, mode=mode,
                            to_read_wishlist=to_read_wishlist, source=source,
                            locs=locs, seen_in_file=seen_in_file, answer=pairs.answers.get(place),
                            generic=fmt == reading_imports.GENERIC,
                            librarything=fmt == reading_imports.LIBRARYTHING,
                            audible=fmt in _FORMAT_SOURCE,
                        )
                except csv_import.CsvSavepointError:
                    raise  # the transaction's state is unknown: abort the import
                except Exception as e:
                    errors.append(i18n.gettext("Row %(row)s: %(reason)s") % {"row": i, "reason": e})
                    pairs.failed(place)
                    continue
                # Released: only now does the row's work reach the run.
                counts[outcome.result] += 1
                seen_in_file.add(outcome.file_key)
                if outcome.aside is not None:
                    set_aside.append((i, *outcome.aside))
                row_drops.update(outcome.drops)
                if outcome.refused_isbn is not None:
                    refused_isbns.append((i, *outcome.refused_isbn))
                if outcome.lost_date is not None and outcome.result != "skipped":
                    lost_dates.append((i, *outcome.lost_date))
                if outcome.matched_id is not None:
                    matched_ids.append(outcome.matched_id)
                if outcome.file_subtitle is not None:
                    item_id, subtitle = outcome.file_subtitle
                    file_subtitles[item_id] = subtitle
                if outcome.audible_created is not None:
                    audible_created.append(outcome.audible_created)
                if outcome.new_item_id is not None:
                    new_item_ids.append(outcome.new_item_id)
                if outcome.cover_hint is not None:
                    cover_hints.append(outcome.cover_hint)
                if outcome.asin_row is not None:
                    asin_rows.append(outcome.asin_row)
    except csv.Error:
        return _unreadable_csv()

    dropped = sorted(
        {(c, "unmapped") for c in nonblank - reading_imports.CONSUMED_COLUMNS[fmt]}
        | row_drops
    )

    covers_queued = 0
    if enrich_covers and new_item_ids and not os.environ.get("SHELF_DISABLE_COVER_ENRICH"):
        eligible = cover_queue.filter_cover_eligible(new_item_ids)
        covers_queued = len(eligible)
        # The hand-off filters again — deliberate, keeps it idempotent and
        # safe for any future producer (G29).
        background.spawn(items_common._enrich_import_covers(eligible))
    if enrich_covers and cover_hints and not os.environ.get("SHELF_DISABLE_COVER_ENRICH"):
        with get_db():  # idle: `enqueue` opens its own connection for each row (G264)
            for hid, url in cover_hints:  # paced by outbound's per-host interval
                cover_queue.enqueue(hid, {"cover_url": url, "skip_title_search": True})
        covers_queued += len(cover_hints)
    if enrich_covers and asin_rows and not os.environ.get("SHELF_DISABLE_COVER_ENRICH"):
        with get_db():  # idle, as above
            for aid in asin_rows:
                cover_queue.enqueue(aid, {"skip_title_search": True})
        covers_queued += len(asin_rows)
    # After the block has committed: auto_link opens its own connection (G112).
    # Only Audible-format rows need linking to their print editions.
    if audible_created or matched_ids:
        audiobookshelf.auto_link(audible_created + matched_ids, file_subtitles)

    return {
        # `imported`, `skipped`, `restored` and `trashed` partition every row
        # that reached a decision, or `errors`: each row is in exactly one of
        # the five, and a row in `errors` wrote nothing — its savepoint
        # rolled it back. Imported (created live, or
        # a live hit updated), skipped (a live hit in skip mode, a row the file
        # marks deleted that matches any item, live or trashed, in either
        # mode, or a row in `set_aside`), restored (a trashed hit a live row
        # brought back), and trashed (no hit, and the file's own row says it
        # is deleted — see `incoming_deleted` in csv_import.import_row).
        # Rows marked deleted are processed after all the others.
        "imported": counts["imported"],
        "skipped": counts["skipped"],
        # Disjoint from `imported`/`skipped`: a restored row is counted here
        # only, even when update mode refreshes it after restoring, and it is
        # never `skipped` — something was written to it.
        "restored": counts["restored"],
        "trashed": counts["trashed"],
        # `errors` is capped for the wire; `error_count` is the true total, so
        # the UI can list twenty of thirty-seven and still say thirty-seven.
        "errors": errors[:20],
        "error_count": len(errors),
        "format": fmt,
        "covers_queued": covers_queued,
        # Existing audiobooks an Audible row matched by title and author and
        # stamped with its ASIN; each is also counted in one of the four above.
        "matched": len(matched_ids),
        # Columns that held data and were not imported, as codes the import
        # card turns into words (G58): `unmapped` (this format does not read
        # the column), `existing_item` (LibraryThing acquisition data on a
        # row that matched an item already in Shelf), `game_platform` (a
        # Libib game's `creators`), `invalid_number` (a page count or year
        # cell that was not a whole number; the row still imported),
        # `invalid_disc_format` (a `disc_format` cell that was not a set of
        # known formats; the row still imported), `invalid_digitization` (a
        # `digitization` cell that was not a known state; the row still
        # imported), `digitization_note_too_long` (that cell was over the
        # note's limit; the row still imported).
        "dropped": [{"column": c, "reason": r} for c, r in dropped],
        # Rows that were written without the ISBN in their cell, because it is
        # not a valid one and the item does not already hold that text. In row
        # order, though rows marked deleted run last. Capped like `errors`,
        # with the true total beside it; a skipped row is never listed.
        "isbn_dropped": [
            {"row": n, "title": title, "isbn": text[:100]}
            for n, title, text in sorted(refused_isbns)[:20]],
        "isbn_dropped_count": len(refused_isbns),
        # Rows whose finish date was left out: `future_date` (it has not come yet)
        # or `invalid_date` (no full date). The rest of the row was imported. In
        # row order and capped like `errors`; a skipped row is never listed.
        "date_dropped": [
            {"row": n, "title": title, "reason": reason}
            for n, title, reason in sorted(lost_dates)[:20]],
        "date_dropped_count": len(lost_dates),
        # Rows that wrote nothing because of another row or item, each also
        # counted in `skipped`. The reason is a code: `repeat` (another row of
        # the file is the same item), `unsure` (it could be one of several
        # items with its title) or `deleted` (marked deleted, and an item with
        # its title is live). In row order and capped like `errors`.
        "set_aside": [
            {"row": n, "title": title, "reason": reason}
            for n, title, reason in sorted(set_aside)[:20]],
        "set_aside_count": len(set_aside),
        # Locations a `location` cell named that did not exist, each once.
        "locations_created": locs.created,
    }
