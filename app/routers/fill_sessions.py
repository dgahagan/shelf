"""Shelf Fill sessions: start, list, rename, finish, reopen, delete, put aside, remove.

A session is the library's, so every route is editor-only and gated on the
Shelf Fill feature. A missing session, or another library's id, answers 404
with an `HX-Trigger` toast (G145: htmx never swaps a 4xx body); a refusal the
user can correct (an empty name, a scan into a finished session) answers 200
with the message inline. Every write takes `BEGIN IMMEDIATE` first (G18) and
nothing logs under it (G3). A write that changes the session's entries carries
the counts and the panel's first page out of band, as Shelf Fill's scan
replies do (`shelf_fill._session_oob`).

The static `/sessions` paths come before the `{session_id}` ones, and the
router is included after `shelf_fill.router` (G119).
"""

import secrets

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response

from app import i18n
from app.auth import require_role
from app.database import get_db
from app.features import require_feature
from app.routers import items_common, shelf_fill
from app.row_ids import QueryInt, RowId
from app.services import fill_sessions

router = APIRouter()

NAME_MAX = 200


def _parse_id(raw: str) -> int | None:
    """A positive integer form value, or None for anything else."""
    raw = (raw or "").strip()
    if raw.isascii() and raw.isdigit() and len(raw) <= 15 and int(raw) > 0:
        return int(raw)
    return None


def _not_found(message: str) -> Response:
    """A 404 whose reason rides in the toast; its body is never swapped."""
    return Response(
        status_code=404,
        headers={"HX-Trigger": items_common._toast_header(message, "error")},
    )


def _gone() -> Response:
    return _not_found(i18n.gettext("That session no longer exists"))


def _viewing(request: Request) -> int | None:
    """The session the page shows, which the list sends as X-Fill-Viewing."""
    return _parse_id(request.headers.get("x-fill-viewing", ""))


def _bar_reload(request: Request, session_id: int, *, deleted: bool = False) -> Response | None:
    """From the page's session bar, reload the page, so that the bar, the seeds
    and the scan form all describe the session as it now is. A finished
    session must stop taking scans at once, not after the next reload.

    The list's row for the session the page shows reloads it too (codex B1):
    reopened from there, the page must take scans into it at once, and
    renamed or deleted, its bar must not go on naming it."""
    if request.headers.get("x-fill-bar") != "1" and _viewing(request) != session_id:
        return None
    target = "/shelf-fill" if deleted else f"/shelf-fill?session={session_id}"
    return Response(status_code=200, headers={"HX-Redirect": target})


def _list_response(request: Request, *, trigger: str | None = None,
                   rename_error: tuple[int, str] | None = None):
    """The session list, read after the write committed."""
    with get_db() as db:
        db.execute("BEGIN")
        sessions = fill_sessions.list_sessions(db)
    response = request.app.state.templates.TemplateResponse(
        request, "fragments/fill_session_list.html",
        {"sessions": sessions, "rename_error": rename_error, "viewing": _viewing(request)},
    )
    if trigger:
        response.headers["HX-Trigger"] = trigger
    return response


def _oob_reply(request: Request, session_id: int, *, trigger: str | None = None):
    """An empty body that carries the counts and the panel's first page."""
    fill = {"session_id": session_id}
    context = {"fill_seq": shelf_fill._fill_seq(request), **shelf_fill._session_oob(fill)}
    if not context.get("fill_panel"):
        response = Response(status_code=200)
    else:
        response = request.app.state.templates.TemplateResponse(
            request, "fragments/fill_session_oob.html", context)
    if trigger:
        response.headers["HX-Trigger"] = trigger
    return response


# ── Static paths first (G119) ───────────────────────────────────────────────

