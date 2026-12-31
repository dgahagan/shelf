"""A reader's own reads of an item: add a past read, edit a read's dates,
delete a read (reading life, part 3a, T6), and record one finish for several
people (`app/services/finish_together.py`).

Split out of `app/routers/items.py`, which sits at its size cap, in the
shape of `items_rating.py`. A read is personal, so a viewer manages their
own. Every write goes through `app/services/reading.py`, the one writer of
`user_reads`; the summary is then written back through `update_item_fields`,
whose reconcile hook is a no-op on a summary its latest read already
projects to (R3 step 0, G96).

Each route answers `fragments/reading_status.html`. A date the reader can
correct answers 200 with an inline `read-error` inside the history, opened,
with the dates they typed kept (G145, codex-R11). An unseen item or an
unknown read answers 404 with an error toast, since htmx swaps no 4xx body.
"""

import json
import re
from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from app import household, i18n
from app.auth import require_role
from app.config import READ_LABELS, status_labels
from app.database import get_db
from app.routers import items_common
from app.row_ids import RowId
from app.services import finish_together, guardians, journal, membership, reading
from app.services.item_write import update_item_fields

router = APIRouter(prefix="/api")

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _refusal(message: str, status_code: int) -> HTMLResponse:
    """A 4xx htmx will not swap, so the error toast is the visible channel (G145)."""
    resp = HTMLResponse(message, status_code=status_code)
    resp.headers["HX-Trigger"] = items_common._toast_header(message, "error")
    return resp


def _dates(started: str, ended: str, stored: tuple[str | None, str | None] = (None, None)
           ) -> tuple[str | None, str | None, str | None]:
    """`(started, ended, error)`: each date `YYYY-MM-DD` or empty (None), and
    a start no later than the end, and an end that has come. `error` is the reader's sentence, or None.

    `stored` is the read's own `(started_at, ended_at)`. A value equal to the
    stored one passes unchanged, so a month- or year-precise date that came
    from Hardcover survives saving the other date (codex-R3)."""
    values = []
    for raw, kept in zip((started.strip(), ended.strip()), stored):
        if not raw:
            values.append(None)
            continue
        if kept and raw == kept:
            values.append(raw)
            continue
        try:
            if not _DATE.fullmatch(raw):
                raise ValueError(raw)
            date.fromisoformat(raw)
        except ValueError:
            return None, None, i18n.gettext("Enter dates as YYYY-MM-DD")
        values.append(raw)
    start, end = values
    if reading.start_after_end(start, end):
        return None, None, i18n.gettext("The start date is after the end date")
    if end != stored[1] and reading.in_future(end):
        return None, None, i18n.gettext("The date cannot be in the future")
    return start, end, None


def _render(request: Request, db, item_id: int, *, message: str | None = None,
            error: dict | None = None, focus_after_delete: bool = False,
            stale_delete: int | None = None, history_open: bool = True,
            finish: dict | None = None):
    """The reading-status fragment, with the history open (codex-R11) and,
    for a refusal the reader can correct, the error and their typed dates.
    `focus_after_delete` marks the surviving summary `autofocus`, so keyboard
    focus has somewhere to land once the deleted read's button is gone (G188).
    `stale_delete` names a read whose delete was refused because its entry
    count changed since the confirm was drawn (codex-D1): its row says so and
    its Delete button, carrying the fresh count, takes focus.
    `finish` is laid over the **Record a finish** panel, when there is one:
    what was sent, and what is wrong with it."""
    item = db.execute(
        "SELECT i.*, l.name as location_name FROM items_live i "
        "LEFT JOIN locations_live l ON i.location_id = l.id WHERE i.id = ?",
        (item_id,),
    ).fetchone()
    if item is None:  # gone since the finish was recorded; the others hold the lock
        return _refusal(i18n.gettext("Not found"), 404)
    panel = finish_together.panel(db, item)
    if panel and finish:
        panel.update(finish)
        if "ticked" in finish:
            for person in panel["people"]:
                person["ticked"] = person["id"] in finish["ticked"]
    context = {
        "item": item,
        "reading_history": reading.history(db, item_id),
        "history_open": history_open,
        "finish_panel": panel,
        "read_error": error,
        "focus_after_delete": focus_after_delete,
        "stale_delete": stale_delete,
    }
    resp = request.app.state.templates.TemplateResponse(
        request, "fragments/reading_status.html", context)
    if message:
        resp.headers["HX-Trigger"] = items_common._toast_header(message, events=("reads-changed",))
    return resp


