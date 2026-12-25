"""The cover review queue's four write verbs: pick, upload, paste a URL, dismiss.

Split out of `cover_review.py` when that module crossed its 400-line cap. The
guard's own remedy text named this split ("split the queue's actions from its
page"), and it is the honest one: the reading half — the projection, the keyset
seek and the card renderer — is what both halves share, so the import runs one
way only, from here into there.

Every route here answers with the NEXT item's card rather than an `HX-Redirect`.
That header is the whole reason these endpoints exist instead of reusing the
shipped ones in `items_covers.py`: it would throw the reviewer out of the queue
after every single action.

The G29 hard rule stated in `cover_review.py` binds here too — nothing in this
module may reach `resolve_missing_cover` or `_search_isbn_for_item`, and
nothing may write an `isbn` the item did not already have.

A pasted URL goes through `manual_cover.download` (public HTTPS only, DNS
pinned, every redirect re-validated), not the provider allowlist a pick uses:
the allowlist would refuse every host a person actually pastes (#210).
"""
import logging

import httpx
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from app.row_ids import FormInt, RowId
from app import i18n, numbers
from app.auth import require_role
from app.config import HTTP_TIMEOUT
from app.database import get_db
from app.routers import items_common
from app.routers.cover_review import (
    card_or_next,
    next_from_key,
    render_card,
    seek_key,
)
from app.services import covers, manual_cover

logger = logging.getLogger(__name__)

router = APIRouter()


def _gone():
    """The item left (trashed, or never existed) before the verb began.

    404 keeps its status, so htmx swaps nothing; the toast is the visible
    channel (G145). Answered before any cover work starts.
    """
    resp = HTMLResponse(i18n.gettext("Not found"), status_code=404)
    resp.headers["HX-Trigger"] = items_common._toast_header(i18n.gettext("Item not found"), "error")
    return resp


@router.post("/api/covers/review/{item_id}/cover-select")
async def cover_review_select(
    request: Request,
    item_id: RowId,
    url: str = Form(...),
    edition_isbn: str | None = Form(None),
    edition_language: str | None = Form(None),
    query: str | None = Form(None),
    pos: FormInt = 1,
    total: FormInt = 0,
    _=Depends(require_role("editor")),
):
    """Download a chosen cover, then advance to the next item.

    The whole reason this endpoint exists rather than reusing
    `items_covers.cover_select` is the response: that one sets `HX-Redirect` to
    `/item/{id}`, which would throw the reviewer out of the queue after every
    single pick. Nothing in this module may set that header.
    """
    with get_db() as db:
        # Capture the ordering key BEFORE the write. Setting a cover bumps
        # `updated_at`, which would move the row to the front of the ordering,
        # so a seek computed afterwards walks the reviewer back to the top.
        # The key read is also the existence check: a separate check first
        # leaves a window in which a trash makes the key None (codex-D2).
        key = seek_key(db, item_id)
        if key is None:
            return _gone()

    # G11: go through the shared helper. The allowlist check on every redirect
    # lives in `covers._download`, which `_download_to_item` calls —
    # re-implementing the fetch here would follow an off-allowlist redirect.
    # The leading underscore is cosmetic; seven production callers and eight
    # test monkeypatches bind this exact name.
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
            item = next_from_key(db, key)
            resp = render_card(request, db, item, pos + 1, total)
        resp.headers["HX-Trigger"] = items_common._toast_header(i18n.gettext("Cover updated"))
        return resp

    # The download failed. Stay on the item that failed rather than advancing —
    # skipping past it would hide the failure from the person who chose it —
    # unless another editor took it out of the queue during the await.
    with get_db() as db:
        item, stayed = card_or_next(db, item_id, key)
        if stayed:
            resp = render_card(request, db, item, pos, total, failed_url=url,
                               query=(query or "").strip())
        else:
            resp = render_card(request, db, item, pos + 1, total)
    resp.headers["HX-Trigger"] = items_common._toast_header(
        i18n.gettext("Failed to download cover"), "error")
    return resp


