import asyncio
import json
import logging
import re

import httpx
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.responses import StreamingResponse

from app import i18n
from app.auth import require_role, require_server_admin
from app.features import require_feature
from app.config import HTTP_TIMEOUT
from app.database import get_db, get_setting
from app.services import hardcover, covers, lists, restore_report, user_settings
from app.services import isbn as isbn_svc
from app.services import rating as rating_svc
from app.services import item_write
from app.services.item_write import (IdentifierInTrash, ItemValueError,
                                     insert_item, update_item_fields)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/hardcover")

# Hardcover status IDs
HC_STATUSES = {
    1: "Want to Read",
    2: "Currently Reading",
    3: "Read",
    4: "Paused",
    5: "Did Not Finish",
}


@router.post("/test")
async def test_hardcover(request: Request, _=Depends(require_server_admin())):
    """Test a Hardcover API token."""
    data = await request.json()
    token = data.get("token", "").strip()
    if not token:
        # Masked field posts empty — test the stored token instead
        with get_db() as db:
            token = get_setting(db, "hardcover_token")
    if not token:
        return {"ok": False, "message": i18n.gettext("No token provided")}
    return await hardcover.test_connection(token)


@router.get("/search")
async def search_hardcover(request: Request, q: str = "", _=Depends(require_role("viewer")),
                           __=Depends(require_feature("hardcover"))):
    """Search Hardcover catalog. Returns HTMX fragment with results."""
    templates = request.app.state.templates
    with get_db() as db:
        token = get_setting(db, "hardcover_token")

    results = []
    if q.strip() and token:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            results = await hardcover.search_books(q.strip(), client, token=token)

        # Mark which books are already in Shelf
        if results:
            hc_ids = [r["hardcover_book_id"] for r in results if r.get("hardcover_book_id")]
            if hc_ids:
                placeholders = ",".join("?" for _ in hc_ids)
                with get_db() as db:
                    existing = {
                        row["hardcover_book_id"]
                        for row in db.execute(
                            f"SELECT hardcover_book_id FROM items_live WHERE hardcover_book_id IN ({placeholders})",
                            hc_ids,
                        ).fetchall()
                    }
                for r in results:
                    r["in_shelf"] = r.get("hardcover_book_id") in existing

    return templates.TemplateResponse(
        request, "fragments/hardcover_search_results.html",
        {"results": results, "query": q},
    )