def _project(db, user_id: int, item_id: int, before) -> None:
    """Write the summary back when the latest read changed and the summary no
    longer projects it (codex-R5: never from a cleared or want-to-read one).
    Read after the change, so an edited end date that moves another read to
    the top projects that read."""
    if reading.latest(db, user_id, item_id) == before:
        return
    summary = reading.projected_summary(db, user_id, item_id)
    if summary is not None:
        # A write-back from an existing read, not a transition (codex-B2).
        with reading.writing_back():
            update_item_fields(db, item_id, summary)


@router.post("/items/{item_id}/reads")
async def add_read(request: Request, item_id: RowId, started: str = Form(""),
                   ended: str = Form(""), _=Depends(require_role("viewer"))):
    """Add a past read: a closed `finished` read with the given dates."""
    with get_db() as db:
        # The write lock first (G18), then the membership, then the visibility gate.
        db.execute("BEGIN IMMEDIATE")
        item = membership.actor_is_member(db) and db.execute(
            "SELECT media_type FROM items_live WHERE id = ?", (item_id,)).fetchone()
        if not item:
            db.rollback()
            return _refusal(i18n.gettext("Not found"), 404)
        start, end, error = _dates(started, ended)
        if not error and end is None:
            # An undated read would sort by when it was added and become the
            # latest closed read, moving a read book's summary dates to it.
            error = (i18n.gettext("A past read needs an end date")
                     if status_labels(item["media_type"]) is READ_LABELS
                     else i18n.gettext("Enter the date it ended"))
        if error:
            db.rollback()
            return _render(request, db, item_id, error={
                "target": "add", "message": error, "started": started, "ended": ended})
        user_id = household.scope_user(db)
        before = reading.latest(db, user_id, item_id)
        reading.add_read(db, user_id, item_id, start, end)
        _project(db, user_id, item_id, before)
        return _render(request, db, item_id, message=(
            i18n.gettext("Read added") if status_labels(item["media_type"]) is READ_LABELS
            else i18n.gettext("Added to the history")))


@router.post("/items/{item_id}/reads/{read_id}")
async def edit_read(request: Request, item_id: RowId, read_id: RowId,
                    started: str = Form(""), ended: str = Form(""),
                    _=Depends(require_role("viewer"))):
    """Edit one read's dates. An open read takes no end date."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not membership.actor_is_member(db) or not db.execute(
                "SELECT id FROM items_live WHERE id = ?", (item_id,)).fetchone():
            db.rollback()
            return _refusal(i18n.gettext("Not found"), 404)
        user_id = household.scope_user(db)
        own = db.execute("SELECT started_at, ended_at FROM user_reads_live WHERE id = ? AND item_id = ?",
                         (read_id, item_id)).fetchone()
        start, end, error = _dates(started, ended, (own["started_at"], own["ended_at"]) if own else (None, None))
        before = None
        if not error:
            before = reading.latest(db, user_id, item_id)
            try:
                done = reading.edit_read(db, user_id, item_id, read_id, start, end)
            except reading.OpenReadEnd:
                error = i18n.gettext("A read in progress has no end date")
            else:
                if done is None:
                    db.rollback()
                    return _refusal(i18n.gettext("Not found"), 404)
        if error:
            db.rollback()
            # An unknown read is a 404 even when its dates were bad too.
            if not reading.owns_read(db, item_id, read_id):
                return _refusal(i18n.gettext("Not found"), 404)
            return _render(request, db, item_id, error={
                "target": read_id, "message": error, "started": started, "ended": ended})
        _project(db, user_id, item_id, before)
        return _render(request, db, item_id, message=i18n.gettext("Read updated"))


@router.post("/items/{item_id}/reads/{read_id}/delete")
async def delete_read(request: Request, item_id: RowId, read_id: RowId,
                      entries: str = Form(""), _=Depends(require_role("viewer"))):
    """Delete one read; the summary follows when it was the latest.

    Its journal entries cascade, and the confirmation that named their count
    is the only guard (design § 7), so `entries` is the count the reader
    confirmed, absent meaning none. It is compared, as text, to the live
    count under the write lock (codex-D1): an entry saved in another tab
    since the confirm was drawn deletes nothing and answers the section again
    at 200, with the fresh count and a sentence saying why."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not membership.actor_is_member(db) or not db.execute(
                "SELECT id FROM items_live WHERE id = ?", (item_id,)).fetchone():
            db.rollback()
            return _refusal(i18n.gettext("Not found"), 404)
        user_id = household.scope_user(db)
        if (reading.owns_read(db, item_id, read_id)
                and (entries.strip() or "0") != str(journal.entry_count(db, read_id))):
            db.rollback()
            return _render(request, db, item_id, stale_delete=read_id)
        before = reading.latest(db, user_id, item_id)
        if reading.delete_read(db, user_id, item_id, read_id) is None:
            db.rollback()
            return _refusal(i18n.gettext("Not found"), 404)
        _project(db, user_id, item_id, before)
        return _render(request, db, item_id, message=i18n.gettext("Read deleted"),
                       focus_after_delete=True)


