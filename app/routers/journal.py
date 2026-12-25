"""The reading journal's routes (reading life, part 3b, plan R2): the
item-page timeline fragment and the entry create, edit and delete routes.

Every route is `require_role("viewer")` then `require_feature("journal")`:
this module is the `journal` feature's `modules` entry. Every write goes
through `app/services/journal.py`, the one writer of `reading_entries`.

**The fragment** is `fragments/journal_timeline.html`, rooted at
`#journal-section`. Its list, `#journal-timeline`, refreshes on its own; the
entry form sits after it, outside what refreshes, so a status change never
discards a drafted note (plan R10). With no read there is no form, and the
whole section refreshes instead (`?part=section`).

**What each write answers** (G145, G54):

- create re-renders the whole section: a fresh form on success; on a
  refusal the reader can correct (plan R5, or no read to attach to, codex-R8)
  the typed values come back with an inline `journal-error`, status 200;
- edit and delete re-render only `#journal-timeline`, so a note drafted in
  the form below is not lost by saving or deleting another entry; an edit's
  refusal re-opens that entry's edit form with its typed values;
- create with `view=home` (the Home strip's dialog, plan R9) answers 200
  either way: a refusal is the sentence alone, into the dialog's error slot;
  a save is an empty slot, the card's progress line out of band, and a
  `journal-saved` event, naming the item, that closes the dialog when it is
  still that item's (codex-D4);
- an unseen item or an unknown entry answers 404 with an error toast, since
  htmx swaps no 4xx body.

**The read's delete button** in the status section names its entry count
(`fragments/reading_status.html`). A create or delete changes that count, so
it answers the button again out of band (codex-R1); only the button, never
the status section, which holds the read-edit forms.

**Order of checks** (G18, codex-R13): `BEGIN IMMEDIATE`, then the live-user
check, so a reader deleted since auth answers `UserGone` (the expired-session
answer) before any "not found" or "start it first"; then the signed-in
person's membership (`membership.actor_is_member`), whose loss answers as an
unseen item; then the item or entry gate; then `reading.entry_read`, resolved at submit time (plan R3).

**`GET /journal`** (plan R8) lists the signed-in reader's entries across every
item, 30 to a page, in the reader's own scope (G187): `journal.recent` reads
only the live views, so another reader's entries and a trashed item's never
reach it. `kind` and `page` are read leniently; Previous and Next are links
that keep `kind`.
"""

import json
from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from markupsafe import escape

from app import household, i18n, live_user
from app.auth import require_role
from app.database import get_db
from app.features import require_feature
from app.routers import items_common
from app.row_ids import FormInt, RowId
from app.services import journal, membership, reading

router = APIRouter()

PAGE_SIZE = 30

_ITEM_SQL = "SELECT id, media_type, page_count, duration_mins FROM items_live WHERE id = ?"


def _refusal(message: str, status_code: int) -> HTMLResponse:
    """A 4xx htmx will not swap, so the error toast is the visible channel (G145)."""
    resp = HTMLResponse(message, status_code=status_code)
    resp.headers["HX-Trigger"] = items_common._toast_header(message, "error")
    return resp


def context(db, item) -> dict:
    """What `fragments/journal_timeline.html` reads beside `item`: the
    timeline, the units the item offers, and today's date for the form's
    default. `pages.item_detail` renders the fragment from the same keys."""
    return {
        "journal": journal.timeline(db, item["id"]),
        "journal_units": journal.offered_units(item),
        "now_date": date.today().isoformat(),
    }


def _render(request: Request, db, item, *, part: str = "section", message: str | None = None,
            form: dict | None = None, error: dict | None = None, read_id: int | None = None):
    """The fragment: the whole section, or only the list (`part="list"`).

    `form` is the create form's typed values, kept on a refusal; `error` is
    `{"target": "new" | entry_id, "message": ...}`, and for an edit also the
    typed values. `read_id` names the read whose delete button is answered
    out of band, with its new entry count (codex-R1)."""
    ctx = {"item": item, "part": part, "journal_form": form, "journal_error": error,
           **context(db, item)}
    if read_id is not None:
        ctx["oob_read"] = next(
            (r for r in reading.history(db, item["id"])["reads"] if r["id"] == read_id), None)
    resp = request.app.state.templates.TemplateResponse(
        request, "fragments/journal_timeline.html", ctx)
    if message:
        resp.headers["HX-Trigger"] = items_common._toast_header(message)
    return resp