@router.post("/add-to-shelf")
async def add_hardcover_to_shelf(request: Request, _=Depends(require_role("editor")),
                                 __=Depends(require_feature("hardcover"))):
    """Add a book from Hardcover search to Shelf as a wishlist item."""
    data = await request.json()
    title = data.get("title", "").strip()
    if not title:
        return {"ok": False, "message": i18n.gettext("Title required")}

    isbn = data.get("isbn")
    hc_book_id = data.get("hardcover_book_id")

    # Download cover
    cover_path = None
    cover_url = data.get("cover_url")

    # A Hardcover ISBN is a provider value: pre-cleaned per #54 rather than
    # refused — a bad check digit is dropped, not rejected outright, since
    # this endpoint has no scan card to show the user a refusal on.
    #
    # This pre-clean (and its logger.warning below) stays here, above the
    # write-lock block, rather than moving down to sit next to the insert.
    # SQLiteHandler opens its own connection to write log_entries, so a log
    # call made from inside a BEGIN IMMEDIATE block blocks on the lock that
    # same block holds and waits out SQLite's 5s busy timeout (G3). The guard
    # moves down to the insert; the insert never moves up to the log call.
    isbn_pair = isbn_svc.canonical_isbn_pair(isbn) if isbn else None
    if isbn and isbn_pair is None:
        logger.warning(
            "%s: %r is not a valid ISBN — stored without one",
            f"Hardcover add-to-shelf ({title})", isbn,
        )
    isbn_clean, isbn10 = isbn_pair or (None, None)

    # --- Duplicate check, under the write lock (G18).
    #
    # This used to be a standalone pre-check block, read before the insert
    # block ever took the lock — a rival Add click had the whole gap between
    # the two blocks to commit the same hardcover_book_id or isbn row. BEGIN
    # IMMEDIATE must be this block's first statement, above the guard
    # queries, so the check and the insert see one consistent state.
    #
    # The isbn arm is guarded on `not existing`, not a bare `if`: a request
    # can carry a matching hardcover_book_id *and* a non-matching isbn, and a
    # bare second `if` would overwrite the first arm's hit with the second
    # arm's None — inserting exactly the duplicate this guard exists to stop.
    #
    # It is `if not existing`, though, and NOT `elif`. The two arms fall
    # through today: a hardcover_book_id that misses still lets the isbn arm
    # run, which is how a book added by barcode scan (isbn, no
    # hardcover_book_id) is recognised when it is added again from Hardcover
    # search (both fields sent, the id missing). An `elif` skips that arm and
    # the request reaches the insert, where `UNIQUE(isbn, media_type)` raises
    # an uncaught IntegrityError — a 500 where the duplicate body belongs.
    existing = None
    item_id = None
    value_error = None
    promoted_to_wishlist = False
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if hc_book_id:
            existing = db.execute(
                f"SELECT id, owned, {lists.WISHLISTED_SQL} AS wishlisted FROM items_live i "
                "WHERE hardcover_book_id = ?", (hc_book_id,)
            ).fetchone()
        if not existing and isbn:
            existing = db.execute(
                f"SELECT id, owned, {lists.WISHLISTED_SQL} AS wishlisted FROM items_live i "
                "WHERE isbn = ?", (isbn,)
            ).fetchone()
        # Both live guards missed. The funnel keys on isbn/upc only, and the
        # series "missing books" button sends a hardcover_book_id and no
        # isbn — so a trashed book is found by its Hardcover id here, or it
        # would be filed a second time beside the trashed one.
        trashed_id = (
            _trashed_by_hardcover_id(db, hc_book_id)
            if existing is None and hc_book_id else None
        )
        if trashed_id is not None and item_write.restore_item(db, trashed_id):
            # The wishlist intent, moving toward owned only (G100).
            if not db.execute("SELECT owned FROM items_live WHERE id = ?",
                              (trashed_id,)).fetchone()["owned"]:
                update_item_fields(db, trashed_id, {"wishlisted": True})
            item_id = item_write.ItemId(trashed_id, restored=True)
        elif existing is None:
            try:
                item_id = insert_item(
                    db,
                    title=title,
                    authors=data.get("authors"),
                    isbn=isbn_clean,
                    isbn10=isbn10,
                    media_type="book",
                    publisher=data.get("publisher"),
                    publish_year=data.get("year"),
                    page_count=data.get("pages"),
                    description=data.get("description"),
                    series_name=data.get("series_name"),
                    series_position=data.get("series_position"),
                    reading_status="want_to_read",
                    source="hardcover",
                    owned=0,
                    wishlisted=True,
                    hardcover_book_id=hc_book_id,
                )
            except ItemValueError as e:
                value_error = str(e)
        elif not existing["owned"] and not existing["wishlisted"]:
            # A neither row: this book is already tracked (by hardcover_book_id
            # or isbn) but is on no list and not owned. Adding it from
            # Hardcover here means "put it on the wishlist", not "insert a
            # second row" — join the existing one to the wishlist instead.
            update_item_fields(db, existing["id"], {"wishlisted": True})
            promoted_to_wishlist = True

    if promoted_to_wishlist:
        return {"ok": True, "message": i18n.gettext("Added to wishlist"), "item_id": existing["id"]}
    if existing:
        return {"ok": False, "message": i18n.gettext("Already in your library"), "item_id": existing["id"]}
    if value_error:
        return {"ok": False, "message": value_error}

    # Download cover — skipped entirely on a restored row that already has
    # one, so the user's own cover survives the re-add (and no outbound call
    # is made for a cover we would then discard, claude-R8).
    if cover_url and not restore_report.keeps_stored_cover(item_id):
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            cover_path = await covers.download_cover(item_id, isbn, None, None, client, hardcover_cover_url=cover_url)
        if cover_path:
            with get_db() as db:
                covers.set_item_cover(db, item_id, cover_path, touch=False)

    return {
        "ok": True, "item_id": item_id, "title": title,
        "restored": item_write.was_restored(item_id),
    }