def _finish_error(who: list[str], ended: str, how: str, key: str) -> tuple[str, str] | None:
    """What is wrong with a sent finish, as `(field, sentence)`, or None."""
    if not finish_together.is_key(key) or how not in ("together", "own"):
        return "form", i18n.gettext("Something was missing from the form. Try again.")
    if not who:
        return "who", i18n.gettext("Tick at least one person")
    if not ended:
        return "ended", i18n.gettext("Enter the date it was finished")
    error = _dates("", ended)[2]
    if error:
        return "ended", error
    return None


def _refuse_finish(request: Request, db, item_id: int, field: str, message: str, sent: dict,
                   *, recorded: list[dict] = (), without_panel: str | None = None):
    """The panel again, open, with the sentence beside `field` and what was
    sent kept. When there is no panel any more (the person's last reader is
    gone), the sentence is an error toast, or nobody would see it (G145);
    `without_panel` is the sentence for that case, where it differs."""
    resp = _render(request, db, item_id, history_open=False,
                   finish={**sent, "open": True, "fix": field, "error": message})
    if resp.status_code != 200:
        return resp
    events = ("reads-changed",) if recorded else ()
    if resp.context["finish_panel"] is None:
        resp.headers["HX-Trigger"] = items_common._toast_header(
            without_panel or message, "error", events=events)
    elif events:
        resp.headers["HX-Trigger"] = json.dumps({event: True for event in events})
    return resp


def _names(people: list[dict]) -> str:
    return ", ".join(person["name"] for person in people)


@router.post("/items/{item_id}/finish")
async def record_finish(request: Request, item_id: RowId, who: list[str] = Form([]),
                        ended: str = Form(""), how: str = Form(""), key: str = Form(""),
                        _=Depends(require_role("viewer"))):
    """Record one finish for the signed-in person and readers they look after.

    `key` names this submission, so sending the same form twice records once.
    A refusal keeps it, so a form that was half recorded is completed by
    sending it again; only a malformed one is replaced. No Hardcover push."""
    ended = ended.strip()
    ids = [guardians.parse_id(value) for value in who]
    sent = {"ticked": set(ids), "ended": ended, "together": how != "own"}
    if finish_together.is_key(key):
        sent["key"] = key
    with get_db() as db:
        # The item before the form, so a hidden or missing one says only that.
        try:
            finish_together.check_item(db, item_id)
        except finish_together.NoSuchBook:
            return _refusal(i18n.gettext("Not found"), 404)
        error = _finish_error(who, ended, how, key)
        if error:
            return _refuse_finish(request, db, item_id, *error, sent)
    try:
        if None in ids:
            raise finish_together.NotYours("an id that is not one")
        # Opens its own connections, so outside the block above (G112).
        result = finish_together.record(item_id, ids, ended, together=how == "together", key=key)
    except finish_together.NoSuchBook:
        return _refusal(i18n.gettext("Not found"), 404)
    except finish_together.NotYours as exc:
        if exc.recorded:
            names = _names(exc.recorded)
            message = i18n.gettext(
                "Already recorded for %(names)s. The people you can record for have changed. "
                "Leave %(names)s ticked and send it again to fill in the rest. "
                "Nobody is recorded twice.") % {"names": names}
            without_panel = i18n.gettext(
                "Recorded for %(names)s. You can no longer record for anyone else."
            ) % {"names": names}
        else:
            message = i18n.gettext("The people you can record for have changed. "
                                   "Check who is ticked and send it again.")
            without_panel = i18n.gettext(
                "Nothing was recorded. You can no longer record for anyone else.")
        with get_db() as db:
            return _refuse_finish(request, db, item_id, "who", message, sent,
                                  recorded=exc.recorded, without_panel=without_panel)
    with get_db() as db:
        # The history opens on the new read, when the person shown has one.
        shown = household.scope_user(db)
        resp = _render(request, db, item_id, finish={"focus": True},
                       history_open=any(p["id"] == shown for p in result.recorded))
    if resp.status_code == 200:
        resp.headers["HX-Trigger"] = (
            items_common._toast_header(
                i18n.gettext("Finish recorded for %(names)s") % {"names": _names(result.recorded)},
                events=("reads-changed",))
            if result.recorded else items_common._toast_header(i18n.gettext("Already recorded")))
    return resp
