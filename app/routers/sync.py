import asyncio
import json
import logging

import httpx
from fastapi import APIRouter, Depends, Request, Form
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.responses import StreamingResponse

from app import i18n, next_page
from app.auth import require_server_admin
from app.features import require_feature
from app import household
from app.config import HTTP_TIMEOUT
from app.database import get_db, get_setting
from app.services import audiobookshelf, item_write, sendable, stored_credential

logger = logging.getLogger(__name__)


# The validator lives with the ABS service: the settings router validates the
# browser-facing URL against the same shape.
_validate_abs_url = audiobookshelf.validate_url

router = APIRouter(prefix="/api/sync", dependencies=[Depends(require_server_admin())])


@router.post("/audiobookshelf/test")
async def test_audiobookshelf(request: Request):
    """Test whether ABS URL and token are valid. Accepts values from POST body or falls back to DB."""
    # Try to read from request body first (user may not have saved yet).
    # Empty or absent values deliberately fall back to the stored setting, but
    # a supplied value must still have the request shape the UI/API promises.
    try:
        body = await request.json()
    except Exception:
        body = {}
    if body is None:
        body = {}
    if not isinstance(body, dict):
        return {"ok": False, "message": i18n.gettext("Invalid request body")}

    raw_url = body.get("url")
    raw_token = body.get("token")
    if ((raw_url is not None and not isinstance(raw_url, str)) or
            (raw_token is not None and not isinstance(raw_token, str))):
        return {"ok": False, "message": i18n.gettext("Invalid request body")}

    sent_url = (raw_url or "").strip().rstrip("/")
    sent_token = (raw_token or "").strip()
    url, token = sent_url, sent_token

    # Fall back to database (with env var override) if not provided in body
    stored_url = ""
    if not url or not token:
        with get_db() as db:
            stored_url = get_setting(db, "abs_url")
            url = url or stored_url
            token = token or get_setting(db, "abs_token")

    if not url or not token:
        return {"ok": False, "message": i18n.gettext("URL and token are required")}

    if not sent_token:
        if not stored_credential.may_use_stored(sent_url, stored_url):
            return {"ok": False, "message": i18n.gettext(
                "The saved token is only used with the saved address. "
                "Enter the token to test a different one."
            )}
        # The stored address itself, not the caller's spelling of it.
        url = stored_url.rstrip("/")

    url_err = _validate_abs_url(url)
    if url_err:
        return {"ok": False, "message": url_err}
    if why := sendable.problem(token):
        return {"ok": False, "message": why}

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            resp = await client.get(
                f"{url}/api/libraries",
                headers={"Authorization": f"Bearer {token}"},
            )
        if resp.status_code == 200:
            libs = resp.json().get("libraries", [])
            return {"ok": True, "message": i18n.gettext("Connected — %(n)s library(ies) found") % {"n": len(libs)}}
        elif resp.status_code == 401 or resp.status_code == 403:
            return {"ok": False, "message": i18n.gettext("Invalid or expired API token")}
        else:
            return {"ok": False, "message": i18n.gettext("Unexpected response: HTTP %(code)s") % {"code": resp.status_code}}
    except httpx.ConnectError:
        return {"ok": False, "message": i18n.gettext("Cannot connect to %(url)s") % {"url": url}}
    except Exception:
        return {"ok": False, "message": i18n.gettext("Connection failed — check URL and network")}


