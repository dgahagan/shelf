"""Trash: restore, delete permanently, empty expired.

Every route names its own role — there is no router-level dependency, so the
editor/admin split is visible at each decorator: **Restore and Restore
selected are editor** (who can delete), **Delete permanently and Empty expired
are admin**.

**Each mutation opens its block with `BEGIN IMMEDIATE`**, above the read that
decides what to act on. sqlite3's deferred isolation takes no lock for a bare
`SELECT`, so a row restored between a purge's guard read and its delete would
otherwise be destroyed while live (G18). Nothing logs inside a locked block:
a log handler opens its own connection and would wait on this one (G3).

Every action answers with the re-rendered Trash list, swapped over
`#trash-list`; the routes pass state and the fragment holds every sentence
(G58).
"""

import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.row_ids import RowId, fits_sqlite_int
from app import config, i18n
from app.auth import require_role
from app.database import get_db
from app.routers import items_common
from app.services import borrowings, item_copies, item_write, restore_report, trash

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/trash")

# The Trash *page* — unprefixed, so app/main.py registers it separately
# from `router` above, next to it rather than folded in (test_router_
# registration.py: only app/main.py may wire a router in). Kept in this
# module rather than a separate pages.py entry so the page and its API stay
# next to each other.
page_router = APIRouter()


def _list_context(db, *, expired_only: bool) -> dict:
    """Everything both the page route and `_render_list` need to render the
    Trash list: the listing itself, plus the retention/expiry state the
    fragment's filter toggle and admin banner read."""
    days = trash.get_retention_days(db)
    data = trash.listing(db, expired_only=expired_only, days=days)
    return {
        "items": data["items"],
        "copy_groups": data["copy_groups"],
        "borrowed": borrowings.open_in_trash(db),
        "expired_count": trash.expired_count(db),
        "retention_days": days,
        "expired_only": expired_only,
    }


def _render_list(request: Request, db, *, status_code: int = 200, **state):
    """The Trash list fragment — every T2 route renders through here, so
    every response carries the same self-contained `#trash-list` wrapper
    (rev 1 R1): the fragment owns that whole div, and every control inside
    it names `#trash-list` as its own target, so a second action still finds
    something to swap into.

    `expired_only` is always False for an action response: these come from a
    control *inside* the list (restore/purge/empty), not from a fresh GET, so
    there is no query string to read it from without reaching into request
    state the route never asked for. A user who wants the filter back after
    an action clicks the toggle again — one request, and the alternative
    (parsing HX-Current-URL) buys nothing here.
    """
    context = {**_list_context(db, expired_only=False), **state}
    return request.app.state.templates.TemplateResponse(
        request, "fragments/trash_list.html", context, status_code=status_code,
    )


def _restore_buttons(db) -> list[str]:
    """The ids of the Restore buttons on the page, in its order."""
    data = trash.listing(db, expired_only=False, days=trash.get_retention_days(db))
    return [f"trash-restore-item-{row['id']}" for row in data["items"]] + [
        f"trash-restore-copy-{copy['id']}" for group in data["copy_groups"] for copy in group["copies"]]


def _list_and_toast(request, db, message: str, toast_type: str = "success", *, beside: str | None = None):
    """The list, and what one row's button did as a toast: a notice above the list
    is out of view from about the fourth row on a phone. `beside` is the Restore
    button that takes the focus. With none left it goes to the link above the list."""
    response = _render_list(request, db)
    response.headers["HX-Trigger"] = items_common._toast_header(message, toast_type)
    return items_common.with_focus(response, beside or "trash-filter")


def _focus_first(db, response):
    """The focus after an action on many rows: the first row that is left."""
    left = _restore_buttons(db)
    return items_common.with_focus(response, left[0] if left else "trash-filter")


def _purged_one() -> str:
    return i18n.ngettext("Permanently deleted %(num)s row.", "Permanently deleted %(num)s rows.", 1) % {"num": 1}


def _refuse(message: str) -> HTMLResponse:
    """A 400 whose only visible channel is the error toast: htmx never swaps
    a 4xx body, so the body is empty on purpose (G145)."""
    return HTMLResponse(
        "", status_code=400,
        headers={"HX-Trigger": items_common._toast_header(message, "error")},
    )