@router.post("/api/shelf-fill/sessions")
async def start_session(
    request: Request,
    name: str = Form(""),
    location_id: str = Form(""),
    media_type: str = Form("auto"),
    platform: str = Form(""),
    tags: str = Form(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            session_id = fill_sessions.create_session(
                db, name=name[:NAME_MAX], location_id=_parse_id(location_id),
                media_type=media_type[:32], platform=platform[:100], tags=tags[:500],
            )
        except fill_sessions.ShelfMissing:
            db.rollback()
            return _not_found(i18n.gettext("That shelf no longer exists"))
        db.commit()
    # An integer read back from the database; BasePathHeadersMiddleware
    # prefixes the redirect.
    return Response(status_code=200,
                    headers={"HX-Redirect": f"/shelf-fill?session={session_id}"})


@router.get("/api/shelf-fill/sessions")
async def list_sessions(
    request: Request,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    return _list_response(request)


# ── Per session ─────────────────────────────────────────────────────────────

@router.get("/api/shelf-fill/sessions/{session_id}/panel")
async def session_panel(
    request: Request,
    session_id: RowId,
    offset: QueryInt = 0,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    """One page of "Filed this session"; Show more asks for the rows alone."""
    offset = max(0, min(offset, 10 ** 9))
    with get_db() as db:
        db.execute("BEGIN")
        session = fill_sessions.get_session(db, session_id)
        if session is None:
            return _gone()
        panel = fill_sessions.panel(db, session, offset=offset)
    return request.app.state.templates.TemplateResponse(
        request, "fragments/fill_session_panel.html",
        {"fill_session": session, "fill_panel": panel, "rows_only": offset > 0},
    )


@router.post("/api/shelf-fill/sessions/{session_id}/rename")
async def rename_session(
    request: Request,
    session_id: RowId,
    name: str = Form(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            found = fill_sessions.rename(db, session_id, name.strip()[:NAME_MAX])
        except fill_sessions.NameEmpty:
            db.rollback()
            found = None
        else:
            db.commit()
    if found is False:
        return _gone()
    if found is None:
        return _list_response(request, rename_error=(
            session_id, i18n.gettext("A session needs a name")))
    return _bar_reload(request, session_id) or _list_response(request)


@router.post("/api/shelf-fill/sessions/{session_id}/finish")
async def finish_session(
    request: Request,
    session_id: RowId,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        session = fill_sessions.get_session(db, session_id)
        if session is None:
            db.rollback()
            return _gone()
        fill_sessions.finish(db, session_id)
        db.commit()
        left = session["open_decisions"]
    message = i18n.ngettext(
        "Session finished. %(num)s scan is still to decide.",
        "Session finished. %(num)s scans are still to decide.", left,
    ) % {"num": left} if left else i18n.gettext("Session finished")
    return _bar_reload(request, session_id) or _list_response(
        request, trigger=items_common._toast_header(message, "success"))


@router.post("/api/shelf-fill/sessions/{session_id}/reopen")
async def reopen_session(
    request: Request,
    session_id: RowId,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if fill_sessions.get_session(db, session_id) is None:
            db.rollback()
            return _gone()
        fill_sessions.reopen(db, session_id)
        db.commit()
    return _bar_reload(request, session_id) or _list_response(
        request, trigger=items_common._toast_header(i18n.gettext("Session reopened"), "success"))


@router.delete("/api/shelf-fill/sessions/{session_id}")
async def delete_session(
    request: Request,
    session_id: RowId,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        dropped = fill_sessions.delete_session(db, session_id)
        if dropped is None:
            db.rollback()
            return _gone()
        db.commit()
    message = i18n.ngettext(
        "Session deleted. %(num)s scan to decide went with it.",
        "Session deleted. %(num)s scans to decide went with it.", dropped,
    ) % {"num": dropped} if dropped else i18n.gettext("Session deleted")
    return _bar_reload(request, session_id, deleted=True) or _list_response(
        request, trigger=items_common._toast_header(message, "success"))


@router.post("/api/shelf-fill/sessions/{session_id}/defer")
async def defer_scan(
    request: Request,
    session_id: RowId,
    isbn: str = Form(""),
    location_id: str = Form(""),
    media_type: str = Form("auto"),
    platform: str = Form(""),
    tags: str = Form(""),
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    """Put a scan aside to decide later: store the barcode, file nothing.

    The reply is a `.scan-result` card, so the Decide later button's
    `closest .scan-result` target swaps it for this line (codex R14).
    """
    barcode = isbn.strip()[:64]
    key = request.headers.get("x-shelf-fill-key", "")
    if not (key.isascii() and shelf_fill._FILL_KEY.fullmatch(key)):
        key = "server-" + secrets.token_hex(16)
    fill = {"session_id": session_id, "key": key}
    entry = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        session = fill_sessions.get_session(db, session_id)
        if session is None:
            db.rollback()
            return _gone()
        if not session["is_open"]:
            db.rollback()
            return shelf_fill._render_refusal(request, fill, barcode, closed=True)
        if not barcode:
            db.rollback()
            return request.app.state.templates.TemplateResponse(
                request, "fragments/fill_session_refusal.html",
                {"isbn": "", "message": i18n.gettext("There is no barcode to put aside."),
                 "closed": False, "session_id": session_id},
            )
        entry = fill_sessions.find_by_key(db, session_id, key)
        if entry is None:
            try:
                entry_id = fill_sessions.defer(
                    db, session, key=key, barcode=barcode,
                    location_id=_parse_id(location_id), media_type=media_type[:32],
                    platform=platform[:100], tags=tags[:500],
                )
            except fill_sessions.KeyTaken:
                db.rollback()
                db.execute("BEGIN")
                entry = fill_sessions.find_by_key(db, session_id, key)
            else:
                db.commit()
                entry = {"id": entry_id}
    return request.app.state.templates.TemplateResponse(
        request, "fragments/fill_session_put_aside.html",
        {"isbn": barcode, "entry": entry, "fill_seq": shelf_fill._fill_seq(request),
         **shelf_fill._session_oob(fill)},
    )


@router.post("/api/shelf-fill/sessions/{session_id}/entries/{fill_entry_id}/remove")
async def remove_entry(
    request: Request,
    session_id: RowId,
    fill_entry_id: RowId,
    _=Depends(require_role("editor")),
    __=Depends(require_feature("shelf_fill")),
):
    """Drop a put-aside entry (a misread barcode). A decided one stays.

    A finished session takes no change, as Defer refuses one: a page that
    still shows Remove after another device finished it removes nothing, and
    its panel is replaced by the finished one (codex M6).
    """
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            session = fill_sessions.open_session_for_write(db, session_id)
        except fill_sessions.SessionMissing:
            db.rollback()
            return _gone()
        except fill_sessions.SessionClosed:
            db.rollback()
            return _oob_reply(request, session_id, trigger=items_common._toast_header(
                i18n.gettext("This session is finished. Reopen it to remove a scan."), "error"))
        removed = fill_sessions.remove_entry(db, session, fill_entry_id)
        db.commit()
    if removed:
        return _oob_reply(request, session_id)
    return _oob_reply(request, session_id, trigger=items_common._toast_header(
        i18n.gettext("Someone has already filed or removed this one"), "info"))