@router.get("/audiobookshelf/libraries")
async def list_abs_libraries():
    """List ABS libraries with their current include/exclude state."""
    with get_db() as db:
        url = get_setting(db, "abs_url")
        token = get_setting(db, "abs_token")
    if not url or not token:
        return {"ok": False, "message": i18n.gettext("Audiobookshelf is not configured")}
    if why := sendable.problem(token):
        return {"ok": False, "message": why}

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            resp = await client.get(
                f"{url}/api/libraries", headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        return {"ok": False, "message": i18n.gettext("Cannot connect to %(url)s") % {"url": url}}
    if resp.status_code != 200:
        return {"ok": False, "message": i18n.gettext("ABS returned HTTP %(code)s") % {"code": resp.status_code}}

    excluded = audiobookshelf.get_excluded_libraries()
    mapping = audiobookshelf.get_library_households()
    with get_db() as db:
        # Physical, instance-wide read: the same one libraries.py makes for server admins.
        households = [{"id": r[0], "name": r[1]} for r in
                      db.execute("SELECT id, name FROM households ORDER BY id")]
    raw_libs = resp.json().get("libraries", [])
    targets = audiobookshelf.library_targets(
        [lib.get("id") for lib in raw_libs], mapping, [h["id"] for h in households])
    libraries = [
        {"id": lib.get("id"), "name": lib.get("name"),
         "media_type": lib.get("mediaType"), "included": lib.get("id") not in excluded,
         "household_id": targets[lib.get("id")]}
        for lib in raw_libs
    ]
    return {"ok": True, "libraries": libraries, "households": households}


@router.post("/audiobookshelf/libraries")
async def save_abs_libraries(request: Request):
    """Save which ABS libraries to sync and where each files.

    Body: {excluded?: [library_id, ...], households?: {library_id: household_id}}.
    A present `households` is merged over the stored map: a posted library's
    entry wins, and a stored entry the body does not name is kept. The UI posts
    only the libraries ABS lists now, so a library ABS stops listing, or one
    whose stored target is stale, keeps its mapping (and Cleanup keeps its
    rows). `{}` clears the map; an absent `households` leaves it.
    """
    invalid = {"ok": False, "message": i18n.gettext("Invalid request body")}
    try:
        body = await request.json()
        if not isinstance(body, dict):
            return invalid
        # Key presence, not truthiness (G87): null/false/""/0 are refused.
        raw_excluded = body["excluded"] if "excluded" in body else []
    except Exception:
        return invalid
    if not isinstance(raw_excluded, list) or not all(
        isinstance(value, str) for value in raw_excluded
    ):
        return invalid
    excluded = raw_excluded

    # Key presence, not truthiness (G87): {} clears the map, null is refused.
    new_map = None
    if "households" in body:
        new_map = body["households"]
        if not isinstance(new_map, dict):
            return invalid
        with get_db() as db:
            known = set(household.all_household_ids(db))
        for key, value in new_map.items():
            if (not isinstance(key, str) or isinstance(value, bool)
                    or not isinstance(value, int) or value not in known):
                return invalid

    dropped = 0
    with get_db() as db:
        # The merge reads the stored map it rewrites: take the lock first (G18).
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('abs_excluded_libraries', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(excluded),),
        )
        if new_map is not None:
            merged = {}
            if new_map:
                stored, dropped = audiobookshelf._parse_library_households(
                    audiobookshelf._read_setting(db, "abs_library_households"))
                merged = {**stored, **new_map}
            db.execute(
                "INSERT INTO settings (key, value) VALUES ('abs_library_households', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (json.dumps(merged),),
            )
    # Logged after the transaction has closed (G3).
    audiobookshelf._warn_dropped(dropped)
    return {"ok": True, "excluded": excluded,
            "households": audiobookshelf.get_library_households()}


@router.post("/audiobookshelf/libraries/cleanup",
            dependencies=[Depends(require_feature("abs_sync"))])