@router.post("/schedule")
async def set_hardcover_schedule(interval: str = Form("off"), _=Depends(require_server_admin())):
    """Set the Hardcover sync schedule."""
    if interval not in ("off", "daily", "weekly"):
        return JSONResponse(
            {"ok": False, "message": i18n.gettext("Invalid sync interval")}, status_code=400
        )
    with get_db() as db:
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('hc_sync_interval', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = ?",
            (interval, interval),
        )
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/push/{item_id}")
async def push_to_hardcover(item_id: int, user=Depends(require_role("editor")),
                            __=Depends(require_feature("hardcover"))):
    """Push a single item to Hardcover, on the caller's own account. Returns JSON result."""
    with get_db() as db:
        token = user_settings.effective_hardcover_token(db, user["id"])
        item = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()

    if not token:
        return {"ok": False, "message": i18n.gettext("Connect your Hardcover account")}
    if not item:
        return {"ok": False, "message": i18n.gettext("Item not found")}

    async with httpx.AsyncClient(timeout=30) as client:
        result = await hardcover.push_item_to_hardcover(token, dict(item), client)

    if result.get("ok"):
        # Store Hardcover IDs back on the item
        # Through the funnel: the book id is the item's, the user-book id is
        # the caller's own row (Households 2b). It stamps updated_at.
        with get_db() as db:
            item_write.update_item_fields(db, item_id, {
                "hardcover_book_id": result.get("hardcover_book_id"),
                "hardcover_user_book_id": result.get("hardcover_user_book_id"),
            })

    return result


