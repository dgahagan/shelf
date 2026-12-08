"""`/covers/{name}` — a cover file, served only to the household that owns it.

Households 1a, design §5 (decisions 11 and 12). This replaces the
`app.mount("/covers", ...)` StaticFiles mount, which served any file in the
covers directory to any signed-in session, whatever library it belonged to.
The URL is unchanged, so no template, script or service-worker entry moves.

- `<id>.jpg` is served when the item is this household's and its stored
  `cover_path` names exactly this file. The lookup reads the physical items
  table with the household predicate, not `items_live`: the Trash page shows
  a trashed item's cover, and the view hides that row. It still fails closed,
  because an unscoped connection matches nothing. It takes the item
  visibility predicate (`household.visible_sql`, row 14d), so a viewer who
  knows a private item's file name gets the same 404 as for another
  library's cover.
- `preview_<isbn13>.jpg` is a scan preview, not yet any item's. It is served
  to any session (the accepted residual until 14).
- Every other name, a symlink leaving the directory, or a missing file is a
  404, the same bytes the mount answered.

Files go out through one module-level `PrivateStaticFiles.file_response`, so
the route keeps the mount's `private, no-cache`, its ETag and its 304 on
`If-None-Match`; a plain `FileResponse` answers no conditional request, and
every Browse page would re-download every cover.

The route is registered with GET and HEAD (G150: `@router.get` would answer
HEAD with 405), and included ahead of every other router, where the mount
stood (G119).
"""

import os

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

from app import household, row_ids
from app.database import get_db
from app.services import covers

router = APIRouter()

_files = None


def _static():
    """The one `PrivateStaticFiles`, built on first use. Its directory is
    never read: only `file_response` is called, with a path checked here."""
    global _files
    if _files is None:
        from app.main import PrivateStaticFiles

        _files = PrivateStaticFiles(directory=str(covers.COVERS_DIR), check_dir=False)
    return _files


def _not_found():
    return PlainTextResponse("Not Found", status_code=404)


@router.api_route("/covers/{name}", methods=["GET", "HEAD"])
async def cover(request: Request, name: str):
    if not covers._COVER_NAME.fullmatch(name):
        return _not_found()
    # An id SQLite cannot hold (a signed 64-bit INTEGER) is no row: answer it
    # as a miss before binding it, not as a 500 (diff review DR2).
    if not name.startswith("preview_") and (len(name) > 23 or not row_ids.fits_sqlite_int(int(name[:-4]))):
        return _not_found()
    if not name.startswith("preview_"):
        with get_db() as db:
            row = db.execute(
                "SELECT cover_path FROM items WHERE id = ? "
                "AND household_id = (SELECT household_id FROM temp._scope) "
                f"AND {household.visible_sql('items')}",
                (int(name[:-4]),),
            ).fetchone()
        if row is None or row["cover_path"] != f"covers/{name}":
            return _not_found()
    path = covers.cover_file(f"covers/{name}")
    if path is None:
        return _not_found()
    # Real-path containment, as the mount's lookup_path did: a symlink in the
    # covers directory must not lead out of it (triage codex-R13).
    real = os.path.realpath(path)
    root = os.path.realpath(covers.COVERS_DIR)
    if os.path.commonpath([real, root]) != root:
        return _not_found()
    return _static().file_response(real, os.stat(real), request.scope)