def _parse_item_ids(values: list) -> list[int] | None:
    """The posted `item_id` values as ints, de-duplicated with order kept,
    or None when any one is not a plain SQLite-sized integer — one bad value
    refuses the whole selection rather than restoring part of it."""
    ids: dict[int, None] = {}
    for value in values:
        if not (isinstance(value, str) and value.isascii() and value.isdigit()
                and len(value) <= 19):
            return None
        parsed = int(value)
        if not fits_sqlite_int(parsed):
            return None
        ids[parsed] = None
    return list(ids)


@router.post("/items/restore")
async def restore_items(
    request: Request,
    _=Depends(require_role("editor")),
):
    """Bring every selected item back from Trash in one locked transaction.

    The form is read here, not through a `Form()` parameter: FastAPI would
    parse it before the handler at Starlette's default `max_fields=1000`,
    and a post past that would fail with a 400 nobody sees. Read with the cap
    plus one, a post one field over the cap still parses and is refused by
    the count below; a post further over fails the parse and gets the same
    toast. Every refusal happens before `get_db()` opens, so nothing is
    restored.

    A row already live, deleted permanently, or in another household is
    skipped — `restore_item`'s guarded `UPDATE` writes nothing for it — and
    the notice counts it. When nothing at all was restored the answer is the
    `not_found` notice at 200, not the single route's 404, so htmx swaps it.
    """
    cap = config.TRASH_BULK_RESTORE_MAX
    over_cap = i18n.gettext("Select at most %(n)s items to restore at once.") % {"n": cap}
    unreadable = i18n.gettext("That selection could not be read — reload Trash and try again.")
    try:
        form = await request.form(max_fields=cap + 1)
    except StarletteHTTPException as exc:
        # Starlette turns its MultiPartException into a 400 HTTPException
        # inside an app scope; only the field ceiling means "too many".
        if str(exc.detail).startswith("Too many fields"):
            return _refuse(over_cap)
        return _refuse(unreadable)
    ids = _parse_item_ids(form.getlist("item_id"))
    if ids is None:
        return _refuse(unreadable)
    if len(ids) > cap:
        return _refuse(over_cap)
    if not ids:
        with get_db() as db:
            return _render_list(request, db)

    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        restored = sum(item_write.restore_item(db, i) for i in ids)
        db.commit()
        if restored:
            response = _render_list(request, db, restored=restored, skipped=len(ids) - restored)
        else:
            response = _render_list(request, db, notice="not_found")
        _focus_first(db, response)
    logger.info("Restored %d of %d items from Trash", restored, len(ids))
    return response


@router.post("/items/{item_id}/restore")
async def restore_item(
    request: Request,
    item_id: RowId,
    render: str = Form(""),
    isbn: str = Form(""),
    mode: str = Form(""),
    _=Depends(require_role("editor")),
):
    """Bring one item back from Trash. Idempotent: an item already live
    answers the list and says that the row is not in Trash anymore; one that does
    not exist is a 404.

    `render=scan` is the Scan page's in-Trash card asking: it answers with the
    `restored` scan card in that card's place, and logs the scan under the
    mode it ran in — after the block, since `_log_scan` opens its own
    connection (G3).
    """
    from_scan = render == "scan"
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        beside = None if from_scan else items_common.neighbour(
            _restore_buttons(db), f"trash-restore-item-{item_id}")
        restored = item_write.restore_item(db, item_id)
        if not restored and not trash.item_is_live(db, item_id):
            db.rollback()
            if not from_scan:
                return _render_list(request, db, status_code=404, notice="not_found")
            live = None
        else:
            db.commit()
            if not from_scan:
                # Already live: restored in another tab, so nothing happened here.
                if restored:
                    return _list_and_toast(
                        request, db, i18n.ngettext("Restored %(num)s item.", "Restored %(num)s items.", 1) % {"num": 1},
                        beside=beside)
                return _list_and_toast(
                    request, db, i18n.gettext("That row is not in Trash anymore."), "error", beside=beside)
            live = db.execute(
                "SELECT media_type FROM items_live WHERE id = ?", (item_id,)
            ).fetchone()

    templates = request.app.state.templates
    if live is None:
        return templates.TemplateResponse(
            request, "fragments/scan_result.html",
            {"status": "error", "isbn": isbn, "message": i18n.gettext("That item no longer exists")},
            status_code=404,
        )
    items_common._log_scan(isbn, live["media_type"], "restored", item_id, mode or "add")
    return templates.TemplateResponse(
        request, "fragments/scan_result.html",
        {"status": "restored", "isbn": isbn, "item_id": item_id,
         **restore_report.restored_card(item_id, mode)},
    )