async def cleanup_excluded_libraries():
    """Move to Trash the Shelf items of excluded or remapped ABS libraries.

    A server-admin action over rows the ABS feed stamped, so it acts in every
    household, not only the caller's. Per household, a live row is trashed
    when its `abs_library_id` is excluded, or when `library_targets` files that
    library into a different household; a row whose `abs_id` is in an excluded
    library's live ABS listing is trashed too (it may predate the stamp). Rows
    of a stale-mapped library, and unstamped rows no listing names, are kept.
    ABS itself is never touched, and only an exclusion makes a network call.
    """
    # Settings and `households` are instance-wide: one connection, closed
    # before any household is scoped (G174).
    with get_db() as db:
        lib_settings = audiobookshelf.read_library_settings(db)
        household_ids = household.all_household_ids(db)
        url = get_setting(db, "abs_url")
        token = get_setting(db, "abs_token")
    lib_settings.warn_dropped()
    excluded, mapping = lib_settings.excluded, lib_settings.mapping

    if not excluded and len(household_ids) <= 1:
        return {"ok": True, "deleted": 0, "message": i18n.gettext("No libraries are excluded")}

    abs_ids: set[str] = set()
    if excluded:
        if not url or not token:
            return {"ok": False, "message": i18n.gettext("Audiobookshelf is not configured")}
        if why := sendable.problem(token):
            return {"ok": False, "message": why}
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                for lib_id in excluded:
                    resp = await client.get(
                        f"{url}/api/libraries/{lib_id}/items",
                        headers={"Authorization": f"Bearer {token}"},
                        params={"limit": 10000},
                    )
                    if resp.status_code == 200:
                        abs_ids.update(
                            item.get("id") for item in resp.json().get("results", [])
                            if item.get("id"))
        except httpx.HTTPError:
            return {"ok": False, "message": i18n.gettext("Cannot connect to %(url)s") % {"url": url}}

    deleted = 0
    for hid in household_ids:
        # The scope encloses the connection it scopes (G174). No user: the
        # cleanup reads as the library, so a private row of an excluded
        # library is trashed even when the server admin is only a viewer.
        with household.household_scope(hid), household.user_scope(None), get_db() as db:
            # Take the write lock before reading the set it acts on (G18).
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT id, abs_id, abs_library_id FROM items_live "
                "WHERE abs_library_id IS NOT NULL OR abs_id IS NOT NULL"
            ).fetchall()
            libs = {r["abs_library_id"] for r in rows if r["abs_library_id"]}
            targets = audiobookshelf.library_targets(libs, mapping, household_ids)
            for r in rows:
                lib = r["abs_library_id"]
                if lib:
                    moved_away = targets[lib] is not None and targets[lib] != hid
                    doomed = lib in excluded or moved_away
                else:
                    doomed = False
                if not doomed and r["abs_id"] in abs_ids:
                    doomed = True
                # Soft: each row keeps its scan history and returns intact
                # from Trash. `deleted` counts rows this call actually moved.
                if doomed and item_write.trash_item(db, r["id"]):
                    deleted += 1

    # Logged after every transaction has closed (G3).
    logger.info("Moved %d Audiobookshelf items to Trash across %d households",
                deleted, len(household_ids))
    return {"ok": True, "deleted": deleted}


@router.post("/audiobookshelf", dependencies=[Depends(require_feature("abs_sync"))])
async def sync_audiobookshelf(request: Request):
    with get_db() as db:
        abs_url_val = get_setting(db, "abs_url")
        abs_token_val = get_setting(db, "abs_token")

    if not abs_url_val or not abs_token_val:
        return {"error": i18n.gettext("Audiobookshelf URL and API token must be configured in Settings")}

    url_err = _validate_abs_url(abs_url_val)
    if url_err:
        return {"error": url_err}

    stats = await audiobookshelf.sync(abs_url_val, abs_token_val)
    return stats


@router.get("/audiobookshelf/stream", dependencies=[Depends(require_feature("abs_sync"))])
async def sync_audiobookshelf_stream(request: Request):
    """SSE endpoint for sync with progress updates."""
    with get_db() as db:
        abs_url_val = get_setting(db, "abs_url")
        abs_token_val = get_setting(db, "abs_token")

    if not abs_url_val or not abs_token_val:
        async def error_stream():
            yield f"data: {json.dumps({'type': 'error', 'message': i18n.gettext('URL and token required')})}\n\n"
        return StreamingResponse(error_stream(), media_type="text/event-stream")

    url_err = _validate_abs_url(abs_url_val)
    if url_err:
        async def url_error_stream():
            yield f"data: {json.dumps({'type': 'error', 'message': url_err})}\n\n"
        return StreamingResponse(url_error_stream(), media_type="text/event-stream")

    queue: asyncio.Queue = asyncio.Queue()

    async def on_progress(current, total, title, status):
        await queue.put({
            "type": "progress",
            "current": current,
            "total": total,
            "title": title,
            "status": status,
        })

    async def run_sync():
        try:
            stats = await audiobookshelf.sync(abs_url_val, abs_token_val, on_progress=on_progress)
            await queue.put({"type": "done", **stats})
        except Exception:
            logger.exception("Audiobookshelf sync failed")
            await queue.put({"type": "error", "message": i18n.gettext("Sync failed — check server logs")})

    async def event_stream():
        task = asyncio.create_task(run_sync())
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


@router.post("/audiobookshelf/schedule")
async def set_sync_schedule(request: Request, interval: str = Form("off")):
    """Set the Audiobookshelf sync schedule. Values: off, daily, weekly."""
    if interval not in ("off", "daily", "weekly"):
        return JSONResponse(
            {"ok": False, "message": i18n.gettext("Invalid sync interval")}, status_code=400
        )
    with get_db() as db:
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('abs_sync_interval', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = ?",
            (interval, interval),
        )
    return next_page.say(request, RedirectResponse(url="/settings", status_code=303), i18n.gettext("Saved"))