@router.post("/api/covers/review/{item_id}/cover-upload")
async def cover_review_upload(
    request: Request,
    item_id: RowId,
    _=Depends(require_role("editor")),
):
    """Save a user-supplied image, then advance to the next item.

    All size and magic-byte validation stays in `covers.save_uploaded_cover` —
    the picker shipped it and this adds no second validator. G11 does not fire:
    the helper takes bytes, never a URL.
    """
    with get_db() as db:
        key = seek_key(db, item_id)  # also the existence check (codex-D2)
        if key is None:
            return _gone()

    form = await request.form()
    cover_file = form.get("cover")
    pos = numbers.whole(form.get("pos") or "", 1) or 1
    total = numbers.whole(form.get("total") or "", 0) or 0

    cover_path = None
    if cover_file and hasattr(cover_file, "read"):
        # One byte past the ceiling, so an oversize upload is rejected without
        # the rest ever being allocated — same read as the shipped endpoint.
        content = await cover_file.read(covers.MAX_COVER_SIZE + 1)
        if content:
            cover_path = covers.save_uploaded_cover(item_id, content)

    if not cover_path:
        with get_db() as db:
            card, stayed = card_or_next(db, item_id, key)
            resp = render_card(request, db, card, pos if stayed else pos + 1, total)
        resp.headers["HX-Trigger"] = items_common._toast_header(
            i18n.gettext("Cover upload failed — needs a JPEG, PNG, GIF or WebP under 10 MB"),
            "error")
        return resp

    with get_db() as db:
        covers.set_item_cover(db, item_id, cover_path, touch=True)
        nxt = next_from_key(db, key)
        resp = render_card(request, db, nxt, pos + 1, total)
    resp.headers["HX-Trigger"] = items_common._toast_header(i18n.gettext("Cover updated"))
    return resp


@router.post("/api/covers/review/{item_id}/cover-url")
async def cover_review_url(
    request: Request,
    item_id: RowId,
    url: str = Form(...),
    pos: FormInt = 1,
    total: FormInt = 0,
    _=Depends(require_role("editor")),
):
    """Use a pasted public HTTPS image as the cover, then advance (#210).

    The download goes through `manual_cover`, never `covers._download_to_item`
    (G11 binds provider picks to the allowlist; a pasted URL has its own
    boundary). Like every verb here it answers with a card, never HX-Redirect.
    """
    with get_db() as db:
        # Before the write: setting a cover bumps updated_at. Also the
        # existence check (codex-D2).
        key = seek_key(db, item_id)
        if key is None:
            return _gone()

    cover_path = await manual_cover.download(item_id, url)

    if not cover_path:
        # 200, not 4xx: htmx never swaps a 4xx body (G145). Stay on the item,
        # unless another editor took it out of the queue during the await.
        with get_db() as db:
            card, stayed = card_or_next(db, item_id, key)
            resp = render_card(request, db, card, pos if stayed else pos + 1, total)
        resp.headers["HX-Trigger"] = items_common._toast_header(
            i18n.gettext("Could not use that cover URL — use a public HTTPS JPEG, PNG, GIF or WebP under 10 MB"),
            "error")
        return resp

    with get_db() as db:
        covers.set_item_cover(db, item_id, cover_path, touch=True)
        nxt = next_from_key(db, key)
        resp = render_card(request, db, nxt, pos + 1, total)
    resp.headers["HX-Trigger"] = items_common._toast_header(i18n.gettext("Cover updated"))
    return resp


@router.post("/api/covers/review/{item_id}/dismiss")
async def cover_review_dismiss(
    request: Request,
    item_id: RowId,
    pos: FormInt = 1,
    total: FormInt = 0,
    _=Depends(require_role("editor")),
):
    """"There is no cover for this" — durably, then advance.

    This is the verb that makes the queue converge. Without it the same handful
    of genuinely coverless items (a self-published paperback, a burned CD)
    surfaces on every visit and the tool gets abandoned after one pass, which is
    the failure mode Retry Missing Covers already has.

    The escape hatch is Remove cover: it clears this flag, so an item whose
    cover is later removed returns to the queue.
    """
    with get_db() as db:
        item = db.execute("SELECT id FROM items_live WHERE id = ?", (item_id,)).fetchone()
        if not item:
            return HTMLResponse(i18n.gettext("Not found"), status_code=404)
        # Same pre-read as the write verbs: the UPDATE bumps updated_at.
        key = seek_key(db, item_id)
        db.execute(
            "UPDATE items SET cover_review_dismissed = 1, "
            "updated_at = datetime('now') WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)",
            (item_id,),
        )
        nxt = next_from_key(db, key)
        resp = render_card(request, db, nxt, pos + 1, total)
    resp.headers["HX-Trigger"] = items_common._toast_header(i18n.gettext("Marked as not available"))
    return resp
