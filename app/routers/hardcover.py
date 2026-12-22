import asyncio
import json
import logging
import re

import httpx
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.responses import StreamingResponse

from app.row_ids import RowId
from app import i18n
from app.auth import require_role, require_self, require_server_admin
from app.features import require_feature
from app.config import BOOK_MEDIA_TYPES, HTTP_TIMEOUT
from app.database import get_db, get_setting
from app.services import hardcover, covers, lists, restore_report, user_settings
from app.services import isbn as isbn_svc
from app.services import rating as rating_svc
from app.services import item_write
from app import live_user
from app.services.item_write import (IdentifierInTrash, ItemValueError,
                                     insert_item, update_item_fields)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/hardcover")


class AccountChanged(Exception):
    """The reader's Hardcover binding moved to another account during an import."""


def _require_reader_live(user_id: int) -> None:
    """Raise `live_user.UserGone` when the stream's reader was deleted mid-run.

    A stream cannot answer 401 once its 200 is sent, so the runs call this
    before `done` (and before the import's cover writes) and end with
    `session_ended` instead.
    """
    with get_db() as db:
        live_user.require_live_user(db, user_id)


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
async def push_to_hardcover(item_id: RowId, user=Depends(require_role("editor")),
                            __=Depends(require_feature("hardcover")),
                            ___=Depends(require_self)):
    """Push a single item to Hardcover, on the caller's own account. Returns JSON result."""
    with get_db() as db:
        token = user_settings.effective_hardcover_token(db, user["id"])

    if not token:
        return {"ok": False, "message": i18n.gettext("Connect your Hardcover account")}

    # Bind the reader's stored ids to this token's account before the item's
    # id is read (#285). Outside every `with get_db()`: it opens its own
    # connection (G112).
    hc_id = await hardcover.bind_account(token, user["id"])
    if hc_id is None:
        return {"ok": False, "message": i18n.gettext("Could not get Hardcover user ID")}

    # The entry's lock, the one the background push takes, is held from the
    # item read through the entry write and the finish write (diff review
    # B4): a star change pushed meanwhile waits, then sends its newer state
    # last. `_push_finish` takes no lock of its own — an asyncio.Lock is not
    # re-entrant, so acquiring it again here would deadlock. No connection
    # is held across an await (G112).
    async with hardcover._status_lock((user["id"], item_id)):
        with get_db() as db:
            item = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
        if not item:
            return {"ok": False, "message": i18n.gettext("Item not found")}

        async with httpx.AsyncClient(timeout=30) as client:
            result = await hardcover.push_item_to_hardcover(
                token, dict(item), client, hc_user_id=hc_id)
        if not result.get("ok"):
            return result

        # Stored before the finish is tried, so a refused finish leaves the
        # entry linked and a retry updates it rather than adding it again.
        _store_pushed_ids(item_id, result, user["id"], hc_id)
        # The finish date goes onto a Hardcover read, as the toggle's push
        # does (design § 2). `_push_finish` re-reads the summary itself and
        # never raises.
        ubid = result.get("hardcover_user_book_id")
        if ubid and item["reading_status"] == "read" and hardcover.is_full_day(item["date_finished"]):
            finish = await hardcover._push_finish(token, user["id"], hc_id, item_id, ubid)
            if finish.state == hardcover.FINISH_REFUSED:
                # Status and rating landed; the date did not (B2). Not a
                # plain success: the reader is told to push again.
                return {
                    **result, "ok": False, "partial": True,
                    "message": i18n.gettext(
                        "Status and rating synced, but Hardcover did not take the "
                        "finish date. Push again to retry."),
                }

    return result


def _store_pushed_ids(item_id: int, result: dict, user_id: int, hc_id: int) -> None:
    """Store a push's Hardcover ids on the item, through the value funnel.

    The book id is the item's; the user-book id is the reader's own row
    (Households 2b), stored only while the reader's binding still names the
    account the push ran under, checked under the write lock (plan R2, G18).
    Nothing logs inside the block (G3).
    """
    updates = {"hardcover_book_id": result.get("hardcover_book_id")}
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if hardcover.ids_still_bound(db, user_id, hc_id):
            updates["hardcover_user_book_id"] = result.get("hardcover_user_book_id")
        item_write.update_item_fields(db, item_id, updates)


