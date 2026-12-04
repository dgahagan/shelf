"""Notifications for borrow requests (row 15, slice 2).

A new request tells the item's library (`notify.notify_targets`); a decision
tells the requester at their own saved URL only. The server-wide URL is never
used for a decision, and a duplicate request or a cancel sends nothing.

`plan` reads who gets what on a connection of its own, opened after the write
transaction has closed (G3: no `user_settings` read under a write lock; G112:
a second connection inside the transaction would read pre-commit state). The
route runs `send` as the redirect's background task, so a slow or dead URL
never delays the response. Every send goes through `notify.send_notification`,
which encodes a non-ASCII title for `X-Title` (G192) and logs only scheme and
host (G76). Nothing here logs a URL, and a failure logs the exception type.

A decline that nobody clicked, because hiding an item declined its pending
requests (`borrow_requests.decline_pending_for_items`), reaches `dispatch`
from the hiding transaction's commit. Inside a request it joins that
response's background tasks (`collect_response_tasks`, an app-wide
dependency); with no request, as in a sync, it is sent from a short-lived
thread. Either way it is best-effort and never fails the hiding write.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from contextvars import ContextVar

from fastapi import BackgroundTasks

from app import household, i18n
from app.database import get_db
from app.services import borrow_requests as br
from app.services import notify, user_settings

logger = logging.getLogger(__name__)

Message = tuple[str, str, str, str]  # url, format, title, body



class _ResponseTasks:
    """One request's background tasks, and whether they can still take more.

    `open` goes False when the tasks start to run, so a decline made after
    that, by a task the request spawned (it runs in a copy of the request's
    context, so it still finds this object), is sent from a thread instead of
    being added to a list nobody will run again.
    """

    def __init__(self, tasks: BackgroundTasks):
        self.tasks = tasks
        self.open = True

    async def close(self) -> None:
        self.open = False


#: The current request's background tasks, set by `collect_response_tasks`.
_response_tasks: ContextVar[_ResponseTasks | None] = ContextVar(
    "borrow_notify_response_tasks", default=None
)


def _title(db, hid: int, what: str) -> str:
    label = notify.library_label(db, hid)
    return f"Shelf · {label}: {what}" if label else f"Shelf: {what}"


def _requester_target(db, requester_id: int, hid: int) -> tuple[str, str] | None:
    """The requester's own URL, only while they still belong to the request's
    library `hid` and are an owner or member somewhere. A departed requester's
    stale request is cleared silently (gemini-F2)."""
    if not db.execute(
        "SELECT 1 FROM household_members WHERE user_id = ? AND household_id = ?",
        (requester_id, hid),
    ).fetchone():
        return None
    row = db.execute(
        "SELECT 1 FROM household_members WHERE user_id = ? "
        "AND role IN ('owner', 'member') LIMIT 1",
        (requester_id,),
    ).fetchone()
    if not row:
        return None
    url = (user_settings.get(db, requester_id, "notify_url") or "").strip()
    if not url:
        return None
    return url, user_settings.get(db, requester_id, "notify_format") or "ntfy"


def plan(result: br.Result) -> list[Message]:
    """The messages `result` calls for, read after the write has committed."""
    info = result.info
    if result.code == br.REQUESTED:
        if not info.get("new"):
            return []
        kind = "request"
    elif result.code == br.APPROVED:
        kind = "approved"
    elif result.code == br.DECLINED:
        kind = "declined"
    else:
        return []
    hid = info["household_id"]
    item = info.get("item_title") or "an item"
    # The hidden-decline count reads `borrow_requests_live`, so that one case
    # opens in the request's library; every other read here is by id.
    scope = hid if info.get("hidden") else None
    with household.household_scope(scope), household.user_scope(None), get_db() as db:
        if kind == "request":
            title = _title(db, hid, "borrow request")
            body = f"{item} — requested by {info['requester_name']}"
            return [(url, fmt, title, body) for url, fmt in notify.notify_targets(db, hid)]
        target = _requester_target(db, info["requester_id"], hid)
        if target is None:
            return []
        if kind == "approved":
            due = info.get("due_date")
            body = f"{item} — approved, due {due}" if due else f"{item} — approved, no due date"
        elif info.get("hidden"):
            body = _hidden_body(db, info)
            if body is None:
                return []
        else:
            reply = info.get("reply")
            body = f"{item} — declined: {reply}" if reply else f"{item} — declined"
        title = _title(db, hid, f"borrow request {kind}")
    return [(target[0], target[1], title, body)]


def _hidden_body(db, info: dict) -> str | None:
    """The body for one requester's declines from one hide, or None.

    Counts only the requests still declined, in one query: `after_commit`
    drops its callbacks on `rollback()`, not on a `ROLLBACK TO SAVEPOINT`, so
    a hide undone by a savepoint (the archive import's per-record one) would
    otherwise announce declines that never landed. One request keeps the
    generic text; more say how many, in the requester's language.
    """
    ids = info.get("request_ids") or [info["request_id"]]
    n = db.execute(
        "SELECT COUNT(*) FROM borrow_requests_live WHERE status = 'declined' "
        "AND id IN (SELECT value FROM json_each(?))",
        (json.dumps(ids),),
    ).fetchone()[0]
    if n == 0:
        return None
    if n == 1:
        return "an item — declined"
    row = db.execute("SELECT language FROM users WHERE id = ?", (info["requester_id"],)).fetchone()
    lang = i18n.resolve(row["language"] if row else None, None) if i18n.enabled() else i18n.DEFAULT
    token = i18n.current_locale.set(lang)
    try:
        return i18n.ngettext("%(num)d request declined", "%(num)d requests declined", n) % {"num": n}
    finally:
        i18n.current_locale.reset(token)


async def send(result: br.Result) -> None:
    """Send what `plan` returns. Never raises; one failed target does not stop the next."""
    try:
        messages = plan(result)
    except Exception as e:
        logger.warning("Borrow-request notification targets unreadable: %s", type(e).__name__)
        return
    for url, fmt, title, body in messages:
        try:
            await notify.send_notification(url, title, body, fmt)
        except Exception as e:
            logger.warning("Borrow-request notification failed: %s", type(e).__name__)


async def collect_response_tasks(background_tasks: BackgroundTasks) -> None:
    """App-wide dependency: remember this request's background tasks.

    FastAPI attaches the same `BackgroundTasks` to the response a route
    returns, unless the route set a `background` of its own. `dispatch`
    adds to it, so a decline made while serving the request is sent after the
    response, the way a clicked decline is. `async` on purpose: an `async`
    dependency runs in the request's own context, so the endpoint sees the
    value it sets. Its first task closes the box (`_ResponseTasks`), so
    anything dispatched once they have started goes to a thread.
    """
    box = _ResponseTasks(background_tasks)
    background_tasks.add_task(box.close)
    _response_tasks.set(box)


def _coalesce(results: list[br.Result]) -> list[br.Result]:
    """One result per (library, requester), each request once.

    A bulk hide can decline a thousand of one person's requests; they get one
    message saying how many, not a thousand identical ones.
    """
    groups: dict[tuple[int, int], dict[int, br.Result]] = {}
    for result in results:
        info = result.info
        groups.setdefault((info["household_id"], info["requester_id"]), {})[
            info["request_id"]] = result
    merged = []
    for by_id in groups.values():
        first = next(iter(by_id.values()))
        merged.append(br.Result(first.code, {**first.info, "request_ids": sorted(by_id)}))
    return merged


def dispatch(results: list[br.Result]) -> None:
    """Send hidden-item `results` once the response has gone, or now when
    there is none, as one message per requester and library."""
    results = _coalesce(results)
    box = _response_tasks.get()
    if box is not None and box.open:
        for result in results:
            box.tasks.add_task(send, result)
        return
    threading.Thread(
        target=_send_now, args=(list(results),), name="borrow-notify", daemon=True
    ).start()


def _send_now(results: list[br.Result]) -> None:
    async def run():
        for result in results:
            await send(result)

    asyncio.run(run())
