"""Cover routes — status polling, retry, manual search and selection, bulk sweeps.

Split out of `app/routers/items.py` (Lever 5). Shared helpers live in
`items_common`; import the module and call through it so tests can patch.
"""

import asyncio
import json
import logging
import sqlite3

import httpx

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from starlette.responses import StreamingResponse

from app.row_ids import QueryInt, RowId
from app import auth, features, i18n
from app.i18n import N_
from app.auth import require_role
from app.config import BOOK_MEDIA_TYPES, HTTP_TIMEOUT, MUSIC_MEDIA_TYPES
from app.database import get_db, get_setting
from app.routers import items_common
from app.services import audnexus, cover_fill, covers, cover_queue, manual_cover, music_cover_picker, scan_outcome

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

MAX_COVER_POLLS = 2

@router.get("/items/{item_id}/cover-status")
async def cover_status(request: Request, item_id: RowId, attempt: QueryInt = 0, _=Depends(require_role("viewer"))):
    """Fragment: the scan card's cover thumbnail, or the next poller.

    Scan queues its cover download, so the result card renders before the
    cover exists and this endpoint is what swaps it in. Read-only, so viewer
    is the right role and GET keeps it CSRF-exempt.

    An unknown item renders the settled placeholder with a 200 — an item
    deleted mid-poll must not produce an htmx error swap.
    """
    templates = request.app.state.templates
    attempt = max(0, min(attempt, MAX_COVER_POLLS))
    with get_db() as db:
        row = db.execute(
            "SELECT cover_path, media_type FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
    if not row:
        return templates.TemplateResponse(
            request, "fragments/cover_thumb.html",
            {"item_id": item_id, "cover_path": None, "media_type": None, "attempt": MAX_COVER_POLLS},
        )
    return templates.TemplateResponse(
        request, "fragments/cover_thumb.html",
        {"item_id": item_id, "cover_path": row["cover_path"], "media_type": row["media_type"],
         "attempt": attempt},
    )

@router.post("/items/{item_id}/retry-cover")
async def retry_cover(item_id: RowId, _=Depends(require_role("editor"))):
    """Re-attempt cover download for an item.

    G29: only a book-family item goes through `resolve_missing_cover`. Its
    title-search fallback has no media-type guard, and a DVD keeps its UPC in
    `isbn`, so sending a cover-less DVD down that path installs a novel's
    cover. Every other type gets the one exact `download_cover` call this
    route always made — the ISBN (or UPC) lookup and nothing after it.
    """
    with get_db() as db:
        item = db.execute(
            "SELECT isbn, asin, cover_path, media_type FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
    # An ISBN-less audiobook with an ASIN is retryable: the resolver's Audnexus
    # leg keys on it. The button in item_detail.html mirrors this condition.
    if not item or not (item["isbn"] or (item["asin"] and item["media_type"] == "audiobook")):
        return {"ok": False, "message": i18n.gettext("No ISBN")}
    if item["cover_path"]:
        return {"ok": True, "cover_path": item["cover_path"]}
    cover_path = None
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            if item["media_type"] in BOOK_MEDIA_TYPES:
                cover_path = await items_common.resolve_missing_cover(item_id, client)
            elif (seen := cover_fill.read(item_id)) and not seen["cover_path"]:
                staged = covers.Staged()
                if await covers.download_cover(item_id, seen["isbn"], None, None, client, into=staged):
                    cover_path = cover_fill.attach(seen, staged.content, same=cover_fill.BY_EDITION, touch=True)
    except OSError:
        logger.warning("Could not store the cover of item %s", item_id, exc_info=True)
    if not cover_path:  # one saved during the retry is the answer too
        with get_db() as db:
            now = db.execute("SELECT cover_path FROM items_live WHERE id = ?", (item_id,)).fetchone()
        cover_path = now["cover_path"] if now else None
    if cover_path:
        return {"ok": True, "cover_path": cover_path}
    return {"ok": False, "message": i18n.gettext("No cover found")}

# The picker's empty state must not report "nothing found" when the provider
# was never configured. Keyed by provider, and the key list the gate checks is
# derived from `covers.required_credentials(...)` rather than restated here, so
# the gate and the dispatch cannot disagree about what "configured" means.
#
# G49: every operand of a compound credential is checked independently. IGDB
# needs a Client ID *and* a Client Secret; a presence flag for one does not
# satisfy the other, which is the defect that entry exists for.
_SEARCH_NOTES = {
    "tmdb": N_("DVD cover search needs a TMDb API key — add one in Settings → Integrations."),
    "igdb": N_(
        "Video game cover search needs a Twitch Client ID and Client Secret — "
        "add both in Settings → Integrations."
    ),
    "bgg": N_("Board game cover search needs a BoardGameGeek token — add one in Settings → Integrations."),
}


def _search_note(media_type: str | None, creds: dict) -> str | None:
    """The "provider not configured" line, or `None` when there is nothing to say.

    `None` for the book path (no credential needed) and for a fully configured
    provider that simply found nothing — that case keeps the generic
    "No covers found for this title." line.

    This answers only "was anything asked?". What the provider *said* when it
    was asked is `_search_status` below, and the template renders this note
    first: an unconfigured provider was never called, so there is no outcome
    to report. (The G47 false negative this docstring used to accept —
    a rejected TMDb key reading as "no covers found" — closed with issue #49.)
    """
    if media_type in MUSIC_MEDIA_TYPES:
        return i18n.gettext("Use Find cover on the item page to see artwork for the saved release.")
    if media_type in covers.NO_COVER_SOURCE:
        return i18n.gettext("Shelf has no cover source for this type. Upload a picture, or paste its address on the edit page.")
    keys = covers.required_credentials(media_type)
    if not keys:
        return None
    if all((creds.get(key) or "").strip() for key in keys):
        return None
    note = _SEARCH_NOTES.get(covers.MEDIA_TYPE_PROVIDERS.get(media_type or ""))
    return i18n.gettext(note) if note else None


def _search_status(result) -> tuple[str | None, str | None]:
    """The picker's half of the scan card's vocabulary: `(state, provider)`.

    The same projection the scan card uses, from the same module, so the two
    surfaces cannot drift into two ways of saying "rejected key". `None` for a
    genuine miss — `not_found_status` squelches `no_match`, because the
    fragment's own "No covers found for this title." already says it.
    """
    return (
        scan_outcome.not_found_status(result),
        scan_outcome.provider_label(result),
    )


def _cover_search_credentials(db, media_type: str | None) -> dict[str, str]:
    """Load required provider credentials plus the optional Google book key."""
    if media_type in MUSIC_MEDIA_TYPES or media_type in covers.NO_COVER_SOURCE:
        return {}
    keys = covers.required_credentials(media_type)
    creds = {key: get_setting(db, key) for key in keys}
    if not keys and media_type == "audiobook":
        # Only the ASIN leg reads it, so other book types keep `creds` as it was.
        # Key by key on this connection, never `audnexus.region()` (G112).
        region = (get_setting(db, "audible_region") or "").strip().lower()
        creds["audible_region"] = region if region in audnexus.REGIONS else audnexus.DEFAULT_REGION
    if not keys:
        google_key = get_setting(db, "google_books_api_key")
        if google_key:
            creds["google_books_api_key"] = google_key
    if not keys:
        token = get_setting(db, "librarything_token")
        if token:
            creds["librarything_token"] = token
    return creds


def _music_target(db, request, item_id):
    # Request entry, listing and final publication can be separated by two
    # network waits. Check the active library and its current role each time.
    identity = auth.identify(request)
    user = identity.user
    fields = ("id", "username", "token_version", "household_id", "role")
    if (not user or user["role"] not in ("admin", "editor") or identity.via != request.state.auth_via
            or any(user[k] != request.state.user[k] for k in fields)):
        raise HTTPException(403)
    item = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
    if not item or item["media_type"] not in MUSIC_MEDIA_TYPES:
        raise HTTPException(404)
    if get_setting(db, features.setting_key("music")) == "0":
        return item, None, None
    release = db.execute("SELECT * FROM music_releases WHERE item_id = ?", (item_id,)).fetchone()
    rid = music_cover_picker.release_id(release["musicbrainz_release_id"]) if release else None
    state = music_cover_picker.fingerprint([user[k] for k in fields], item, release)
    return item, rid, state


def _stale_artwork():
    message = i18n.gettext("This artwork choice has expired or the item has changed. Open Find cover again.")
    return HTMLResponse("", status_code=409, headers={"HX-Trigger": items_common._toast_header(message, "error")})


async def _music_picker(request, item_id, *, failed_url=None):
    with get_db() as db:
        item, rid, state = _music_target(db, request, item_id)
    candidates = []
    if state is None:
        note = features.disabled_message("music")
    elif not rid:
        note = i18n.gettext("No valid MusicBrainz release is saved for this item.")
    else:
        result = await music_cover_picker.choices(rid, state)
        with get_db() as db:
            if _music_target(db, request, item_id)[2] != state:
                return _stale_artwork()
        if result.found or result.outcome == "no_match":
            candidates = result.payload or []
            note = i18n.gettext("No artwork found for this release.")
        else:
            note = i18n.gettext("The Cover Art Archive is unavailable. Try again later.")
    response = request.app.state.templates.TemplateResponse(
        request, "fragments/cover_search.html",
        {"item_id": item_id, "cover_path": item["cover_path"], "media_type": item["media_type"],
         "music_picker": True, "search_note": note, "candidates": candidates, "failed_url": failed_url},
        headers={"Cache-Control": "no-store"},
    )
    if failed_url:
        response.headers["HX-Trigger"] = items_common._toast_header(i18n.gettext("Failed to download cover"), "error")
    return response


@router.get("/items/{item_id}/cover-thumbnail")
async def cover_thumbnail(request: Request, item_id: RowId, url: str = "", preview: str = "",
                          _=Depends(require_role("editor")), __=Depends(features.require_feature("music"))):
    """Keep archive requests inside Shelf's paced client, including lazy previews."""
    with get_db() as db:
        _, rid, state = _music_target(db, request, item_id)
    if not rid or not music_cover_picker.valid_choice(state, url, preview, preview=True):
        raise HTTPException(404)
    content = await music_cover_picker.download(url, rid, preview=True)
    if not content:
        raise HTTPException(404)
    with get_db() as db:
        if _music_target(db, request, item_id)[2] != state:
            raise HTTPException(404)
    mime = {b"GIF8": "image/gif", b"\x89PNG": "image/png", b"RIFF": "image/webp"}.get(content[:4], "image/jpeg")
    return Response(content, media_type=mime, headers={"Cache-Control": "private, no-store"})


async def _select_artwork(request, item_id, url, choice):
    with get_db() as db:
        _, rid, state = _music_target(db, request, item_id)
    if state is None:
        return features._refusal(request, "music")
    if not rid or not music_cover_picker.valid_choice(state, url, choice):
        return _stale_artwork()
    content = await music_cover_picker.download(url, rid)
    if content is None:
        return await _music_picker(request, item_id, failed_url=url)
    try:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            with covers.publication_lock():
                _, _, current = _music_target(db, request, item_id)
                if current != state or not music_cover_picker.valid_choice(current, url, choice):
                    return _stale_artwork()
                name = f"{item_id}.jpg"
                covers.set_item_cover(db, item_id, f"covers/{name}", touch=True)
                if not covers.store_cover(name, content, min_size=covers._DOWNLOAD_MIN_SIZE, commit=db.commit):
                    raise ValueError("Invalid cover")
    except (OSError, ValueError, sqlite3.Error):
        return HTMLResponse("", status_code=409, headers={
            "HX-Trigger": items_common._toast_header(i18n.gettext("Failed to download cover"), "error"),
        })
    return HTMLResponse("", headers={"HX-Trigger": items_common._toast_header(i18n.gettext("Cover updated")),
                                     "HX-Redirect": f"/item/{item_id}"})


@router.get("/items/{item_id}/cover-search")
async def cover_search(request: Request, item_id: RowId, query: str | None = None, _=Depends(require_role("editor"))):
    """Search for cover candidates by title/author. Returns HTMX fragment."""
    return await _render_picker(request, item_id, query)


async def _render_picker(request, item_id, query, *, failed_url=None):
    """Search and a failed selection must use the same media type and credentials."""
    templates = request.app.state.templates
    with get_db() as db:
        item = db.execute(
            "SELECT title, authors, cover_path, media_type, publish_year, platform, isbn, asin, cover_edition_language, bgg_id "
            "FROM items_live WHERE id = ?", (item_id,)
        ).fetchone()
        # Key-by-key through get_setting, never the bulk settings accessor:
        # Provider credentials are in SECRET_ENV_VARS, and the bulk one
        # returns only keys that have a row, so an env-only install would be
        # told its provider is unconfigured (G15).
        creds = {} if not item else _cover_search_credentials(db, item["media_type"])
    if not item:
        return HTMLResponse(i18n.gettext("Not found"), status_code=404)

    if item["media_type"] in MUSIC_MEDIA_TYPES:
        return await _music_picker(request, item_id, failed_url=failed_url)

    search_query = (query or "").strip() or item["title"]

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        result = await covers.search_covers(item, search_query, client, creds=creds)

    search_status, search_provider = _search_status(result)
    resp = templates.TemplateResponse(
        request, "fragments/cover_search.html",
        {
            "candidates": result.payload or [],
            "item_id": item_id,
            "cover_path": item["cover_path"],
            "cover_edition_language": item["cover_edition_language"],
            "media_type": item["media_type"],
            "query": search_query,
            "search_note": _search_note(item["media_type"], creds),
            "search_status": search_status,
            "search_provider": search_provider,
            "failed_url": failed_url,
        },
    )
    if failed_url:
        resp.headers["HX-Trigger"] = items_common._toast_header(i18n.gettext("Failed to download cover"), "error")
    return resp


@router.post("/items/{item_id}/cover-select")
async def cover_select(
    request: Request,
    item_id: RowId,
    url: str = Form(...),
    artwork: str | None = Form(None),
    edition_isbn: str | None = Form(None),
    edition_language: str | None = Form(None),
    query: str | None = Form(None),
    _=Depends(require_role("editor")),
):
    """Download a selected cover URL and save it for an item."""
    # The downloader can replace the cover file before any scoped UPDATE runs.
    # Refuse an out-of-scope or non-live target before network/filesystem IO.
    with get_db() as db:
        item = db.execute("SELECT id, media_type FROM items_live WHERE id = ?", (item_id,)).fetchone()
    if not item:
        return HTMLResponse(i18n.gettext("Not found"), status_code=404)
    if artwork or item["media_type"] in MUSIC_MEDIA_TYPES:
        return await _select_artwork(request, item_id, url, artwork)

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        cover_path = await covers._download_to_item(item_id, url, client)

    if cover_path:
        from app.services.librarything import selected_provenance
        provenance = selected_provenance(edition_isbn, edition_language)
        with get_db() as db:
            covers.set_item_cover(db, item_id, cover_path, touch=True)
            if provenance:
                items_common.update_item_fields(db, item_id, {"cover_edition_isbn": provenance[0],
                                                           "cover_edition_language": provenance[1]})
        resp = HTMLResponse("")
        resp.headers["HX-Trigger"] = items_common._toast_header(i18n.gettext("Cover updated"))
        resp.headers["HX-Redirect"] = f"/item/{item_id}"
        return resp

    return await _render_picker(request, item_id, query, failed_url=url)


@router.post("/items/{item_id}/cover-url")
async def cover_from_url(
    item_id: RowId,
    url: str = Form(...),
    return_to: str | None = Form(None),
    _=Depends(require_role("editor")),
):
    """Use a user-pasted public HTTPS image as an item's cover."""
    with get_db() as db:
        item = db.execute("SELECT id FROM items_live WHERE id = ?", (item_id,)).fetchone()
    if not item:
        return HTMLResponse(i18n.gettext("Not found"), status_code=404)

    cover_path = await manual_cover.download(item_id, url)
    if not cover_path:
        resp = HTMLResponse("")
        resp.headers["HX-Trigger"] = items_common._toast_header(
            i18n.gettext("Could not use that cover URL — use a public HTTPS JPEG, PNG, GIF or WebP under 10 MB"),
            "error",
        )
        return resp

    with get_db() as db:
        covers.set_item_cover(db, item_id, cover_path, touch=True)
    resp = HTMLResponse("")
    resp.headers["HX-Trigger"] = items_common._toast_header(i18n.gettext("Cover updated"))
    if return_to != "edit":
        resp.headers["HX-Redirect"] = f"/item/{item_id}"
    return resp


@router.post("/items/{item_id}/cover-upload")
async def cover_upload(request: Request, item_id: RowId, _=Depends(require_role("editor"))):
    """Save a user-supplied image as an item's cover. Returns no body.

    Both outcomes return an empty body on purpose: the picker's upload form is
    `hx-swap="none"` with no `hx-target`, so a rejected file leaves the gallery,
    the query box and the Remove control exactly where they were. `HX-Redirect`
    still navigates on success regardless of swap.
    """
    with get_db() as db:
        item = db.execute("SELECT id FROM items_live WHERE id = ?", (item_id,)).fetchone()
    if not item:
        return HTMLResponse(i18n.gettext("Not found"), status_code=404)

    form = await request.form()
    cover_file = form.get("cover")

    cover_path = None
    if cover_file and hasattr(cover_file, "read"):
        # Read one byte past the ceiling rather than the whole upload:
        # save_uploaded_cover's existing `> MAX_COVER_SIZE` branch then rejects
        # without the rest ever being allocated. Size and magic-byte validation
        # both live in the helper — do not duplicate them here.
        content = await cover_file.read(covers.MAX_COVER_SIZE + 1)
        if content:
            cover_path = covers.save_uploaded_cover(item_id, content)

    if not cover_path:
        resp = HTMLResponse("")
        resp.headers["HX-Trigger"] = items_common._toast_header(
            i18n.gettext("Cover upload failed — needs a JPEG, PNG, GIF or WebP under 10 MB"), "error")
        return resp

    with get_db() as db:
        covers.set_item_cover(db, item_id, cover_path, touch=True)
    resp = HTMLResponse("")
    resp.headers["HX-Trigger"] = items_common._toast_header(i18n.gettext("Cover updated"))
    resp.headers["HX-Redirect"] = f"/item/{item_id}"
    return resp

@router.post("/items/{item_id}/cover-remove")
async def cover_remove(item_id: RowId, _=Depends(require_role("editor"))):
    """Clear an item's cover. Returns no body.

    The file stays on disk — covers overwrite `{item_id}.jpg` in place, so
    orphan cleanup is a separate concern.

    Removing a cover returns the item to the cover review queue, and **clears
    any previous "not available" verdict** — otherwise an item dismissed once
    could never be reviewed again after a later removal, because the queue's
    Remove control renders only when a cover exists.

    The suppression the old note called impossible now exists: migration 32
    added the dismissal column that roadmap item 7 was waiting on, and the
    startup requeue honours it. A removal is therefore durable in the sense
    that matters — it puts the item in front of a human rather than back into
    the automatic chain.
    """
    with get_db() as db:
        item = db.execute("SELECT id FROM items_live WHERE id = ?", (item_id,)).fetchone()
        if not item:
            return HTMLResponse(i18n.gettext("Not found"), status_code=404)
        db.execute(
            "UPDATE items SET cover_path = NULL, cover_edition_isbn = NULL, cover_edition_language = NULL, cover_review_dismissed = 0, "
            "updated_at = datetime('now') WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)",
            (item_id,),
        )

    resp = HTMLResponse("")
    resp.headers["HX-Trigger"] = items_common._toast_header(i18n.gettext("Cover removed"))
    resp.headers["HX-Redirect"] = f"/item/{item_id}"
    return resp

# These two sweeps are deliberately NOT filtered on `cover_review_dismissed`.
# Both are admin-only and media-type-gated, so G29's defect cannot fire and no
# wrong data is written; the worst case is an admin who asked for a sweep
# getting one on a row they earlier dismissed. The deciding factor is the other
# direction: there is no un-dismiss path in the UI (the Remove control renders
# only when a cover exists, and a dismissed item is cover-less), so this sweep
# is the only way an accidental dismissal comes back on its own. Adding the
# clause would make "Not available" permanent short of a database edit.
# Pinned by test_cover_review.py::TestRetryMissingCoversStaysDismissalBlind.
# Revisit when un-dismissing from the UI ships.
#
# Bulk cover retry is restricted to book media types for the same reason the
# startup requeue is (GOTCHAS G29): items_common.resolve_missing_cover's fallback is a
# book-catalogue title search that accepts the first Open Library hit when the
# item has no authors, then writes that book's ISBN onto the row. Sweeping a
# cover-less DVD or video game through it attaches a novel's cover and ISBN to
# the disc. Non-book cover misses are re-fetched from the item page instead.
# The type is checked again at the item's turn (`expected`): one retyped while the
# sweep runs may keep its book's ISBN, which is tried before any type check.
_COVER_RETRY_PLACEHOLDERS = ", ".join(
    "?" for _ in cover_queue.COVER_REQUEUE_MEDIA_TYPES
)

@router.post("/covers/bulk-retry")
async def bulk_retry_covers(request: Request, _=Depends(require_role("admin"))):
    """Retry downloading covers for all book items missing them."""
    with get_db() as db:
        items = db.execute(
            f"SELECT id, media_type FROM items_live WHERE cover_path IS NULL "
            f"AND media_type IN ({_COVER_RETRY_PLACEHOLDERS})",
            cover_queue.COVER_REQUEUE_MEDIA_TYPES,
        ).fetchall()

    results = {"success": 0, "failed": 0, "total": len(items)}

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for item in items:
            try:
                if await items_common.resolve_missing_cover(
                        item["id"], client, expected={"media_type": item["media_type"]}):
                    results["success"] += 1
                else:
                    results["failed"] += 1
            except Exception:
                # One slow or broken item must not abort the sweep and throw
                # away the covers already fetched in this run. Open Library's
                # search endpoint is slow and is not routed through
                # outbound.fetch, so a ReadTimeout here is routine.
                logger.exception("Cover retry failed for item %d", item["id"])
                results["failed"] += 1

    return results

@router.get("/covers/bulk-retry/stream")
async def bulk_retry_covers_stream(request: Request, _=Depends(require_role("admin"))):
    """SSE endpoint for bulk cover retry with progress updates."""
    with get_db() as db:
        items = db.execute(
            f"SELECT id, isbn, title, media_type FROM items_live WHERE cover_path IS NULL "
            f"AND media_type IN ({_COVER_RETRY_PLACEHOLDERS})",
            cover_queue.COVER_REQUEUE_MEDIA_TYPES,
        ).fetchall()

    if not items:
        async def empty_stream():
            yield f"data: {json.dumps({'type': 'done', 'success': 0, 'failed': 0, 'total': 0})}\n\n"
        return StreamingResponse(empty_stream(), media_type="text/event-stream")

    queue: asyncio.Queue = asyncio.Queue()

    async def run_retry():
        results = {"success": 0, "failed": 0, "total": len(items)}
        try:
            # The idle connection keeps the WAL open between the items (G264).
            with get_db():
                async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                    for i, item in enumerate(items, 1):
                        dropped: list = []  # filled when the find could not be stored
                        try:
                            if await items_common.resolve_missing_cover(
                                    item["id"], client, dropped=dropped,
                                    expected={"media_type": item["media_type"]}):
                                results["success"] += 1
                                status = "found"
                            else:
                                results["failed"] += 1
                                status = "skipped" if dropped else "not found"
                        except Exception:
                            # Per-item guard: without it one Open Library search
                            # timeout ends the whole run at "error" and the user
                            # loses the progress already made.
                            logger.exception(
                                "Cover retry failed for item %d", item["id"])
                            results["failed"] += 1
                            status = "not found"

                        await queue.put({
                            "type": "progress", "current": i, "total": len(items),
                            "title": item["title"] or item["isbn"], "status": status,
                        })

            await queue.put({"type": "done", **results})
        except Exception:
            logger.exception("Bulk cover retry failed")
            await queue.put({"type": "error", "message": i18n.gettext("Cover retry failed — check server logs")})

    async def event_stream():
        task = asyncio.create_task(run_retry())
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
