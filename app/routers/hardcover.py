import asyncio
import json
import logging
import math
import re
import sqlite3

import httpx
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.responses import StreamingResponse

from app.row_ids import RowId, fits_sqlite_int
from app import household, i18n, numbers
from app.auth import require_role, require_self, require_server_admin
from app.features import require_feature
from app.config import BOOK_MEDIA_TYPES, HTTP_TIMEOUT
from app.database import get_db, get_setting
from app.json_body import json_object
from app.services import hardcover, cover_fill, covers, lists, publish_year, reading, restore_report, title_match, user_settings
from app.services import authors as authors_svc
from app.services import isbn as isbn_svc
from app.services import isbn_holder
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
    data = await json_object(request)
    token = (data or {}).get("token") or ""
    if data is None or not isinstance(token, str):
        return JSONResponse({"ok": False, "message": i18n.gettext("Invalid request")}, status_code=400)
    token = token.strip()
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


_BOOK_TEXT = ("title", "authors", "isbn", "cover_url", "publisher", "description", "series_name")


def _series_position(raw) -> int | float | None:
    """A posted series position as a number, or None for no position.

    Raises ValueError for anything else. The column takes text without an
    error, and the item page of every book in the series then fails on it.
    """
    if isinstance(raw, str):
        raw = float(raw) if raw.strip() else None
    if raw is None:
        return None
    if type(raw) not in (int, float) or not math.isfinite(raw) or not fits_sqlite_int(int(raw)):
        raise ValueError("not a series position")
    return raw


def _posted_book(data: dict | None) -> dict | None:
    """The posted book with its position and year as numbers, or None when a
    field has the wrong type or a number is one SQLite cannot store."""
    if data is None:
        return None
    if any(not isinstance(data.get(k), str | None) for k in _BOOK_TEXT):
        return None
    year = data.get("year")
    if isinstance(year, str):
        text, year = year.strip(), publish_year.parse(year)
        if text and year is None:
            return None
    # `type`, not isinstance: `true` is no book id (G182).
    if any(v is not None and not (type(v) is int and fits_sqlite_int(v))
           for v in (data.get("hardcover_book_id"), data.get("pages"), year)):
        return None
    try:
        return {**data, "year": year, "series_position": _series_position(data.get("series_position"))}
    except (ValueError, OverflowError):
        return None