def _home_refusal(message: str) -> HTMLResponse:
    """The home dialog's correctable refusal: 200, the sentence alone, swapped
    into the dialog's error slot, so the dialog stays open with what was typed
    (R9, G145)."""
    return HTMLResponse(str(escape(message)))


def _home_saved(request: Request, db, item_id: int):
    """The home dialog's save: an empty error slot, the card's progress line
    out of band, and `journal-saved`, on which the dialog closes (R9). The
    event's detail names the item, so a save that lands after the dialog was
    reopened for another card leaves that draft open (codex-D4)."""
    progress = journal.latest_progress(db, [item_id]).get(item_id)
    resp = request.app.state.templates.TemplateResponse(
        request, "fragments/home_progress.html",
        {"item": {"id": item_id, "progress": progress}, "oob": True})
    trigger = json.loads(items_common._toast_header(i18n.gettext("Entry saved")))
    trigger["journal-saved"] = {"itemId": str(item_id)}
    resp.headers["HX-Trigger"] = json.dumps(trigger)
    return resp


def _live_user(db) -> int:
    """The write lock, then the reader re-checked under it (G18, G209,
    codex-R13). Raises `UserGone`, which answers as an expired session."""
    db.execute("BEGIN IMMEDIATE")
    user_id = household.scope_user(db)
    live_user.require_live_user(db, user_id)
    return user_id


@router.get("/api/items/{item_id}/journal")
async def timeline(request: Request, item_id: RowId, part: str = "list",
                   _=Depends(require_role("viewer")), __=Depends(require_feature("journal"))):
    """The timeline, refreshed: `?part=list` (the default) or `?part=section`.
    A plain 404 for an unseen item: a refresh that cannot swap is harmless."""
    with get_db() as db:
        item = db.execute(_ITEM_SQL, (item_id,)).fetchone()
        if item is None:
            return HTMLResponse(i18n.gettext("Not found"), status_code=404)
        return _render(request, db, item, part="section" if part == "section" else "list")


@router.post("/api/journal/entries")
async def create_entry(request: Request, item_id: FormInt, entered_on: str = Form(""),
                       progress: str = Form(""), progress_unit: str = Form(""),
                       kind: str = Form(""), body: str = Form(""), quote_ref: str = Form(""),
                       view: str = Form("item"),
                       _=Depends(require_role("viewer")), __=Depends(require_feature("journal"))):
    """Add an entry to the item's read (plan R3). `item_id` is a form field,
    so one static form serves the home strip too (plan R2); `view` picks the
    answer: `item` the timeline section, `home` the strip dialog's (R9)."""
    if view not in ("item", "home"):
        return _refusal(i18n.gettext("Invalid request"), 400)
    typed = {"entered_on": entered_on, "progress": progress, "progress_unit": progress_unit,
             "kind": kind, "body": body, "quote_ref": quote_ref}
    with get_db() as db:
        user_id = _live_user(db)
        item = (db.execute(_ITEM_SQL, (item_id,)).fetchone()
                if membership.actor_is_member(db) else None)
        if item is None:
            db.rollback()
            return _refusal(i18n.gettext("Not found"), 404)
        read_id = reading.entry_read(db, user_id, item_id)
        entry_id = None
        if read_id is None:
            message = i18n.gettext("Start it first: there is no read to add this to")
        else:
            fields, message = journal.validate(
                journal.offered_units(item), entered_on, progress, progress_unit, kind,
                body, quote_ref, today=date.today())
            if fields is not None:
                entry_id = journal.create(db, user_id, read_id, fields)
                if entry_id is None:
                    message = i18n.gettext("Start it first: there is no read to add this to")
        if entry_id is None:
            db.rollback()
            if view == "home":
                return _home_refusal(message)
            # The form comes back with what was typed (codex-R8), never the
            # no-read placeholder that would discard it.
            return _render(request, db, item, form=typed,
                           error={"target": "new", "message": message})
        if view == "home":
            return _home_saved(request, db, item["id"])
        return _render(request, db, item, message=i18n.gettext("Entry saved"), read_id=read_id)


