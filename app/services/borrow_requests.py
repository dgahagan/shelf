"""Borrow requests: a viewer asks, the library approves or declines.

A viewer of a library asks to borrow one of its items; an owner or member
approves (which records the loan) or declines; the requester may cancel while
the request is pending. This module holds those four writes, and a fifth
that no person asks for: `decline_pending_for_items` declines what is still
pending on an item that has just been hidden (trashed or made private). Each
answers a `Result` whose `code` is a short machine word and never user-facing
text: the route maps it to a redirect and the template holds the copy (G58).

The rules every function keeps:

- **One transaction, closed before return.** The writes on the caller's
  connection begin with `BEGIN IMMEDIATE` (G18), so every guard reads under the
  write lock it acts under. On success the function commits; on a refusal it
  rolls back. Either way the lock is released when it returns, so the caller
  may log at once (G3). Nothing here logs inside a transaction: the one log
  call, in `_dispatch`, runs after the commit has released the lock.
- **Every read goes through a `*_live` view**, and every write to
  `borrow_requests` or `borrowers` names `household_id` or carries the scope
  predicate (G105, `make check-deleted`).
- **A borrower row is linked to an account only by being inserted linked.**
  `approve` reuses the requester's linked row or inserts a new one; it never
  re-points a row that already exists, so a plain-named borrower never becomes
  somebody's account (design fork 4).
- **What a notification needs is read inside the transaction** and returned in
  `Result.info`, so the route sends after the commit without reopening the row.
"""

from __future__ import annotations

import functools
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta

from app import household, live_user
from app.database import after_commit, commit_hook_pending, get_db
from app.services import cross_library, membership

logger = logging.getLogger(__name__)

#: Notes and replies are cut to this many characters after `strip()`.
MAX_TEXT = 500

# Result codes. A route maps each to a status or a `?notice=` value, so they
# are URL-safe words.
REQUESTED = "requested"
APPROVED = "approved"
DECLINED = "declined"
CANCELLED = "cancelled"
NOT_FOUND = "not_found"
FORBIDDEN = "forbidden"
UNAVAILABLE = "unavailable"
NOT_PENDING = "not_pending"
OWN_REQUEST = "own_request"
ITEM_GONE = "item_gone"
PRIVATE = "private"
NOT_OWNED = "not_owned"
ON_LOAN = "on_loan"
NOT_MEMBER = "not_member"
BAD_DUE_DATE = "bad_due_date"


@dataclass(frozen=True)
class Result:
    """What a write did. `ok` is true for the success code only.

    `info` carries the fields a notification needs, read inside the
    transaction: `request_id`, `household_id`, `item_id`, `item_title`,
    `requester_id`, `requester_name`, plus `note` (create), `due_date`
    (approve), `reply` (decline) and `new` (create: false when the request
    already existed). Empty on a refusal.
    """

    code: str
    info: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.code in (REQUESTED, APPROVED, DECLINED, CANCELLED)


def _bounded(text: str | None) -> str | None:
    """Strip, cut to `MAX_TEXT`, and turn an empty string into NULL."""
    text = (text or "").strip()[:MAX_TEXT]
    return text or None


def _refuse(db, code: str) -> Result:
    # Roll back before returning: the caller may log the refusal, and a log
    # record written while this connection holds the write lock waits out the
    # busy timeout and is dropped (G3).
    db.rollback()
    return Result(code)


