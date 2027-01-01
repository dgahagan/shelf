"""Settings, library choice and sync of the Kavita connection. The link on the
item page comes with the page, so there is no item route."""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, Request
from starlette.responses import StreamingResponse

from app import i18n
from app.auth import require_server_admin
from app.features import require_feature
from app.services import kavita_sync
from app.services.kavita_client import KavitaError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/kavita", dependencies=[Depends(require_server_admin())])


async def _json_body(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def _refused(message: str) -> dict:
    return {"ok": False, "message": message}


def _invalid() -> dict:
    return _refused(i18n.gettext("Invalid request"))


@router.get("/status")
async def status():
    config = kavita_sync.configuration()
    return {"ok": True, **{name: config[name] for name in (
        "url", "public_url", "api_key_saved", "interval", "last_run")}}


@router.post("/settings")
async def save_settings(request: Request):
    body = await _json_body(request)
    texts = [body.get("url"), body.get("public_url", ""), body.get("api_key", "")]
    clear = body.get("clear_api_key", False)
    if not all(isinstance(text, str) for text in texts) or not isinstance(clear, bool):
        return _invalid()
    try:
        kavita_sync.save_configuration(
            url=texts[0], public_url=texts[1], api_key=texts[2], clear_api_key=clear)
    except KavitaError as exc:
        return _refused(str(exc))
    return {"ok": True, "message": i18n.gettext("Kavita settings saved")}


@router.post("/test")
async def test_connection(request: Request):
    body = await _json_body(request)
    url, api_key = body.get("url") or "", body.get("api_key") or ""
    if not isinstance(url, str) or not isinstance(api_key, str):
        return _invalid()
    try:
        count = await kavita_sync.test_connection(url=url, api_key=api_key)
    except KavitaError as exc:
        return _refused(str(exc))
    return {"ok": True, "message": i18n.ngettext(
        "Connected — %(count)s ebook library found", "Connected — %(count)s ebook libraries found", count,
    ) % {"count": count}}


@router.get("/libraries")
async def libraries():
    try:
        return {"ok": True, **await kavita_sync.discover_libraries()}
    except KavitaError as exc:
        return {**_refused(str(exc)), "libraries": []}


@router.post("/libraries")
async def save_libraries(request: Request):
    body = await _json_body(request)
    rows, target = body.get("libraries"), body.get("household")
    if not isinstance(rows, list) or not (target is None or type(target) is int):
        return _invalid()
    included = {}
    for row in rows:
        # `type`, because True is an int, too.
        if (not isinstance(row, dict) or type(row.get("id")) is not int
                or not isinstance(row.get("included"), bool)):
            return _invalid()
        included[row["id"]] = row["included"]
    try:
        kavita_sync.save_library_selection(included, target)
    except KavitaError as exc:
        return _refused(str(exc))
    return {"ok": True, "message": i18n.gettext("Kavita library selection saved")}


@router.post("/schedule")
async def save_schedule(request: Request):
    body = await _json_body(request)
    interval = body.get("interval")
    if not isinstance(interval, str):
        return _invalid()
    try:
        kavita_sync.save_schedule(interval)
    except KavitaError as exc:
        return _refused(str(exc))
    return {"ok": True, "message": i18n.gettext("Kavita auto-sync saved")}


@router.get("/sync/stream", dependencies=[Depends(require_feature("kavita"))])
async def sync_stream():
    queue: asyncio.Queue = asyncio.Queue()

    async def on_progress(current: int, total: int, title: str, status: str):
        await queue.put({"type": "progress", "current": current, "total": total,
                         "title": title, "status": status})

    async def run_sync():
        try:
            stats = await kavita_sync.sync(on_progress=on_progress)
            await queue.put({"type": "done", **stats})
        except KavitaError as exc:
            await queue.put({"type": "error", "message": str(exc)})
        except Exception:
            logger.exception("Kavita sync failed")
            await queue.put({"type": "error", "message": kavita_sync.failed_text()})

    async def events():
        task = asyncio.create_task(run_sync())
        try:
            while True:
                message = await queue.get()
                yield f"data: {json.dumps(message)}\n\n"
                if message["type"] in {"done", "error"}:
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(events(), media_type="text/event-stream")