def _fill_series(item_id: int, found: dict) -> bool:
    """Store a looked-up series on an item that still has none.

    The lookup is a network call, so the row is read again under the write
    lock (G18): a series typed in meanwhile stays, and so does a number typed
    in before. Returns whether anything was stored.
    """
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT series_name, series_position FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        if not row or (row["series_name"] or "").strip():
            return False
        updates = {"series_name": found["series_name"]}
        if row["series_position"] is None:
            updates["series_position"] = found.get("series_position")
        update_item_fields(db, item_id, updates)
    return True


@router.get("/series-backfill/stream")
async def backfill_series_stream(request: Request, _=Depends(require_role("admin")),
                                 __=Depends(require_feature("hardcover"))):
    """SSE endpoint: look up series name and number for books that have none.

    A scan asks Hardcover for the series only at that moment, so books added
    before the token was saved, or by CSV import, never get one. By ISBN only:
    a title search could put a book in the wrong series.
    """
    placeholders = ",".join("?" * len(BOOK_MEDIA_TYPES))
    with get_db() as db:
        token = get_setting(db, "hardcover_token")
        items = db.execute(
            f"SELECT id, isbn, title FROM items_live "
            f"WHERE TRIM(COALESCE(series_name, '')) = '' AND COALESCE(isbn, '') != '' "
            f"AND media_type IN ({placeholders}) ORDER BY id",
            tuple(BOOK_MEDIA_TYPES),
        ).fetchall()
    # Read here: the stream runs after the request's language is gone.
    stopped = {
        "no_credential": i18n.gettext("Save a Hardcover token under Integrations first."),
        "rejected": i18n.gettext("Hardcover refused the token. Check it under Integrations."),
        "rate_limited": i18n.gettext("Hardcover asked Shelf to slow down. Try again later; what was found is saved."),
    }
    failed_message = i18n.gettext("Series lookup failed — check server logs")

    async def event_stream():
        def frame(**msg):
            return f"data: {json.dumps(msg)}\n\n"

        if not token:
            yield frame(type="error", message=stopped["no_credential"])
            return
        success = failed = 0
        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                for i, item in enumerate(items, 1):
                    result = await hardcover.lookup_by_isbn(item["isbn"], client, token=token)
                    if result.outcome in stopped:
                        yield frame(type="error", message=stopped[result.outcome])
                        return
                    status = "no series"
                    if result.outcome == "transport_failed":
                        failed += 1
                        status = "error"
                    elif result.found and result.payload.get("series_name") \
                            and _fill_series(item["id"], result.payload):
                        success += 1
                        status = "found"
                    yield frame(type="progress", current=i, total=len(items),
                                title=item["title"] or item["isbn"], status=status)
            yield frame(type="done", success=success, failed=failed, total=len(items))
        except Exception:
            logger.exception("Series backfill failed")
            yield frame(type="error", message=failed_message)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/export/stream")