@router.post("/copies/{copy_id}/restore")
async def restore_copy(
    request: Request,
    copy_id: RowId,
    _=Depends(require_role("editor")),
):
    """Bring one copy back from Trash.

    `restore_copy` returns `None` for three reasons, so the state is read
    first, under the lock: no such copy is a 404; a copy whose item is in
    Trash is refused (restore the item — its copies come back with it); a
    copy already live answers the list and says that it is not in Trash anymore.
    """
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        state = trash.copy_state(db, copy_id)
        if state is None:
            db.rollback()
            return _render_list(request, db, status_code=404, notice="not_found")
        if state == "item_trashed":
            db.rollback()
            return _list_and_toast(request, db, i18n.gettext(
                "This copy's item is in Trash too — restore the item and its copies come back with it."), "error")
        beside = items_common.neighbour(_restore_buttons(db), f"trash-restore-copy-{copy_id}")
        if state == "trashed":
            item_copies.restore_copy(db, copy_id)
        db.commit()
        if state == "trashed":
            return _list_and_toast(request, db, i18n.gettext("Restored the copy."), beside=beside)
        return _list_and_toast(
            request, db, i18n.gettext("That row is not in Trash anymore."), "error", beside=beside)


@router.delete("/items/{item_id}")
async def purge_item(
    request: Request,
    item_id: RowId,
    _=Depends(require_role("admin")),
):
    """Delete one trashed item permanently. A live or missing item is a 404
    — only what is in Trash can be deleted from here."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        beside = items_common.neighbour(_restore_buttons(db), f"trash-restore-item-{item_id}")
        if not trash.purge_item(db, item_id):
            db.rollback()
            return _render_list(request, db, status_code=404, notice="not_found")
        db.commit()
        response = _list_and_toast(request, db, _purged_one(), beside=beside)
    logger.info("Deleted item %s permanently from Trash", item_id)
    return response


@router.delete("/copies/{copy_id}")
async def purge_copy(
    request: Request,
    copy_id: RowId,
    _=Depends(require_role("admin")),
):
    """Delete one trashed copy permanently; a live or missing copy is a 404."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        beside = items_common.neighbour(_restore_buttons(db), f"trash-restore-copy-{copy_id}")
        if not item_copies.purge_copy(db, copy_id):
            db.rollback()
            return _render_list(request, db, status_code=404, notice="not_found")
        db.commit()
        response = _list_and_toast(request, db, _purged_one(), beside=beside)
    logger.info("Deleted copy %s permanently from Trash", copy_id)
    return response


@router.post("/empty-expired")
async def empty_expired(
    request: Request,
    _=Depends(require_role("admin")),
):
    """Delete everything past the retention window.

    The lock comes first and the set is chosen under it, so a row restored
    while the admin read the confirm dialog is not purged (G18).
    """
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        item_ids, copy_ids = trash.expired_ids(db, trash.get_retention_days(db))
        purged = sum(trash.purge_item(db, i) for i in item_ids)
        purged += sum(item_copies.purge_copy(db, c) for c in copy_ids)
        db.commit()
        response = _focus_first(db, _render_list(request, db, purged=purged))
    logger.info("Emptied expired Trash: %d rows deleted permanently", purged)
    return response


@router.post("/nag/dismiss")
async def dismiss_nag(_=Depends(require_role("admin"))):
    """Hide the admin banner until the expired count grows past today's.

    The lock comes first: the count read and the marker write are one unit,
    so a restore or purge committed in between cannot leave a marker for a
    count that never appeared (G18). Answers an empty body, which the
    banner's own `hx-swap="outerHTML"` swaps in for itself.
    """
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        trash.dismiss(db)
    return HTMLResponse("")


@page_router.get("/trash")
async def trash_page(
    request: Request,
    expired: str = "",
    _=Depends(require_role("editor")),
):
    """The Trash page. Viewer and anonymous are redirected by `require_role`
    itself (303 /browse and 303 /login respectively — this path is outside
    /api, so that's the non-HTMX branch of `_raise_insufficient_role`/
    `_raise_auth_required`)."""
    with get_db() as db:
        context = _list_context(db, expired_only=(expired == "1"))
    return request.app.state.templates.TemplateResponse(
        request, "trash.html", context,
    )
