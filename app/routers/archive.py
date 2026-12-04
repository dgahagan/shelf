"""Portable library archive export/import — moving a Shelf collection
between instances (or apps that can read the format) without credentials
or instance-specific data. See app/services/archive.py for the format
contract."""

import logging
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse

from app import i18n
from app.auth import require_role
from app.database import get_db
from app.services import archive_tmp
from app.services import import_staging
from app.services.archive import (
    ArchiveError,
    FORMAT_NAME,
    MAX_IMPORT_UPLOAD_SIZE,
    SELECTION_DEFAULTS,
    apply_plan,
    build_archive,
    import_tmp_path,
    library_label,
    merge_archive,
    normalize_selection,
    plan_archive,
    read_archive,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

_TRUTHY_STRINGS = {"true", "on", "1", "yes"}

_PREVIEW_EXPIRED = "Preview expired — upload the archive again."


def _truthy(value, default: bool) -> bool:
    """Checkbox-style form truthiness for a single field. A field that is
    absent from the form (`value is None`) falls back to `default` — the
    matching SELECTION_DEFAULTS value, not False, so an old client that
    never sends an unknown toggle doesn't silently turn it off. A field
    that is present is true only for the conventional checkbox/boolean
    spellings, case-insensitive; anything else (including an empty
    string) is false."""
    if value is None:
        return default
    return str(value).strip().lower() in _TRUTHY_STRINGS


def _refusal(message: str) -> dict:
    """A zeroed report carrying a user-facing reason. Built fresh each call —
    a module-level template would share one `errors` list across responses.
    The settings card keys off `error` before anything else, so a refusal
    renders as its message, not as an import that did nothing."""
    return {
        "error": message,
        "imported": 0, "updated": 0, "skipped": 0, "errors": [],
        "covers_installed": 0, "format": FORMAT_NAME,
        "covers_replaced": 0, "drifted": 0,
        "deselected": {
            "creates": 0, "updates": 0, "covers": 0,
            "reading_log": 0, "checkouts": 0, "valuation_history": 0,
        },
    }


class _SelfRemovingFileResponse(FileResponse):
    """A FileResponse that unlinks its file once the response ends, however
    it ends: sent in full, refused with 416 or 400 on a bad Range, or cut
    short by a client that went away. A `BackgroundTask` runs only after a
    full send, so it misses the last two (G199). The `pathsend` extension is
    withheld because it hands the server a path to read *after* this call
    returns, when the file is already gone."""

    async def __call__(self, scope, receive, send):
        extensions = scope.get("extensions") or {}
        if "http.response.pathsend" in extensions:
            scope = {**scope, "extensions": {
                k: v for k, v in extensions.items() if k != "http.response.pathsend"}}
        try:
            await super().__call__(scope, receive, send)
        finally:
            Path(self.path).unlink(missing_ok=True)


@router.get("/export/archive")
async def export_archive(_=Depends(require_role("admin"))):
    """Download a portable library archive (zip) of the collection.

    The zip is this request's own file, unlinked when the response ends,
    whether it was sent, refused or abandoned. Only process death leaves it,
    and the sweep removes it once it is old."""
    archive_tmp.sweep_stray()
    with get_db() as db:
        archive_path = build_archive(db)
    filename = f"shelf_archive_{datetime.now():%Y%m%d}.zip"
    return _SelfRemovingFileResponse(
        str(archive_path),
        filename=filename,
        media_type="application/zip",
        headers={"Cache-Control": "no-store"},
    )


@router.post("/import/archive")
async def import_archive(request: Request, user=Depends(require_role("admin"))):
    """Import a portable library archive (zip), merging it into this
    instance in one request (no staging) — plan-everything then
    apply-everything under the hood. Merge logic lives in
    app.services.archive.merge_archive; this stays a thin upload/dispatch
    layer. `replace_covers` is the one behavior-change knob added in 0.7.0:
    off by default, same as the /plan+/apply flow."""
    archive_tmp.sweep_stray()
    form = await request.form()
    mode = form.get("mode", "skip")
    if mode not in ("skip", "update"):
        return _refusal(i18n.gettext("Invalid import mode"))
    replace_covers = _truthy(form.get("replace_covers"), False)

    upload = form.get("file")
    if not upload or not hasattr(upload, "read"):
        return _refusal(i18n.gettext("No file uploaded"))

    content = await upload.read(MAX_IMPORT_UPLOAD_SIZE + 1)
    if len(content) > MAX_IMPORT_UPLOAD_SIZE:
        return _refusal(
            f"Archive is too large (max {MAX_IMPORT_UPLOAD_SIZE // (1024 * 1024)} MB)."
        )

    # This request's own file (archive_tmp); the write sits inside the try,
    # so a failed write leaves nothing behind either.
    tmp_path = import_tmp_path()
    try:
        tmp_path.write_bytes(content)
        with read_archive(tmp_path) as reader:
            with get_db() as db:
                return merge_archive(
                    db, reader, mode, replace_covers=replace_covers,
                    may_create_platforms=bool(user.get("is_server_admin")),
                )
    except ArchiveError as e:
        # These messages are written to be shown to the user verbatim.
        return _refusal(e.args[0])
    finally:
        tmp_path.unlink(missing_ok=True)


@router.post("/import/archive/plan")
async def plan_archive_import(request: Request, user=Depends(require_role("admin"))):
    """Preview an archive import: validate the upload, compute what a merge
    would do, and stage the bytes + the plan for a later /apply call.
    Writes nothing to the library. Validation runs *before* staging — a
    file that fails read_archive() is never staged (nothing to clean up,
    nothing half-done for /apply to trip over)."""
    form = await request.form()
    mode = form.get("mode", "skip")
    if mode not in ("skip", "update"):
        return _refusal(i18n.gettext("Invalid import mode"))

    upload = form.get("file")
    if not upload or not hasattr(upload, "read"):
        return _refusal(i18n.gettext("No file uploaded"))

    content = await upload.read(MAX_IMPORT_UPLOAD_SIZE + 1)
    if len(content) > MAX_IMPORT_UPLOAD_SIZE:
        return _refusal(
            f"Archive is too large (max {MAX_IMPORT_UPLOAD_SIZE // (1024 * 1024)} MB)."
        )

    import_staging.sweep_expired()
    archive_tmp.sweep_stray()

    # This request's own temp file (archive_tmp), as on the legacy endpoint —
    # validation runs against a real file on disk (read_archive takes a
    # Path), not the raw bytes, so this reuses that rail exactly rather than
    # re-implementing it against an in-memory buffer.
    tmp_path = import_tmp_path()
    try:
        tmp_path.write_bytes(content)
        with read_archive(tmp_path) as reader:
            source_library = library_label(reader.manifest)
            with get_db() as db:
                plan = plan_archive(
                    db, reader, mode=mode,
                    may_create_platforms=bool(user.get("is_server_admin")),
                )
    except ArchiveError as e:
        return _refusal(e.args[0])
    finally:
        tmp_path.unlink(missing_ok=True)

    # Only a validated upload reaches here — stage the raw bytes (not the
    # tmp file, which is already gone) and persist the plan alongside them.
    # Bound to the request's active library and user — the same pair
    # get_db() scoped the plan to, so /apply resolves rows in this library.
    upload_id = import_staging.stage(content, user["household_id"], user["id"])
    import_staging.save_plan(upload_id, plan)
    return {"upload_id": upload_id, "plan": plan, "source_library": source_library}


@router.post("/import/archive/apply")
async def apply_archive_import(request: Request, user=Depends(require_role("admin"))):
    """Apply a plan previously returned by /plan. The plan's own `mode` is
    authoritative — the submitted `mode` is only compared against it, to
    refuse a stale form (reviewed under one mode, submitted under another)
    rather than silently applying the wrong one. Selection fields are
    checkbox-style truthy strings; an absent field falls back to its
    SELECTION_DEFAULTS value. Staged files are consumed in `finally`,
    whether apply succeeds or errors."""
    form = await request.form()
    mode = form.get("mode", "skip")
    if mode not in ("skip", "update"):
        return _refusal(i18n.gettext("Invalid import mode"))
    upload_id = form.get("upload_id") or ""

    import_staging.sweep_expired()
    archive_tmp.sweep_stray()

    # The pair is the request's active library and user, the same values
    # get_db() scopes the plan and the apply to (G174, G194). Another pair's
    # upload reads as expired, before the try whose finally consumes it.
    zip_path = import_staging.staged_path(upload_id, user["household_id"], user["id"])
    plan = import_staging.load_plan(upload_id, user["household_id"], user["id"])
    if zip_path is None or plan is None:
        return _refusal(_PREVIEW_EXPIRED)

    if mode != plan.get("mode"):
        # The staged upload/plan are left in place — this is a stale form,
        # not an invalid or expired preview, so the same upload_id can be
        # retried once the form's mode matches what was actually reviewed.
        return _refusal(i18n.gettext("This plan was reviewed under a different mode — preview it again."))

    selection = normalize_selection({
        key: _truthy(form.get(key), default)
        for key, default in SELECTION_DEFAULTS.items()
    })

    try:
        with read_archive(zip_path) as reader:
            with get_db() as db:
                return apply_plan(
                    db, reader, plan, selection,
                    may_create_platforms=bool(user.get("is_server_admin")),
                )
    except ArchiveError as e:
        return _refusal(e.args[0])
    finally:
        import_staging.consume(upload_id)