async def export_hardcover_stream(request: Request, user=Depends(require_role("editor")),
                                  __=Depends(require_feature("hardcover")),
                                  ___=Depends(require_self)):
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
    conditions = ["isbn IS NOT NULL"]
    if owned_filter == "1":
        conditions.append("owned = 1")
    where = " AND ".join(conditions)

    queue: asyncio.Queue = asyncio.Queue()
    user_id = user["id"]

    async def run_export():
        stats = {"pushed": 0, "updated": 0, "skipped": 0, "not_found": 0, "errors": 0, "total": 0}
        try:
            # Bind the reader's stored ids to this token's account before
            # any is read (#285). Outside every `with get_db()`: it opens
            # its own connection (G112).
            hc_id = await hardcover.bind_account(token, user_id)
            if hc_id is None:
                _require_reader_live(user_id)
                await queue.put({"type": "error", "message": i18n.gettext("Could not get Hardcover user ID")})
                return

            async with httpx.AsyncClient(timeout=30) as client:
                books = await hardcover.get_user_books(token, hc_id, client=client)
                if books is None:
                    _require_reader_live(user_id)
                    await queue.put({"type": "error", "message": i18n.gettext("Could not read your Hardcover library")})
                    return

                # The snapshot and the binding check share one connection:
                # a rebind after `bind_account` (another run, another
                # account) has cleared these ids, and a snapshot taken
                # after it must not be pushed under this account (codex-R2).
                # Snapshot first, check second: a rebind on either side of
                # the snapshot is then seen by the check.
                with get_db() as db:
                    items = db.execute(
                        "SELECT id, title, isbn, reading_status, rating, hardcover_book_id, hardcover_user_book_id "
                        f"FROM items_live WHERE {where} ORDER BY title"
                    ).fetchall()
                    bound = hardcover.ids_still_bound(db, user_id, hc_id)
                if not bound:
                    _require_reader_live(user_id)
                    await queue.put({"type": "error", "message": i18n.gettext(
                        "Your Hardcover account changed during the export — start it again")})
                    return

                # book_id -> user_book_id: the account's own entries, adopted
                # before anything is created (#285). Every entry this run
                # creates or adopts joins it, so two Shelf rows for one work
                # create one entry (codex-R4).
                library = {int(b["hardcover_book_id"]): b["hardcover_user_book_id"]
                           for b in books
                           if b.get("hardcover_book_id") and b.get("hardcover_user_book_id")}
                stats["total"] = len(items)

                for i, item in enumerate(items, 1):
                    _require_reader_live(user_id)  # stop before the next push
                    title = item["title"]
                    try:
                        result = await hardcover.push_item_to_hardcover(
                            token, dict(item), client, hc_user_id=hc_id, library=library)
                        if result.get("ok"):
                            status = result.get("status", "pushed")
                            if status == "added":
                                stats["pushed"] += 1
                            else:
                                stats["updated"] += 1
                            if result.get("hardcover_book_id") and result.get("hardcover_user_book_id"):
                                library[int(result["hardcover_book_id"])] = result["hardcover_user_book_id"]
                            _store_pushed_ids(item["id"], result, user_id, hc_id)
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
                    except live_user.UserGone:
                        raise
                    except Exception:
                        logger.exception("Error processing item during Hardcover export")
                        stats["errors"] += 1
                        await queue.put({
                            "type": "progress", "current": i, "total": len(items),
                            "title": title, "status": "error",
                        })

            _require_reader_live(user_id)
            await queue.put({"type": "done", **stats})
        except live_user.UserGone:
            await queue.put({"type": "session_ended"})
            return
        except Exception:
            logger.exception("Hardcover export failed")
            await queue.put({"type": "error", "message": i18n.gettext("Export failed — check server logs")})

    async def event_stream():
        task = asyncio.create_task(run_export())
        try:
            while True:
                msg = await queue.get()
                yield f"data: {json.dumps(msg)}\n\n"
                if msg["type"] in ("done", "error", "session_ended"):
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/import/stream")
async def import_hardcover_stream(request: Request, user=Depends(require_role("editor")),
                                  __=Depends(require_feature("hardcover")),
                                  ___=Depends(require_self)):
    """SSE endpoint for importing books from the caller's Hardcover account."""
    with get_db() as db:
        token = user_settings.effective_hardcover_token(db, user["id"])

    if not token:
        message = i18n.gettext("Connect your Hardcover account")

        async def error_stream():  # 200 with one error frame, never a 4xx (G125)
            yield f"data: {json.dumps({'type': 'error', 'message': message})}\n\n"
        return StreamingResponse(error_stream(), media_type="text/event-stream")

    # Parse filter params from query string
    status_ids = request.query_params.get("statuses")
    overwrite = request.query_params.get("overwrite", "false") == "true"

    selected_statuses = []
    if status_ids is not None:
        # Present but naming no real status (empty, junk): never the whole
        # library. Omitted entirely keeps the whole-library contract.
        selected_statuses = [int(s) for s in status_ids.split(",")
                             if s.isascii() and s.isdigit() and 1 <= int(s) <= 5]
        if not selected_statuses:
            message = i18n.gettext("Choose at least one status to import.")

            async def no_status_stream():  # 200 with one error frame (G125)
                yield f"data: {json.dumps({'type': 'error', 'message': message})}\n\n"
            return StreamingResponse(no_status_stream(), media_type="text/event-stream")

    queue: asyncio.Queue = asyncio.Queue()
    user_id = user["id"]

    async def run_import():
        stats = {"added": 0, "updated": 0, "skipped": 0, "in_trash": 0,
                 "errors": 0, "total": 0}
        try:
            # Bind the reader's stored ids to this token's account before
            # any is read or written (#285). Outside every `with get_db()`:
            # it opens its own connection (G112).
            hc_id = await hardcover.bind_account(token, user_id)
            if hc_id is None:
                _require_reader_live(user_id)
                await queue.put({"type": "error", "message": i18n.gettext("Could not get Hardcover user ID")})
                return

            # Fetch user's books
            await queue.put({"type": "progress", "current": 0, "total": 0, "title": "Fetching library from Hardcover...", "status": "loading"})

            async with httpx.AsyncClient(timeout=30) as client:
                books = await hardcover.get_user_books(
                    token, hc_id,
                    status_ids=selected_statuses or None,
                    client=client,
                )

            if books is None:
                _require_reader_live(user_id)
                await queue.put({"type": "error", "message": i18n.gettext("Could not read your Hardcover library")})
                return

            stats["total"] = len(books)
            if not books:
                _require_reader_live(user_id)
                await queue.put({"type": "done", **stats})
                return

            # Pre-build fuzzy title index to avoid full table scan per book
            title_index = _build_title_index()

            # Phase 1: Process metadata (fast — no network calls)
            cover_jobs = []  # (item_id, isbn, cover_url) tuples for phase 2
            for i, book in enumerate(books, 1):
                _require_reader_live(user_id)  # stop before the next book
                title = book["title"]
                try:
                    result, cover_job = _import_single_book_metadata(
                        book, overwrite, title_index, user_id=user_id, hc_id=hc_id)
                    stats[result] += 1
                    if cover_job:
                        cover_jobs.append(cover_job)
                    await queue.put({
                        "type": "progress", "current": i, "total": len(books),
                        "title": title, "status": result,
                    })
                except live_user.UserGone:
                    raise
                except AccountChanged:
                    # Every book still to come is from the old account too, so
                    # the run ends here, before the cover phase.
                    _require_reader_live(user_id)
                    await queue.put({"type": "error", "message": i18n.gettext(
                        "Your Hardcover account changed during the import. "
                        "The books already imported are kept. Start the import again.")})
                    return
                except Exception as e:
                    stats["errors"] += 1
                    await queue.put({
                        "type": "progress", "current": i, "total": len(books),
                        "title": title, "status": f"error: {e}",
                    })

            # Phase 2: Download covers in parallel batches
            _require_reader_live(user_id)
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
                                    live_user.require_live_user(db, user_id)
                                    covers.set_item_cover(db, job["item_id"], result, touch=False)
                        await queue.put({
                            "type": "progress", "current": done_covers, "total": len(cover_jobs),
                            "title": f"Covers: {done_covers}/{len(cover_jobs)}", "status": "covers",
                        })

            _require_reader_live(user_id)
            await queue.put({"type": "done", **stats})
        except live_user.UserGone:
            await queue.put({"type": "session_ended"})
            return
        except Exception:
            logger.exception("Hardcover import failed")
            await queue.put({"type": "error", "message": i18n.gettext("Import failed — check server logs")})

    async def event_stream():
        task = asyncio.create_task(run_import())
        try:
            while True:
                msg = await queue.get()
                yield f"data: {json.dumps(msg)}\n\n"
                if msg["type"] in ("done", "error", "session_ended"):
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
    """Build Hardcover ID fields to always update on an existing item.

    The user-book id names an entry in one account's library, so the caller
    has already checked, under its write lock, that the binding still holds.
    """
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