@router.post("/add-to-shelf")
async def add_hardcover_to_shelf(request: Request, _=Depends(require_role("editor")),
                                 __=Depends(require_feature("hardcover"))):
    """Add a book from Hardcover search to Shelf as a wishlist item."""
    data = _posted_book(await json_object(request))
    if data is None:
        return JSONResponse({"ok": False, "message": i18n.gettext("Invalid request")}, status_code=400)
    title = (data.get("title") or "").strip()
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
    owned = False
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if hc_book_id:
            existing = db.execute(
                f"SELECT id, owned, {lists.WISHLISTED_SQL} AS wishlisted FROM items_live i "
                "WHERE hardcover_book_id = ?", (hc_book_id,)
            ).fetchone()
        if not existing and isbn:
            existing = _find_by_isbn(
                db, isbn, f"id, owned, {lists.WISHLISTED_SQL} AS wishlisted")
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
            except sqlite3.IntegrityError:
                # A lost race for the ISBN slot: answer with the holder. With
                # none, the error is about something else.
                existing = db.execute(
                    "SELECT id FROM items_live WHERE isbn = ? AND media_type = 'book'", (isbn_clean,)
                ).fetchone() if isbn_clean else None
                if existing is None:
                    raise
        elif not existing["owned"] and not existing["wishlisted"]:
            # A neither row: this book is already tracked (by hardcover_book_id
            # or isbn) but is on no list and not owned. Adding it from
            # Hardcover here means "put it on the wishlist", not "insert a
            # second row" — join the existing one to the wishlist instead.
            update_item_fields(db, existing["id"], {"wishlisted": True})
            promoted_to_wishlist = True
        # Both ways in can restore a book that is owned already, which then joins no
        # wishlist. The series card marks it by this.
        if item_id is not None:
            owned = bool(db.execute("SELECT owned FROM items_live WHERE id = ?", (item_id,)).fetchone()["owned"])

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
            cover_path = await covers.download_cover(item_id, isbn_clean or isbn, None, None, client, hardcover_cover_url=cover_url)
        if cover_path:
            with get_db() as db:
                covers.set_item_cover(db, item_id, cover_path, touch=False)

    return {
        "ok": True, "item_id": item_id, "title": title,
        "restored": item_write.was_restored(item_id), "owned": owned,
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
    """Push a single book to Hardcover, on the caller's own account. Returns JSON result."""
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
        # Checked here too: a page left open may still offer the push.
        if item["media_type"] not in BOOK_MEDIA_TYPES:
            return {"ok": False, "message": i18n.gettext("Only books can be sent to Hardcover")}

        async with httpx.AsyncClient(timeout=30) as client:
            result = await hardcover.push_item_to_hardcover(
                token, dict(item), client, hc_user_id=hc_id)
        if not result.get("ok"):
            message = result["message"]
            return {**result, "message": i18n.gettext(message)}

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


#: Libraries whose series lookup is running now. Shelf is one server process.
_series_running: set[int] = set()
#: Per library, the last book an unfinished run got an answer for: the next run starts after it.
_series_resume: dict[int, int] = {}
#: Failures in a row that end a run.
_SERIES_FAILURES = 5


def _fill_series(item_id: int, isbn: str, found: dict) -> bool:
    """Store a looked-up series on an item that still has none.

    `isbn` is the number that was looked up. A run can take an hour, so the row
    is read again under the write lock (G18). It is left alone when its ISBN
    changed, it is no longer a book, it went to Trash, or a series was typed in
    meanwhile; a number typed in before stays too. Returns whether anything
    was stored.
    """
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT series_position, media_type FROM items_live "
            "WHERE id = ? AND isbn = ? AND TRIM(COALESCE(series_name, '')) = ''",
            (item_id, isbn),
        ).fetchone()
        if not row or row["media_type"] not in BOOK_MEDIA_TYPES:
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

    One run for each library at a time. A run that ends early is picked up by
    the next one after the last book that got an answer.

    `household_id` names the library the page was drawn for. The active library
    is one cookie for all tabs, so an old page could otherwise fill another
    library's books (G226). It is only compared, never used to choose books.
    """
    def frame(**msg):
        return f"data: {json.dumps(msg)}\n\n"

    library = household.current_household.get()
    if request.query_params.get("household_id") != str(library):
        # 200 and one frame: an EventSource cannot read a 4xx (G125).
        switched = i18n.gettext("The active library has changed. Reload Settings to start the series lookup.")
        return StreamingResponse(iter([frame(type="error", message=switched)]),
                                 media_type="text/event-stream")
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
        "no_credential": i18n.gettext("Shelf has no Hardcover token. A server admin can save one under Settings → Integrations."),
        "rejected": i18n.gettext("Hardcover refused the token. A server admin can check it under Settings → Integrations."),
        "rate_limited": i18n.gettext("Hardcover asked Shelf to slow down. Try again later; what was found is saved."),
    }
    gave_up = {
        "transport_failed": i18n.gettext("Hardcover did not answer five times in a row. Try again later; what was found is saved."),
        "raised": i18n.gettext("Series lookup failed — check server logs"),
    }
    already_running = i18n.gettext("A series lookup is already running in this library.")

    async def event_stream():
        if not token:
            yield frame(type="error", message=stopped["no_credential"])
            return
        if library in _series_running:
            yield frame(type="error", message=already_running)
            return
        _series_running.add(library)  # nothing awaits between the check and this
        try:
            last = _series_resume.get(library, 0)
            queue = [i for i in items if i["id"] > last] + [i for i in items if i["id"] <= last]
            success = failed = in_a_row = 0
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                for n, item in enumerate(queue, 1):
                    status = "no series"
                    try:
                        result = await hardcover.lookup_by_isbn(item["isbn"], client, token=token)
                        outcome = result.outcome
                        if result.found and result.payload.get("series_name"):
                            status = "skipped"  # the book changed during the run (G308)
                            if _fill_series(item["id"], item["isbn"], result.payload):
                                success += 1
                                status = "found"
                    except Exception:
                        logger.exception("Series lookup failed for item %d", item["id"])
                        outcome = "raised"
                    if outcome in stopped:
                        yield frame(type="error", message=stopped[outcome])
                        return
                    if outcome in gave_up:
                        failed += 1
                        in_a_row += 1
                        status = "error"
                    else:
                        in_a_row = 0
                        _series_resume[library] = item["id"]
                    yield frame(type="progress", current=n, total=len(queue),
                                title=item["title"] or item["isbn"], status=status)
                    if in_a_row == _SERIES_FAILURES:
                        yield frame(type="error", message=gave_up[outcome])
                        return
            _series_resume.pop(library, None)
            yield frame(type="done", success=success, failed=failed, total=len(queue))
        finally:
            _series_running.discard(library)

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

    # Filter: only books with an ISBN, optionally filter by owned
    owned_filter = request.query_params.get("owned", "")
    conditions = ["isbn IS NOT NULL", _IS_BOOK]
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
                        f"FROM items_live WHERE {where} ORDER BY title",
                        tuple(BOOK_MEDIA_TYPES),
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
                            # The service answers in English, so this counts
                            # the same whatever the reader's language is.
                            message = result.get("message", "")
                            if "not found" in message.lower():
                                stats["not_found"] += 1
                                status = "not found"
                            else:
                                stats["errors"] += 1
                                status = i18n.gettext(message) if message else "error"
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
        selected_statuses = [n for s in status_ids.split(",")
                             if s.isascii() and s.isdigit()
                             and (n := numbers.whole(s, 1, 5)) is not None]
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
            await queue.put({"type": "progress", "current": 0, "total": 0, "title": i18n.gettext("Fetching library from Hardcover..."), "status": "loading"})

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
            cover_jobs = []  # `_cover_job` dicts for phase 2
            for i, book in enumerate(books, 1):
                _require_reader_live(user_id)  # stop before the next book
                title = book["title"]
                try:
                    result, cover_job = _import_single_book_metadata(
                        book, overwrite, title_index, user_id=user_id, hc_id=hc_id)
                    if cover_job and not overwrite:
                        cover_job = _with_reading(cover_job)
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
                        "title": title, "status": i18n.gettext("error: %(error)s") % {"error": e},
                    })

            # Phase 2: Download covers in parallel batches
            _require_reader_live(user_id)
            if cover_jobs:
                await queue.put({
                    "type": "progress", "current": 0, "total": len(cover_jobs),
                    "title": i18n.ngettext("Downloading %(count)s cover...", "Downloading %(count)s covers...",
                                           len(cover_jobs)) % {"count": len(cover_jobs)},
                    "status": "loading",
                })
                batch_size = 5
                done_covers = 0
                async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                    for batch_start in range(0, len(cover_jobs), batch_size):
                        _require_reader_live(user_id)  # stop before the next requests
                        batch = cover_jobs[batch_start:batch_start + batch_size]
                        tasks = [_download_cover_with_fallback(job, client, overwrite=overwrite) for job in batch]
                        results = await asyncio.gather(*tasks, return_exceptions=True)
                        for job, result in zip(batch, results):
                            done_covers += 1
                            if isinstance(result, sqlite3.Error):
                                raise result
                            if isinstance(result, Exception):
                                logger.warning("Could not fetch the cover of item %s",
                                               job["item_id"], exc_info=result)
                            elif isinstance(result, tuple):
                                seen, content = result
                                try:
                                    cover_fill.attach(
                                        seen, content, same=_COVER_FOUND_BY, touch=False,
                                        check=lambda db: live_user.require_live_user(db, user_id))
                                except OSError:  # never wider: `UserGone` ends the run
                                    logger.warning("Could not store the cover of item %s",
                                                   job["item_id"], exc_info=True)
                            elif isinstance(result, str) and result:
                                with get_db() as db:
                                    live_user.require_live_user(db, user_id)
                                    covers.set_item_cover(db, job["item_id"], result, touch=False)
                        await queue.put({
                            "type": "progress", "current": done_covers, "total": len(cover_jobs),
                            "title": i18n.gettext("Covers: %(done)s/%(total)s")
                            % {"done": done_covers, "total": len(cover_jobs)},
                            "status": "covers",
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


def _whole_title(title: str) -> str:
    """The title in lower case and trimmed, with each accent in one form (NFC), and
    with a space after a colon that starts a subtitle (`title_match.spaced_colon`)."""
    import unicodedata
    return title_match.spaced_colon(unicodedata.normalize("NFC", title)).lower().strip()


def _main_title(title: str) -> str:
    """`_whole_title` without a leading English article and without the subtitle."""
    t = re.sub(r"^(the|a|an)\s+", "", _whole_title(title))
    return re.sub(r"\s*[:—–\-]\s.*$", "", t)


def _normalize_title(title: str) -> str:
    """The key a book is matched by: `title_match.title_key` of `_main_title`.

    An empty key means "cannot tell", so the caller must not match on it.
    """
    return title_match.title_key(_main_title(title))


def _subtitle_key(title: str, subtitle: str | None) -> tuple[str, str]:
    """`title_match.subtitle_keys` of the part `_main_title` drops, and `subtitle`."""
    whole = re.sub(r"^(the|a|an)\s+", "", _whole_title(title))
    main = _main_title(title)
    return title_match.subtitle_keys(whole[len(main):], subtitle, main)


class _TitleIndex(dict):
    """The ids of the live items by `_normalize_title`, lowest first. It only says
    where to look: `_title_candidates` reads the items again under the lock."""

    def __init__(self, rows=()):
        super().__init__()
        self.newest = 0  # the highest id read so far
        self.added: set[int] = set()  # the items this run made
        for row in rows:
            self._take(row)

    def _take(self, row) -> None:
        self.setdefault(_normalize_title(row["title"] or ""), []).append(row["id"])
        self.newest = row["id"]

    def read_on(self, db) -> None:
        """Take in the items added since the last read, by a person or a sync.
        One that is linked to a Hardcover book, or that this run made, is left
        out: two records of one title stay two items on a first import."""
        for row in db.execute(
                "SELECT id, title, hardcover_book_id FROM items_live WHERE id > ? ORDER BY id",
                (self.newest,)).fetchall():
            if row["hardcover_book_id"] is None and row["id"] not in self.added:
                self._take(row)
            self.newest = row["id"]


def _build_title_index() -> _TitleIndex:
    with get_db() as db:
        return _TitleIndex(db.execute("SELECT id, title FROM items_live ORDER BY id").fetchall())


# What a cover found for a Hardcover book depends on; the id because a later
# book of the run can match the same item and leave its own there.
_COVER_FOUND_BY = ("hardcover_book_id", "media_type")


def _with_reading(job: dict) -> dict | None:
    """`job` with the item as it is now, in "seen". None when there is no item,
    or no covers folder to read: that costs the cover, not the book."""
    try:
        seen = cover_fill.read(job["item_id"])
    except OSError:
        logger.warning("Could not read the cover of item %s", job["item_id"], exc_info=True)
        return None
    return {**job, "seen": seen} if seen else None


async def _download_cover_with_fallback(job: dict, client: httpx.AsyncClient, *,
                                        overwrite: bool) -> str | tuple[dict, bytes | None] | None:
    """Download cover using full pipeline: Hardcover URL -> Open Library -> Amazon.

    With `overwrite` the reader asked for their covers to be replaced: the file
    is written here and its path returned. Without it, returns the item's
    reading and the image for `cover_fill.attach`, or None. An item that has a
    cover by now, or that changed since the job was made (`_with_reading`),
    costs no request: a large import waits minutes for its last covers.
    """
    item_id = job["item_id"]
    isbn = job.get("isbn")
    hc_url = job.get("cover_url")

    if not overwrite:
        seen = cover_fill.read(item_id)
        if not seen or seen["cover_path"] or any(
                seen[name] != job["seen"][name] for name in ("file", "cover_review_dismissed", *_COVER_FOUND_BY)):
            return None
        staged = covers.Staged()
        found = await covers.download_cover(item_id, isbn, None, None, client,
                                            hardcover_cover_url=hc_url, into=staged)
        return (seen, staged.content) if found else None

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


# What may stand for a Hardcover book, for a query on `items_live`. An ebook or an
# audiobook is the same book; a film or a CD only carries its number or its title.
# The family is named, not what is left out, so a new media type stays out.
_IS_BOOK = f"media_type IN ({', '.join('?' for _ in BOOK_MEDIA_TYPES)})"


def _find_by_isbn(db, raw, columns: str):
    """The live item of the book family holding this ISBN in any of its forms, or None.

    Older rows can hold an ISBN-10 or unclean text, so compare every form the
    library stores and the text as sent. A `book` wins over an ebook or another
    of the family, then the ISBN-13 holder, then the lowest id. A value that is
    no valid ISBN is compared only as sent.
    """
    pair = isbn_svc.canonical_isbn_pair(raw)
    forms = [raw, *(isbn_holder.stored_forms(db, pair[0]) if pair else ())]
    return db.execute(
        f"SELECT {columns} FROM items_live i WHERE isbn IN ({', '.join('?' for _ in forms)}) "
        f"AND {_IS_BOOK} ORDER BY media_type IS NOT 'book', isbn IS NOT ?, id LIMIT 1",
        (*forms, *BOOK_MEDIA_TYPES, pair[0] if pair else None),
    ).fetchone()


def _book_isbn(book: dict):
    """A Hardcover edition may carry only an ISBN-10."""
    return book.get("isbn") or book.get("isbn10")


def _first_surname(authors: str) -> str | None:
    """The last word of the first author, in lower case, or None if there is none."""
    words = authors.split(",")[0].split()
    return words[-1].lower() if words else None


def _of_the_same_volume(book: dict, candidates: list, added: list) -> list:
    """The candidates that may be `book`, by the numbers and the words after the
    main title (`title_match.same_book`).

    An item is taken only if no other known book of the title, a candidate or an
    item this run `added`, could be meant as well (`title_match.no_other_fits`):
    "The Lord of the Rings" is not placed when *Fellowship* and *Towers* are known.

    Items that agree stand alone, so the exact title wins over the bare one.
    Without one, an item stays when it cannot be told ("Dune" and "Dune: House
    Atreides"), but only when
    - the item has no Hardcover id. Its id would be another book's, because the
      look-up by id came first;
    - a book that names a number or words brings an id, or nothing would keep the
      next book off the same item;
    - its numbers are the book's own, if any item has those: "One Piece: Volume One"
      is "One Piece: Volume One: Romance Dawn" before it is "One Piece".
    """
    ours = _subtitle_key(book["title"], book.get("subtitle"))
    keys = [_subtitle_key(row["title"], row["subtitle"]) for row in candidates]
    answers = [title_match.same_book(ours, key) for key in keys]
    known = keys + [_subtitle_key(row["title"], row["subtitle"]) for row in added]
    if True in answers:
        return [row for row, key, answer in zip(candidates, keys, answers)
                if answer and title_match.no_other_fits(ours, key, known)]
    named = title_match.subtitle_numbers(ours) or title_match.subtitle_text(ours)
    if named and not book.get("hardcover_book_id"):
        return []
    unsure = [(row, key) for row, key, answer in zip(candidates, keys, answers) if answer is None]
    own_numbers = [(row, key) for row, key in unsure if title_match.same_volume(ours, key)]
    return [row for row, key in own_numbers or unsure
            if row["hardcover_book_id"] is None and title_match.no_other_fits(ours, key, known)]


def _title_candidates(db, book: dict, title_index: dict) -> tuple[list, list]:
    """The live items of the book family that share the book's title key and its
    author's surname, and may be by the same person.

    The index is older than the first book of the run, so the items are read
    again here, under the caller's write lock (G18): one that was renamed or
    trashed since is no candidate, and one that a person added is.

    An author spelled another way ("A. Martin", "Andrew Martin") is the same
    person, "B. Martin" is not. If no item is by the same person, one that is
    linked to a Hardcover book is that other person's, and is left alone. An
    unlinked item comes before a linked one.

    The second list is the items this run added. They only show which books
    the title has (`_of_the_same_volume`) and are no match by title.
    """
    # An empty title key or an author with no name cannot tell, so neither matches.
    surname = _first_surname(book["authors"]) if book.get("authors") else None
    key = _normalize_title(book["title"]) if surname else ""
    if not key:
        return [], []
    if isinstance(title_index, _TitleIndex):
        title_index.read_on(db)
    ids = title_index.get(key, [])
    rows = [row for row in db.execute(
        "SELECT id, title, subtitle, authors, cover_path, hardcover_book_id FROM items_live "
        f"WHERE id IN ({', '.join('?' for _ in ids)}) AND {_IS_BOOK} "
        "ORDER BY hardcover_book_id IS NOT NULL, id", (*ids, *BOOK_MEDIA_TYPES))
        if row["authors"] and _first_surname(row["authors"]) == surname
        and _normalize_title(row["title"] or "") == key]
    added_ids = getattr(title_index, "added", ())
    added = [row for row in rows if row["id"] in added_ids]
    rows = [row for row in rows if row["id"] not in added_ids]

    def by_the_author(some: list) -> list:
        # The item's first author only: a co-author's own book is another book.
        return [row for row in some
                if authors_svc.matches(book["authors"], row["authors"].split(",")[0])]

    same = by_the_author(rows)
    if same:
        return same, by_the_author(added)  # another author's volumes say nothing here
    return [row for row in rows if row["hardcover_book_id"] is None], added


def _find_existing_item(db, book: dict, title_index: dict):
    """Find an existing item matching a Hardcover book. Returns sqlite3.Row or None."""
    hc_book_id = book.get("hardcover_book_id")
    isbn = _book_isbn(book)

    if hc_book_id:
        existing = db.execute(
            "SELECT id, title, cover_path, authors FROM items_live WHERE hardcover_book_id = ?", (hc_book_id,)
        ).fetchone()
        if existing:
            return existing

    if isbn:
        existing = _find_by_isbn(db, isbn, "id, title, cover_path, authors")
        if existing:
            return existing

    # By title and author. The key drops the subtitle, and that is where a
    # volume or a book of a series may be named.
    candidates, added = _title_candidates(db, book, title_index)
    if not candidates:
        return None
    candidates = _of_the_same_volume(book, candidates, added)
    # The key drops the article, the subtitle and the accents. An item with the
    # whole title comes first, then one that has its accents, then any other.
    for form in (_whole_title, _main_title):
        title = form(book["title"])
        for row in candidates:
            if form(row["title"]) == title:
                return row
    return candidates[0] if candidates else None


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
    # An import that took this book for another one left its reads there.
    reading.release_hardcover_read_ids(db, user_id, item_id, reads)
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
    raw = _book_isbn(book)
    pair = isbn_svc.canonical_isbn_pair(raw) if raw else None
    return {"item_id": item_id, "isbn": pair[0] if pair else raw,
            "cover_url": book.get("cover_url")}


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
        raw_isbn = _book_isbn(book)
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
                # As in `_merge_reads`.
                reading.release_hardcover_read_ids(db, user_id, item_id, book["reads"])
                hardcover.apply_remote_reads(db, user_id, item_id, book["reads"], current=None,
                                             target=book.get("reading_status"))
            outcome = ("added", _cover_job(item_id, book))

    # After the commit: an insert that was rolled back gives its id away again.
    if outcome[0] == "added" and isinstance(title_index, _TitleIndex):
        title_index.added.add(item_id)
        title_index.setdefault(_normalize_title(book["title"]), []).append(item_id)
    if bad_isbn is not None:
        logger.warning(
            "%s: %r is not a valid ISBN — stored without one",
            f"Hardcover import ({book.get('title')})", bad_isbn,
        )
    return outcome