@router.get("/export/stream")
async def export_hardcover_stream(request: Request, user=Depends(require_role("editor")),
                                  __=Depends(require_feature("hardcover"))):
    """SSE endpoint for bulk exporting items to the caller's Hardcover account."""
    with get_db() as db:
        token = user_settings.effective_hardcover_token(db, user["id"])

    if not token:
        message = i18n.gettext("Connect your Hardcover account")

        async def error_stream():  # 200 with one error frame, never a 4xx (G125)
            yield f"data: {json.dumps({'type': 'error', 'message': message})}\n\n"
        return StreamingResponse(error_stream(), media_type="text/event-stream")

    # Filter: only items with ISBN, optionally filter by owned
    owned_filter = request.query_params.get("owned", "")

    with get_db() as db:
        conditions = ["isbn IS NOT NULL"]
        if owned_filter == "1":
            conditions.append("owned = 1")
        where = " AND ".join(conditions)
        items = db.execute(
            f"SELECT id, title, isbn, reading_status, hardcover_book_id, hardcover_user_book_id FROM items_live WHERE {where} ORDER BY title"
        ).fetchall()

    queue: asyncio.Queue = asyncio.Queue()

    async def run_export():
        stats = {"pushed": 0, "updated": 0, "skipped": 0, "not_found": 0, "errors": 0, "total": len(items)}
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                for i, item in enumerate(items, 1):
                    title = item["title"]
                    try:
                        result = await hardcover.push_item_to_hardcover(token, dict(item), client)
                        if result.get("ok"):
                            status = result.get("status", "pushed")
                            if status == "added":
                                stats["pushed"] += 1
                            else:
                                stats["updated"] += 1
                            # Store IDs
                            with get_db() as db:
                                item_write.update_item_fields(db, item["id"], {
                                    "hardcover_book_id": result.get("hardcover_book_id"),
                                    "hardcover_user_book_id": result.get("hardcover_user_book_id"),
                                })
                        else:
                            if "not found" in result.get("message", "").lower():
                                stats["not_found"] += 1
                                status = "not found"
                            else:
                                stats["errors"] += 1
                                status = result.get("message", "error")
                        await queue.put({
                            "type": "progress", "current": i, "total": len(items),
                            "title": title, "status": status,
                        })
                    except Exception:
                        logger.exception("Error processing item during Hardcover export")
                        stats["errors"] += 1
                        await queue.put({
                            "type": "progress", "current": i, "total": len(items),
                            "title": title, "status": "error",
                        })

            await queue.put({"type": "done", **stats})
        except Exception:
            logger.exception("Hardcover export failed")
            await queue.put({"type": "error", "message": i18n.gettext("Export failed — check server logs")})

    async def event_stream():
        task = asyncio.create_task(run_export())
        try:
            while True:
                msg = await queue.get()
                yield f"data: {json.dumps(msg)}\n\n"
                if msg["type"] in ("done", "error"):
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/import/stream")
async def import_hardcover_stream(request: Request, user=Depends(require_role("editor")),
                                  __=Depends(require_feature("hardcover"))):
    """SSE endpoint for importing books from the caller's Hardcover account."""
    with get_db() as db:
        token = user_settings.effective_hardcover_token(db, user["id"])

    if not token:
        message = i18n.gettext("Connect your Hardcover account")

        async def error_stream():  # 200 with one error frame, never a 4xx (G125)
            yield f"data: {json.dumps({'type': 'error', 'message': message})}\n\n"
        return StreamingResponse(error_stream(), media_type="text/event-stream")

    # Parse filter params from query string
    status_ids = request.query_params.get("statuses", "")
    overwrite = request.query_params.get("overwrite", "false") == "true"

    selected_statuses = []
    if status_ids:
        selected_statuses = [int(s) for s in status_ids.split(",") if s.isdigit()]

    queue: asyncio.Queue = asyncio.Queue()

    async def run_import():
        stats = {"added": 0, "updated": 0, "skipped": 0, "in_trash": 0,
                 "errors": 0, "total": 0}
        try:
            # Get user ID
            user_id = await hardcover.get_user_id(token)
            if not user_id:
                await queue.put({"type": "error", "message": i18n.gettext("Could not get Hardcover user ID")})
                return

            # Fetch user's books
            await queue.put({"type": "progress", "current": 0, "total": 0, "title": "Fetching library from Hardcover...", "status": "loading"})

            async with httpx.AsyncClient(timeout=30) as client:
                books = await hardcover.get_user_books(
                    token, user_id,
                    status_ids=selected_statuses or None,
                    client=client,
                )

            stats["total"] = len(books)
            if not books:
                await queue.put({"type": "done", **stats})
                return

            # Pre-build fuzzy title index to avoid full table scan per book
            title_index = _build_title_index()

            # Phase 1: Process metadata (fast — no network calls)
            cover_jobs = []  # (item_id, isbn, cover_url) tuples for phase 2
            for i, book in enumerate(books, 1):
                title = book["title"]
                try:
                    result, cover_job = _import_single_book_metadata(book, overwrite, title_index)
                    stats[result] += 1
                    if cover_job:
                        cover_jobs.append(cover_job)
                    await queue.put({
                        "type": "progress", "current": i, "total": len(books),
                        "title": title, "status": result,
                    })
                except Exception as e:
                    stats["errors"] += 1
                    await queue.put({
                        "type": "progress", "current": i, "total": len(books),
                        "title": title, "status": f"error: {e}",
                    })

            # Phase 2: Download covers in parallel batches
            if cover_jobs:
                await queue.put({"type": "progress", "current": 0, "total": len(cover_jobs), "title": f"Downloading {len(cover_jobs)} covers...", "status": "loading"})
                batch_size = 5
                done_covers = 0
                async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                    for batch_start in range(0, len(cover_jobs), batch_size):
                        batch = cover_jobs[batch_start:batch_start + batch_size]
                        tasks = [_download_cover_with_fallback(job, client) for job in batch]
                        results = await asyncio.gather(*tasks, return_exceptions=True)
                        for job, result in zip(batch, results):
                            done_covers += 1
                            if isinstance(result, str) and result:
                                with get_db() as db:
                                    covers.set_item_cover(db, job["item_id"], result, touch=False)
                        await queue.put({
                            "type": "progress", "current": done_covers, "total": len(cover_jobs),
                            "title": f"Covers: {done_covers}/{len(cover_jobs)}", "status": "covers",
                        })

            await queue.put({"type": "done", **stats})
        except Exception:
            logger.exception("Hardcover import failed")
            await queue.put({"type": "error", "message": i18n.gettext("Import failed — check server logs")})

    async def event_stream():
        task = asyncio.create_task(run_import())
        try:
            while True:
                msg = await queue.get()
                yield f"data: {json.dumps(msg)}\n\n"
                if msg["type"] in ("done", "error"):
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(event_stream(), media_type="text/event-stream")