def _merge_reads(db, item_id: int, book: dict, updates: dict, *, user_id: int,
                 current: str | None) -> bool:
    """Apply `updates` to an existing item. When the book has reads, they are
    merged before the status is written. Returns whether the reads or the
    summary were written (the caller counts `updates` itself).

    With reads, `updates`' `reading_status`, if any, is the target and is
    written after the merge by `hardcover.apply_remote_reads`, never with the
    other fields: written first, its hook would make a read the merge could
    not see coming (design § 3). The target is otherwise today's status.
    """
    reads = book.get("reads")  # absent is None, not [] (G87)
    if not reads:
        _apply_updates(db, item_id, updates)
        return False
    fields = {k: v for k, v in updates.items() if k != "reading_status"}
    _apply_updates(db, item_id, fields)
    target = updates.get("reading_status", current)
    return hardcover.apply_remote_reads(db, user_id, item_id, reads,
                                        current=current, target=target)


def _fill_rating(db, item_id: int, book: dict) -> bool:
    """Store Hardcover's rating for the scope user only if they have none (R6, R8).

    Returns True when a rating was filled, so a pull that adds only a rating
    is counted as an update, not a skip.
    """
    return item_write.fill_personal_if_unset(
        db, item_id, "rating", rating_svc.from_stars(book.get("rating")))