def _display_name(db, user_id: int) -> str:
    row = db.execute(
        "SELECT username, display_name FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if row is None:
        return ""
    return (row["display_name"] or "").strip() or row["username"]


def _open_loan(db, item_id: int):
    return db.execute(
        "SELECT id FROM checkouts_live WHERE item_id = ? AND checked_in IS NULL",
        (item_id,),
    ).fetchone()


def create(db, user: dict, item_id: int, note: str | None) -> Result:
    """Ask to borrow `item_id` from the active library, as `user`.

    `db` is the request's own connection, scoped to the active library and to
    `user`. Codes, in the order they are tested: `not_found` (the item is not
    in `items_live`: missing, trashed, another library's, or private, since a
    viewer's connection does not see private items), `forbidden` (the user's
    role here is not `viewer`), `unavailable` (a wishlist row, or on loan),
    then `requested`. The item is looked up before the role so an owner or
    member gets 403 only for an item that exists (decision 2).

    A second ask while one is pending writes nothing and answers `requested`
    with `info["new"]` false.
    """
    db.execute("BEGIN IMMEDIATE")
    # The requester is named in `requester_id`. An account deleted since auth
    # answers as an expired session (`UserGone`), not as the 403 its lost
    # membership would give below.
    live_user.require_live_user(db, user["id"])
    item = db.execute(
        "SELECT id, title, owned FROM items_live WHERE id = ?", (item_id,)
    ).fetchone()
    if item is None:
        return _refuse(db, NOT_FOUND)
    hid = household.scope_id(db)
    if membership.role_of(db, hid, user["id"]) != "viewer":
        return _refuse(db, FORBIDDEN)
    if not item["owned"] or _open_loan(db, item_id) is not None:
        return _refuse(db, UNAVAILABLE)

    note = _bounded(note)
    info = {
        "household_id": hid,
        "item_id": item_id,
        "item_title": item["title"],
        "requester_id": user["id"],
        "requester_name": _display_name(db, user["id"]),
        "note": note,
    }
    existing = db.execute(
        "SELECT id FROM borrow_requests_live "
        "WHERE item_id = ? AND requester_id = ? AND status = 'pending'",
        (item_id, user["id"]),
    ).fetchone()
    if existing is not None:
        db.rollback()
        return Result(REQUESTED, {**info, "request_id": existing["id"], "new": False})
    try:
        request_id = db.execute(
            "INSERT INTO borrow_requests (household_id, item_id, requester_id, note) "
            "VALUES (?, ?, ?, ?)",
            (hid, item_id, user["id"], note),
        ).lastrowid
    except sqlite3.IntegrityError as exc:
        # The partial pending key: unreachable under the lock above, kept so a
        # double tap can never answer 500. Any other constraint propagates.
        if "UNIQUE" not in str(exc):
            raise
        db.rollback()
        return Result(REQUESTED, {**info, "request_id": None, "new": False})
    db.commit()
    return Result(REQUESTED, {**info, "request_id": request_id, "new": True})


def _pending_request(db, request_id: int):
    """The request through the scoped view, as `(row, refusal code or None)`."""
    row = db.execute(
        "SELECT id, item_id, requester_id, status, note FROM borrow_requests_live WHERE id = ?",
        (request_id,),
    ).fetchone()
    if row is None:
        return None, NOT_FOUND
    if row["status"] != "pending":
        return row, NOT_PENDING
    return row, None


def _borrower_for(db, hid: int, user_id: int) -> int:
    """The library's borrower row for this account, inserted if there is none.

    Reuses the lowest-id row already linked to the account. Otherwise inserts
    a new row, linked at insertion, named after the account's display name.
    When any borrower here already has that name, compared without case, the
    new row takes the first free suffix: `Sam (2)`, `Sam (3)` (decision 6).
    An existing row is never re-pointed at an account (design fork 4).
    """
    linked = db.execute(
        "SELECT id FROM borrowers_live WHERE user_id = ? ORDER BY id LIMIT 1", (user_id,)
    ).fetchone()
    if linked is not None:
        return linked["id"]
    base = _display_name(db, user_id)
    name, n = base, 1
    while db.execute(
        "SELECT 1 FROM borrowers_live WHERE name = ? COLLATE NOCASE", (name,)
    ).fetchone() is not None:
        n += 1
        name = f"{base} ({n})"
    return db.execute(
        "INSERT INTO borrowers (name, household_id, user_id) VALUES (?, ?, ?)",
        (name, hid, user_id),
    ).lastrowid


def approve(db, approver: dict, request_id: int, due_days: int) -> Result:
    """Approve a pending request: record the loan in the same transaction.

    `db` is the approver's connection, scoped to the active library. The loan
    is an ordinary `checkouts` row, `lent_by` the approver, due `due_days`
    from today (`<= 0` is no due date). Codes: `bad_due_date` (out of range,
    before any lock), `not_found`, `not_pending`, `own_request` (the approver
    is the requester, e.g. after a promotion), `item_gone` (trashed),
    `private` (the approver's connection sees private items, so this is its
    own test), `not_owned`, `on_loan`, `not_member` (the requester has left
    this library), then `approved`. Every refusal rolls back and leaves the
    request pending.
    """
    if due_days > 0:
        try:
            due = (date.today() + timedelta(days=due_days)).isoformat()
        except OverflowError:
            return Result(BAD_DUE_DATE)
    else:
        due = None

    db.execute("BEGIN IMMEDIATE")
    req, refusal = _pending_request(db, request_id)
    if refusal:
        return _refuse(db, refusal)
    if req["requester_id"] == approver["id"]:
        return _refuse(db, OWN_REQUEST)
    item = db.execute(
        "SELECT id, title, owned, visibility FROM items_live WHERE id = ?", (req["item_id"],)
    ).fetchone()
    if item is None:
        return _refuse(db, ITEM_GONE)
    if item["visibility"] == "private":
        return _refuse(db, PRIVATE)
    if not item["owned"]:
        return _refuse(db, NOT_OWNED)
    if _open_loan(db, item["id"]) is not None:
        return _refuse(db, ON_LOAN)
    hid = household.scope_id(db)
    if membership.role_of(db, hid, req["requester_id"]) is None:
        return _refuse(db, NOT_MEMBER)

    # The approver is named in `lent_by` and `decided_by`: an account deleted
    # since auth answers as an expired session, not a foreign-key 500.
    live_user.require_live_user(db, approver["id"])
    borrower_id = _borrower_for(db, hid, req["requester_id"])
    checkout_id = db.execute(
        "INSERT INTO checkouts (item_id, borrower_id, due_date, lent_by) VALUES (?, ?, ?, ?)",
        (item["id"], borrower_id, due, approver["id"]),
    ).lastrowid
    db.execute(
        "UPDATE borrow_requests SET status = 'approved', decided_by = ?, "
        "decided_at = datetime('now'), checkout_id = ? "
        "WHERE id = ? AND status = 'pending' "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (approver["id"], checkout_id, request_id),
    )
    info = {
        "request_id": request_id,
        "household_id": hid,
        "item_id": item["id"],
        "item_title": item["title"],
        "requester_id": req["requester_id"],
        "requester_name": _display_name(db, req["requester_id"]),
        "due_date": due,
        "checkout_id": checkout_id,
    }
    db.commit()
    return Result(APPROVED, info)


def decline(db, decider: dict, request_id: int, reply: str | None) -> Result:
    """Decline a pending request, with an optional reply.

    `db` is the decider's connection, scoped to the active library. Codes:
    `not_found`, `not_pending`, then `declined`. The item may since have been
    trashed or made private: a decline still clears the request, and
    `item_title` is then None.
    """
    db.execute("BEGIN IMMEDIATE")
    req, refusal = _pending_request(db, request_id)
    if refusal == NOT_FOUND:
        return _refuse(db, NOT_FOUND)
    reply = _bounded(reply)
    live_user.require_live_user(db, decider["id"])
    cur = db.execute(
        "UPDATE borrow_requests SET status = 'declined', reply = ?, decided_by = ?, "
        "decided_at = datetime('now') "
        "WHERE id = ? AND status = 'pending' "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (reply, decider["id"], request_id),
    )
    if cur.rowcount != 1:
        return _refuse(db, NOT_PENDING)
    # The title goes to the requester, a viewer, so it is read as they would
    # see it: this connection sees private items, and a stale form can decline
    # after the item was renamed and made private (codex-B3). None falls back
    # to the generic text in `borrow_notify.plan`.
    title = db.execute(
        "SELECT title FROM items_live WHERE id = ? AND visibility <> 'private'",
        (req["item_id"],),
    ).fetchone()
    info = {
        "request_id": request_id,
        "household_id": household.scope_id(db),
        "item_id": req["item_id"],
        "item_title": title["title"] if title else None,
        "requester_id": req["requester_id"],
        "requester_name": _display_name(db, req["requester_id"]),
        "reply": reply,
    }
    db.commit()
    return Result(DECLINED, info)


def cancel(user: dict, request_id: int) -> Result:
    """Cancel the user's own pending request, in whichever library holds it.

    **This is the only write this feature makes in a library other than the
    active one.** The holding library is found by reading each of the user's
    memberships through `cross_library.each_library` (authority:
    `user["households"]`); no library id comes from the caller. The write then
    opens its own connection scoped to that library and the user, and its
    guarded `UPDATE` also requires the user to be a member there now, so a
    membership removed after the request resolved changes nothing. The
    requester is recorded as `decided_by`, so a NULL there still means only
    that the decider's account was deleted (G146).

    Opens its own connections: call it with none of the caller's open (G112).
    Codes: `not_found` (no library of the user's holds the user's request),
    `not_pending`, then `cancelled`.
    """

    def holds(db):
        return db.execute(
            "SELECT id FROM borrow_requests_live WHERE id = ? AND requester_id = ?",
            (request_id, user["id"]),
        ).fetchall()

    found = cross_library.each_library(user, holds)
    if not found:
        return Result(NOT_FOUND)
    lib = found[0][0]
    with household.household_scope(lib["id"]), household.user_scope(user["id"]), \
            get_db() as db:
        # `decided_by` names the requester. A user deleted before the lookup
        # above has lost their memberships and requests, so they get
        # `not_found`; this covers one deleted between the lookup and here.
        live_user.require_live_user(db, user["id"])
        cur = db.execute(
            "UPDATE borrow_requests SET status = 'cancelled', decided_by = ?, "
            "decided_at = datetime('now') "
            "WHERE id = ? AND requester_id = ? AND status = 'pending' "
            "AND household_id = (SELECT household_id FROM temp._scope) "
            "AND EXISTS (SELECT 1 FROM household_members "
            "WHERE household_id = (SELECT household_id FROM temp._scope) AND user_id = ?)",
            (user["id"], request_id, user["id"], user["id"]),
        )
        if cur.rowcount != 1:
            db.rollback()
            return Result(NOT_PENDING)
    return Result(CANCELLED, {"request_id": request_id, "household_id": lib["id"]})


#: Ids per statement in `decline_pending_for_items`, under SQLite's variable limit.
_DECLINE_CHUNK = 500


def decline_pending_for_items(db, item_ids) -> list[Result]:
    """Decline every pending request on `item_ids` whose item is now hidden.

    The write half of "hiding an item answers its requests". An item is
    hidden when it is trashed or private: no connection can then act on its
    pending requests (`ACTIONABLE_CONDITION`), and the requester's Borrowing
    page cannot name it. Left pending, such a request is stranded, and it
    reappears as new if the item is shown again. So each transition that
    hides an item calls this in its own transaction: the update funnels in
    `item_write` when they write `visibility = 'private'`, `item_write.trash_item`,
    and `item_merge._reparent_requests` (a request moved onto a kept row that
    is already private).

    The predicate is the item's state, not the caller's intent: a request is
    declined only when no live, non-private item row backs it, the negation
    of `ACTIONABLE_CONDITION`'s `EXISTS`. So a call for an item that is still
    visible writes nothing, and a caller need not know which transition it is.
    `decided_by` is the connection's scope user, the acting person, or NULL
    when there is none (a sync, a boot step). `reply` stays NULL. Restoring or
    showing the item again reopens nothing.

    Runs on the caller's connection and inside its transaction, after the
    write that hid the item. It never logs (G3). It returns one `DECLINED`
    `Result` per request, sorted by id, with `item_title` None, so the
    notification carries only the generic text (G196). Each result is handed
    to `borrow_notify.dispatch` once the transaction commits, and dropped if
    it rolls back. Every call in one transaction joins one hand-off, at most
    once per request (`_Declined`), and `borrow_notify.dispatch` sends one
    notice per requester and library.
    """
    ids = list(dict.fromkeys(int(i) for i in item_ids))
    if ids:
        # `decided_by` names the actor (the signed-in person, never a reader
        # they read as): one deleted since auth answers as an expired session
        # (`UserGone`), and the caller's hiding write rolls back with it. A
        # connection with no user writes NULL.
        actor = household.actor(db)
        if actor is not None:
            live_user.require_live_user(db, actor)
    rows = []
    for start in range(0, len(ids), _DECLINE_CHUNK):
        chunk = ids[start:start + _DECLINE_CHUNK]
        marks = ",".join("?" for _ in chunk)
        rows += db.execute(
            "UPDATE borrow_requests SET status = 'declined', "
            f"decided_by = {household.ACTOR_SQL}, decided_at = datetime('now') "
            f"WHERE item_id IN ({marks}) AND status = 'pending' "
            "AND household_id = (SELECT household_id FROM temp._scope) "
            "AND NOT EXISTS (SELECT 1 FROM items_live i "
            "WHERE i.id = borrow_requests.item_id AND i.visibility <> 'private') "
            "RETURNING id, household_id, item_id, requester_id",
            chunk,
        ).fetchall()
    results = [
        Result(DECLINED, {
            "request_id": row["id"],
            "household_id": row["household_id"],
            "item_id": row["item_id"],
            "item_title": None,
            "requester_id": row["requester_id"],
            "requester_name": _display_name(db, row["requester_id"]),
            "reply": None,
            "hidden": True,
        })
        for row in sorted(rows, key=lambda r: r["id"])
    ]
    if results:
        _gather(db, results)
    return results


class _Declined:
    """One transaction's hidden-item declines, keyed by request id.

    A transaction may call `decline_pending_for_items` more than once (a merge
    tightens a kept row after moving requests onto it), and a decline undone
    by `ROLLBACK TO SAVEPOINT` and made again declines the same request twice
    while `after_commit` keeps the first callback. One gatherer per
    transaction, keyed by id, hands each request to the notifier once.
    """

    def __init__(self):
        self.results: dict[int, Result] = {}

    def flush(self) -> None:
        results, self.results = list(self.results.values()), {}
        _dispatch(results)


def _gather(db, results: list[Result]) -> None:
    gatherer = getattr(db, "_hidden_declines", None)
    if gatherer is None or not commit_hook_pending(db, gatherer.flush):
        # A new transaction: the last gatherer has run, or a rollback dropped
        # it with its results.
        gatherer = _Declined()
        try:
            db._hidden_declines = gatherer
        except AttributeError:
            # A plain sqlite3 connection takes no attribute and has no commit
            # hook, so `after_commit` runs the callback at once anyway.
            after_commit(db, functools.partial(_dispatch, results))
            return
        after_commit(db, gatherer.flush)
    for result in results:
        gatherer.results[result.info["request_id"]] = result


def _dispatch(results: list[Result]) -> None:
    """Hand committed declines to the notifier. Runs inside `commit()`, so it
    must never raise: a notice is best-effort, and the hiding write has
    already landed. The lock is released by then, so logging is safe (G3)."""
    try:
        # Lazy: borrow_notify imports this module.
        from app.services import borrow_notify
        borrow_notify.dispatch(results)
    except Exception as e:
        logger.warning("Borrow-request decline notice not queued: %s", type(e).__name__)


# --- readers ---------------------------------------------------------------

#: "A pending request this library can act on": pending, and its item is live
#: and not private. `items_live` for an approver's connection still shows
#: private items, so the visibility test is its own (G114: a request keeps its
#: foreign key while its item is hidden). The page list, `pending_count` and
#: `pending_count_for_item` all spell it, as the overdue readers share
#: `OVERDUE_CONDITION`. Alias `r` is `borrow_requests_live`. An `EXISTS`, not a
#: JOIN, so the count never materialises the view (G180).
ACTIONABLE_CONDITION = (
    "r.status = 'pending' AND EXISTS ("
    "SELECT 1 FROM items_live i WHERE i.id = r.item_id AND i.visibility <> 'private')"
)

#: Rows of other requests per library on the Borrowing page (decision 13).
BORROWING_RECENT_CAP = 20

_REQUESTER_NAME = (
    "COALESCE(NULLIF(TRIM(u.display_name), ''), u.username)"
)


def pending_for_library(db) -> list[dict]:
    """Every actionable pending request here, newest first."""
    rows = db.execute(
        "SELECT r.id, r.item_id, i.title, r.requester_id, "
        f"{_REQUESTER_NAME} AS requester_name, r.note, r.created_at "
        "FROM borrow_requests_live r "
        "JOIN items_live i ON i.id = r.item_id "
        "JOIN users u ON u.id = r.requester_id "
        f"WHERE {ACTIONABLE_CONDITION} "
        "ORDER BY r.created_at DESC, r.id DESC"
    ).fetchall()
    return [dict(r) for r in rows]


def decided_for_library(db, limit: int = 10) -> list[dict]:
    """The `limit` most recently decided requests here, newest first."""
    rows = db.execute(
        "SELECT r.id, r.item_id, i.title, r.requester_id, "
        f"{_REQUESTER_NAME} AS requester_name, r.note, r.created_at, "
        "r.status, r.reply, r.decided_at "
        "FROM borrow_requests_live r "
        "JOIN items_live i ON i.id = r.item_id "
        "JOIN users u ON u.id = r.requester_id "
        "WHERE r.status <> 'pending' "
        "ORDER BY COALESCE(r.decided_at, r.created_at) DESC, r.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def pending_count(db) -> int:
    """How many requests the library can act on, in one statement."""
    return db.execute(
        f"SELECT COUNT(*) FROM borrow_requests_live r WHERE {ACTIONABLE_CONDITION}"
    ).fetchone()[0]


def actionable_summary(db) -> tuple[int, int]:
    """`(how many, the highest id)` of the requests `pending_count` counts;
    `(0, 0)` when there are none."""
    row = db.execute(
        "SELECT COUNT(*), COALESCE(MAX(r.id), 0) FROM borrow_requests_live r "
        f"WHERE {ACTIONABLE_CONDITION}"
    ).fetchone()
    return row[0], row[1]


def any_actionable_after(db, request_id: int) -> bool:
    """Is there an actionable request with a higher id than `request_id`?"""
    return bool(db.execute(
        "SELECT EXISTS (SELECT 1 FROM borrow_requests_live r "
        f"WHERE r.id > ? AND {ACTIONABLE_CONDITION})",
        (request_id,),
    ).fetchone()[0])


def pending_count_for_item(db, item_id: int) -> int:
    """The same count for one item."""
    return db.execute(
        "SELECT COUNT(*) FROM borrow_requests_live r "
        f"WHERE r.item_id = ? AND {ACTIONABLE_CONDITION}",
        (item_id,),
    ).fetchone()[0]


def own_request_for_item(db, user_id: int, item_id: int) -> dict | None:
    """The user's own pending request for the item, in this library, or None."""
    row = db.execute(
        "SELECT id, note, created_at FROM borrow_requests_live "
        "WHERE item_id = ? AND requester_id = ? AND status = 'pending'",
        (item_id, user_id),
    ).fetchone()
    return dict(row) if row else None


def has_borrowing_rows(db, user_id: int) -> bool:
    """True when this library holds a request by the user or a borrower row
    linked to their account (decision 1)."""
    row = db.execute(
        "SELECT EXISTS (SELECT 1 FROM borrow_requests_live WHERE requester_id = ?) "
        "OR EXISTS (SELECT 1 FROM borrowers_live WHERE user_id = ?)",
        (user_id, user_id),
    ).fetchone()
    return bool(row[0])


#: The keys of one Borrowing request row, and of one loan row. Nothing else
#: may leave a library's connection: no item id, cover, location, borrower,
#: lender or decider name. `id` is the request's own, the one Cancel posts.
BORROWING_REQUEST_KEYS = (
    "id", "title", "authors", "media_type", "status", "reply",
    "created_at", "decided_at", "due_date", "loan_state",
)
BORROWING_LOAN_KEYS = ("title", "authors", "media_type", "checked_out", "due_date", "overdue")


def borrowing(user: dict | None) -> list[dict]:
    """The user's requests and loans in every library they belong to.

    One `{"id", "name", "requests", "loans"}` group per library that holds
    something, in library id order. Read through `cross_library.each_library`,
    so every connection is under `public_scope()`: an item made private is
    absent from both lists, in a library the user owns too (design fork 3).
    The one exception is a declined request, which stays with its title,
    authors and media type None: hiding an item declines its pending
    requests, and the requester is owed that answer.

    `requests`: every pending one, newest first, then the 20 most recent
    others. `loan_state` is derived for an approved request: `open`,
    `returned`, or `gone` when the loan row was deleted, so a request whose
    checkout is gone never reads as on loan. `loans`: every open loan of a
    borrower row linked to the user, oldest first.
    """
    if not user:
        return []
    # Lazy, as browse_query does: the router imports services at load.
    from app.routers.checkouts import OVERDUE_CONDITION, get_overdue_days

    uid = user["id"]

    def read(db):
        base = (
            "SELECT r.id, i.title, i.authors, i.media_type, r.status, r.reply, "
            "r.created_at, r.decided_at, c.due_date, "
            "CASE WHEN r.status <> 'approved' THEN NULL "
            "WHEN c.id IS NULL THEN 'gone' "
            "WHEN c.checked_in IS NULL THEN 'open' ELSE 'returned' END AS loan_state "
            "FROM borrow_requests_live r "
            "LEFT JOIN items_live i ON i.id = r.item_id "
            "LEFT JOIN checkouts_live c ON c.id = r.checkout_id "
            "WHERE r.requester_id = ? "
            # A declined request stays listed when its item is hidden, so
            # the requester sees the answer that hiding gave them
            # (`decline_pending_for_items`). Its title, authors and media
            # type are then NULL: this connection is `public_scope()`, so
            # the join finds no private or trashed row to read them from.
            "AND (i.id IS NOT NULL OR r.status = 'declined') "
        )
        pending = db.execute(
            base + "AND r.status = 'pending' ORDER BY r.created_at DESC, r.id DESC", (uid,)
        ).fetchall()
        recent = db.execute(
            base + "AND r.status <> 'pending' "
            "ORDER BY COALESCE(r.decided_at, r.created_at) DESC, r.id DESC LIMIT ?",
            (uid, BORROWING_RECENT_CAP),
        ).fetchall()
        loans = db.execute(
            "SELECT i.title, i.authors, i.media_type, c.checked_out, c.due_date, "
            f"({OVERDUE_CONDITION}) AS overdue "
            "FROM checkouts_live c "
            "JOIN items_live i ON i.id = c.item_id "
            "JOIN borrowers_live b ON b.id = c.borrower_id "
            "WHERE b.user_id = ? AND c.checked_in IS NULL "
            "ORDER BY c.checked_out ASC, c.id ASC",
            (get_overdue_days(db), uid),
        ).fetchall()
        requests = [dict(r) for r in (*pending, *recent)]
        loans = [dict(r) for r in loans]
        if not requests and not loans:
            return []
        return [{"requests": requests, "loans": loans}]

    return [
        {"id": lib["id"], "name": lib["name"], **rows[0]}
        for lib, rows in cross_library.each_library(user, read)
    ]