def _normalize_title(title: str) -> str:
    """Normalize a title for fuzzy matching."""
    t = title.lower().strip()
    t = re.sub(r"^(the|a|an)\s+", "", t)
    t = re.sub(r"\s*[:—–\-]\s.*$", "", t)  # strip subtitle
    t = re.sub(r"[^\w\s]", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _build_title_index() -> dict:
    """Build a lookup dict of normalized_title -> [(id, authors, cover_path, title)] for fuzzy matching."""
    index: dict[str, list] = {}
    with get_db() as db:
        rows = db.execute("SELECT id, title, authors, cover_path FROM items_live WHERE title IS NOT NULL").fetchall()
    for row in rows:
        norm = _normalize_title(row["title"])
        if norm not in index:
            index[norm] = []
        index[norm].append({"id": row["id"], "title": row["title"], "authors": row["authors"], "cover_path": row["cover_path"]})
    return index


async def _download_cover_with_fallback(job: dict, client: httpx.AsyncClient) -> str | None:
    """Download cover using full pipeline: Hardcover URL -> Open Library -> Amazon."""
    item_id = job["item_id"]
    isbn = job.get("isbn")
    hc_url = job.get("cover_url")

    # Use the full cover pipeline with all fallback sources
    cover_path = await covers.download_cover(
        item_id, isbn, None, None, client,
        hardcover_cover_url=hc_url,
    )
    return cover_path


def _trashed_by_hardcover_id(db, hc_book_id) -> int | None:
    """The id of a trashed item carrying this Hardcover book id, or None.

    Called only after every live strategy has missed — that ordering is the
    whole of the live-wins rule for a non-unique key. Physical by definition:
    it exists to find the row `items_live` hides. The sync skips on a hit;
    add-to-shelf restores it.
    """
    row = db.execute(
        "SELECT id FROM items WHERE hardcover_book_id = ? "
        "AND deleted_at IS NOT NULL AND household_id = (SELECT household_id FROM temp._scope) LIMIT 1",
        (hc_book_id,),
    ).fetchone()
    return row["id"] if row else None


def _find_existing_item(db, book: dict, title_index: dict):
    """Find an existing item matching a Hardcover book. Returns sqlite3.Row or None."""
    hc_book_id = book.get("hardcover_book_id")
    isbn = book.get("isbn")

    if hc_book_id:
        existing = db.execute(
            "SELECT id, title, cover_path, authors FROM items_live WHERE hardcover_book_id = ?", (hc_book_id,)
        ).fetchone()
        if existing:
            return existing

    if isbn:
        existing = db.execute(
            "SELECT id, title, cover_path, authors FROM items_live WHERE isbn = ?", (isbn,)
        ).fetchone()
        if existing:
            return existing

    # Fuzzy match using pre-built title index
    if book.get("authors"):
        norm_title = _normalize_title(book["title"])
        candidates = title_index.get(norm_title, [])
        hc_first = book["authors"].split(",")[0].strip().split()[-1].lower()
        for row in candidates:
            if row["authors"]:
                shelf_first = row["authors"].split(",")[0].strip().split()[-1].lower()
                if shelf_first == hc_first:
                    return row

    return None


_MERGE_FIELDS = ("subtitle", "description", "series_name", "series_position",
                 "publisher", "page_count", "publish_year", "authors")


def _build_hc_id_updates(book: dict) -> dict:
    """Build Hardcover ID fields to always update on an existing item."""
    updates = {}
    for key in ("hardcover_book_id", "hardcover_edition_id", "hardcover_user_book_id"):
        if book.get(key):
            updates[key] = book[key]
    return updates


def _apply_updates(db, item_id: int, updates: dict):
    """Apply a dict of field updates to an item, through the value funnel."""
    if not updates:
        return
    update_item_fields(db, item_id, updates)


def _fill_rating(db, item_id: int, book: dict) -> bool:
    """Store Hardcover's rating for the scope user only if they have none (R6, R8).

    Returns True when a rating was filled, so a pull that adds only a rating
    is counted as an update, not a skip.
    """
    return item_write.fill_personal_if_unset(
        db, item_id, "rating", rating_svc.from_stars(book.get("rating")))


def _cover_job(item_id: int, book: dict) -> dict:
    return {"item_id": item_id, "isbn": book.get("isbn"), "cover_url": book.get("cover_url")}


def _import_single_book_metadata(book: dict, overwrite: bool, title_index: dict) -> tuple[str, dict | None]:
    """Import metadata for a single book (no network). Returns (status, cover_job_or_None)."""
    with get_db() as db:
        existing = _find_existing_item(db, book, title_index)

        # Live wins (claude-R4 / codex-R1). `hardcover_book_id` is a plain
        # index, not unique, so a trashed row must never beat a live one:
        # every live strategy above runs first, and only when all of them
        # miss does a trashed row sharing the Hardcover id count. A machine
        # re-syncing leaves it alone — skipped before any write.
        if existing is None and book.get("hardcover_book_id"):
            if _trashed_by_hardcover_id(db, book["hardcover_book_id"]):
                return ("in_trash", None)

        if existing:
            if not overwrite:
                updates = _build_hc_id_updates(book)
                item = db.execute("SELECT * FROM items_live WHERE id = ?", (existing["id"],)).fetchone()
                for field in _MERGE_FIELDS:
                    if not item[field] and book.get(field):
                        updates[field] = book[field]
                if not item["reading_status"] and book.get("reading_status"):
                    updates["reading_status"] = book["reading_status"]

                _apply_updates(db, existing["id"], updates)
                filled = _fill_rating(db, existing["id"], book)
                cover_job = None if existing["cover_path"] else _cover_job(existing["id"], book)
                return ("updated" if updates or filled else "skipped", cover_job)
            else:
                updates = _build_hc_id_updates(book)
                for field in (*_MERGE_FIELDS, "reading_status"):
                    if book.get(field) is not None:
                        updates[field] = book[field]
                _apply_updates(db, existing["id"], updates)
                _fill_rating(db, existing["id"], book)  # fill-only even here (R6)
                return ("updated", _cover_job(existing["id"], book))

        # New item — insert. A Hardcover ISBN is a provider value: pre-clean
        # it per #54 rather than passing it to the funnel raw, which would
        # refuse to insert the whole book over a bad check digit.
        raw_isbn = book.get("isbn")
        isbn_pair = isbn_svc.canonical_isbn_pair(raw_isbn) if raw_isbn else None
        if raw_isbn and isbn_pair is None:
            logger.warning(
                "%s: %r is not a valid ISBN — stored without one",
                f"Hardcover import ({book.get('title')})", raw_isbn,
            )
        isbn, isbn10 = isbn_pair or (None, None)

        is_owned = 0 if book.get("reading_status") == "want_to_read" else 1

        try:
            item_id = insert_item(
                db,
                title=book["title"],
                subtitle=book.get("subtitle"),
                authors=book.get("authors"),
                isbn=isbn,
                isbn10=isbn10,
                media_type="book",
                publisher=book.get("publisher"),
                publish_year=book.get("publish_year"),
                page_count=book.get("page_count"),
                description=book.get("description"),
                series_name=book.get("series_name"),
                series_position=book.get("series_position"),
                reading_status=book.get("reading_status"),
                source="hardcover",
                owned=is_owned,
                wishlisted=(is_owned == 0),
                hardcover_book_id=book.get("hardcover_book_id"),
                hardcover_edition_id=book.get("hardcover_edition_id"),
                hardcover_user_book_id=book.get("hardcover_user_book_id"),
                rating=rating_svc.from_stars(book.get("rating")),
                restore_trashed=False,
            )
        except IdentifierInTrash:
            # A trashed ISBN twin. Counted as its own outcome and refused
            # before any write — this arm must sit ahead of the caller's
            # broad `except Exception`, which would count it an error.
            return ("in_trash", None)

    return ("added", _cover_job(item_id, book))