def _cover_job(item_id: int, book: dict) -> dict:
    return {"item_id": item_id, "isbn": book.get("isbn"), "cover_url": book.get("cover_url")}


def _import_single_book_metadata(book: dict, overwrite: bool, title_index: dict, *,
                                 user_id: int, hc_id: int) -> tuple[str, dict | None]:
    """Import metadata for a single book (no network). Returns (status, cover_job_or_None).

    `user_id` is the importing reader and `hc_id` the Hardcover account the
    run bound at its start. Both are required: when the reader's binding no
    longer names `hc_id`, checked under the same write lock as the write
    (G18), this raises `AccountChanged` and writes nothing. The check comes
    before every other outcome, a book in Trash included. Nothing logs inside
    the write block (G3).

    A book carrying reads (a non-empty `reads` list) brings them in first,
    then its summary (`hardcover.apply_remote_reads`): fill-only either way,
    like the rating. The target status is today's fill rule with
    **overwrite** off, the book's with it on. A new book with reads is inserted without a status
    (plan R5), so the insert's status hook makes no read before the merge.
    No reads data: today's path, unchanged.
    """
    bad_isbn = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not hardcover.ids_still_bound(db, user_id, hc_id):
            raise AccountChanged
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
            item = db.execute("SELECT * FROM items_live WHERE id = ?", (existing["id"],)).fetchone()
            # Book-family rows only take the reader's state (reads, status,
            # rating), the scheduled sync's rule (codex-B5): an item retyped
            # to a disc or game keeps its Hardcover ids, and its personal
            # state stays Shelf's. Its metadata merge is as before, so it
            # reports `updated` or `skipped` by that alone.
            personal = item["media_type"] in BOOK_MEDIA_TYPES
            if not overwrite:
                updates = _build_hc_id_updates(book)
                for field in _MERGE_FIELDS:
                    if not item[field] and book.get(field):
                        updates[field] = book[field]
                if not personal:
                    _apply_updates(db, existing["id"], updates)
                    merged = filled = False
                else:
                    if not item["reading_status"] and book.get("reading_status"):
                        updates["reading_status"] = book["reading_status"]
                    merged = _merge_reads(db, existing["id"], book, updates,
                                          user_id=user_id,
                                          current=item["reading_status"])
                    filled = _fill_rating(db, existing["id"], book)
                cover_job = None if existing["cover_path"] else _cover_job(existing["id"], book)
                return ("updated" if updates or filled or merged else "skipped", cover_job)
            else:
                updates = _build_hc_id_updates(book)
                fields = (*_MERGE_FIELDS, "reading_status") if personal else _MERGE_FIELDS
                for field in fields:
                    if book.get(field) is not None:
                        updates[field] = book[field]
                if not personal:
                    _apply_updates(db, existing["id"], updates)
                else:
                    _merge_reads(db, existing["id"], book, updates,
                                 user_id=user_id, current=item["reading_status"])
                    _fill_rating(db, existing["id"], book)  # fill-only even here (R6)
                return ("updated", _cover_job(existing["id"], book))

        # New item — insert. A Hardcover ISBN is a provider value: pre-clean
        # it per #54 rather than passing it to the funnel raw, which would
        # refuse to insert the whole book over a bad check digit.
        raw_isbn = book.get("isbn")
        isbn_pair = isbn_svc.canonical_isbn_pair(raw_isbn) if raw_isbn else None
        if raw_isbn and isbn_pair is None:
            bad_isbn = raw_isbn  # logged once the write lock is released (G3)
        isbn, isbn10 = isbn_pair or (None, None)

        is_owned = 0 if book.get("reading_status") == "want_to_read" else 1
        # R5, keyed on a non-empty reads list (codex-R9).
        with_reads = bool(book.get("reads"))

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
                reading_status=None if with_reads else book.get("reading_status"),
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
            outcome = ("in_trash", None)
        else:
            if with_reads:
                hardcover.apply_remote_reads(db, user_id, item_id, book["reads"], current=None,
                                             target=book.get("reading_status"))
            outcome = ("added", _cover_job(item_id, book))

    if bad_isbn is not None:
        logger.warning(
            "%s: %r is not a valid ISBN — stored without one",
            f"Hardcover import ({book.get('title')})", bad_isbn,
        )
    return outcome