@router.post("/api/journal/entries/{entry_id}")
async def edit_entry(request: Request, entry_id: RowId, entered_on: str = Form(""),
                     progress: str = Form(""), progress_unit: str = Form(""),
                     kind: str = Form(""), body: str = Form(""), quote_ref: str = Form(""),
                     _=Depends(require_role("viewer")), __=Depends(require_feature("journal"))):
    """Edit one entry. Its read does not change; its unit is kept even when
    the item no longer offers it (plan R5)."""
    with get_db() as db:
        user_id = _live_user(db)
        entry = journal.own_entry(db, entry_id) if membership.actor_is_member(db) else None
        item = db.execute(_ITEM_SQL, (entry["item_id"],)).fetchone() if entry else None
        if item is None:
            db.rollback()
            return _refusal(i18n.gettext("Not found"), 404)
        fields, message = journal.validate(
            journal.offered_units(item), entered_on, progress, progress_unit, kind,
            body, quote_ref, today=date.today(), keep_unit=entry["progress_unit"])
        if fields is None:
            db.rollback()
            return _render(request, db, item, part="list", error={
                "target": entry_id, "message": message, "entered_on": entered_on,
                "progress": progress, "progress_unit": progress_unit, "kind": kind,
                "body": body, "quote_ref": quote_ref})
        journal.edit(db, user_id, entry_id, fields)
        return _render(request, db, item, part="list", message=i18n.gettext("Entry updated"))


@router.post("/api/journal/entries/{entry_id}/delete")
async def delete_entry(request: Request, entry_id: RowId,
                       _=Depends(require_role("viewer")), __=Depends(require_feature("journal"))):
    """Delete one entry."""
    with get_db() as db:
        user_id = _live_user(db)
        entry = journal.own_entry(db, entry_id) if membership.actor_is_member(db) else None
        item = db.execute(_ITEM_SQL, (entry["item_id"],)).fetchone() if entry else None
        if item is None:
            db.rollback()
            return _refusal(i18n.gettext("Not found"), 404)
        journal.delete(db, user_id, entry_id)
        return _render(request, db, item, part="list", message=i18n.gettext("Entry deleted"),
                       read_id=entry["read_id"])


def _page_number(raw: str) -> int:
    """`?page=` read leniently (R8): anything but a positive whole number is 1.
    The digits are bounded before `int()`, which raises past 4,300 of them
    (codex-D3)."""
    raw = raw.strip()
    digits = raw.lstrip("0")
    return int(digits) if raw.isascii() and raw.isdigit() and 0 < len(digits) <= 9 else 1


def _page_url(kind: str | None, page: int) -> str:
    query = [f"kind={kind}"] if kind else []
    if page > 1:
        query.append(f"page={page}")
    return "/journal" + ("?" + "&".join(query) if query else "")


@router.get("/journal")
async def journal_page(request: Request, kind: str = "", page: str = "1",
                       _=Depends(require_role("viewer")), __=Depends(require_feature("journal"))):
    """Every entry the reader has written, newest first (plan R8)."""
    kind = kind if kind in journal.KINDS else ""
    number = _page_number(page)
    with get_db() as db:
        rows, has_next = journal.recent(db, kind=kind or None, page=number, size=PAGE_SIZE)
        if number > 1 and not rows:
            # Past the end reads as the first page (R8), links and all.
            number = 1
            rows, has_next = journal.recent(db, kind=kind or None, page=1,
                                            size=PAGE_SIZE)
    return request.app.state.templates.TemplateResponse(request, "journal.html", {
        "entries": rows,
        "kind": kind,
        "page": number,
        "prev_url": _page_url(kind or None, number - 1) if number > 1 else None,
        "next_url": _page_url(kind or None, number + 1) if has_next else None,
        "filters": [("", i18n.gettext("All")), ("note", i18n.gettext("Notes")),
                    ("quote", i18n.gettext("Quotes"))],
        "filter_urls": {k: _page_url(k or None, 1) for k in ("", "note", "quote")},
    })
